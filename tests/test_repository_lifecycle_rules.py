"""Repository lifecycle route and accepted-chain rules using literal read ports."""
import copy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

import dk_pr_fix  # noqa: F401 (exposes installed production helpers)
import action
from prfix import app, drafting, repository_drafting as repository
from prfix.core import canonical, digest
from prfix.prepare import CHECKLIST

AGENT = 'agent_' + '1' * 32


class RepositoryLifecycleRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('repository lifecycle rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        self.root = Path('/unit/workspace')
        request = {'repository': 'github.com/owner/repo', 'instructions': 'Describe the original local changes.'}
        self.target = {'version': 1, 'kind': 'repository_drafting', 'entry': 'dk-commit-message',
            'repository': request['repository'], 'request': request, 'request_digest': digest(request)}
        self.task = {'id': 'task-original', 'kind': 'inspection', 'required': True,
                     'definition': 'leaf', 'definition_digest': 'a' * 64, 'checklist': CHECKLIST}
        self.plan = {'target': self.target, 'logical_run': 'local_lifecycle', 'instructions': request['instructions'],
            'settings': {}, 'definitions': {'leaf': 'a' * 64}, 'resources': {}, 'authorizations': {},
            'tasks': [self.task], 'turns': 8, 'fingerprint': 'b' * 64, 'execution_fingerprint': 'c' * 64}
        self.snapshot = {'kind': 'repository_drafting_snapshot', 'target': self.target,
            'instructions': self.plan['instructions'], 'settings': {}, 'definitions': self.plan['definitions'],
            'resource_digests': {}, 'drafting': {'kind': 'drafting', 'entry': 'dk-commit-message'}}
        self.ledger = SimpleNamespace(root=self.root, db=Mock())
        self.ledger.db.execute.return_value = []
        self.reference = 'artifacts/' + 'd' * 64 + '.json'

    def assignment_values(self):
        # Frozen original claim coordinates for the literal snapshot/task above.
        claim = {'id': 'claim_bf2fbaf1a526ea1766ae341108efbe8cc9a1132d004d413924fc9e68488fda24', 'task': 'task-original', 'fingerprint': 'cb9e5b60e177bd2e2bf2502c3b83a75890846ab8d7a0aaef50dc513054da5ab8'}
        value = app._initial_assignment(self.root, None, self.ledger, self.plan, self.task,
                                        self.snapshot, {}, claim['id'], 0)
        value['drafting'] = self.snapshot['drafting']
        return claim, value

    def test_closed_operations_publication_controls_and_unknown_inputs_refuse_in_every_phase(self):
        def envelope(inputs, phase):
            return {'protocol': 'action-v1', 'phase': phase,
                'context': {'operation_key': 'original', 'execution_fingerprint': 'c' * 64},
                'input': {'plan': self.reference, **inputs}}
        with patch.object(Path, 'resolve', autospec=True, side_effect=lambda path, strict=False: path), \
             patch.object(app, 'load_plan', return_value=self.plan) as reader, \
             patch.object(repository, 'verify_binding') as binding, \
             patch.object(action, 'verify_closure') as closure, patch.object(action, 'Ledger') as ledger:
            count = 0
            for phase in ('bindings', 'execute', 'validate_checkpoint', 'reconcile'):
                cases = [(operation, {}) for operation in ('accept', 'turn_result', 'extend', 'continue', 'ci',
                    'alignment', 'publication_list', 'publication_execute', 'split_apply', 'decisions_answer', 'unknown')]
                cases += [(operation, {'task': 'task-original', 'publication': 'foreign'}) for operation in repository.OPERATIONS]
                cases.append(('claim', {'task': 'task-original', 'unknown': True}))
                for operation, inputs in cases:
                    with self.subTest(operation=operation, phase=phase), self.assertRaises(ValueError):
                        action._handle(operation, envelope(inputs, phase), self.root)
                    count += 1
            self.assertEqual(reader.call_args_list, [call(self.root, self.reference)] * count)
            binding.assert_not_called()
            closure.assert_not_called()
            ledger.assert_not_called()
            result = action._handle('claim', envelope({'task': 'task-original'}, 'bindings'), self.root)
            self.assertEqual(result['bindings']['logical_run'], 'local_lifecycle')
            self.assertEqual(result['bindings']['plan'], self.plan['fingerprint'])
            binding.assert_called_once_with(self.root, self.plan, self.reference)
            closure.assert_called_once_with(self.root, self.plan, 'c' * 64)
            ledger.assert_not_called()

    def test_original_assignment_invocation_report_contract_and_preferences_are_exact(self):
        claim, value = self.assignment_values()
        self.assertIs(repository.assignment(self.ledger, self.plan, self.task, claim, value), value)
        for field, foreign in (('invocation', 1), ('report_contract', 'foreign original report protocol'),
                               ('preferences', {'foreign': 'not part of the original assignment'})):
            changed = {**copy.deepcopy(value), field: foreign}
            with self.subTest(field=field), self.assertRaises(ValueError):
                repository.assignment(self.ledger, self.plan, self.task, claim, changed)

    def test_original_assignment_route_rejects_substituted_task_snapshot_authority_or_findings(self):
        claim, value = self.assignment_values()
        self.assertIs(repository.assignment(self.ledger, self.plan, self.task, claim, value), value)
        for changes in ({'instructions': 'foreign'}, {'authorization': {'push': True}}, {'findings': [{'id': 'foreign'}]},
                        {'verified_existing_fixes': {'foreign': {}}}, {'task': {**self.task, 'id': 'foreign'}},
                        {'snapshot': {**self.snapshot, 'definitions': {'leaf': 'f' * 64}}}):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, 'original assignment association'):
                repository.assignment(self.ledger, self.plan, self.task, claim, {**value, **changes})

    def test_current_chain_requires_same_claim_submission_and_accepted_native_agent(self):
        claim, delivered = self.assignment_values()
        coverage = app._fingerprint(self.snapshot, self.task)
        claim.update(state='complete', coverage=coverage, assignment='assignment-reference', report=self.reference, agent=AGENT)
        report = {'complete': True, 'checklist': [{'id': item['id'], 'status': 'completed', 'evidence': ['source']}
            for item in CHECKLIST], 'evidence': [{'id': 'source', 'path': 'code.py', 'sha256': 'e' * 64}], 'findings': [], 'blockers': []}
        wrapper = {'claim': claim['id'], 'agent': AGENT, 'round': 0, 'report': report}
        accepted = {'task': self.task['id'], 'kind': self.task['kind'], 'fingerprint': coverage, 'agent': AGENT,
                    'report': canonical(report).decode()}
        submission = {'agent': AGENT, 'report': canonical(report).decode()}
        def query(sql, parameters):
            if sql == "SELECT * FROM claims WHERE task=? AND state='complete' AND coverage=? ORDER BY rowid DESC":
                self.assertEqual(parameters, ('task-original', coverage))
                return SimpleNamespace(fetchall=lambda: [claim])
            if sql == 'SELECT * FROM accepted_reports WHERE reference=?':
                self.assertEqual(parameters, (self.reference,))
                row = accepted
            elif sql == 'SELECT * FROM submissions WHERE claim_id=? AND round=?':
                self.assertEqual(parameters, (claim['id'], 0))
                row = submission
            else:
                self.assertEqual(sql, 'SELECT max(round) FROM submissions WHERE claim_id=?')
                self.assertEqual(parameters, (claim['id'],))
                row = (0,)
            return SimpleNamespace(fetchone=lambda: row)
        self.ledger.db.execute.side_effect = query
        def read(root, reference):
            self.assertEqual(root, self.root)
            return copy.deepcopy({'assignment-reference': delivered, self.reference: wrapper}[reference])
        with patch.object(repository, 'bound_plan', return_value=self.plan) as bound, \
             patch.object(repository, 'assignment', return_value=delivered) as assignment, \
             patch.object(repository, 'read_artifact', side_effect=read), \
             patch.object(app, 'source_file', return_value='e' * 64) as source, \
             patch.object(drafting, 'check', return_value={'message': 'Validated original draft'}) as draft:
            self.assertEqual(repository.current(self.ledger, self.snapshot, self.task), claim)
            bound.assert_called_once_with(self.ledger)
            assignment.assert_called_once_with(self.ledger, self.plan, self.task, claim, delivered)
            self.assertEqual(source.call_args_list, [call(self.root, 'code.py')] * 2)
            draft.assert_called_once_with(self.root, self.plan, report, delivered)
            draft.reset_mock()
            for row in (claim, submission, accepted):
                row['agent'] = 'agent_' + '2' * 32
                with self.subTest(row=row), self.assertRaisesRegex(ValueError, 'accepted native association'):
                    repository.current(self.ledger, self.snapshot, self.task)
                row['agent'] = AGENT
            draft.assert_not_called()

    def test_public_completion_coordinates_require_closed_schema_and_artifact_shapes(self):
        proof = {'version': 1, 'kind': 'repository-drafting-public-proof-v1', 'plan': self.reference,
            'completion_operation': '1' * 64, 'plan_fingerprint': '2' * 64, 'logical_run': 'local_lifecycle',
            'target_digest': '3' * 64, 'input_digest': '4' * 64, 'reports': ['artifacts/' + '5' * 64 + '.json']}
        self.assertIs(repository.public_proof(proof), proof)
        for changes in ({'version': True}, {'plan': '../plan'}, {'logical_run': 'a.b'},
                        {'reports': []}, {'reports': proof['reports'] * 2}, {'publication': True},
                        {'completion_operation': 'foreign'}, {'target_digest': 'foreign'}):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, 'closed original'):
                repository.public_proof({**proof, **changes})
