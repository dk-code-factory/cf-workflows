"""Original reader proof and association rules with literal bytes and retained-plan ports."""
import copy
import hashlib
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

import dk_pr_fix  # noqa: F401 (exposes installed production helpers)
import repository_drafting_read as reader
from cf_workflows import admission, installed_workflow_state, installed_workflows
from prfix import repository_drafting as local
from prfix.core import canonical, digest


def proof():
    return {'version': 1, 'kind': 'repository-drafting-public-proof-v1',
        'plan': 'artifacts/' + 'a' * 64 + '.json', 'completion_operation': 'b' * 64,
        'plan_fingerprint': 'c' * 64, 'logical_run': 'original-proof',
        'target_digest': 'd' * 64, 'input_digest': 'e' * 64,
        'reports': ['artifacts/' + 'f' * 64 + '.json']}


class RepositoryOriginalProofRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('original proof rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        self.root = Path('/unit/workspace')

    def test_ordinary_pr_null_compatibility_requires_closed_boolean_outputs(self):
        port = object.__new__(installed_workflows.MainTransport)
        port.contract = installed_workflow_state.contract('dk-pr-fix')
        original = {'complete': True, 'ready': True, 'clean_review': True, 'provisional': False}
        self.assertEqual(port._outputs({'outputs': original}), original)
        self.assertEqual(port._outputs({'outputs': {**original, 'repository_drafting': None}}), original)
        for value in ({}, False, 1, 'foreign'):
            with self.subTest(non_null=value), self.assertRaises(admission.AdmissionError):
                port._outputs({'outputs': {**original, 'repository_drafting': value}})
        with self.assertRaises(admission.AdmissionError):
            port._outputs({'outputs': {**original, 'unknown': None}})

    def test_closed_original_proof_shape_rejects_before_state_and_valid_coordinates_reach_read_port(self):
        value = proof()
        self.assertIs(local.public_proof(value), value)
        stop = BaseException('valid closed proof reached state-directory read port')
        with patch.object(reader.core, 'state_directory', side_effect=stop) as state:
            for change in ({'version': True}, {'kind': 'foreign'}, {'plan': '../plan.json'},
                    {'completion_operation': 'foreign'}, {'plan_fingerprint': 'C' * 64},
                    {'logical_run': '../foreign'}, {'target_digest': None}, {'input_digest': False},
                    {'reports': []}, {'reports': value['reports'] * 2}, {'reports': ['../report']},
                    {'local_draft': {'title': 'injected'}}):
                with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'closed original'):
                    reader.read(self.root, 'requests/' + '0' * 64 + '.json', {**value, **change})
            state.assert_not_called()
            with self.assertRaises(BaseException) as reached:
                reader.read(self.root, 'requests/' + '0' * 64 + '.json', value)
            self.assertIs(reached.exception, stop)
            state.assert_called_once_with(self.root)

    def test_request_plan_fingerprint_run_and_target_associations_precede_ledger_read(self):
        request = {'repository': 'github.com/owner/repo', 'instructions': 'Describe original changes.',
                   'logical_run': 'original-proof'}
        data = canonical(request)
        reference = 'requests/' + hashlib.sha256(data).hexdigest() + '.json'
        target = {'version': 1, 'kind': 'repository_drafting', 'entry': 'dk-commit-message',
            'repository': request['repository'], 'request': request, 'request_digest': digest(request)}
        plan = {'target': target, 'logical_run': 'original-proof', 'fingerprint': 'c' * 64,
                'execution_fingerprint': 'original-execution'}
        original = {**proof(), 'target_digest': digest(target)}
        stop = BaseException('associated original proof reached pinned database read port')
        namespace = Path('/unit/state')
        database = reader.core.ledger_path(namespace, plan['logical_run']).relative_to(namespace).as_posix()
        def pin(path, limit=None):
            if path == database:
                self.assertIsNone(limit)
                raise stop
            self.assertIn((path, limit), ((reference, reader.core.MAX_JSON), (original['plan'], 16 << 20)))
            return 11
        held = SimpleNamespace(pin=Mock(side_effect=pin), close=Mock())
        with patch.object(reader.core, 'state_directory', return_value=namespace), \
             patch.object(reader, '_OriginalFiles', return_value=held) as files, \
             patch.object(reader, 'os', SimpleNamespace(pread=Mock(return_value=data))) as source, \
             patch.object(reader.core, 'read_artifact', return_value=plan) as artifact, \
             patch.object(local, 'validate_plan', return_value=plan) as validated, \
             patch.object(reader.core, 'Ledger', side_effect=AssertionError('foreign association reached SQLite')) as ledger:
            for change in ({'plan_fingerprint': '0' * 64}, {'logical_run': 'foreign'},
                           {'target_digest': '0' * 64}):
                with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'request, plan and proof association'):
                    reader.read(self.root, reference, {**original, **change})
            foreign = copy.deepcopy(plan)
            foreign['target']['request']['instructions'] = 'Foreign exact ask.'
            artifact.return_value = foreign
            with self.assertRaisesRegex(ValueError, 'request, plan and proof association'):
                reader.read(self.root, reference, original)
            artifact.return_value = plan
            with self.assertRaises(BaseException) as reached:
                reader.read(self.root, reference, original)
            self.assertIs(reached.exception, stop)
            ledger.assert_not_called()
            self.assertEqual(files.call_args_list, [call(namespace)] * 5)
            self.assertEqual(source.pread.call_args_list, [call(11, reader.core.MAX_JSON + 1, 0)] * 5)
            self.assertEqual(artifact.call_args_list, [call(self.root, original['plan'])] * 5)
            self.assertEqual(validated.call_args_list, [call(self.root, plan, plan['execution_fingerprint'])] * 3 +
                [call(self.root, foreign, foreign['execution_fingerprint']), call(self.root, plan, plan['execution_fingerprint'])])
            self.assertEqual(held.pin.call_args_list.count(call(database)), 1)
            self.assertEqual(held.close.call_count, 5)
