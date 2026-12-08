"""Iteration identity and original-deadline rules with literal inputs and read ports."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from tests import dk_pr_fix  # noqa: F401 (installed helper import path only)
from prfix import capture, core, preparation, runtime_controls
from prfix.iteration import capture_identity

PR = 'https://github.com/owner/repo/pull/7'
REQUEST = {'pr': PR, 'instructions': 'Keep the exact original instruction.'}
PULL = {'html_url': PR, 'number': 7, 'user': {'id': 7, 'login': 'OriginalAuthor'}}
VIEWER = {'id': 9, 'login': 'OriginalActor'}


def envelope(phase='execute', end_ns=4_000_000_000):
    context = {'run_id': 'a' * 32, 'job_id': 'capture', 'step_id': 'identity', 'iteration': 1,
        'attempt_id': 'original-attempt', 'attempt': 1, 'generation': 1, 'operation_key': 'original-identity',
        'execution_fingerprint': 'b' * 64, 'credential_refs': 'private-reference'}
    owner = {'run_id': 'c' * 32, 'generation': 1}
    return {'protocol': 'action-v1', 'phase': phase, 'context': context, 'runtime_owner': owner,
        'caller_deadline': {'version': 1, 'clock': 'linux-clock-monotonic-v1', 'end_ns': end_ns,
            'scope': {'phase': phase, 'context': {key: value for key, value in context.items()
                if key not in ('execution_fingerprint', 'credential_refs')}, 'runtime_owner': copy.deepcopy(owner)}},
        'input': {'request': 'requests/' + 'd' * 64 + '.json'}}


class IdentityRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('iteration identity rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        for target, value in (('time.monotonic', 1.0), ('time.monotonic_ns', 1_000_000_000)):
            clock = patch(target, return_value=value)
            clock.start()
            self.addCleanup(clock.stop)
        self.root = Path('/unit/repository')
        self.provider = Mock(spec=['pull_request', 'viewer'])
        self.provider.pull_request.return_value = copy.deepcopy(PULL)
        self.provider.viewer.return_value = copy.deepcopy(VIEWER)

    def test_two_original_reads_capture_only_positive_immutable_ids_without_authority(self):
        with patch.dict(preparation.os.environ, {core.STATE_ENV: ''}), \
                patch.object(preparation, 'state_directory') as directory:
            bindings = preparation.handle('iter_identity', envelope('bindings'), self.root, self.provider)
        self.assertEqual(bindings['read_only_phases'], ['bindings', 'validate_checkpoint', 'reconcile'])
        directory.assert_not_called()
        self.assertEqual(self.provider.mock_calls, [])
        result = capture_identity(self.root, self.provider, REQUEST, envelope())
        self.assertEqual(result, {'version': 1, 'pr': PR, 'number': 7,
            'author': {'id': 7, 'login': 'OriginalAuthor'}, 'actor': {'id': 9, 'login': 'OriginalActor'},
            'authority': 'none', 'reads': ['pull_request', 'viewer']})
        self.provider.pull_request.assert_called_once_with(PR)
        self.provider.viewer.assert_called_once_with('github.com')
        self.assertNotIn('private-reference', json.dumps(result))
        self.assertNotIn('caller_deadline', json.dumps(result))

    def test_no_missing_or_foreign_deadline_scope_and_no_payload_identity_inference(self):
        for mutation in ('missing', 'expired', 'owner', 'action'):
            value = envelope()
            if mutation == 'missing': value.pop('caller_deadline')
            elif mutation == 'expired': value['caller_deadline']['end_ns'] = 999_999_999
            elif mutation == 'owner': value['runtime_owner'] = {**value['runtime_owner'], 'generation': 2}
            else: value['context']['operation_key'] = 'foreign'
            with self.subTest(mutation=mutation), self.assertRaises((ValueError, runtime_controls.RuntimeUnavailable)):
                capture_identity(self.root, self.provider, REQUEST, value)
        self.assertEqual(self.provider.mock_calls, [])
        value = envelope(); value['input']['identity'] = {'author': 7, 'actor': 9}
        with patch.dict(preparation.os.environ, {core.STATE_ENV: ''}), \
                patch.object(preparation, 'state_directory', return_value=Path('/unit/state')), \
                patch.object(preparation, '_snapshot') as snapshot, \
                self.assertRaisesRegex(ValueError, 'only the original staged request path'):
            preparation.handle('iter_identity', value, self.root, self.provider, engine_envelope=value)
        snapshot.assert_not_called()
        self.assertEqual(self.provider.mock_calls, [])

    def test_foreign_pr_or_invalid_account_never_becomes_identity(self):
        self.assertEqual(capture_identity(self.root, self.provider, REQUEST, envelope())['author']['id'], 7)
        for mutation in ('foreign', 'number', 'missing', 'zero', 'boolean', 'login'):
            value = copy.deepcopy(PULL)
            if mutation == 'foreign': value['html_url'] = 'https://github.com/foreign/repo/pull/7'
            elif mutation == 'number': value['number'] = 8
            elif mutation == 'missing': value['user'].pop('id')
            elif mutation == 'zero': value['user']['id'] = 0
            elif mutation == 'boolean': value['user']['id'] = True
            else: value['user']['login'] = ''
            self.provider.pull_request.return_value = value
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                capture_identity(self.root, self.provider, REQUEST, envelope())
        self.provider.pull_request.return_value = copy.deepcopy(PULL)
        for value in ({}, {'id': 0, 'login': 'actor'}, {'id': True, 'login': 'actor'}, {'id': 9, 'login': ''}):
            self.provider.viewer.return_value = value
            with self.subTest(actor=value), self.assertRaises(ValueError):
                capture_identity(self.root, self.provider, REQUEST, envelope())

    def test_default_transport_reads_only_exact_pr_and_viewer_with_original_command_end(self):
        records = []
        def run(root, args, data, **controls):
            records.append((root, args, data, controls))
            self.assertLessEqual(controls['original_end'], 4.0)
            self.assertTrue(controls['export_deadline'])
            if args[-1] == 'repos/owner/repo/pulls/7': return json.dumps(PULL).encode()
            self.assertEqual(args[-1], 'user')
            return json.dumps(VIEWER).encode()
        with patch.object(capture, 'run', side_effect=run):
            result = capture_identity(self.root, None, REQUEST, envelope())
        self.assertEqual(result['actor']['id'], 9)
        self.assertEqual(len(records), 2)
        for root, args, data, controls in records:
            self.assertEqual(root, self.root)
            self.assertEqual(args[:6], ['gh', 'api', '--hostname', 'github.com', '--method', 'GET'])
            self.assertIsNone(data)

    def test_expiry_after_either_read_keeps_the_original_end(self):
        for moments, reads in (([1.0, 4.0], 0), ([1.0, 1.0, 4.0], 1)):
            self.provider.reset_mock()
            with self.subTest(moments=moments), patch('time.monotonic', side_effect=moments), \
                    self.assertRaisesRegex(TimeoutError, 'original identity capture deadline elapsed'):
                capture_identity(self.root, self.provider, REQUEST, envelope())
            self.provider.pull_request.assert_called_once()
            self.assertEqual(self.provider.viewer.call_count, reads)
