"""Opt-in actual no-skill requested-control lifecycle; public execution holds."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import signal
import tempfile
import unittest

from cf_workflows import ordinary_effort_component

ROOT = Path(__file__).resolve().parents[1]
ASSETS_SHA256 = 'e7317bfdd0bc93086ad214d77fab7552f3ed1f31ffa380d3b43be2ef6d399823'
# Filled from the reviewed source closure before any build/runtime qualification.
COMPONENT_FILES = {'pkg/clirunner/cf_ordinary_effort_component_test.go': '86c56434a0e833b1f94c4ace095cc5d366453482042d965d21949f4eb7187829', 'pkg/clirunner/cf_selected_native_component_test.go': 'df777f7c9c464ad1159022da9444e6e0e32d5f2b93076ab4b04f150648fb14df', 'pkg/clirunner/cf_selected_native_gateway_test.go': 'bc6485ff195972b96442f1692a4921a5448362c5f7c4b423bbbad342e6cd003e', 'pkg/clirunner/cf_selected_native_loopback_test.go': '0eceba0f5b5874fc5a2d0686603b39592b3222366405c4d0a062d9594fd22f09'}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class OrdinaryEffortNative(unittest.TestCase):
    def setUp(self):
        selected = os.environ.get('CF_PLAN_ENGINE')
        if not selected:
            self.skipTest('requires explicit frozen ordinary-effort engine component probe')
        self.probe = Path(selected).resolve()

    def test_actual_requested_high_low_model_sibling_verifier_continuation_and_recovery(self):
        name = os.environ.get('CF_ORDINARY_EFFORT_TUPLE')
        if not name:
            self.skipTest('requires separately reviewed ordinary-effort component tuple')
        self.assertEqual(sha(name), os.environ.get('CF_ORDINARY_EFFORT_TUPLE_SHA256'))
        tuple_ = json.loads(Path(name).read_bytes())
        self.assertEqual(tuple_['kind'], 'cf-ordinary-effort-applied-component-tuple-v1')
        self.assertEqual(tuple_['component_files'], COMPONENT_FILES)
        self.assertEqual(len(COMPONENT_FILES), 4)
        self.assertEqual(tuple_['bounds'], {'native_seconds':45, 'parent_turns':8,
            'child_turns':2, 'child_calls':1, 'reader_seconds':2, 'caller_seconds':15})
        self.assertEqual(tuple_['harness_bounds'], {'go_seconds':47, 'subprocess_seconds':49, 'piece_seconds':60})
        self.assertEqual(self.probe, Path(tuple_['probe']['path']).resolve())
        self.assertEqual(sha(self.probe), tuple_['probe']['sha256'])
        self.assertTrue(os.access(self.probe, os.X_OK))
        self.assertIs(tuple_['engine']['dirty'], False)
        self.assertEqual(tuple_['assets']['sha256'], ASSETS_SHA256)
        self.assertEqual(sha(tuple_['assets']['path']), ASSETS_SHA256)
        output = os.environ.get('CF_ORDINARY_EFFORT_OUTPUT')
        self.assertTrue(output, 'an explicit new retained component output directory is required')
        root = Path(output).absolute()
        self.assertFalse(root.exists())
        root.mkdir(mode=0o700)
        with tempfile.TemporaryDirectory(prefix='cf-oe-', dir='/tmp') as sockets:
            frozen = tuple_['packet']
            self.assertEqual(sha(frozen['path']), frozen['sha256'])
            packet_path = root / 'packet.json'
            packet_path.write_bytes(Path(frozen['path']).read_bytes())
            packet = json.loads(packet_path.read_bytes())
            ordinary_effort_component.validate_packet(packet)
            self.assertIs(packet['cf_source_dirty'], False)
            self.assertEqual(packet['cf_source_commit'], tuple_['CF_source']['head'])
            result = {'packet_sha256':frozen['sha256']}
            evidence = root / 'evidence'
            assets = json.loads(Path(tuple_['assets']['path']).read_bytes())
            env = {**os.environ, 'TMPDIR':sockets,
                'PATH':str(Path(assets['node']['path']).parent)+os.pathsep+os.environ['PATH'],
                'AW_CF_NATIVE_PACKET':str(packet_path),
                'AW_CF_NATIVE_PACKET_SHA':result['packet_sha256'],
                'AW_CF_NATIVE_ASSETS':tuple_['assets']['path'], 'AW_CF_NATIVE_ASSETS_SHA':ASSETS_SHA256,
                'AW_CF_NATIVE_ENGINE_COMMIT':tuple_['engine']['commit'],
                'AW_CF_NATIVE_ENGINE_FINGERPRINT':tuple_['engine']['source_fingerprint'],
                'AW_CF_NATIVE_EVIDENCE':str(evidence)}
            method = 'TestCFOrdinaryEffortAppliedControlsAndRecovery'
            command = [str(self.probe), '-test.run=^'+method+'$', '-test.count=1', '-test.timeout=47s', '-test.v']
            process = subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       text=True, start_new_session=True)
            timed_out = False
            try:
                stdout, stderr = process.communicate(timeout=49)
            except subprocess.TimeoutExpired:
                timed_out = True
                os.killpg(process.pid, signal.SIGKILL)
                stdout, stderr = process.communicate()
            # Persist actual returncode and original diagnostics before observers.
            (root/'actual-result.json').write_text(json.dumps({'command':command,
                'returncode':process.returncode,'timed_out':timed_out})+'\n')
            (root/'stdout').write_text(stdout); (root/'stderr').write_text(stderr)
            actual = subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
            self.assertFalse(timed_out, 'original49s component subprocess bound expired; evidence retained')
            # The immutable probe retains original admission/post-Run diagnostics
            # before assertions, including a refusal. Preserve original stdout.
            print(actual.stdout, end=''); print(actual.stderr, end='')
            self.assertEqual(actual.returncode, 0, actual.stdout + actual.stderr)
            self.assertNotIn('SKIP', actual.stdout)
            report = json.loads((evidence / (method+'.json')).read_bytes())
            ordinary_effort_component.validate_runtime(packet, report,
                engine_commit=tuple_['engine']['commit'], engine_fingerprint=tuple_['engine']['source_fingerprint'],
                asset_sha256=ASSETS_SHA256)
            self.assertEqual(sha(self.probe), tuple_['probe']['sha256'])
            self.assertEqual(sha(tuple_['assets']['path']), ASSETS_SHA256)
            self.assertEqual(sha(packet_path), result['packet_sha256'])
            print(json.dumps({'kind':'cf-ordinary-effort-applied-qualified-result-v1',
                              'execution_authority':'none','report':report}, sort_keys=True))
