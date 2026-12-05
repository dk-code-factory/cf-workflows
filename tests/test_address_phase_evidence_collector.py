"""Portable diagnostic SQLite mechanics, never an engine acceptance fixture."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

import installed_feedback_evidence as original
try:
    from address_phase_evidence_collector import FixedAddressClosure
except ModuleNotFoundError as error:
    if error.name != 'address_phase_evidence_collector':
        raise
    FixedAddressClosure = original.Closure  # Signed OLD precursor exercises the actual old limit.

ROOT = 'a' * 32
COLUMNS = {
    'runs': ('id', 'status', 'record', 'snapshot', 'updated', 'origin_id', 'generation', 'owner', 'admitted'),
    'attempts': ('id', 'run_id', 'job_id', 'step_id', 'iteration', 'number', 'status', 'record'),
    'action_attempts': ('attempt_id', 'revision', 'record'),
    'workers': ('id', 'run_id', 'parent_id', 'role', 'status', 'record'),
    'messages': ('id', 'worker_id', 'request_id', 'sequence', 'status', 'record'),
    'invocations': ('id', 'run_id', 'generation', 'state', 'record', 'updated'),
    'admission_requests': ('request_id', 'run_id'),
}
COUNTS = {'runs': 32, 'attempts': 19, 'action_attempts': 16, 'workers': 3,
          'messages': 3, 'invocations': 519, 'admission_requests': 1}
OWNED = ' IN (SELECT id FROM runs WHERE id=? OR origin_id=?)'
WHERE = {'runs': ' WHERE id=? OR origin_id=?', 'attempts': ' WHERE run_id' + OWNED,
    'action_attempts': ' WHERE attempt_id IN (SELECT id FROM attempts WHERE run_id' + OWNED + ')',
    'workers': ' WHERE run_id' + OWNED,
    'messages': ' WHERE worker_id IN (SELECT id FROM workers WHERE run_id' + OWNED + ')',
    'invocations': ' WHERE run_id' + OWNED}
ORIGINAL_SHA256 = 'a6f719a645a82cb88198f5a8148cb968c842da7c46861145cdfcb490837b9c87'


class Collector(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='address-collector-diagnostic-')
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.serial = 0

    def collector(self, kind=FixedAddressClosure, seconds=3):
        self.serial += 1
        return kind(self.base, self.base / 'namespace', self.base / ('capture-' + str(self.serial)),
                    time.monotonic() + seconds)

    def scalar(self, count):
        database = sqlite3.connect(':memory:', timeout=0)
        self.addCleanup(database.close)
        database.execute('CREATE TABLE scalar_rows (id INTEGER PRIMARY KEY, value BLOB)')
        database.executemany('INSERT INTO scalar_rows VALUES (?,?)', ((i, bytes([i % 256])) for i in range(count)))
        return database

    def test_all_822_rows_and_joins(self):
        # This identical expected-success method is run under the OLD fallback.
        database = self.scalar(822)
        capture = self.collector()
        try:
            rows = list(capture.query(database, 'SELECT id,value FROM scalar_rows ORDER BY id'))
        except ValueError:
            print('CAUSAL_ACTUAL_ROWS=' + str(capture.rows), flush=True)
            raise
        self.assertEqual(rows, [(i, bytes([i % 256])) for i in range(822)])
        self.assertEqual(list(capture.query(database,
            'SELECT a.id,b.id FROM scalar_rows a JOIN scalar_rows b ON b.id=a.id+1 WHERE a.id=511')), [(511, 512)])
        self.assertEqual(capture.rows, 823)

    def engine(self, change=None):
        """Create schema-shaped SCRIPTED rows; no genuine engine record is claimed."""
        self.serial += 1
        source = self.base / ('scripted-' + str(self.serial) + '.sqlite')
        expected = {}
        with closing(sqlite3.connect(source)) as database:
            for table, columns in COLUMNS.items():
                database.execute('CREATE TABLE ' + table + '(' + ','.join('"' + c + '"' for c in columns) + ')')
                values = []
                for number in range(COUNTS[table]):
                    row = {'id': ROOT if table == 'runs' and number == 0 else table + '-' + str(number),
                        'run_id': ROOT, 'origin_id': ROOT, 'attempt_id': 'attempts-' + str(number),
                        'worker_id': 'workers-' + str(number), 'record': json.dumps({'id': table + '-' + str(number)}).encode(),
                        'snapshot': b'{"unchanged_snapshot":true}', 'request_id': 'request-' + str(number),
                        'updated': 123 if table == 'invocations' else 'now', 'generation': 1, 'admitted': number + 1,
                        'iteration': 0, 'number': 1, 'revision': 1, 'sequence': 0, 'status': 'succeeded',
                        'state': 'completed', 'job_id': 'job', 'step_id': 'step', 'owner': 'owner',
                        'parent_id': '', 'role': 'selected'}
                    values.append(tuple(row[name] for name in columns))
                database.executemany('INSERT INTO ' + table + ' VALUES (' + ','.join('?' for _ in columns) + ')', values)
                expected[table] = values
            database.execute('PRAGMA user_version=14')
            if change:
                change(database)
            database.commit()
        return source, expected

    def prepared(self, change=None):
        source, expected = self.engine(change)
        capture = self.collector()
        target = capture.backup(source, 'engine.sqlite')
        return capture, target, expected

    def connect(self, path):
        database = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=0)
        self.addCleanup(database.close)
        return database

    def load(self, capture, target):
        database = self.connect(target)
        self.assertEqual(list(capture.query(database, 'SELECT run_id FROM admission_requests')), [(ROOT,)])
        for table, where in WHERE.items():
            decoded = list(capture.records(database, table, where, (ROOT, ROOT)))
            self.assertEqual(len(decoded), COUNTS[table])
        return database

    def test_full_snapshot_cache_keeps_all_columns_order_joins_and_source_822(self):
        capture, target, expected = self.prepared()
        self.load(capture, target)
        observed = {}
        for table in COLUMNS:
            database = self.connect(target)
            database.row_factory = sqlite3.Row
            observed[table] = [dict(row) for row in capture.query(database, 'SELECT * FROM ' + table)]
            self.assertEqual(observed[table], [dict(zip(COLUMNS[table], row)) for row in expected[table]])
        self.assertEqual(capture.rows, 650)
        # Source ceiling's other application/Record/schema rows remain counted.
        self.assertEqual(len(list(capture.query(self.scalar(172), 'SELECT id,value FROM scalar_rows'))), 172)
        self.assertEqual(capture.rows, 822)
        workers = {row['id'] for row in observed['workers']}
        self.assertEqual({row['worker_id'] for row in observed['messages']}, workers)
        attempts = {row['id'] for row in observed['attempts']}
        self.assertTrue(all(row['attempt_id'] in attempts for row in observed['action_attempts']))
        self.assertEqual(len(observed['invocations']), 519)
        self.assertEqual(observed['runs'][0]['snapshot'], b'{"unchanged_snapshot":true}')
        self.assertIn(512, capture.page_sizes)
        self.assertTrue(all(0 < n <= 512 for n in capture.page_sizes))
        raw_bytes = sum(len(v.encode() if isinstance(v, str) else v) if isinstance(v, (str, bytes))
            else len(json.dumps(v, separators=(',', ':')).encode())
            for rows in expected.values() for row in rows for v in row)
        self.assertEqual(capture.bytes, raw_bytes)

    def test_default_513_and_opt_in_1025_refuse_without_page_reset(self):
        database = self.scalar(1025)
        old = self.collector(original.Closure)
        with self.assertRaisesRegex(ValueError, 'row limit'):
            list(old.query(database, 'SELECT id FROM scalar_rows'))
        self.assertEqual(old.rows, 513)
        new = self.collector()
        with self.assertRaisesRegex(ValueError, 'row limit'):
            list(new.query(database, 'SELECT id FROM scalar_rows'))
        self.assertEqual(new.rows, 1025)
        self.assertEqual(new.page_sizes, [512, 512, 1])

    def test_unknown_query_is_counted_and_cached_rows_cannot_be_mutated(self):
        capture, target, _ = self.prepared()
        database = self.load(capture, target)
        before = capture.rows
        self.assertEqual(len(list(capture.query(database, 'SELECT id FROM runs ORDER BY id DESC LIMIT 2'))), 2)
        self.assertEqual(capture.rows, before + 2)
        first = next(capture.query(database, 'SELECT * FROM runs'))
        with self.assertRaises(TypeError):
            first['snapshot'] = b'forged'
        mutable = dict(first); mutable['snapshot'] = b'forged'
        self.assertEqual(next(capture.query(database, 'SELECT * FROM runs'))['snapshot'], b'{"unchanged_snapshot":true}')
        with self.assertRaises(sqlite3.DatabaseError):
            database.execute('CREATE TEMP TABLE runs(record)')
        with self.assertRaises(ValueError):
            list(capture.records(database, 'runs', ' WHERE id=?', (ROOT,)))

    def test_snapshot_inode_hash_mode_link_and_path_substitutions_refuse(self):
        for mutation in ('inode', 'hash', 'mode', 'link', 'foreign_path', 'live_path'):
            with self.subTest(mutation=mutation):
                capture, target, _ = self.prepared()
                self.load(capture, target)
                if mutation == 'inode':
                    replacement = target.with_suffix('.replacement')
                    shutil.copyfile(target, replacement); replacement.chmod(0o600); replacement.replace(target)
                elif mutation == 'hash':
                    before = target.stat()
                    with target.open('r+b') as stream:
                        stream.seek(-1, 2); value = stream.read(1); stream.seek(-1, 2); stream.write(bytes([value[0] ^ 1]))
                    os.utime(target, ns=(before.st_atime_ns, before.st_mtime_ns))
                elif mutation == 'mode':
                    target.chmod(0o644)
                elif mutation == 'link':
                    os.link(target, target.with_suffix('.hardlink'))
                else:
                    source, _ = self.engine()
                    if mutation == 'foreign_path':
                        other = self.base / 'foreign'; other.mkdir(); shutil.copyfile(source, other / 'engine.sqlite')
                        target = other / 'engine.sqlite'
                    else:
                        target = source
                with self.assertRaises((ValueError, OSError)):
                    list(capture.query(self.connect(target), 'SELECT * FROM runs'))

    def test_schema_version_columns_view_shadow_foreign_join_and_cells_refuse(self):
        mutations = {
            'version': lambda db: db.execute('PRAGMA user_version=13'),
            'extra_column': lambda db: db.execute('ALTER TABLE runs ADD COLUMN extra'),
            'view': lambda db: (db.execute('ALTER TABLE workers RENAME TO old_workers'), db.execute('CREATE VIEW workers AS SELECT * FROM old_workers')),
            'foreign_origin': lambda db: db.execute("UPDATE runs SET origin_id='foreign' WHERE rowid=2"),
            'foreign_join': lambda db: db.execute("UPDATE messages SET worker_id='foreign' WHERE rowid=1"),
            'oversized': lambda db: db.execute('UPDATE runs SET snapshot=? WHERE rowid=1', (b'x' * ((1 << 20) + 1),)),
            'nonfinite': lambda db: db.execute('UPDATE runs SET generation=? WHERE rowid=1', (float('inf'),)),
            'invalid_record': lambda db: db.execute("UPDATE runs SET record=x'6e6f742d6a736f6e' WHERE rowid=1"),
        }
        for name, mutate in mutations.items():
            with self.subTest(mutation=name):
                capture, target, _ = self.prepared(mutate)
                with self.assertRaises((ValueError, UnicodeError)):
                    self.load(capture, target)
        capture, target, _ = self.prepared()
        database = self.connect(target)
        database.execute('CREATE TEMP TABLE runs(record)')
        with self.assertRaisesRegex(ValueError, '^only the owned captured engine connection may use the cache$'):
            self.load_with_database(capture, database)

    def load_with_database(self, capture, database):
        return list(capture.records(database, 'runs', WHERE['runs'], (ROOT, ROOT)))

    def test_earlier_deadline_actual_locked_read_and_primary_failure_are_bounded(self):
        expired = self.collector(seconds=-1)
        with self.assertRaisesRegex(TimeoutError, 'closure deadline'):
            list(expired.query(self.scalar(1), 'SELECT id FROM scalar_rows'))
        source, _ = self.engine()
        with closing(sqlite3.connect(source, timeout=0)) as writer:
            writer.execute('BEGIN EXCLUSIVE')
            capture = self.collector()
            with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True, timeout=0)) as reader:
                started = time.monotonic()
                with self.assertRaisesRegex(sqlite3.OperationalError, 'locked'):
                    list(capture.query(reader, 'SELECT id FROM runs ORDER BY id'))
                self.assertLess(time.monotonic() - started, .4)
        capture = self.collector()
        database = self.scalar(1)
        with self.assertRaisesRegex(sqlite3.OperationalError, 'no such table'):
            list(capture.query(database, 'SELECT * FROM missing_table'))
        self.assertEqual(list(capture.query(database, 'SELECT id FROM scalar_rows')), [(0,)])
        capture, target, _ = self.prepared()
        database = self.load(capture, target)
        def failed_read(*_):
            with target.open('r+b') as stream:
                stream.seek(-1, 2); stream.write(b'!')
            raise RuntimeError('primary diagnostic read failure')
            yield  # Keep the same generator protocol as the physical reader.
        with patch.object(capture, '_physical_query', failed_read):
            with self.assertRaisesRegex(RuntimeError, '^primary diagnostic read failure$') as failure:
                list(capture.query(database, 'SELECT id FROM runs ORDER BY id'))
        self.assertTrue(any('snapshot verification also failed' in note for note in failure.exception.__notes__))

    def test_original_methods_caps_bytes_and_per_instance_cache_are_preserved(self):
        self.assertEqual(hashlib.sha256(Path(original.__file__).read_bytes()).hexdigest(), ORIGINAL_SHA256)
        for name in ('decode', 'scan', 'copy_json', 'action_producers', 'capture', 'known_directory',
                     'reconciliation', 'ci_registry', 'registry_directory'):
            self.assertIs(getattr(FixedAddressClosure, name), getattr(original.Closure, name))
        self.assertEqual((original.MAX_BYTES, original.MAX_BODY, original.MAX_FILES,
            original.MAX_NODES, original.MAX_DEPTH, original.MAX_ROWS), (8 << 20, 1 << 20, 128, 50000, 32, 512))
        capture, target, _ = self.prepared()
        capture.bytes = original.MAX_BYTES
        with self.assertRaisesRegex(ValueError, 'byte/node/row limit'):
            self.load(capture, target)
        first, first_path, _ = self.prepared(); self.load(first, first_path)
        second, second_path, _ = self.prepared(); self.load(second, second_path)
        self.assertIsNot(first._cache, second._cache)
        self.assertEqual(first.rows, second.rows)
        with self.assertRaises(ValueError):
            list(second.query(self.connect(first_path), 'SELECT * FROM runs'))
