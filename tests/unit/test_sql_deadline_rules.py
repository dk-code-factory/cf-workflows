"""Original SQL/read deadline rules through explicit memory connection ports."""
from pathlib import Path
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import tests.dk_pr_fix  # Helper import path, without filesystem fixtures.
from prfix import app, capture, core, issue_deadline


def ledger_port(*, busy=431, mode='wal', databases=((0, 'main', '/unit/run.sqlite'),), in_transaction=False):
    """Script only the connection metadata reads used by the real guards."""
    state = {'busy': busy}
    db = Mock(spec=['execute', 'set_progress_handler', 'in_transaction', 'commit', 'rollback'])
    db.in_transaction = in_transaction
    def execute(sql, parameters=()):
        if sql == 'PRAGMA busy_timeout':
            return SimpleNamespace(fetchone=lambda: (state['busy'],))
        if sql.startswith('PRAGMA busy_timeout='):
            state['busy'] = int(sql.partition('=')[2])
            return None
        if sql == 'PRAGMA journal_mode':
            return SimpleNamespace(fetchone=lambda: (mode,))
        if sql == 'PRAGMA database_list':
            return SimpleNamespace(fetchall=lambda: list(databases))
        if sql == 'BEGIN IMMEDIATE':
            return None
        raise AssertionError('unexpected SQL: ' + sql)
    db.execute.side_effect = execute
    ledger = object.__new__(core.Ledger)
    ledger.read_only = False
    ledger.db = db
    ledger._progress_end = None
    return ledger, state


class SQLDeadlineRules(unittest.TestCase):
    def setUp(self):
        self.clock = SimpleNamespace(monotonic=Mock(return_value=100.0))
        for module in (core, capture):
            clock = patch.object(module, 'time', self.clock)
            clock.start(); self.addCleanup(clock.stop)

    def test_fixed_schema_split_contains_complete_original_statements(self):
        statements=[statement+';' for statement in core.SCHEMA.split(';') if statement.strip()]
        self.assertTrue(statements)
        self.assertTrue(all(sqlite3.complete_statement(statement) for statement in statements))
        complete=[];pending=''
        for char in core.SCHEMA:
            pending+=char
            if sqlite3.complete_statement(pending):complete.append(pending.strip());pending=''
        self.assertFalse(pending.strip())
        self.assertEqual([x.strip() for x in statements],complete)

    def test_foreign_attachment_refuses_before_begin_and_restores_settings(self):
        admitted, state = ledger_port()
        with capture._read_deadline(101), admitted.transaction() as db:
            self.assertIs(db, admitted.db)
        admitted.db.commit.assert_called_once_with()
        self.assertEqual(state['busy'], 431)
        for name in ('foreign_db', 'MAIN', ''):
            ledger, state = ledger_port(databases=((0, 'main', '/unit/run.sqlite'), (2, name, '/unit/foreign.sqlite')))
            with self.subTest(name=name), capture._read_deadline(101), self.assertRaisesRegex(ValueError, 'foreign attached'):
                with ledger.transaction():self.fail('foreign body entered')
            self.assertNotIn('BEGIN IMMEDIATE', [call.args[0] for call in ledger.db.execute.call_args_list])
            ledger.db.rollback.assert_not_called();ledger.db.commit.assert_not_called()
            self.assertEqual(state['busy'], 431);self.assertIsNone(ledger._progress_end)

    def test_nested_transaction_refusal_does_not_rollback_original_owner(self):
        ledger, state = ledger_port(in_transaction=True)
        with capture._read_deadline(101), self.assertRaisesRegex(sqlite3.OperationalError, 'within a transaction'):
            with ledger.transaction():self.fail('nested body entered')
        self.assertTrue(ledger.db.in_transaction)
        ledger.db.rollback.assert_not_called();ledger.db.commit.assert_not_called()
        ledger.db.execute.assert_not_called();self.assertEqual(state['busy'], 431)

    def test_writer_time_left_rounds_down_caps_and_refuses_submillisecond_remainder(self):
        for end, expected in ((100.1259, 125), (115.0, 15000), (200.0, 15000)):
            with self.subTest(end=end):self.assertEqual(core._writer_time_left(end), expected)
        for end in (100.0009, 100.0, 99.0):
            with self.subTest(end=end), self.assertRaisesRegex(TimeoutError, 'writer deadline expired'):
                core._writer_time_left(end)

    def test_statement_wait_uses_actual_remaining_and_existing_connection_ceiling(self):
        ledger, state = ledger_port(busy=431)
        core._writer_before_statement(ledger.db, 101, ceiling=431)
        self.assertEqual(state['busy'], 431)
        self.clock.monotonic.return_value = 100.75
        core._writer_before_statement(ledger.db, 101, ceiling=431)
        self.assertEqual(state['busy'], 250)
        self.clock.monotonic.return_value = 101.0
        before = ledger.db.execute.call_count
        with self.assertRaises(TimeoutError):core._writer_before_statement(ledger.db, 101, ceiling=431)
        self.assertEqual(ledger.db.execute.call_count, before)

    def test_nested_read_frames_cannot_extend_end_and_restore_after_body_failure(self):
        ledger, state = ledger_port(busy=927)
        with capture._read_deadline(102), ledger._read_before_end():
            self.assertEqual(ledger._progress_end, 102);self.assertEqual(state['busy'], 0)
            with self.assertRaisesRegex(RuntimeError, 'inner'), capture._read_deadline(103), ledger._read_before_end():
                self.assertEqual(ledger._progress_end, 102)
                raise RuntimeError('inner')
            self.assertEqual(ledger._progress_end, 102);self.assertEqual(state['busy'], 0)
            with capture._read_deadline(101), ledger._read_before_end():
                self.assertEqual(ledger._progress_end, 101)
            self.assertEqual(ledger._progress_end, 102)
        self.assertIsNone(ledger._progress_end);self.assertEqual(state['busy'], 927)

    def test_progress_callback_compares_absolute_end_without_sampling_a_new_window(self):
        ledger, state = ledger_port()
        ledger._set_progress_end(101)
        callback, interval = ledger.db.set_progress_handler.call_args.args
        self.assertEqual(interval, 1)
        self.assertEqual(callback(), 0)
        self.clock.monotonic.return_value = 101
        self.assertEqual(callback(), 1)
        ledger._set_progress_end(None)
        ledger.db.set_progress_handler.assert_called_with(None, 0)
        self.assertIsNone(ledger._progress_end)

    def test_absent_read_scope_keeps_connection_settings_and_handler_untouched(self):
        ledger, state = ledger_port(busy=927)
        with ledger._read_before_end() as db:self.assertIs(db, ledger.db)
        ledger.db.execute.assert_not_called();ledger.db.set_progress_handler.assert_not_called()
        self.assertEqual(state['busy'], 927)

    def test_read_scope_rejects_invalid_or_expired_end_and_restores_context(self):
        self.assertIsNone(capture._READ_END.get())
        for end in (True, None, '101', float('inf'), float('nan')):
            with self.subTest(end=end), self.assertRaises(ValueError):
                with capture._read_deadline(end):self.fail('invalid body entered')
        for end in (99, 100):
            with self.subTest(end=end), self.assertRaises(TimeoutError):
                with capture._read_deadline(end):self.fail('expired body entered')
        with self.assertRaises(TimeoutError), capture._read_deadline(101):
            self.clock.monotonic.return_value = 101
        self.assertIsNone(capture._READ_END.get())

    def test_expired_git_scope_never_spawns_a_command(self):
        with capture._read_deadline(101):
            self.clock.monotonic.return_value = 101
            with patch.object(capture.subprocess, 'Popen', side_effect=AssertionError('expired Git spawned')) as spawn:
                with self.assertRaises(TimeoutError):app.git(Path('/unit/repo'), 'ignored')
                spawn.assert_not_called()
            # Restore only the controlled clock so exiting the scope remains valid.
            self.clock.monotonic.return_value = 100

    def test_newer_schema_refuses_through_the_original_version_read_port(self):
        for version in (0, 1, core.SCHEMA_VERSION, core.SCHEMA_VERSION + 1):
            db = Mock(spec=['execute'])
            db.execute.return_value = SimpleNamespace(fetchone=lambda: (version, 0))
            if version in (0, core.SCHEMA_VERSION):
                self.assertEqual(core._schema_version(db), version)
            else:
                message = 'newer' if version > core.SCHEMA_VERSION else 'unsupported'
                with self.assertRaisesRegex(ValueError, message):
                    core._schema_version(db)
            self.assertEqual(db.execute.call_args.args, ("SELECT user_version, "
                "(SELECT count(*) FROM main.sqlite_master WHERE type='table') "
                "FROM temp.pragma_user_version() WHERE NOT EXISTS "
                "(SELECT 1 FROM temp.sqlite_master WHERE name='pragma_user_version' COLLATE NOCASE)",))
            self.assertEqual(db.execute.call_count, 1)
