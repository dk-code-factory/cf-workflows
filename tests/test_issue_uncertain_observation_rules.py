"""Retry decisions use one fixed observer end and a narrow copied-store port."""
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cf_workflows import admission
from tests import issue_uncertain_absent_runtime as observer

TABLES = ('runs', 'attempts', 'action_attempts', 'workers', 'messages', 'invocations',
    'native_handle_scopes', 'native_handle_workers')
WORKSPACE = Path('/unit/uncertain-observation')


class UncertainObservationRules(unittest.TestCase):
    def setUp(self):
        self.now = 100.; self.copies = []; self.queries = []; self.sleeps = []
        self.exit_error = None; self.entry_error = None; self.end_after_close = None
        def sleep(seconds):
            self.assertGreaterEqual(seconds, 0); self.assertLessEqual(seconds, .01)
            self.sleeps.append(seconds); self.now += seconds
        clock = patch.object(observer, 'time', SimpleNamespace(monotonic=lambda: self.now, sleep=sleep))
        clock.start(); self.addCleanup(clock.stop)
        @contextmanager
        def read(path):
            self.assertEqual(path, WORKSPACE / '.agent-workflow/state.db')
            self.copies.append(path); number = len(self.copies)
            if number == 1 and self.entry_error is not None: raise self.entry_error
            def execute(sql):
                self.assertIn(sql, ['SELECT * FROM ' + table for table in TABLES])
                self.queries.append((number, sql)); return [{'observation': number}]
            yield SimpleNamespace(execute=execute), {'copied': number}
            if self.end_after_close is not None: self.now = self.end_after_close
            if number == 1 and self.exit_error is not None: raise self.exit_error
        port = patch.object(observer.store_observer, '_read_store', side_effect=read)
        port.start(); self.addCleanup(port.stop)

    def reset(self):
        self.now = 100.; self.copies.clear(); self.queries.clear(); self.sleeps.clear()

    def test_exact_cut_exit_injuries_discard_all_first_rows_before_retry(self):
        for message in ('disposition discovery source changed', 'disposition discovery source changed before copy',
                'disposition discovery source changed during copy', 'disposition discovery source bytes changed',
                'disposition discovery source shortened', 'disposition discovery source grew'):
            self.reset(); self.exit_error = admission.AdmissionError('issue_assessment', message)
            with self.subTest(message=message):
                self.assertEqual(observer.engine(WORKSPACE, 101.), {table: [{'observation': 2}] for table in TABLES})
                self.assertEqual(len(self.copies), 2); self.assertEqual(self.sleeps, [.01])
                self.assertEqual(self.queries, [(number, 'SELECT * FROM ' + table) for number in (1, 2) for table in TABLES])

    def test_foreign_or_non_cut_exit_refusals_are_never_retried(self):
        for error in (admission.AdmissionError('foreign_owner', 'disposition discovery source changed'),
                admission.AdmissionError('issue_assessment', 'foreign physical owner'),
                admission.AdmissionError('issue_assessment', 'disposition discovery requires regular unlinked source files'),
                OSError('actual query injury')):
            self.reset(); self.exit_error = error
            with self.subTest(error=str(error)), self.assertRaises(type(error)) as caught: observer.engine(WORKSPACE, 101.)
            self.assertIs(caught.exception, error); self.assertEqual(len(self.copies), 1); self.assertEqual(self.sleeps, [])

    def test_cut_refusal_without_original_end_cannot_retry_or_mint_a_window(self):
        self.assertEqual(observer.engine(WORKSPACE), {table: [{'observation': 1}] for table in TABLES})
        self.reset(); self.exit_error = admission.AdmissionError('issue_assessment', 'disposition discovery source changed')
        with self.assertRaises(admission.AdmissionError) as caught: observer.engine(WORKSPACE)
        self.assertIs(caught.exception, self.exit_error); self.assertEqual(len(self.copies), 1); self.assertEqual(self.sleeps, [])

    def test_already_expired_original_end_never_copies_or_queries(self):
        self.assertEqual(observer.engine(WORKSPACE, 101.), {table: [{'observation': 1}] for table in TABLES})
        self.reset(); self.now = 102.
        with self.assertRaisesRegex(TimeoutError, 'same original observer end'): observer.engine(WORKSPACE, 101.)
        self.assertEqual((self.copies, self.queries, self.sleeps), ([], [], []))

    def test_stable_close_after_original_end_never_publishes_rows_or_retries(self):
        self.assertEqual(observer.engine(WORKSPACE, 101.), {table: [{'observation': 1}] for table in TABLES})
        self.reset(); self.end_after_close = 102.
        with self.assertRaisesRegex(TimeoutError, 'same original observer end'): observer.engine(WORKSPACE, 101.)
        self.assertEqual(len(self.copies), 1); self.assertEqual(self.sleeps, [])
        self.assertEqual(self.queries, [(1, 'SELECT * FROM ' + table) for table in TABLES])

    def test_copy_entry_cut_retry_uses_the_same_original_end(self):
        self.entry_error = admission.AdmissionError('issue_assessment', 'disposition discovery source changed before copy')
        self.assertEqual(observer.engine(WORKSPACE, 101.), {table: [{'observation': 2}] for table in TABLES})
        self.assertEqual(len(self.copies), 2); self.assertEqual(self.sleeps, [.01])
        self.assertEqual(self.queries, [(2, 'SELECT * FROM ' + table) for table in TABLES])
