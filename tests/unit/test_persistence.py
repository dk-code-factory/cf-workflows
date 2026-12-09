"""Shared host/helper codecs and real SQLite transaction failure boundaries."""
from dataclasses import dataclass
import math
from pathlib import Path
import sqlite3
import tempfile
import unittest

import dk_pr_fix as _helpers
from cf_workflows import admission, helper_sources, persistence
from prfix import persistence as installed


@dataclass(frozen=True)
class Record:
    name: str
    count: int


class JsonCodec(unittest.TestCase):
    def test_host_and_installed_codecs_have_identical_canonical_bytes(self):
        record = Record('café', 2)
        expected = b'{"count":2,"name":"caf\xc3\xa9"}'
        self.assertEqual(persistence.canonical(record), expected)
        self.assertEqual(installed.canonical(record), expected)
        self.assertEqual(persistence.loads(expected), {'name': record.name, 'count': record.count})
        self.assertEqual(admission.digest(record), installed.digest(record))

    def test_malformed_or_ambiguous_json_is_rejected_by_both_routes(self):
        for raw in ('{"a":1,"a":2}', '{"a":{"b":1,"b":2}}', 'NaN', 'Infinity', '-Infinity', '1e999', '{'):
            for codec in (persistence, installed):
                with self.subTest(raw=raw, codec=codec.__name__), self.assertRaises(ValueError):
                    codec.loads(raw)
        for value in (math.nan, math.inf, -math.inf):
            with self.subTest(value=value), self.assertRaises(ValueError):
                persistence.dumps(value, allow_nan=True)

    def test_bounds_count_utf8_bytes_and_admission_retains_its_error_path(self):
        raw = '"é"'
        self.assertEqual(persistence.loads(raw, limit=4), 'é')
        with self.assertRaisesRegex(ValueError, 'byte bound'):
            persistence.loads(raw, limit=3)
        with self.assertRaises(admission.AdmissionError) as raised:
            admission.load_json('{"a":1,"a":2}')
        self.assertEqual(raised.exception.path, '$')

    def test_captured_module_cache_is_bound_to_the_actual_source_bytes(self):
        self.assertIs(helper_sources.load('persistence'), helper_sources.load('persistence'))
        self.assertTrue(helper_sources.load('persistence').__name__.startswith('_cf_workflows_persistence_'))


class SqliteStore(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / 'records.sqlite'
        self.database = persistence.Database(self.path).open()
        self.addCleanup(self.database.close)
        self.database.execute('CREATE TABLE records (id INTEGER PRIMARY KEY, value TEXT NOT NULL)')

    def test_entities_roundtrip_through_json_columns_and_read_only_connections(self):
        with persistence.transaction(self.database):
            self.database.execute('INSERT INTO records VALUES (?, ?)', (1, persistence.dumps(Record('first', 3))))
        reader = persistence.Database(self.path, read_only=True).open()
        self.addCleanup(reader.close)
        row = reader.execute('SELECT * FROM records').fetchone()
        self.assertEqual(Record(**persistence.loads(row['value'])), Record('first', 3))
        with self.assertRaises(sqlite3.OperationalError):
            reader.execute('DELETE FROM records')

    def test_failure_and_interrupt_roll_back_all_writes(self):
        for exception in (ValueError('rejected'), KeyboardInterrupt()):
            with self.subTest(exception=type(exception).__name__), self.assertRaises(type(exception)):
                with persistence.transaction(self.database):
                    self.database.execute('INSERT INTO records VALUES (1, "{}")')
                    raise exception
            self.assertFalse(self.database.in_transaction)
            self.assertEqual(self.database.execute('SELECT count(*) FROM records').fetchone()[0], 0)

    def test_commit_failure_rolls_back_and_leaves_connection_reusable(self):
        self.database.execute('PRAGMA foreign_keys=ON')
        self.database.executescript('CREATE TABLE parent (id PRIMARY KEY); '
            'CREATE TABLE child (parent REFERENCES parent(id) DEFERRABLE INITIALLY DEFERRED);')
        with self.assertRaises(sqlite3.IntegrityError):
            with persistence.transaction(self.database):
                self.database.execute('INSERT INTO child VALUES (1)')
        self.assertFalse(self.database.in_transaction)
        with persistence.transaction(self.database):
            self.database.execute('INSERT INTO parent VALUES (1)')
            self.database.execute('INSERT INTO child VALUES (1)')

    def test_read_only_open_never_creates_missing_state(self):
        missing = self.path.with_name('missing.sqlite')
        with self.assertRaises(sqlite3.OperationalError):
            persistence.Database(missing, read_only=True).open()
        self.assertFalse(missing.exists())
