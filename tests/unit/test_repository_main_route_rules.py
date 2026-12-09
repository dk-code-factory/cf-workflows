"""Main repository route rules with literal requests and narrow snapshot/capture ports."""
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import call, patch

import dk_pr_fix  # noqa: F401 (exposes installed production helpers)
import action
from prfix import preparation, repository_drafting as local
from prfix.core import digest


class RepositoryMainRouteRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('main route rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        guard = patch.object(Path, 'resolve', autospec=True, side_effect=lambda path, strict=False: path)
        guard.start()
        self.addCleanup(guard.stop)
        self.root, self.base = Path('/unit/workspace'), Path('/unit/state')
        self.request = {'repository': 'github.com/owner/repo', 'instructions': 'Describe original local changes.',
                        'logical_run': 'main_drafting'}
        self.path = 'requests/' + 'a' * 64 + '.json'
        self.snapshot = 'artifacts/' + 'b' * 64 + '.json'
        self.controls = {'entry': 'dk-commit-message', 'mode': 'fix', 'tasks': ['draft-commit-message'],
            'permissions': {}, 'prompts': [], 'policy': {}, 'finalizers': [], 'reviewers': [],
            'settings': {}, 'turns': 8}
        for target, name, value in ((preparation, 'os', SimpleNamespace(environ={})),):
            guard = patch.object(target, name, value)
            guard.start()
            self.addCleanup(guard.stop)
        guard = patch.object(preparation, 'state_directory', return_value=self.base)
        self.state = guard.start()
        self.addCleanup(guard.stop)

    def invoke(self, operation, payload):
        return action._handle('invoke', {'protocol': 'action-v1', 'phase': 'execute',
            'input': {'operation': operation, 'payload': payload},
            'context': {'operation_key': 'main-operation', 'execution_fingerprint': 'exec-main-repository'}}, self.root)

    def test_repository_snapshot_entry_and_request_matrix_uses_actual_fixed_validators(self):
        staged = self.request
        def read(root, base, path, ident, fingerprint, *, validator):
            self.assertEqual((root, base, path), (self.root, self.base, self.path))
            self.assertEqual(ident, digest(['snapshot_request', 'main-operation']))
            validator(staged)
            return self.snapshot
        reference = 'artifacts/' + 'c' * 64 + '.json'
        with patch.object(preparation, '_snapshot', side_effect=read) as snapshot, \
             patch.object(preparation, 'artifact', return_value=reference) as artifact, \
             patch.object(preparation, 'atomic_json') as receipt:
            cases = [(self.request, ''), (self.request, 'unknown'),
                ({**self.request, 'pr': 'https://github.com/owner/repo/pull/7'}, 'dk-commit-message'),
                ({**self.request, 'authorizations': {}}, 'dk-commit-message'),
                ({'issue': 'github.com/owner/repo/1', 'instructions': 'Issue'}, 'dk-commit-message')]
            for staged, entry in cases:
                with self.subTest(staged=staged, entry=entry), self.assertRaises(ValueError):
                    self.invoke('snapshot_request', {'request': self.path, 'entry': entry})
            artifact.assert_not_called()
            receipt.assert_not_called()
            staged = self.request
            for entry in ('dk-commit-message', 'dk-issue'):
                payload = {'request': self.path, 'entry': entry}
                ident = digest(['snapshot_request', 'main-operation'])
                fingerprint = digest(['snapshot_request', payload, 'exec-main-repository'])
                result = {'output': {'snapshot': self.snapshot}, 'evidence': {'preparation': ident, 'input': fingerprint}}
                self.assertEqual(self.invoke('snapshot_request', payload),
                                 {'protocol': 'action-v1', 'phase': 'execute', 'result': result})
                snapshot.assert_called_with(self.root, self.base, self.path, ident, fingerprint,
                                            validator=(preparation._issue_request if entry == 'dk-issue'
                                                       else preparation._commit_message_request))
                artifact.assert_called_with(self.root, {'input': fingerprint, 'result': result})
                receipt.assert_called_with(self.base / 'preparations' / (ident + '.json'),
                                           {'input': fingerprint, 'artifact': reference})
        self.assertEqual(self.state.call_args_list, [call(self.root, create=True)] * 7)

    def test_repository_prepare_control_authority_matrix_refuses_before_local_capture(self):
        stop = BaseException('valid main repository preset reached local capture read port')
        with patch.object(preparation, 'read_artifact', return_value=self.request) as snapshot, \
             patch.object(local, 'capture', side_effect=stop) as capture:
            for key, value in [('entry', 'dk-issue'), ('permissions', {'push_commits': True}),
                               ('prompts', [{'text': 'custom'}]), ('policy', {'requirements': 'custom'}),
                               ('assignment_contract', 'cf-initial-assignment-v1')]:
                controls = {**self.controls, key: value}
                with self.subTest(control=key), self.assertRaises(ValueError):
                    self.invoke('prepare', {'snapshot': self.snapshot, 'controls': controls})
            capture.assert_not_called()
            with self.assertRaises(BaseException) as reached:
                self.invoke('prepare', {'snapshot': self.snapshot, 'controls': self.controls})
            self.assertIs(reached.exception, stop)
            target = {'version': 1, 'kind': 'repository_drafting', 'entry': 'dk-commit-message',
                'repository': self.request['repository'], 'request': self.request, 'request_digest': digest(self.request)}
            capture.assert_called_once_with(self.root, {'pr': None, 'target': target,
                'instructions': self.request['instructions'], 'settings': {}, '_resources': []})
            self.assertEqual(snapshot.call_args_list, [call(self.root, self.snapshot)] * 6)
