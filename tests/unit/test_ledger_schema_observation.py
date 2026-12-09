"""Real SQLite schema observations across an atomic initializer commit."""
from contextlib import closing
import sqlite3
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import dk_pr_fix
from prfix import core

PR = 'https://github.com/owner/repo/pull/17'


class LedgerSchemaObservation(unittest.TestCase):
    def test_initializer_commit_after_metadata_row_does_not_create_a_mixed_schema(self):
        with tempfile.TemporaryDirectory(prefix='schema-observation-') as temporary:
            base = Path(temporary)
            root, state = base / 'repo', base / 'state'
            root.mkdir()
            state.mkdir()
            initialized = []
            connect = sqlite3.connect
            path = core.ledger_path(state, 'concurrent_schema')

            def initialize():
                with closing(connect(path, isolation_level=None)) as writer:
                    writer.execute('BEGIN IMMEDIATE')
                    for statement in core.SCHEMA.split(';'):
                        if statement.strip():
                            writer.execute(statement)
                    core._initialize(writer)
                    writer.execute('INSERT INTO groups VALUES(?,?,?)', ('concurrent_schema', PR, 1))
                    writer.commit()
                initialized.append(True)

            class MetadataRow:
                def __init__(self, cursor):
                    self.cursor = cursor

                def fetchone(self):
                    row = self.cursor.fetchone()
                    initialize()
                    return row

            class ConcurrentReader(sqlite3.Connection):
                observed = False

                def execute(self, sql, *arguments):
                    cursor = super().execute(sql, *arguments)
                    if not self.observed and (sql == 'PRAGMA user_version' or
                            sql.startswith('SELECT user_version, ')):
                        self.observed = True
                        return MetadataRow(cursor)
                    return cursor

            with patch.dict('os.environ', CF_WORKFLOWS_STATE=str(state)), \
                    patch.object(core.persistence, 'connect',
                        side_effect=lambda *args, **kwargs: connect(*args, **kwargs, factory=ConcurrentReader)):
                with core.Ledger(root, 'concurrent_schema', PR) as ledger:
                    self.assertEqual(initialized, [True])
                    self.assertEqual(ledger.db.execute('PRAGMA user_version').fetchone()[0], core.SCHEMA_VERSION)
                    self.assertEqual(tuple(ledger.db.execute('SELECT * FROM groups').fetchone()),
                                     ('concurrent_schema', PR, 1))
                    self.assertFalse(ledger.db.in_transaction)

    def test_commit_inside_the_pragma_subquery_keeps_one_read_snapshot(self):
        with tempfile.TemporaryDirectory(prefix='schema-statement-') as temporary:
            path = Path(temporary) / 'ledger.sqlite'
            with closing(sqlite3.connect(path, isolation_level=None)) as writer, \
                    closing(sqlite3.connect(path, isolation_level=None)) as reader:
                writer.execute('PRAGMA journal_mode=WAL')
                writer.execute('BEGIN IMMEDIATE')
                writer.execute('CREATE TABLE owned(value)')
                writer.execute('PRAGMA user_version=' + str(core.SCHEMA_VERSION))
                committed = []

                def commit_during_pragma(sql):
                    statement = sql.lstrip('- ').lower()
                    if statement.startswith('pragma ') and 'user_version' in statement and not committed:
                        writer.commit()
                        committed.append(True)

                reader.set_trace_callback(commit_during_pragma)
                self.assertEqual(core._schema_version(reader), 0)
                reader.set_trace_callback(None)
                self.assertEqual(committed, [True])
                self.assertEqual(reader.execute('PRAGMA user_version').fetchone()[0], core.SCHEMA_VERSION)
                self.assertEqual(reader.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0], 1)

    def test_metadata_read_preserves_readonly_and_caller_transaction(self):
        with tempfile.TemporaryDirectory(prefix='schema-readonly-') as temporary:
            path = Path(temporary) / 'ledger.sqlite'
            with closing(sqlite3.connect(path, isolation_level=None)) as writer:
                writer.execute('CREATE TABLE owned(value)')
                writer.execute('PRAGMA user_version=' + str(core.SCHEMA_VERSION))
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, isolation_level=None)) as reader:
                self.assertEqual(core._schema_version(reader), core.SCHEMA_VERSION)
                self.assertFalse(reader.in_transaction)
                reader.execute('BEGIN')
                self.assertEqual(core._schema_version(reader), core.SCHEMA_VERSION)
                self.assertTrue(reader.in_transaction)
                reader.rollback()

    def test_persistent_pragma_named_table_cannot_spoof_the_version(self):
        with closing(sqlite3.connect(':memory:', isolation_level=None)) as db:
            db.execute('CREATE TABLE pragma_user_version(user_version INTEGER)')
            db.execute('INSERT INTO pragma_user_version VALUES(?)', (core.SCHEMA_VERSION,))
            with self.assertRaisesRegex(ValueError, 'unversioned existing'):
                core._schema_version(db)
            db.execute('PRAGMA main.user_version=' + str(core.SCHEMA_VERSION))
            db.execute('PRAGMA temp.user_version=99')
            self.assertEqual(core._schema_version(db), core.SCHEMA_VERSION)
            db.execute('PRAGMA main.user_version=' + str(core.SCHEMA_VERSION + 1))
            with self.assertRaisesRegex(ValueError, 'newer'):
                core._schema_version(db)
            db.execute('PRAGMA main.user_version=1')
            with self.assertRaisesRegex(ValueError, 'unsupported ledger schema'):
                core._schema_version(db)

    def test_temporary_pragma_named_table_fails_closed(self):
        with closing(sqlite3.connect(':memory:', isolation_level=None)) as db:
            db.execute('CREATE TABLE foreign_table(value)')
            db.execute('CREATE TEMP TABLE pragma_user_version(user_version INTEGER)')
            db.execute('INSERT INTO temp.pragma_user_version VALUES(?)', (core.SCHEMA_VERSION,))
            with self.assertRaises(sqlite3.OperationalError):
                core._schema_version(db)

    def test_temporary_virtual_table_cannot_spoof_the_metadata_source(self):
        for name in ('pragma_user_version', 'PRAGMA_USER_VERSION', 'PrAgMa_UsEr_VeRsIoN'):
            with self.subTest(name=name), closing(sqlite3.connect(':memory:', isolation_level=None)) as db:
                modules = {row[0] for row in db.execute('SELECT name FROM pragma_module_list()')}
                if 'fts5' not in modules:
                    self.skipTest('SQLite FTS5 unavailable for temporary virtual-table injury')
                db.execute('CREATE TABLE foreign_table(value)')
                db.execute('CREATE VIRTUAL TABLE temp.' + name + ' USING fts5(user_version)')
                db.execute('INSERT INTO temp.' + name + ' VALUES(?)', (core.SCHEMA_VERSION,))
                for version in (0, 1, core.SCHEMA_VERSION, core.SCHEMA_VERSION + 1):
                    db.execute('PRAGMA main.user_version=' + str(version))
                    with self.subTest(version=version), \
                            self.assertRaisesRegex(ValueError, 'metadata source is shadowed'):
                        core._schema_version(db)

    def test_schema_factor_preserves_complete_prior_and_depth_inverse_targets(self):
        import hashlib
        from ledger_schema_inverse import BASE_SHA256, restore
        from json_depth_inverse import CORE_ORIGINAL_SHA256, restore_core
        raw = Path(core.__file__).read_bytes()
        prior = restore(raw)
        self.assertEqual(hashlib.sha256(prior).hexdigest(), BASE_SHA256)
        self.assertEqual(restore(prior), prior)
        self.assertEqual(hashlib.sha256(restore_core(raw)).hexdigest(), CORE_ORIGINAL_SHA256)
        for injured in (raw + b'\n# foreign source\n',
                        raw.replace(b'FROM temp.pragma_user_version()', b'FROM pragma_user_version()')):
            with self.subTest(injured=injured[-64:]), self.assertRaises(AssertionError):
                restore(injured)
