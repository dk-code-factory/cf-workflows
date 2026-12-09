"""Pure decoder checks for the engine-carried original helper deadline."""
import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.test_runtime_contract_rules import (envelope, rc, current, component_evidence as evidence,
    native_inputs, contract_values, DEFINITION, NATIVE, ROOT, RESOURCE)


def carried(end=100_500_000_000):
    value = envelope()
    value['caller_deadline'] = {'version': 1, 'clock': 'linux-clock-monotonic-v1', 'end_ns': end,
        'scope': {'phase': value['phase'], 'context': {key: item for key, item in value['context'].items()
            if key not in ('execution_fingerprint', 'credential_refs')}, 'runtime_owner': dict(value['runtime_owner'])}}
    return value


class CallerDeadline(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('deadline rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)

    def test_shared_helper_decoder_requires_only_original_carrier_and_reuses_clipped_end(self):
        value = carried(); value.pop('task_state')
        value['input']['operation'] = 'issue-private-procedure'
        with patch.object(rc.time, 'monotonic_ns', return_value=100_000_000_000), \
             patch.object(rc.time, 'monotonic', return_value=100.0):
            end = rc.caller_deadline(value)
            self.assertLessEqual(end, 100.5)
            self.assertAlmostEqual(end, 100.5)
            self.assertEqual(rc.caller_deadline(envelope(), required=False), 102.0)
            for injury in ('absent', 'scope', 'owner-type', 'context-type', 'protocol', 'phase', 'payload', 'bool-end'):
                changed = copy.deepcopy(value)
                if injury == 'absent': changed.pop('caller_deadline')
                elif injury == 'scope': changed['caller_deadline']['scope']['context']['operation_key'] = 'foreign'
                elif injury == 'owner-type':
                    changed['runtime_owner']['generation'] = True
                    changed['caller_deadline']['scope']['runtime_owner']['generation'] = True
                elif injury == 'context-type':
                    changed['context']['attempt'] = True
                    changed['caller_deadline']['scope']['context']['attempt'] = True
                elif injury == 'protocol': changed['protocol'] = 'other'
                elif injury == 'phase': changed['phase'] = 'other'
                elif injury == 'payload': changed['input']['payload']['caller_deadline'] = changed.pop('caller_deadline')
                else: changed['caller_deadline']['end_ns'] = True
                with self.subTest(injury=injury), self.assertRaises(rc.RuntimeUnavailable):
                    rc.caller_deadline(changed)

    def test_original_end_clips_read_cap_and_absent_envelope_keeps_legacy(self):
        with patch.object(rc.time, 'monotonic_ns', return_value=100_000_000_000), \
             patch.object(rc.time, 'monotonic', return_value=100.0):
            port = rc.RuntimeComponentPort.from_engine_envelope(carried())
            self.assertAlmostEqual(port._inspection_deadline(require_caller=True), 100.5)
            self.assertLessEqual(port._inspection_deadline(require_caller=True), 100.5)
            wide = rc.RuntimeComponentPort.from_engine_envelope(carried(150_000_000_000))
            self.assertEqual(wide._inspection_deadline(require_caller=True), 102.0)
            legacy = rc.RuntimeComponentPort.from_engine_envelope(envelope())
            self.assertEqual(legacy._inspection_deadline(), 102.0)
            with self.assertRaises(rc.RuntimeUnavailable):
                legacy._inspection_deadline(require_caller=True)

    def test_closed_types_scope_and_clock_refuse_before_any_rpc(self):
        with patch.object(rc.time, 'monotonic_ns', return_value=100_000_000_000), \
             patch.object(rc, '_rpc', side_effect=AssertionError('decoder called RPC')):
            for injury in ('version', 'clock', 'end-bool', 'end-float', 'end-text', 'end-wide', 'expired',
                           'phase', 'context', 'owner', 'extra', 'context-extra', 'context-bool'):
                value = carried(); deadline = value['caller_deadline']
                if injury == 'version': deadline['version'] = True
                elif injury == 'clock': deadline['clock'] = 'wall-clock'
                elif injury == 'end-bool': deadline['end_ns'] = True
                elif injury == 'end-float': deadline['end_ns'] = float(deadline['end_ns'])
                elif injury == 'end-text': deadline['end_ns'] = str(deadline['end_ns'])
                elif injury == 'end-wide': deadline['end_ns'] = 1 << 63
                elif injury == 'expired': deadline['end_ns'] = 100_000_000_000
                elif injury == 'phase': deadline['scope']['phase'] = 'validate_checkpoint'
                elif injury == 'context': deadline['scope']['context']['operation_key'] = 'foreign'
                elif injury == 'owner': deadline['scope']['runtime_owner']['generation'] += 1
                elif injury == 'extra': deadline['timeout'] = 2
                elif injury == 'context-extra': deadline['scope']['context']['credential_refs'] = 'foreign'
                else: deadline['scope']['context']['attempt'] = True
                with self.subTest(injury=injury), self.assertRaises(rc.RuntimeUnavailable):
                    rc.RuntimeComponentPort.from_engine_envelope(value)

    def test_expiry_is_rechecked_and_payload_cannot_create_original_authority(self):
        original = carried()
        with patch.object(rc.time, 'monotonic_ns', return_value=100_000_000_000):
            port = rc.RuntimeComponentPort.from_engine_envelope(original)
        original['caller_deadline']['end_ns'] = 999_000_000_000
        with patch.object(rc.time, 'monotonic_ns', return_value=101_000_000_000), \
             patch.object(rc.time, 'monotonic', return_value=101.0):
            with self.assertRaises(rc.RuntimeUnavailable):
                port._inspection_deadline(require_caller=True)
        value = envelope(); value['input']['payload']['caller_deadline'] = copy.deepcopy(carried()['caller_deadline'])
        with patch.object(rc.time, 'monotonic', return_value=100.0):
            port = rc.RuntimeComponentPort.from_engine_envelope(value)
            with self.assertRaises(rc.RuntimeUnavailable):
                port._inspection_deadline(require_caller=True)


    def test_original_expiry_precedes_source_reads_and_rpc(self):
        with patch.object(rc.time, 'monotonic_ns', return_value=100_000_000_000):
            port = rc.RuntimeComponentPort.from_engine_envelope(carried())
        with patch.object(rc.time, 'monotonic_ns', return_value=101_000_000_000), \
             patch.object(rc, '_contract', side_effect=AssertionError('source read after expiry')), \
             patch.object(rc, '_rpc', side_effect=AssertionError('RPC after expiry')):
            with self.assertRaises(rc.RuntimeUnavailable):
                port.inspect_initial({}, object())

    def test_all_original_fence_reads_share_one_clipped_end(self):
        # This invents RPC controls deliberately; it verifies deadline plumbing,
        # never authenticates a runtime or provider observation.
        ends = []
        def read(descriptor, query, deadline):
            ends.append(deadline)
            return current() if query['operation'] == 'get_current_run' else evidence(query['component']['inputs'])
        contract, bindings = contract_values()
        assets = {RESOURCE: rc.go_json(contract), 'native.yml': NATIVE, 'agents/leaf.yaml': DEFINITION}
        def asset(root, relative):
            self.assertEqual(root, ROOT)
            return assets[relative]
        with patch.object(rc.time, 'monotonic_ns', return_value=100_000_000_000), \
             patch.object(rc.time, 'monotonic', return_value=100.0), patch.object(rc, '_rpc', side_effect=read), \
             patch.object(rc, '_read_file', side_effect=asset):
            port = rc.RuntimeComponentPort.from_engine_envelope(carried())
            port.inspect_initial(native_inputs(), bindings, _actions_root=ROOT)
        self.assertEqual(len(ends), 3)
        self.assertEqual(len(set(ends)), 1)
        self.assertLessEqual(ends[0], 100.5)
        self.assertAlmostEqual(ends[0], 100.5)
