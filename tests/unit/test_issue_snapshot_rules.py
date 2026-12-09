"""Issue snapshot shape, routing and readonly phase rules using literal values."""
import copy
from pathlib import Path
import unittest
from unittest.mock import patch

import dk_pr_fix  # noqa: F401 (exposes installed production helpers)
from prfix import alternatives, preparation
from prfix.core import STATE_ENV, digest

OPERATION = 'issue_alternatives_snapshot_request'
REQUEST = {'repository': 'github.com/owner/repo', 'instructions': 'Compare the whole issue, preserving constraints.\n',
           'logical_run': 'issue_27', 'authorizations': {}}


class IssueSnapshotRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('issue snapshot rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        self.root, self.base = Path('/unit/workspace'), Path('/unit/state')
        guard = patch.dict(preparation.os.environ, {STATE_ENV: ''})
        guard.start()
        self.addCleanup(guard.stop)

    def envelope(self, inputs, phase='execute'):
        return {'phase': phase, 'input': inputs,
            'context': {'operation_key': 'issue-operation', 'execution_fingerprint': 'exec-1'}}

    def test_closed_issue_shape_paths_and_authority_refuse_before_snapshot(self):
        original = copy.deepcopy(REQUEST)
        self.assertIs(alternatives.validate_issue_request(original), original)
        self.assertEqual(original, REQUEST)
        minimal = {'repository': REQUEST['repository'], 'instructions': 'Issue text.'}
        self.assertIs(alternatives.validate_issue_request(minimal), minimal)
        cases = [None, [], {}, {**REQUEST, 'pr': 'https://github.com/owner/repo/pull/17'},
            {**REQUEST, 'repository': 'GitHub.com/owner/repo'}, {**REQUEST, 'repository': 'github.com/owner/repo/extra'},
            {**REQUEST, 'repository': 1}, {**REQUEST, 'instructions': ''}, {**REQUEST, 'instructions': 'x\0'},
            {**REQUEST, 'instructions': 'x' * (65536 + 1)}, {**REQUEST, 'logical_run': '../other'},
            {**REQUEST, 'logical_run': True}, {**REQUEST, 'logical_run': 'a' * 129},
            {**REQUEST, 'authorizations': []}, {**REQUEST, 'authorizations': {'post_findings': {}}},
            {**REQUEST, 'continuations': []}, {**REQUEST, 'maintain_other': {}}, {**REQUEST, 'target': 'a' * 40},
            {**REQUEST, 'validator': 'arbitrary'}, {**REQUEST, 'workflow': 'workflows/main.yml'}]
        for index, value in enumerate(cases):
            with self.subTest(case=index), self.assertRaises(ValueError):
                alternatives.validate_issue_request(value)
        with self.assertRaises(ValueError):
            preparation.validate_request(REQUEST)

    def test_staged_request_path_shape_refuses_before_filesystem_lookup(self):
        with patch.object(Path, 'is_symlink', autospec=True, side_effect=AssertionError('invalid path reached filesystem')) as lookup:
            for value in ('../outside.json', '/tmp/request.json', 'requests/short.json',
                          'requests/' + 'A' * 64 + '.json', 'requests/' + 'a' * 64 + '.json/extra', '', None):
                with self.subTest(path=value), self.assertRaises(ValueError):
                    preparation._snapshot(self.root, self.base, value, 'identity', 'fingerprint',
                                          validator=alternatives.validate_issue_request)
            lookup.assert_not_called()
            stop = BaseException('valid staged path reached filesystem read port')
            lookup.side_effect = stop
            with self.assertRaises(BaseException) as reached:
                preparation._snapshot(self.root, self.base, 'requests/' + 'a' * 64 + '.json',
                    'identity', 'fingerprint', validator=alternatives.validate_issue_request)
            self.assertIs(reached.exception, stop)
            lookup.assert_called_once_with(self.base / 'requests')

    def test_issue_snapshot_routing_chooses_fixed_validator_and_writes_exact_receipt(self):
        inputs = {'request': 'requests/' + 'a' * 64 + '.json'}
        envelope = self.envelope(inputs)
        ident, fingerprint = digest([OPERATION, 'issue-operation']), digest([OPERATION, inputs, 'exec-1'])
        snapshot_ref, result_ref = 'artifacts/' + 'b' * 64 + '.json', 'artifacts/' + 'c' * 64 + '.json'
        result = {'output': {'snapshot': snapshot_ref}, 'evidence': {'preparation': ident, 'input': fingerprint}}
        with patch.object(preparation, 'state_directory', return_value=self.base) as state, \
             patch.object(preparation, '_snapshot', return_value=snapshot_ref) as snapshot, \
             patch.object(preparation, 'artifact', return_value=result_ref) as artifact, \
             patch.object(preparation, 'atomic_json') as atomic:
            self.assertEqual(preparation.handle(OPERATION, envelope, self.root, None),
                             {'protocol': 'action-v1', 'phase': 'execute', 'result': result})
        state.assert_called_once_with(self.root, create=True)
        snapshot.assert_called_once_with(self.root, self.base, inputs['request'], ident, fingerprint,
                                        validator=alternatives.validate_issue_request)
        artifact.assert_called_once_with(self.root, {'input': fingerprint, 'result': result})
        atomic.assert_called_once_with(self.base / 'preparations' / (ident + '.json'),
                                       {'input': fingerprint, 'artifact': result_ref})

    def test_caller_cannot_choose_issue_snapshot_validator_or_other_payload_fields(self):
        path = 'requests/' + 'a' * 64 + '.json'
        with patch.object(preparation, 'state_directory', return_value=self.base), \
             patch.object(preparation, '_snapshot') as snapshot, patch.object(preparation, 'artifact') as artifact:
            for inputs in ({}, {'request': path, 'validator': 'caller'}, {'request': path, 'entry': 'dk-issue'},
                           {'request': path, 'controls': {}}, [], None):
                with self.subTest(inputs=inputs), self.assertRaises(ValueError):
                    preparation.handle(OPERATION, self.envelope(inputs), self.root, None)
            snapshot.assert_not_called()
            artifact.assert_not_called()

    def test_unstarted_readonly_phases_need_no_state_snapshot_or_artifact_write(self):
        inputs = {'request': 'requests/' + 'a' * 64 + '.json'}
        ident = digest([OPERATION, 'issue-operation'])
        with patch.object(preparation, 'state_directory') as state, \
             patch.object(preparation, '_snapshot') as snapshot, patch.object(preparation, 'artifact') as artifact, \
             patch.object(preparation, 'atomic_json') as atomic:
            self.assertEqual(preparation.handle(OPERATION, self.envelope(inputs, 'reconcile'), self.root, None),
                {'protocol': 'action-v1', 'phase': 'reconcile', 'outcome': 'no_effect',
                 'proof': {'no_dispatch_or_publication': ident}})
            self.assertEqual(preparation.handle(OPERATION, self.envelope(inputs, 'validate_checkpoint'), self.root, None),
                {'protocol': 'action-v1', 'phase': 'validate_checkpoint', 'valid': False})
            bindings = preparation.handle(OPERATION, self.envelope(inputs, 'bindings'), self.root, None)
            self.assertEqual(bindings['bindings'], {'input': digest([OPERATION, inputs, 'exec-1']),
                                                   'execution_fingerprint': 'exec-1'})
            self.assertEqual(bindings['read_only_phases'], ['bindings', 'validate_checkpoint', 'reconcile'])
            state.assert_not_called()
            snapshot.assert_not_called()
            artifact.assert_not_called()
            atomic.assert_not_called()
