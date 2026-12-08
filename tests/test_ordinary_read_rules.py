"""Original read-scope decisions using controlled clocks and a process-create port."""
import contextvars
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import tests.dk_pr_fix  # Import path only; no integration fixture ancestry.
from prfix import capture, issue_deadline

ROOT=Path('/unit/ordinary-read')


class OrdinaryReadRules(unittest.TestCase):
    def setUp(self):
        self.clock=SimpleNamespace(monotonic=Mock(return_value=100))
        clock=patch.object(capture,'time',self.clock);clock.start();self.addCleanup(clock.stop)
        issue_clock=patch.object(issue_deadline,'time',self.clock);issue_clock.start();self.addCleanup(issue_clock.stop)

    def test_expired_refuses_before_spawn_nested_min_and_exception_reset(self):
        with capture._read_deadline(101):
            with capture._read_deadline(111):self.assertEqual(capture._READ_END.get(),101)
            with capture._read_deadline(100.5):self.assertEqual(capture._READ_END.get(),100.5)
            self.assertEqual(capture._READ_END.get(),101)
            with self.assertRaisesRegex(ValueError,'body'):
                with capture._read_deadline(101):raise ValueError('body')
            self.assertEqual(capture._READ_END.get(),101)
        self.assertIsNone(capture._READ_END.get())
        with patch.object(capture.subprocess,'Popen',side_effect=AssertionError('expired scope spawned')) as spawn:
            with self.assertRaises(TimeoutError):
                with capture._read_deadline(99):capture.run(ROOT,['/unit/command'])
            with capture._read_deadline(101):
                self.clock.monotonic.return_value=102
                with self.assertRaises(TimeoutError):capture.run(ROOT,['/unit/command'])
                self.clock.monotonic.return_value=100
            spawn.assert_not_called()
        for end in (True,float('inf'),float('nan'),'future'):
            with self.subTest(end=end),self.assertRaises(ValueError):
                with capture._read_deadline(end):self.fail('invalid deadline entered body')
        self.assertIsNone(capture._READ_END.get())

    def test_scope_exit_expiry_restores_the_previous_context(self):
        with capture._read_deadline(102):
            with self.assertRaises(TimeoutError),capture._read_deadline(101):self.clock.monotonic.return_value=101
            self.assertEqual(capture._READ_END.get(),102)
        self.assertIsNone(capture._READ_END.get())

    def test_command_boundary_exports_minimum_original_issue_and_command_end(self):
        class ProcessBoundary(RuntimeError):pass
        for scoped_end,issue_end,timeout,expected in ((105,None,10,105),(105,103,10,103),(105,None,2,102)):
            token=issue_deadline._END.set(issue_end)
            try:
                with self.subTest(scope=scoped_end,issue=issue_end,timeout=timeout),capture._read_deadline(scoped_end), \
                        patch.object(capture.subprocess,'Popen',side_effect=ProcessBoundary()) as spawn:
                    with self.assertRaises(ProcessBoundary):
                        capture.run(ROOT,['/unit/command','arg'],timeout=timeout,export_deadline=True,env={'UNIT':'literal'})
                    spawn.assert_called_once()
                    self.assertEqual(spawn.call_args.args,(['/unit/command','arg'],))
                    self.assertEqual(spawn.call_args.kwargs['env'],{'UNIT':'literal',
                        'CF_WORKFLOWS_COMMAND_DEADLINE_NS':str(expected*1_000_000_000)})
                    self.assertEqual(spawn.call_args.kwargs['cwd'],ROOT)
                    self.assertTrue(spawn.call_args.kwargs['start_new_session'])
            finally:issue_deadline._END.reset(token)
        self.assertIsNone(capture._READ_END.get())

    def test_command_arguments_input_size_and_original_end_refuse_before_spawn(self):
        with patch.object(capture.subprocess,'Popen',side_effect=AssertionError('invalid command spawned')) as spawn:
            for argv,data in (([],None),(['/unit/command\0'],None),([True],None),(['/unit/command'],b'x'*((1<<20)+1))):
                with self.subTest(argv=argv),self.assertRaises(ValueError):capture.run(ROOT,argv,data)
            for end in (True,float('nan'),float('inf'),'later',99,100):
                with self.subTest(end=end),self.assertRaises(TimeoutError):
                    capture.run(ROOT,['/unit/command'],original_end=end)
            spawn.assert_not_called()

    def test_fanout_submission_copies_scope_without_leaking_branch_changes(self):
        seen=[]
        def work(label):
            seen.append((label,capture._READ_END.get()))
            capture._READ_END.set(100.25)
            return label
        pool=Mock(spec=['submit'])
        pool.submit.side_effect=lambda fn,*args:fn(*args)
        with capture._read_deadline(102):
            self.assertEqual(capture._submit_read(pool,work,'first'),'first')
            self.assertEqual(capture._submit_read(pool,work,'second'),'second')
            self.assertEqual(capture._READ_END.get(),102)
            contexts=[call.args[0].__self__ for call in pool.submit.call_args_list]
            self.assertIsNot(contexts[0],contexts[1])
            self.assertIsNone(contextvars.Context().run(capture._READ_END.get))
        self.assertEqual(seen,[('first',102),('second',102)])
        self.assertIsNone(capture._READ_END.get())

    def test_unscoped_submission_keeps_original_function_and_arguments(self):
        pool=Mock(spec=['submit']);function=Mock()
        self.assertIs(capture._submit_read(pool,function,'literal'),pool.submit.return_value)
        pool.submit.assert_called_once_with(function,'literal');function.assert_not_called()
