"""Mounted-input request, port and context rules without captured filesystems."""
import copy
from pathlib import Path
import unittest
from unittest.mock import patch

from tests.test_selected_capsule_rules import capsule_values, read_values
from prfix import selected_mounted_inputs as mounted

rc = mounted.rc


class MountedInputRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('mounted input rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        for name, value in (('monotonic', 100.0), ('monotonic_ns', 100_000_000_000)):
            clock = patch.object(rc.time, name, return_value=value)
            clock.start(); self.addCleanup(clock.stop)
        self.files, self.capsule, _, _, _ = capsule_values()
        self.port, self.before = read_values(self.capsule)
        self.raw = copy.deepcopy(self.capsule['original']['raw_request'])

    def context(self):
        source = mounted.mount.MountedSource(self.files, self.files,
            {'current_run': self.before, 'capture_identity': 'a' * 64}, 102.0, _seal=mounted.mount._SEAL)
        return mounted.SelectedMountedInputContext(self.files, source, self.capsule, {}, self.port,
                                                   Path('/unit/actions'), _seal=mounted._SEAL)

    def test_changed_request_values_refuse_the_original_request_binding(self):
        mounted._current_request(self.capsule, self.before, self.raw)
        self.raw['inputs']['request']['instructions'] += ' changed'
        with self.assertRaises(rc.RuntimeUnavailable):
            mounted._current_request(self.capsule, self.before, self.raw)

    def test_changed_original_host_digest_refuses_without_resealing(self):
        mounted._current_request(self.capsule, self.before, self.raw)
        self.before['provenance']['host_digest'] = 'f' * 64
        with self.assertRaises(rc.RuntimeUnavailable):
            mounted._current_request(self.capsule, self.before, self.raw)
        self.assertEqual(self.capsule['original']['scope']['host_digest'], '2' * 64)

    def test_each_original_provenance_value_and_raw_digest_remains_bound(self):
        mounted._current_request(self.capsule, self.before, self.raw)
        for field in self.before['provenance']:
            with self.subTest(field=field):
                changed = copy.deepcopy(self.before)
                changed['provenance'][field] = 'foreign'
                with self.assertRaises(rc.RuntimeUnavailable):
                    mounted._current_request(self.capsule, changed, self.raw)
        changed = copy.deepcopy(self.capsule)
        changed['original']['raw_request_value_sha256'] = 'f' * 64
        with self.assertRaises(rc.RuntimeUnavailable): mounted._current_request(changed, self.before, self.raw)

    def test_missing_or_expired_original_carrier_refuses_before_any_rpc(self):
        mounted._claim_port(self.port)
        self.assertEqual(self.port._inspection_deadline(2.0, require_caller=True), 102.0)
        for end in (None, 1):
            with self.subTest(end=end), patch.object(rc, '_rpc', side_effect=AssertionError('unexpected expired RPC')):
                self.port._caller_end_ns = end
                with self.assertRaises(rc.RuntimeUnavailable):
                    mounted.read(self.port, self.raw, _actions_root=Path('/unit/actions'))

    def test_arbitrary_ports_operations_and_unsealed_context_cannot_grant_authority(self):
        context = self.context()
        self.assertIs(mounted._family(context), mounted._LEGACY)
        self.assertEqual(context.original_inputs(), self.capsule['original'])
        with self.assertRaises(rc.RuntimeUnavailable):
            mounted.SelectedMountedInputContext({}, None, {}, {}, self.port, Path('/unit/actions'))
        for field, value in (('_phase', 'reconcile'), ('_operation', 'native_accept')):
            old = getattr(self.port, field)
            with self.subTest(field=field), patch.object(rc, '_rpc', side_effect=AssertionError('unexpected foreign RPC')):
                setattr(self.port, field, value)
                with self.assertRaises(rc.RuntimeUnavailable):
                    mounted.read(self.port, self.raw, _actions_root=Path('/unit/actions'))
            setattr(self.port, field, old)
        with patch.object(rc, '_rpc', side_effect=AssertionError('unexpected arbitrary-port RPC')):
            with self.assertRaises(rc.RuntimeUnavailable): mounted.read(object(), self.raw)

    def test_context_has_detached_original_values_and_same_end_without_claim_permit(self):
        context = self.context()
        saved = copy.deepcopy(self.capsule['original'])
        self.capsule['original']['raw_request']['changed'] = True
        first = context.original_inputs(); first['raw_request']['changed'] = True
        self.assertEqual(context.original_inputs(), saved)
        self.assertEqual(context.deadline, 102.0)
        self.assertEqual(context.caller_end_ns, self.port._caller_end_ns)
        self.assertFalse(hasattr(context, 'before_reserve'))
        with patch.object(rc.time, 'monotonic', return_value=context.deadline):
            with self.assertRaises(rc.RuntimeUnavailable): context.original_inputs()
