"""Actual address collector accounting/cache rules over literal SQL read results."""
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
from types import MappingProxyType
import unittest
from unittest.mock import Mock, patch

import installed_feedback_evidence as original
from tests.address_phase_evidence_collector import FixedAddressClosure


ROOT = 'a' * 32
COLUMNS = {
    'runs': ('id', 'status', 'record', 'snapshot', 'updated', 'origin_id', 'generation', 'owner', 'admitted'),
    'attempts': ('id', 'run_id', 'job_id', 'step_id', 'iteration', 'number', 'status', 'record'),
    'action_attempts': ('attempt_id', 'revision', 'record'),
    'workers': ('id', 'run_id', 'parent_id', 'role', 'status', 'record'),
    'messages': ('id', 'worker_id', 'request_id', 'sequence', 'status', 'record'),
    'invocations': ('id', 'run_id', 'generation', 'state', 'record', 'updated'),
    'admission_requests': ('request_id', 'run_id')}
RUN_WHERE = ' WHERE id=? OR origin_id=?'


def cached_rows():
    return {
        'runs': [(ROOT, 'succeeded', b'{"id":"run"}', b'{"snapshot":true}', 'now', ROOT, 1, 'owner', 1)],
        'attempts': [('attempt', ROOT, 'job', 'step', 0, 1, 'succeeded', b'{"id":"attempt"}')],
        'action_attempts': [('attempt', 1, b'{"id":"action"}')],
        'workers': [('worker', ROOT, '', 'selected', 'succeeded', b'{"id":"worker"}')],
        'messages': [('message', 'worker', 'request', 0, 'succeeded', b'{"id":"message"}')],
        'invocations': [('invocation', ROOT, 1, 'completed', b'{"id":"invocation"}', 123)],
        'admission_requests': [('request', ROOT)]}


class Cursor:
    def __init__(self, rows):
        self.rows = iter(rows)
        self.closed = False

    def __iter__(self):
        return self.rows

    def fetchone(self):
        return next(self.rows, None)

    def close(self):
        self.closed = True


def closure(kind=FixedAddressClosure):
    # Construction creates a directory, which belongs to the integration suite.
    # These are explicit state inputs for actual accounting/cache methods.
    value = object.__new__(kind)
    value.__dict__.update(base=Path('/unit'), namespace=Path('/unit/namespace'), target=Path('/unit/capture'),
        deadline=5.0, bytes=0, nodes=0, rows=0, files={}, pending=[], references=set(),
        preparations=set(), logical_runs=set(), snapshot_requests=set(), request_coordinates={},
        ledger_producer_seen=False, page_sizes=[], _engine=Path('/unit/capture/engine.sqlite'),
        _identity=('literal-coordinate', b'literal-digest'), _cache=None, _connections={}, _root=None)
    return value


def database_port(values=None, *, version=14, columns=None, schema=None, shadow=(), oversized=None):
    values = cached_rows() if values is None else values
    columns = COLUMNS if columns is None else columns
    if schema is None:
        schema = [('table', name, name, 'CREATE TABLE ' + name + ' (literal columns)') for name in sorted(COLUMNS)]
    database = Mock(spec=['execute', 'set_progress_handler', 'set_authorizer'])
    cursors = []
    def execute(sql, args=()):
        if sql == 'PRAGMA database_list': rows = [(0, 'main', '/unit/capture/engine.sqlite')]
        elif sql == 'PRAGMA user_version': rows = [(version,)]
        elif sql.startswith('SELECT name FROM sqlite_temp_master'): rows = shadow
        elif sql.startswith('SELECT type,name,tbl_name,'): rows = schema
        elif sql.startswith('PRAGMA table_info('):
            table = sql[len('PRAGMA table_info('):-1]
            rows = [(index, name, '', 0, None, 0) for index, name in enumerate(columns[table])]
        elif sql.startswith('SELECT CASE WHEN '):
            table = sql.rsplit(' FROM ', 1)[1].split(' ORDER BY ')[0]
            rows = [(int(table == oversized), *row) for row in values[table]]
        elif sql == 'SELECT id FROM runs ORDER BY id DESC LIMIT 2': rows = [(ROOT,)]
        else: raise AssertionError('unexpected SQL read port: ' + sql)
        cursor = Cursor(rows); cursors.append(cursor)
        return cursor
    database.execute.side_effect = execute
    return database, cursors


class AddressEvidenceRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('address evidence rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        clock = patch('time.monotonic', return_value=1.0)
        clock.start(); self.addCleanup(clock.stop)

    def capture(self, kind=FixedAddressClosure):
        value = closure(kind)
        if kind is FixedAddressClosure:
            fingerprint = patch.object(value, '_fingerprint', return_value=value._identity)
            fingerprint.start(); self.addCleanup(fingerprint.stop)
        return value

    def test_all_822_rows_and_cumulative_pages_are_preserved(self):
        capture = self.capture()
        expected = [(index, bytes([index % 256])) for index in range(822)]
        database = Mock(spec=['execute', 'set_progress_handler'])
        first = Cursor(expected); second = Cursor([(511, 512)])
        database.execute.side_effect = (first, second)
        self.assertEqual(list(capture.query(database, 'SELECT id,value FROM scalar_rows ORDER BY id')), expected)
        self.assertEqual(capture.page_sizes, [512, 310])
        self.assertEqual(list(capture.query(database, 'SELECT another bounded read')), [(511, 512)])
        self.assertEqual(capture.rows, 823)
        self.assertEqual(capture.page_sizes, [512, 310, 1])
        self.assertTrue(first.closed and second.closed)

    def test_default_513_and_opt_in_1025_refuse_without_page_reset(self):
        for kind, maximum in ((original.Closure, 512), (FixedAddressClosure, 1024)):
            capture = self.capture(kind)
            cursor = Cursor([(index,) for index in range(1025)])
            database = Mock(spec=['execute', 'set_progress_handler'])
            database.execute.return_value = cursor
            with self.subTest(kind=kind.__name__), self.assertRaisesRegex(ValueError, 'row limit'):
                list(capture.query(database, 'SELECT id FROM scalar_rows'))
            self.assertEqual(capture.rows, maximum + 1)
            self.assertTrue(cursor.closed)
            if kind is FixedAddressClosure:
                self.assertEqual(capture.page_sizes, [512, 512, 1])

    def test_unknown_query_is_counted_and_cached_rows_cannot_be_mutated(self):
        capture = self.capture()
        database, cursors = database_port()
        self.assertEqual(list(capture.records(database, 'runs', RUN_WHERE, (ROOT, ROOT))), [{'id': 'run'}])
        before = capture.rows
        self.assertEqual(list(capture.query(database, 'SELECT id FROM runs ORDER BY id DESC LIMIT 2')), [(ROOT,)])
        self.assertEqual(capture.rows, before + 1)
        first = next(capture.query(database, 'SELECT * FROM runs'))
        with self.assertRaises(TypeError): first['snapshot'] = b'forged'
        mutable = dict(first); mutable['snapshot'] = b'forged'
        self.assertEqual(next(capture.query(database, 'SELECT * FROM runs'))['snapshot'], b'{"snapshot":true}')
        self.assertTrue(all(cursor.closed for cursor in cursors))
        with self.assertRaisesRegex(ValueError, 'record query differs'):
            list(capture.records(database, 'runs', ' WHERE id=?', (ROOT,)))
        with self.assertRaisesRegex(ValueError, 'mutable engine query'):
            list(capture.query(database, 'DELETE FROM runs'))
        other = self.capture()
        self.assertIsNone(other._cache)
        self.assertIsNot(other._connections, capture._connections)

    def test_schema_version_columns_views_shadow_and_missing_tables_refuse(self):
        changes = [{'version': 13}, {'shadow': [('runs',)]}]
        extra = deepcopy(COLUMNS); extra['runs'] += ('extra',); changes.append({'columns': extra})
        reordered = deepcopy(COLUMNS); reordered['runs'] = tuple(reversed(reordered['runs'])); changes.append({'columns': reordered})
        schema = [('table', name, name, 'CREATE TABLE ' + name) for name in sorted(COLUMNS)]
        view = deepcopy(schema); index = next(i for i, row in enumerate(view) if row[1] == 'workers')
        view[index] = ('view', 'workers', 'workers', 'CREATE VIEW workers'); changes.append({'schema': view})
        changes.append({'schema': schema[:-1]})
        for injury, change in enumerate(changes):
            with self.subTest(injury=injury), self.assertRaises(ValueError):
                self.capture()._load_cache(database_port(**change)[0])

    def test_cached_cells_are_bounded_typed_and_finite(self):
        valid = self.capture()
        valid._load_cache(database_port()[0])
        expected = sum(len(value.encode() if isinstance(value, str) else value) if isinstance(value, (str, bytes))
            else len(json.dumps(value, separators=(',', ':')).encode())
            for rows in cached_rows().values() for row in rows for value in row)
        self.assertEqual(valid.bytes, expected)
        for replacement in (float('inf'), float('nan'), object(), True):
            values = cached_rows()
            row = list(values['runs'][0]); row[6] = replacement; values['runs'] = [tuple(row)]
            with self.subTest(value=type(replacement).__name__), self.assertRaisesRegex(ValueError, 'unsupported fixed engine cell'):
                self.capture()._load_cache(database_port(values)[0])
        with self.assertRaisesRegex(ValueError, 'oversized fixed engine cell'):
            self.capture()._load_cache(database_port(oversized='runs')[0])

    def test_owned_root_and_all_foreign_joins_refuse(self):
        valid = self.capture(); valid._cache = cached_rows(); valid._owned_rows(ROOT)
        self.assertEqual(valid._root, ROOT)
        with self.assertRaisesRegex(ValueError, 'root changed'): valid._owned_rows('b' * 32)
        for table, column in (('runs', 'origin_id'), ('admission_requests', 'run_id'),
                              ('attempts', 'run_id'), ('workers', 'run_id'), ('invocations', 'run_id'),
                              ('action_attempts', 'attempt_id'), ('messages', 'worker_id')):
            cache = cached_rows(); row = list(cache[table][0]); row[COLUMNS[table].index(column)] = 'foreign'
            cache[table] = [tuple(row)]
            capture = self.capture(); capture._cache = cache
            with self.subTest(table=table, column=column), self.assertRaisesRegex(ValueError, 'foreign root or join'):
                capture._owned_rows(ROOT)

    def test_record_json_and_saved_query_root_are_checked(self):
        for raw in (None, b'not-json', b'x' * ((1 << 20) + 1)):
            capture = self.capture(); cache = cached_rows()
            row = list(cache['runs'][0]); row[2] = raw; cache['runs'] = [tuple(row)]
            capture._cache = MappingProxyType(cache)
            with self.subTest(value=type(raw).__name__), self.assertRaises(ValueError):
                list(capture.records(database_port()[0], 'runs', RUN_WHERE, (ROOT, ROOT)))
        capture = self.capture()
        database, _ = database_port()
        with self.assertRaisesRegex(ValueError, 'bind the root'):
            list(capture.query(database, 'SELECT * FROM runs'))
        self.assertEqual(list(capture.records(database, 'runs', RUN_WHERE, (ROOT, ROOT))), [{'id': 'run'}])

    def test_connection_authorizer_and_fixed_database_identity_are_closed(self):
        capture = self.capture(); database, _ = database_port(); capture._bind(database)
        authorize = database.set_authorizer.call_args.args[0]
        for action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION):
            self.assertEqual(authorize(action, None, None), sqlite3.SQLITE_OK)
        for name, second, result in (('database_list', None, sqlite3.SQLITE_OK),
                ('user_version', None, sqlite3.SQLITE_OK), ('table_info', 'runs', sqlite3.SQLITE_OK),
                ('user_version', '14', sqlite3.SQLITE_DENY), ('journal_mode', None, sqlite3.SQLITE_DENY)):
            self.assertEqual(authorize(sqlite3.SQLITE_PRAGMA, name, second), result)
        self.assertEqual(authorize(sqlite3.SQLITE_CREATE_TEMP_TABLE, 'runs', None), sqlite3.SQLITE_DENY)
        for paths in ([], [(0, 'main', '/foreign/engine.sqlite')], [(0, 'main', str(capture._engine)), (1, 'temp', '')]):
            other = self.capture(); db = Mock(spec=['execute', 'set_progress_handler', 'set_authorizer'])
            db.execute.return_value = Cursor(paths)
            with self.subTest(paths=paths), self.assertRaisesRegex(ValueError, 'owned captured engine connection'):
                other._bind(db)

    def test_deadline_and_cumulative_byte_node_row_limits_are_checked_before_read(self):
        for field, limit in (('bytes', 8 << 20), ('nodes', 50000), ('rows', 1024)):
            capture = self.capture(); setattr(capture, field, limit); capture.check()
            setattr(capture, field, limit + 1)
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'byte/node/row limit'):
                capture.check()
        expired = self.capture(); expired.deadline = 1
        database = Mock(spec=['execute', 'set_progress_handler'])
        with self.assertRaisesRegex(TimeoutError, 'closure deadline'):
            list(expired.query(database, 'SELECT bounded read'))
        database.execute.assert_not_called()
