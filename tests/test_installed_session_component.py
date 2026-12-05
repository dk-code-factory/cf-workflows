"""One real installed native leaf per generated host, using scripted Claude SDK."""
import contextlib
import io
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest

from scripts import run_test_pieces as runner

from tests.installed_session_component import Leaf


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE'), 'select a verified component engine explicitly')
class InstalledSessionCodexLeaf(unittest.TestCase):
    def test_one_configuration_explain_native_leaf(self):
        leaf = Leaf(self, 'codex')
        leaf.prepare()
        leaf.execute()


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE'), 'select a verified component engine explicitly')
class InstalledSessionClaudeLeaf(unittest.TestCase):
    def test_one_configuration_explain_native_leaf(self):
        leaf = Leaf(self, 'claude')
        leaf.prepare()
        leaf.execute()


class CleanupOwnership(unittest.TestCase):
    def test_exited_original_still_stops_replacement_workspace_owner_after_assertion(self):
        """A controlled socket owner models the engine's detached replacement."""
        temporary = tempfile.TemporaryDirectory(prefix='installed replacement cleanup ')
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name).resolve()
        workspace = base / 'workspace'
        workspace.mkdir()
        address = workspace / '.agent-workflow/controller.address'
        address.parent.mkdir()
        socket_name = 'f03b-cleanup-' + base.name.rsplit(' ', 1)[-1]
        replacement_source = """import pathlib, socket, sys, time
address = pathlib.Path(sys.argv[1])
path = chr(0) + sys.argv[2]
listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
listener.bind(path)
listener.listen(1)
listener.settimeout(10)
address.write_text(path)
try:
    connection, _ = listener.accept()
    with connection:
        if connection.recv(32) != b'stop':
            raise RuntimeError('unexpected replacement-owner request')
        connection.sendall(b'stopping')
    time.sleep(.05)
finally:
    listener.close()
    address.unlink(missing_ok=True)
"""
        replacement = subprocess.Popen([sys.executable, '-B', '-c', replacement_source,
            str(address), socket_name], cwd=workspace, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        # Both leaders stay reserved until these cleanups finish their groups.
        # Registration precedes readiness/assertions, so the negative control
        # also cleans itself when the lifecycle code under test is broken.
        self.addCleanup(runner._stop, replacement)
        original = subprocess.Popen([sys.executable, '-B', '-c', 'pass'], cwd=workspace,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True)
        self.addCleanup(runner._stop, original)
        ready_by = time.monotonic() + 3
        while not address.exists() or not runner._leader_exited(original):
            self.assertLess(time.monotonic(), ready_by, 'isolated cleanup fixture readiness')
            time.sleep(.01)
        self.assertFalse(runner._leader_exited(replacement))
        leaf = Leaf.__new__(Leaf)
        leaf.case, leaf.base, leaf.workspace = self, base, workspace
        leaf.temp, leaf.controller = temporary, original
        leaf.controller_log = tempfile.TemporaryFile()
        self.addCleanup(leaf.controller_log.close)
        leaf.started = time.monotonic()
        leaf.previous_handler = signal.getsignal(signal.SIGALRM)
        leaf.previous_alarm = signal.getitimer(signal.ITIMER_REAL)
        leaf.receipt = {}
        calls = []
        def stop_current_owner(*args, **kwargs):
            calls.append((args, kwargs))
            self.assertEqual(args, ('stop', '--workspace', str(workspace)))
            self.assertEqual(kwargs, {'limit': 3, 'cleanup': True})
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.settimeout(1)
                connection.connect(address.read_text())
                connection.sendall(b'stop')
                self.assertEqual(connection.recv(32), b'stopping')
        leaf.command = stop_current_owner
        def fail_before_cleanup():
            self.fail('synthetic assertion with exited original and live replacement')
        failed = unittest.FunctionTestCase(fail_before_cleanup)
        failed.addCleanup(leaf.finish)
        result = unittest.TestResult()
        with contextlib.redirect_stdout(io.StringIO()) as output:
            failed.run(result)
        self.assertEqual(len(result.failures), 1)
        self.assertEqual(result.errors, [])
        self.assertEqual(len(calls), 1)
        self.assertTrue(runner._leader_exited(replacement))
        self.assertFalse(address.exists())
        receipt = json.loads(output.getvalue().split('INSTALLED_LEAF_RECEIPT ', 1)[1])
        self.assertEqual(receipt['cleanup']['leftover_pids'], [])
        self.assertIs(receipt['cleanup']['address_removed'], True)


class ExpiredWorkAlarm(unittest.TestCase):
    def test_explicit_expiration_consumes_imminent_and_pending_owned_alarm_before_reporting(self):
        for pending in (False, True):
            with self.subTest(pending=pending), tempfile.TemporaryDirectory() as directory:
                previous_handler = signal.getsignal(signal.SIGALRM)
                previous_alarm = signal.getitimer(signal.ITIMER_REAL)
                previous_mask = signal.pthread_sigmask(signal.SIG_BLOCK, set())
                alarms, cleaned = [], []
                def expired(_signum, _frame):
                    alarms.append('duplicate expiration')
                    raise TimeoutError('duplicate work alarm interrupted failure reporting')
                leaf = Leaf.__new__(Leaf)
                leaf.deadline = time.monotonic() - .001
                leaf.work_alarm_handler = expired
                class RecordingResult(unittest.TestResult):
                    def addError(inner, test, error):
                        time.sleep(.02)  # The imminent alarm must not fire here.
                        super().addError(test, error)
                def work():
                    if pending:
                        signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGALRM})
                        signal.raise_signal(signal.SIGALRM)
                    try:
                        leaf.budget(0)
                    finally:
                        signal.pthread_sigmask(signal.SIG_SETMASK, previous_mask)
                failed = unittest.FunctionTestCase(work)
                failed.addCleanup(lambda: cleaned.append('registered cleanup ran'))
                signal.signal(signal.SIGALRM, expired)
                signal.setitimer(signal.ITIMER_REAL, .005)
                try:
                    result = RecordingResult()
                    failed.run(result)
                    self.assertEqual(alarms, [])
                    self.assertEqual(cleaned, ['registered cleanup ran'])
                    self.assertEqual(len(result.errors), 1)
                    self.assertIn('45-second work deadline', result.errors[0][1])
                    self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0.0, 0.0))
                    self.assertIs(signal.getsignal(signal.SIGALRM), expired)
                finally:
                    signal.setitimer(signal.ITIMER_REAL, 0)
                    signal.pthread_sigmask(signal.SIG_SETMASK, previous_mask)
                    signal.signal(signal.SIGALRM, previous_handler)
                    signal.setitimer(signal.ITIMER_REAL, *previous_alarm)

    def test_expired_check_does_not_disarm_another_handlers_timer(self):
        previous_handler = signal.getsignal(signal.SIGALRM)
        previous_alarm = signal.getitimer(signal.ITIMER_REAL)
        leaf = Leaf.__new__(Leaf)
        leaf.deadline = time.monotonic() - .001
        leaf.work_alarm_handler = lambda _s, _f: None
        other = lambda _s, _f: None
        try:
            signal.signal(signal.SIGALRM, other)
            signal.setitimer(signal.ITIMER_REAL, 2)
            with self.assertRaisesRegex(TimeoutError, '45-second work deadline'):
                leaf.budget(0)
            self.assertIs(signal.getsignal(signal.SIGALRM), other)
            self.assertGreater(signal.getitimer(signal.ITIMER_REAL)[0], 1)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous_handler)
            signal.setitimer(signal.ITIMER_REAL, *previous_alarm)
