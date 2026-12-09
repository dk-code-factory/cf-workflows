"""Owned local Python child only; these tests never invoke an engine artifact."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import test_installed_selected_controls_engine_runtime as cold


class Witness(unittest.TestCase):
    def run_case(self, mode):
        temp = tempfile.TemporaryDirectory(prefix='cold-witness-test-', dir='/tmp')
        self.addCleanup(temp.cleanup)
        external = Path(temp.name)
        destination = external / 'receipt.json'
        source = Path(cold.__file__).resolve().parents[1]
        binding = {'engine_commit': cold.ENGINE_COMMIT, 'source_fingerprint': 'a' * 64,
            'engine_sha256': hashlib.sha256(Path(sys.executable).resolve().read_bytes()).hexdigest(),
            'consumer_tree': subprocess.check_output(['git', 'rev-parse', 'HEAD^{tree}'], cwd=source).decode().strip(),
            'test_source_sha256': hashlib.sha256(Path(cold.__file__).read_bytes()).hexdigest()}
        document = external / 'binding.json'
        document.write_text(json.dumps(binding))
        original = subprocess.Popen
        observed = {}
        def launch(argv, **kw):
            if argv[:2] != [str(Path(sys.executable).resolve()), 'version']:
                return original(argv, **kw)
            observed['base'] = Path(kw['cwd'])
            if mode == 'receipt':
                program = 'print(' + repr(json.dumps({'commit':cold.ENGINE_COMMIT,
                    'source_fingerprint':'a'*64,'dirty':'false'})) + ')'
            else:
                program = "import os,signal;os.write(1,b'partial stdout\\n');os.write(2,b'partial stderr\\n');signal.pause()"
            child = original([sys.executable, '-c', program], **kw)
            observed['child'] = child
            if mode == 'alarm':
                signal.setitimer(signal.ITIMER_REAL, .15)
            return child
        environment = {'CF_PLAN_ENGINE':sys.executable, 'CF_SELECTED_CONTROLS_BINDING':str(document),
                       'CF_SELECTED_CONTROLS_RECEIPT':str(destination)}
        marker = RuntimeError('original stage failure')
        with patch.dict(os.environ, environment), patch.object(cold.subprocess, 'Popen', side_effect=launch), \
                patch.object(cold.runtime_package, 'stage', side_effect=marker):
            if mode == 'receipt':
                real_open = Path.open
                def opened(path, *args, **kw):
                    if path == destination:
                        raise OSError('receipt write injury')
                    return real_open(path, *args, **kw)
                with patch.object(Path, 'open', opened):
                    with self.assertRaises(RuntimeError) as caught:
                        cold.SelectedControlsEngine()._case('codex')
                self.assertIs(caught.exception, marker)
            else:
                with self.assertRaises(TimeoutError) as caught:
                    cold.SelectedControlsEngine()._case('codex')
                expected = 'original case deadline' if mode == 'alarm' else 'bounded cold command expired'
                self.assertIn(expected, str(caught.exception))
        # Assert the actual failure path before our explicit fixture disposal.
        self.addCleanup(lambda: shutil.rmtree(observed['base'], ignore_errors=True))
        self.assertIsNotNone(observed['child'].returncode, 'owned child must be reaped')
        return destination, observed['base']

    def test_command_timeout_retains_partial_raw_and_owned_fixture(self):
        destination, base = self.run_case('timeout')
        receipt = json.loads(destination.read_bytes())
        self.assertEqual(len(receipt['commands']), 1)
        command = receipt['commands'][0]
        self.assertEqual(command['stdout'], 'partial stdout\n')
        self.assertEqual(command['stderr'], 'partial stderr\n')
        self.assertIn('TimeoutError', command['failure'])
        self.assertTrue(base.is_dir(), 'failure fixture must survive implicit cleanup')
        self.assertEqual((base / command['stdout_path']).read_bytes(), b'partial stdout\n')

    def test_outer_alarm_retains_raw_primary_and_restores_original_handler(self):
        handler = signal.getsignal(signal.SIGALRM)
        destination, base = self.run_case('alarm')
        receipt = json.loads(destination.read_bytes())
        self.assertEqual(len(receipt['commands']), 1)
        self.assertEqual(receipt['commands'][0]['stderr'], 'partial stderr\n')
        self.assertIn('original case deadline', receipt['failure'])
        self.assertTrue(base.is_dir())
        self.assertIs(signal.getsignal(signal.SIGALRM), handler)

    def test_failed_receipt_keeps_successful_command_bytes_and_primary_fixture(self):
        destination, base = self.run_case('receipt')
        self.assertFalse(destination.exists())
        self.assertTrue(base.is_dir(), 'failed durable capture must deny disposal')
        outputs = list(base.glob('command-*.stdout'))
        self.assertEqual(len(outputs), 1)
        self.assertIn(b'"dirty": "false"', outputs[0].read_bytes())

    def test_prior_alarm_is_restored_at_its_original_absolute_end(self):
        entered = time.monotonic()
        handler = signal.getsignal(signal.SIGALRM)
        delay, interval = signal.getitimer(signal.ITIMER_REAL)
        due = entered + delay if delay else None
        try:
            signal.setitimer(signal.ITIMER_REAL, 1.5)
            self.run_case('receipt')
            left, _ = signal.getitimer(signal.ITIMER_REAL)
            self.assertGreater(left, 0)
            self.assertLessEqual(left, 1.5 - (time.monotonic() - entered) + .01)
            self.assertIs(signal.getsignal(signal.SIGALRM), handler)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, handler)
            if due:
                signal.setitimer(signal.ITIMER_REAL, max(.001, due - time.monotonic()), interval)

    def test_stop_failure_preserves_timeout_primary_and_raw_fixture(self):
        stop = cold.runner._stop
        def stopped(process):
            stop(process)
            raise RuntimeError('owned stop readback injury')
        with patch.object(cold.runner, '_stop', side_effect=stopped):
            destination, base = self.run_case('stop')
        receipt = json.loads(destination.read_bytes())
        self.assertIn('bounded cold command expired', receipt['failure'])
        self.assertIn('owned stop readback injury', receipt['commands'][0]['stop_failure'])
        self.assertEqual(receipt['commands'][0]['stdout'], 'partial stdout\n')
        self.assertTrue(base.exists())


class Disposal(unittest.TestCase):
    def test_success_disposes_only_after_durable_exact_receipt_readback(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp) / 'owned'
            base.mkdir()
            destination = Path(temp) / 'receipt.json'
            original = Path.read_bytes
            observed = []
            def read(path):
                if path == destination:
                    self.assertTrue(base.exists())
                    observed.append(path)
                return original(path)
            with patch.object(Path, 'read_bytes', read):
                cold.finish_fixture(base, destination, {'success': True}, disposable=True)
            self.assertEqual(observed, [destination])
            self.assertFalse(base.exists())
            self.assertTrue(json.loads(destination.read_bytes())['success'])

    def test_missing_or_inexact_receipt_denies_successful_fixture_disposal(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp) / 'owned'
            base.mkdir()
            cold.finish_fixture(base, None, {'success': True}, disposable=True)
            self.assertTrue(base.exists())
            destination = Path(temp) / 'receipt.json'
            with patch.object(Path, 'read_bytes', return_value=b'wrong'):
                with self.assertRaisesRegex(ValueError, 'readback differs'):
                    cold.finish_fixture(base, destination, {'success': True}, disposable=True)
            self.assertTrue(base.exists())
