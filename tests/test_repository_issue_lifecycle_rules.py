"""Repository issue lifecycle operation/phase guards with literal validated plan ports."""
import copy
from pathlib import Path
import unittest
from unittest.mock import call, patch

import dk_pr_fix  # noqa: F401 (exposes installed production helpers)
import action
from prfix import app, repository_drafting as drafting
from prfix.core import digest


class RepositoryIssueLifecycleRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('repository issue lifecycle rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        self.root = Path('/unit/workspace')
        self.reference = 'artifacts/' + 'a' * 64 + '.json'
        request = {'repository': 'github.com/owner/repo', 'instructions': 'Draft the missing test issue.'}
        target = {'version': 1, 'kind': 'repository_drafting', 'entry': 'dk-issue',
                  'repository': request['repository'], 'request': request, 'request_digest': digest(request)}
        self.plan = {'target': target, 'tasks': [{'id': 'task-original'}], 'turns': 8,
            'logical_run': 'issue_lifecycle', 'fingerprint': 'b' * 64, 'execution_fingerprint': 'c' * 64,
            'definitions': {'leaf': 'd' * 64}, 'authorizations': {}, 'options': {'permissions': {}}}

    def envelope(self, inputs, phase):
        return {'protocol': 'action-v1', 'phase': phase,
            'context': {'operation_key': 'original-operation', 'execution_fingerprint': self.plan['execution_fingerprint']},
            'input': {'plan': self.reference, **inputs}}

    def test_publication_operation_and_phase_matrix_refuses_before_binding_closure_or_ledger(self):
        with patch.object(Path, 'resolve', autospec=True, side_effect=lambda path, strict=False: path), \
             patch.object(app, 'load_plan', return_value=self.plan) as plan_reader, \
             patch.object(drafting, 'verify_binding') as binding, \
             patch.object(action, 'verify_closure') as closure, patch.object(action, 'Ledger') as ledger:
            for operation, inputs in [('publication_list', {'kind': 'all'}), ('publication_prepare', {}),
                    ('publication_execute', {}), ('publication_record', {}), ('publication_recover', {}),
                    ('claim', {'task': 'task-original', 'publication': 'invented'})]:
                for phase in ('bindings', 'execute', 'validate_checkpoint', 'reconcile'):
                    with self.subTest(operation=operation, phase=phase), self.assertRaises(ValueError):
                        action._handle(operation, self.envelope(inputs, phase), self.root)
            self.assertEqual(plan_reader.call_args_list, [call(self.root, self.reference)] * 24)
            binding.assert_not_called()
            closure.assert_not_called()
            ledger.assert_not_called()
            result = action._handle('publication_list', self.envelope({'kind': 'ordinary'}, 'bindings'), self.root)
            self.assertEqual(result['bindings'], {'format': action.FORMAT, 'plan': self.plan['fingerprint'],
                'logical_run': 'issue_lifecycle', 'execution_fingerprint': 'c' * 64, 'definitions': self.plan['definitions']})
            self.assertEqual(result['read_only_phases'], ['bindings', 'validate_checkpoint', 'reconcile'])
            binding.assert_called_once_with(self.root, self.plan, self.reference)
            closure.assert_called_once_with(self.root, self.plan, 'c' * 64)
            ledger.assert_not_called()

    def test_guard_allows_only_ordinary_empty_barrier_and_internal_native_delivery(self):
        for inputs in ({}, {'kind': 'ordinary'}, {'kind': 'ordinary', 'plan': self.reference}):
            self.assertIsNone(drafting.guard(self.plan, 'publication_list', inputs))
        for inputs in ({'kind': 'all'}, {'kind': 'ordinary', 'sources': []},
                       {'kind': 'ordinary', 'publication': 'foreign'}):
            with self.subTest(inputs=inputs), self.assertRaises(ValueError):
                drafting.guard(self.plan, 'publication_list', inputs)
        for operation in ('accept', 'turn_result'):
            with self.subTest(operation=operation):
                self.assertIsNone(drafting.guard(self.plan, operation, {}, native_delivery=True))
                with self.assertRaisesRegex(ValueError, 'outside closed'):
                    drafting.guard(self.plan, operation, {})
                with self.assertRaisesRegex(ValueError, 'cannot publish'):
                    drafting.guard(self.plan, operation, {'publication': 'foreign'}, native_delivery=True)

    def test_claim_keeps_fixed_task_turn_count_payload_and_nonnegative_cycle(self):
        valid = {'task': 'task-original', 'turns': 8, 'payload': {'original': True}, 'cycle': 0}
        self.assertIsNone(drafting.guard(self.plan, 'claim', valid))
        self.assertIsNone(drafting.guard(self.plan, 'claim', {'task': 'task-original'}))
        for changes in ({'task': 'foreign'}, {'turns': 9}, {'turns': True}, {'payload': []},
                        {'cycle': -1}, {'cycle': True}, {'publication': 'invented'}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                drafting.guard(self.plan, 'claim', {**valid, **changes})

    def test_empty_publication_barrier_requires_validated_issue_without_any_write_authority(self):
        with patch.object(drafting, 'validate_plan', return_value=self.plan) as validate:
            self.assertEqual(drafting.publications(self.root, self.plan), {'items': []})
            validate.assert_called_once_with(self.root, self.plan, 'c' * 64)
            for field, value in (('authorizations', {'create_issue': {'source': 'chat:1'}}),
                                 ('options', {'permissions': {'create_issue': True}})):
                plan = {**copy.deepcopy(self.plan), field: value}
                with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'authority is unavailable'):
                    drafting.publications(self.root, plan)
                validate.assert_called_with(self.root, plan, 'c' * 64)
            plan = copy.deepcopy(self.plan)
            plan['target']['entry'] = 'dk-commit-message'
            with self.assertRaisesRegex(ValueError, 'authority is unavailable'):
                drafting.publications(self.root, plan)

    def test_barrier_checkpoint_accepts_only_exact_current_empty_publication_projection(self):
        with patch.object(drafting, 'validate_plan', return_value=self.plan) as validate:
            for output, expected in (({'items': []}, True), ({'items': [], 'ready': True}, False),
                                     ({'items': [{'id': 'invented'}]}, False), ({}, False), ([], False)):
                with self.subTest(output=output):
                    self.assertIs(drafting.checkpoint('publication_list', self.root, object(), self.plan,
                        {'kind': 'ordinary'}, output), expected)
            self.assertEqual(validate.call_args_list, [call(self.root, self.plan, 'c' * 64)] * 5)
