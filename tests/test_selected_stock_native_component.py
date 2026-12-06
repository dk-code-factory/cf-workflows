"""Opt-in genuine native component; exact engine/assets must be frozen first.

This intentionally consumes an explicit reviewed tuple. Missing prerequisites
are incomplete coverage, and the piece runner must reject skipped selectors.
Public CF claim/report acceptance remains held regardless of this component.
The positive Codex component admits empty selected effort. Requested high
selected effort remains unsupported and is not qualified by this component.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts.build_selected_native_packet import freeze

ENGINE_COMPONENT_FILES = {
    'pkg/clirunner/cf_selected_native_component_test.go':
        'df777f7c9c464ad1159022da9444e6e0e32d5f2b93076ab4b04f150648fb14df',
    'pkg/clirunner/cf_selected_native_loopback_test.go':
        '0eceba0f5b5874fc5a2d0686603b39592b3222366405c4d0a062d9594fd22f09',
    'pkg/clirunner/cf_selected_native_gateway_test.go':
        'bc6485ff195972b96442f1692a4921a5448362c5f7c4b423bbbad342e6cd003e',
}


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        while data := stream.read(1 << 20):
            h.update(data)
    return h.hexdigest()


class SelectedStockNative(unittest.TestCase):
    def setUp(self):
        # Keep the catalog's explicit component opt-in visible in the lifecycle.
        engine = os.environ.get('CF_PLAN_ENGINE')
        if not engine:
            self.skipTest('requires the exact frozen stock-native component probe')
        self.engine = Path(engine).resolve()
        self.assertTrue(self.engine.is_file() and os.access(self.engine, os.X_OK))

    def test_codex_original_invocation_continuation_sibling_verifier_and_recovery(self):
        self.qualify(False, False)

    def test_claude_required_child_continuation_sibling_verifier_and_recovery(self):
        self.qualify(True, False)

    def test_codex_consumed_attempt_preserves_original_uncertainty(self):
        self.qualify(False, True)

    def test_claude_consumed_child_preserves_original_uncertainty(self):
        self.qualify(True, True)

    def qualify(self, child, unknown, *, single_slot=False):
        name = os.environ.get('CF_SELECTED_NATIVE_TUPLE')
        if not name:
            self.skipTest('requires separately frozen stock-native engine component tuple')
        path = Path(name)
        self.assertEqual(digest(path), os.environ.get('CF_SELECTED_NATIVE_TUPLE_SHA256'))
        tuple_ = json.loads(path.read_bytes())
        self.assertEqual(tuple_['kind'], 'cf-selected-stock-native-component-tuple-v1')
        self.assertEqual(tuple_['version'], 1)
        self.assertEqual(tuple_['component_files'], ENGINE_COMPONENT_FILES)
        self.assertEqual(tuple_.get('capacity_profile', ''),
                         'single-slot-v1' if single_slot else '',
                         'the component tuple must select its exact captured capacity profile')
        self.assertIs(tuple_['engine']['dirty'], False)
        self.assertEqual(tuple_['bounds'], {'native_seconds': 45, 'parent_turns': 8,
            'child_turns': 2, 'child_calls': 1, 'reader_seconds': 2, 'caller_seconds': 15})
        self.assertEqual(self.engine, Path(tuple_['probe']['path']).resolve(),
            'the piece runner --engine must be the frozen native component probe')
        self.assertEqual(digest(self.engine), tuple_['probe']['sha256'])
        for artifact in ('probe', 'assets'):
            self.assertEqual(digest(tuple_[artifact]['path']), tuple_[artifact]['sha256'])
        assets = json.loads(Path(tuple_['assets']['path']).read_bytes())
        self.assertIs(assets['lock_sri_verified'], True)
        self.assertIs(assets['closure_read_only'], True)
        self.assertEqual(assets['sdk_receipt_sha256'],
            'afe948c824725a79b05278603fa912cb7682603a9c7a22b01c52872ea4695196')
        method = ('TestCFSelectedStockNativeClaudeConsumedChildRecoveryHold' if child else
            'TestCFSelectedStockNativeCodexConsumedAttemptRecoveryHold') if unknown else (
            'TestCFSelectedStockNativeClaudeChildLifecycle' if child else
            'TestCFSelectedStockNativeCodexLifecycle')
        if single_slot:
            self.assertFalse(unknown, 'consumed uncertainty remains a separate original selector')
            method = ('TestCFSelectedStockNativeSingleSlotClaudeChildLifecycle' if child else
                      'TestCFSelectedStockNativeSingleSlotCodexLifecycle')
        # Packet generation is structural fixture preparation. It cannot invoke
        # the native binary; the separately frozen probe supplies only the
        # configured component prerequisite used by the original fixture.
        with tempfile.TemporaryDirectory(prefix='cf-native-packet-') as directory, \
                tempfile.TemporaryDirectory(prefix='cf-nat-', dir='/tmp') as sockets:
            base = Path(directory)
            with patch.dict(os.environ, CF_PLAN_ENGINE=str(self.engine)):
                packet = freeze(base / 'packet', child=child)
            evidence = base / 'evidence'
            env = {**os.environ, 'TMPDIR': sockets,
                'PATH': str(Path(assets['node']['path']).parent) + os.pathsep + os.environ['PATH'],
                'AW_CF_NATIVE_PACKET': str(base / 'packet/native-packet.json'),
                'AW_CF_NATIVE_PACKET_SHA': packet['sha256'],
                'AW_CF_NATIVE_ASSETS': tuple_['assets']['path'],
                'AW_CF_NATIVE_ASSETS_SHA': tuple_['assets']['sha256'],
                'AW_CF_NATIVE_ENGINE_COMMIT': tuple_['engine']['commit'],
                'AW_CF_NATIVE_ENGINE_FINGERPRINT': tuple_['engine']['source_fingerprint'],
                'AW_CF_NATIVE_EVIDENCE': str(evidence)}
            observed = subprocess.run([str(self.engine), '-test.run=^' + method + '$',
                '-test.count=1', '-test.timeout=47s', '-test.v'], env=env,
                capture_output=True, text=True, timeout=49)
            self.assertEqual(observed.returncode, 0, observed.stdout + observed.stderr)
            self.assertNotIn('SKIP', observed.stdout)
            self.assertIn('--- PASS: ' + method, observed.stdout)
            report = json.loads((evidence / (method + '.json')).read_bytes())
            self.assertEqual(report['engine']['commit'], tuple_['engine']['commit'])
            self.assertEqual(report['engine']['source_fingerprint'], tuple_['engine']['source_fingerprint'])
            self.assertEqual(report['engine']['dirty'], 'false')
            self.assertEqual(report['packet_sha256'], packet['sha256'])
            self.assertEqual(report['asset_manifest_sha256'], tuple_['assets']['sha256'])
            self.assertEqual(report['native_component_limit_seconds'], 45)
            self.assertEqual(report['execution_authority'], 'none')
            self.assertEqual(report['application_acceptance'], 'not_executed')
            self.assertEqual(report['live_provider_calls'], 0)
            self.assertIs(report['actual_container'], False)
            if single_slot:
                capacity = report['execution_capacity']
                self.assertEqual(capacity['capacity_profile'], 'single-slot-v1')
                self.assertEqual(capacity['captured_capacity'], 1)
                self.assertIs(capacity['shared_pool_preserved'], True)
                self.assertEqual(capacity['suspended_after'], 0)
                self.assertEqual(capacity['held_slots_after'], 0)
                self.assertTrue(capacity['reopened_store_family'])
                self.assertTrue(all(row['parallel'] == 1 and
                    row['capacity_profile'] == 'single-slot-v1' and
                    row['capture_identity'] == capacity['capture_identity']
                    for row in capacity['reopened_store_family']))
                self.assertEqual(report['selected_effective_effort'], 'high' if child else '')
            if unknown:
                self.assertIs(report['original_worker']['skill_turn_uncertain'], True)
                self.assertIs(report['fresh_worker']['skill_turn_uncertain'], True)
                self.assertEqual(report['fresh_worker']['remaining_turns'], 7)
                self.assertIs(report['usage']['summary']['complete'], False)
            else:
                self.assertEqual(len(report['workers_before']), 1)
                self.assertEqual(len(report['workers_after']), 3)
                self.assertEqual(len(report['original_messages']), 2)
                self.assertIs(report['gateway']['verifier_saw_original_finding'], True)
            print(json.dumps({'kind': 'cf-selected-stock-native-component-result-v1',
                'required_child': child, 'consumed_uncertainty': unknown,
                'component_tuple_sha256': digest(path), 'record': report}, sort_keys=True))
            return report


class SelectedStockNativeSingleSlot(unittest.TestCase):
    def setUp(self):
        engine = os.environ.get('CF_PLAN_ENGINE')
        if not engine:
            self.skipTest('requires the exact frozen single-slot native component probe')
        self.engine = Path(engine).resolve()
        self.assertTrue(self.engine.is_file() and os.access(self.engine, os.X_OK))

    def test_codex_original_invocation_continuation_sibling_verifier_and_recovery(self):
        SelectedStockNative.qualify(self, False, False, single_slot=True)

    def test_claude_required_child_continuation_sibling_verifier_and_recovery(self):
        SelectedStockNative.qualify(self, True, False, single_slot=True)
