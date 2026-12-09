"""Command-export and finite journal-lock decisions using explicit memory ports."""
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests.test_ci_grant_journal import KEY, USER
from tests.test_ci_grant_fixture import stub
from prfix import capture, issue_deadline


class SpawnBoundary(BaseException):
    """Stop at the process-create port after actual argument/environment policy."""


class Clock:
    def __init__(self): self.now, self.sleeps = 100, []
    def monotonic_ns(self): return self.now
    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += round(seconds * 1000000000)


class JournalRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('journal rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)

    def test_export_is_explicit_same_end_and_leaves_default_environment_unchanged(self):
        inherited = {KEY: 'caller-value', 'RETAIN': 'inherited'}
        clock = SimpleNamespace(monotonic=lambda: 100)
        for supplied in (None, {KEY: 'explicit-value', 'RETAIN': 'explicit'}):
            for export in (False, True):
                for issue_end, original_end, expected in ((None,None,102), (101.5,None,101.5),
                                                           (None,101,101), (101.5,101,101)):
                    with self.subTest(supplied=supplied, export=export, issue=issue_end, original=original_end):
                        calls = []
                        def spawn(*args, **kwargs):
                            calls.append((args, kwargs))
                            raise SpawnBoundary()
                        process = SimpleNamespace(Popen=spawn, PIPE='pipe', DEVNULL='null')
                        before = None if supplied is None else dict(supplied)
                        token = issue_deadline._END.set(issue_end)
                        try:
                            with patch.object(capture, 'time', clock), patch.object(issue_deadline, 'time', clock), \
                                 patch.object(capture, 'os', SimpleNamespace(environ=inherited)), \
                                 patch.object(capture, 'subprocess', process), self.assertRaises(SpawnBoundary):
                                capture.run(Path('/unit/command'), ['/unit/program'], timeout=2,
                                    export_deadline=export, env=supplied, original_end=original_end)
                        finally: issue_deadline._END.reset(token)
                        [(args, kwargs)] = calls
                        self.assertEqual(args, (['/unit/program'],))
                        self.assertEqual(kwargs['cwd'], Path('/unit/command'))
                        self.assertTrue(kwargs['start_new_session'])
                        self.assertEqual(kwargs['stdin'], 'null')
                        if export:
                            source = inherited if supplied is None else supplied
                            self.assertEqual(kwargs['env'], {**source, KEY: str(int(expected * 1000000000))})
                            self.assertIsNot(kwargs['env'], source)
                        else: self.assertIs(kwargs['env'], supplied)
                        self.assertEqual(supplied, before)
                        self.assertEqual(inherited, {KEY: 'caller-value', 'RETAIN': 'inherited'})

    def test_github_request_exports_original_command_end(self):
        provider = capture.GitHub(Path('/unit/repository'))
        with patch.object(capture, 'run', return_value=b'{"id":1}') as transport:
            self.assertEqual(provider.request('GET', 'user'), {'id': 1})
        transport.assert_called_once_with(Path('/unit/repository'), ['gh', *USER], None,
                                          env=None, export_deadline=True)

    def test_journal_deadline_grammar_environment_and_sixty_second_bound(self):
        now = 100000000000
        with patch.object(stub, 'os', SimpleNamespace(environ={})), \
             patch.object(stub, 'time', SimpleNamespace(monotonic_ns=lambda: now)):
            self.assertIsNone(stub.journal_end())
            for end in (now + 1, now + 60000000000):
                self.assertEqual(stub.journal_end(str(end)), end)
            for raw in ('', ' ', '+100000000001', '-1', '1.0', '１２３', '1' * 21, 123, True):
                with self.subTest(raw=raw), self.assertRaisesRegex(stub.Refused, '^invalid original command deadline$'):
                    stub.journal_end(raw)
            for end in (now - 1, now, now + 60000000001):
                with self.subTest(end=end), self.assertRaisesRegex(stub.Refused, '^expired or foreign command deadline$'):
                    stub.journal_end(str(end))
            self.assertIsNone(stub.require_journal_time(None))
            self.assertIsNone(stub.require_journal_time(now + 1))
            for end in (now - 1, now):
                with self.assertRaisesRegex(stub.Refused, '^original command deadline exhausted$'):
                    stub.require_journal_time(end)
        with patch.object(stub, 'os', SimpleNamespace(environ={KEY: str(now + 1)})), \
             patch.object(stub, 'time', SimpleNamespace(monotonic_ns=lambda: now)):
            self.assertEqual(stub.journal_end(), now + 1)
            self.assertEqual(stub.journal_end(str(now + 2)), now + 2)

    def test_standalone_lock_acquires_once_or_refuses_contention_without_waiting(self):
        clock = Clock()
        for contended in (False, True):
            calls = []
            def flock(fd, flags):
                calls.append((fd, flags))
                if contended: raise BlockingIOError()
            with patch.object(stub, 'time', clock), \
                 patch.object(stub, 'fcntl', SimpleNamespace(LOCK_EX=2, LOCK_NB=4, flock=flock)):
                if contended:
                    with self.assertRaisesRegex(stub.Refused, '^contended journal requires original command deadline$'):
                        stub.journal_lock(31, None)
                else: self.assertIsNone(stub.journal_lock(31, None))
            self.assertEqual(calls, [(31, 6)])
            self.assertEqual(clock.sleeps, [])

    def test_deadline_lock_wait_uses_original_end_and_checks_after_acquisition(self):
        for outcome in ('eventual', 'expired-wait', 'expired-acquisition', 'already-expired'):
            clock = Clock()
            calls = []
            end = clock.now + (12000000 if outcome == 'eventual' else 6000000)
            if outcome == 'already-expired': end = clock.now
            def flock(fd, flags):
                calls.append((fd, flags))
                if outcome == 'expired-acquisition': clock.now = end; return
                if outcome == 'expired-wait' or len(calls) < 3: raise BlockingIOError()
            with patch.object(stub, 'time', clock), \
                 patch.object(stub, 'fcntl', SimpleNamespace(LOCK_EX=2, LOCK_NB=4, flock=flock)):
                if outcome == 'eventual': self.assertIsNone(stub.journal_lock(31, end))
                else:
                    with self.assertRaisesRegex(stub.Refused, '^original command deadline exhausted$'):
                        stub.journal_lock(31, end)
            if outcome == 'eventual':
                self.assertEqual(len(calls), 3)
                self.assertEqual(clock.sleeps, [.005, .005])
                self.assertLess(clock.now, end)
            elif outcome == 'expired-wait':
                self.assertEqual(clock.sleeps, [.005, .001])
                self.assertEqual(clock.now, end)
            else:
                self.assertEqual(clock.sleeps, [])
                self.assertEqual(len(calls), int(outcome == 'expired-acquisition'))
            self.assertTrue(all(call == (31, 6) for call in calls))
