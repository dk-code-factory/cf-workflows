"""Pure issue-only request snapshots through the real installed helper protocol."""
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import dk_pr_fix  # puts the checked-in helpers and portable fixtures on sys.path
import action
import git_fixture
from prfix import preparation
from prfix.core import read_artifact

OPERATION = 'issue_alternatives_snapshot_request'
REQUEST = {'repository': 'github.com/owner/repo', 'instructions': 'Compare the whole issue, preserving constraints.\n',
           'logical_run': 'issue_27', 'authorizations': {}}


class IssueSnapshot(unittest.TestCase):
    def setUp(self):
        owned = tempfile.TemporaryDirectory(prefix='issue-snapshot-')
        self.addCleanup(owned.cleanup)
        self.root = Path(owned.name) / 'checkout'
        self.root.mkdir()
        git_fixture.state(self)
        self.state = Path(self.state_dir)

    def call(self, operation=OPERATION, payload=None, *, phase='execute', key='issue-operation', execution='exec-1',
             checkpoint=None):
        request = {'protocol': 'action-v1', 'phase': phase,
            'input': {'operation': operation, 'payload': payload or {}},
            'context': {'operation_key': key, 'execution_fingerprint': execution}}
        if checkpoint is not None:
            request['checkpoint'] = checkpoint
        # No PR Ledger or provider may be reached by this local preparation.
        with patch.object(action, 'Ledger', side_effect=AssertionError('PR Ledger forbidden')), \
                patch.object(action, 'GitHub', side_effect=AssertionError('provider forbidden')):
            return action.handle('invoke', request, self.root)

    def stage(self, request):
        return git_fixture.stage_request(self, request)

    def test_repository_request_is_retained_exactly_without_a_pr(self):
        original = copy.deepcopy(REQUEST)
        reference = self.stage(original)
        result = self.call(payload={'request': reference})['result']['output']
        self.assertEqual(read_artifact(self.root, result['snapshot']), original)
        self.assertEqual(original, REQUEST)
        self.assertNotIn('pr', read_artifact(self.root, result['snapshot']))
        self.assertFalse(list(self.state.rglob('*.sqlite*')))
        # Optional public projection fields are not manufactured by snapshotting.
        minimal = {'repository': REQUEST['repository'], 'instructions': 'Issue text.'}
        result = self.call(payload={'request': self.stage(minimal)}, key='minimal')['result']['output']
        self.assertEqual(read_artifact(self.root, result['snapshot']), minimal)

    def test_reconcile_and_checkpoint_reuse_original_request_and_refuse_foreign_inputs(self):
        reference = self.stage(REQUEST)
        payload = {'request': reference}
        result = self.call(payload=payload)['result']
        (self.state / reference).write_text('{"repository":"changed"}')
        before = {str(p.relative_to(self.state)): p.read_bytes() for p in self.state.rglob('*') if p.is_file()}
        with patch.object(preparation, '_snapshot', side_effect=AssertionError('fresh snapshot forbidden')):
            observed = self.call(payload=payload, phase='reconcile')
            self.assertEqual((observed['outcome'], observed['result']), ('completed', result))
            self.assertTrue(self.call(payload=payload, phase='validate_checkpoint', checkpoint={'result': result})['valid'])
            self.assertFalse(self.call(payload=payload, phase='validate_checkpoint', checkpoint={'result': {}})['valid'])
        self.assertEqual(before, {str(p.relative_to(self.state)): p.read_bytes()
                                  for p in self.state.rglob('*') if p.is_file()})
        for changes in ({'execution': 'exec-2'}, {'payload': {'request': 'requests/' + 'f' * 64 + '.json'}}):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, 'identity conflict'):
                self.call(**{'payload': payload, **changes})

    def test_readonly_unstarted_phases_create_nothing_and_preserve_generic_pr_snapshot(self):
        payload = {'request': 'requests/' + 'a' * 64 + '.json'}
        self.assertEqual(self.call(payload=payload, phase='reconcile')['outcome'], 'no_effect')
        self.assertFalse(self.call(payload=payload, phase='validate_checkpoint', checkpoint={'result': {}})['valid'])
        self.assertEqual(list(self.state.iterdir()), [])
        pr = {'pr': 'https://github.com/owner/repo/pull/17', 'instructions': 'Compare PR.', 'logical_run': 'pr17'}
        reference = self.stage(pr)
        snapshot = self.call('snapshot_request', {'request': reference})['result']['output']['snapshot']
        self.assertEqual(read_artifact(self.root, snapshot), pr)
        with self.assertRaises(ValueError):
            self.call('snapshot_request', {'request': self.stage(REQUEST)}, key='generic-repo')
        with self.assertRaises(ValueError):
            preparation.validate_request(REQUEST)

    def test_closed_issue_shape_paths_and_authority_refuse_before_snapshot(self):
        cases = [None, [], {}, {**REQUEST, 'pr': 'https://github.com/owner/repo/pull/17'},
            {**REQUEST, 'repository': 'GitHub.com/owner/repo'}, {**REQUEST, 'repository': 'github.com/owner/repo/extra'},
            {**REQUEST, 'repository': 1}, {**REQUEST, 'instructions': ''}, {**REQUEST, 'instructions': 'x\0'},
            {**REQUEST, 'instructions': 'x' * (65536 + 1)}, {**REQUEST, 'logical_run': '../other'},
            {**REQUEST, 'logical_run': True}, {**REQUEST, 'logical_run': 'a' * 129},
            {**REQUEST, 'authorizations': []}, {**REQUEST, 'authorizations': {'post_findings': {}}},
            {**REQUEST, 'continuations': []}, {**REQUEST, 'maintain_other': {}}, {**REQUEST, 'target': 'a' * 40},
            {**REQUEST, 'validator': 'arbitrary'}, {**REQUEST, 'workflow': 'workflows/main.yml'}]
        for index, value in enumerate(cases):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.call(payload={'request': self.stage(value)}, key='invalid-' + str(index))
        reference = self.stage(REQUEST)
        for value in ('../outside.json', '/tmp/request.json', 'requests/short.json'):
            with self.subTest(path=value), self.assertRaises(ValueError):
                self.call(payload={'request': value}, key='path-' + value)
        with self.assertRaises(ValueError):
            self.call(payload={'request': reference, 'validator': 'caller'})
        wrong = self.state / ('requests/' + 'b' * 64 + '.json')
        wrong.write_bytes(b'{}')
        with self.assertRaisesRegex(ValueError, 'content name'):
            self.call(payload={'request': str(wrong.relative_to(self.state))}, key='wrong-content')
        linked = self.state / ('requests/' + 'c' * 64 + '.json')
        linked.symlink_to(self.state / reference)
        with self.assertRaisesRegex(ValueError, 'symlink'):
            self.call(payload={'request': str(linked.relative_to(self.state))}, key='linked')
