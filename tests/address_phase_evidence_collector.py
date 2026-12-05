"""Opt-in stopped address snapshot mechanics; no engine acceptance or authority.

The shared Closure keeps its original 512-row limit. This derivative has an
explicit 1024-row cumulative limit and streams pages of at most 512 rows. Only
the seven fixed engine tables in its own immutable backup can enter its cache.
"""
from contextlib import contextmanager
import hashlib
import math
from pathlib import Path
import sqlite3
import time
from types import MappingProxyType

import installed_feedback_evidence as original
from cf_workflows import admission

TOTAL_ROWS = 1024
PAGE_ROWS = 512
ENGINE_COLUMNS = MappingProxyType({
    'runs': ('id', 'status', 'record', 'snapshot', 'updated', 'origin_id', 'generation', 'owner', 'admitted'),
    'attempts': ('id', 'run_id', 'job_id', 'step_id', 'iteration', 'number', 'status', 'record'),
    'action_attempts': ('attempt_id', 'revision', 'record'),
    'workers': ('id', 'run_id', 'parent_id', 'role', 'status', 'record'),
    'messages': ('id', 'worker_id', 'request_id', 'sequence', 'status', 'record'),
    'invocations': ('id', 'run_id', 'generation', 'state', 'record', 'updated'),
    'admission_requests': ('request_id', 'run_id'),
})
_OWNED = ' IN (SELECT id FROM runs WHERE id=? OR origin_id=?)'
_RECORD_WHERE = MappingProxyType({
    'runs': ' WHERE id=? OR origin_id=?',
    'attempts': ' WHERE run_id' + _OWNED,
    'action_attempts': ' WHERE attempt_id IN (SELECT id FROM attempts WHERE run_id' + _OWNED + ')',
    'workers': ' WHERE run_id' + _OWNED,
    'messages': ' WHERE worker_id IN (SELECT id FROM workers WHERE run_id' + _OWNED + ')',
    'invocations': ' WHERE run_id' + _OWNED,
})


class FixedAddressClosure(original.Closure):
    """Full fixed-table cache belonging to one captured engine.sqlite backup."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.page_sizes = []
        self._engine = self._identity = self._cache = None
        self._connections = {}
        self._root = None

    def check(self):
        if time.monotonic() >= self.deadline:
            raise TimeoutError('evidence closure deadline')
        if self.bytes > original.MAX_BYTES or self.nodes > original.MAX_NODES or self.rows > TOTAL_ROWS:
            raise ValueError('evidence closure byte/node/row limit')

    def _fingerprint(self):
        self.check()
        descriptor = original.owned_descriptor(self._engine, self.base)
        import os
        with os.fdopen(descriptor, 'rb') as stream:
            before = os.fstat(stream.fileno())
            digest = hashlib.sha256()
            while True:
                self.check()
                raw = stream.read(65536)
                if not raw:
                    break
                digest.update(raw)
            after = os.fstat(stream.fileno())
        fields = lambda info: (info.st_dev, info.st_ino, info.st_uid, info.st_gid,
            info.st_mode, info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        if fields(before) != fields(after):
            raise ValueError('captured engine snapshot changed while reading')
        return fields(after), digest.digest()

    def _unchanged(self):
        if self._engine is None or self._fingerprint() != self._identity:
            raise ValueError('captured engine snapshot identity differs')

    @contextmanager
    def _use(self):
        self._unchanged()
        try:
            yield
        except BaseException as primary:
            try:
                self._unchanged()
            except BaseException as secondary:
                if isinstance(primary, GeneratorExit):
                    raise
                primary.add_note('snapshot verification also failed: ' + str(secondary))
            raise
        else:
            self._unchanged()

    def backup(self, source, name, **kwargs):
        if name == 'engine.sqlite' and self._engine is not None:
            raise ValueError('one engine snapshot per collector required')
        target = super().backup(source, name, **kwargs)
        if name == 'engine.sqlite':
            self._engine = target
            self._identity = self._fingerprint()
        return target

    def _physical_query(self, database, sql, args=()):
        self.check()
        database.set_progress_handler(lambda: 0 if time.monotonic() < self.deadline else 1, 100)
        cursor = database.execute(sql, args)
        try:
            while True:
                count = 0
                try:
                    # Stream each page so the next row cannot materialize a
                    # whole batch of large cells before byte/deadline checks.
                    for _ in range(PAGE_ROWS):
                        self.check()
                        row = cursor.fetchone()
                        if row is None:
                            return
                        count += 1
                        self.rows += 1
                        self.check()
                        yield row
                finally:
                    if count:
                        self.page_sizes.append(count)
        finally:
            cursor.close()

    def _bind(self, database):
        self._unchanged()
        if database not in self._connections:
            paths = list(self._physical_query(database, 'PRAGMA database_list'))
            if (len(paths) != 1 or len(paths[0]) != 3 or paths[0][1] != 'main'
                    or not isinstance(paths[0][2], str) or len(paths[0][2].encode()) > 4096
                    or paths[0][2] != str(self._engine)):
                raise ValueError('only the owned captured engine connection may use the cache')
            # Retain the actual connection object, not its reusable id.
            self._connections[database] = self._identity
            allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION,
                       sqlite3.SQLITE_PRAGMA, sqlite3.SQLITE_RECURSIVE}
            def authorize(action, first, second, *_):
                if action == sqlite3.SQLITE_PRAGMA and (
                        first not in ('database_list', 'user_version', 'table_info')
                        or first != 'table_info' and second is not None):
                    return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY
            database.set_authorizer(authorize)
        self._unchanged()

    def _load_cache(self, database):
        self._bind(database)
        if self._cache is not None:
            return
        if [tuple(row) for row in self._physical_query(database, 'PRAGMA user_version')] != [(14,)]:
            raise ValueError('fixed engine schema version differs')
        names = ','.join("'" + name + "'" for name in ENGINE_COLUMNS)
        if list(self._physical_query(database,
                'SELECT name FROM sqlite_temp_master WHERE name IN (' + names + ')')):
            raise ValueError('temporary engine table shadow')
        schema = list(self._physical_query(database,
            'SELECT type,name,tbl_name,CASE WHEN length(CAST(sql AS BLOB))<=1048576 THEN sql END '
            'FROM sqlite_master WHERE name IN (' + names + ') ORDER BY name'))
        if (len(schema) != len(ENGINE_COLUMNS) or {row[1] for row in schema} != set(ENGINE_COLUMNS)
                or any(row[0] != 'table' or row[1] != row[2] or not isinstance(row[3], str) for row in schema)):
            raise ValueError('fixed engine table schema differs')
        cache = {}
        for table, expected in ENGINE_COLUMNS.items():
            info = list(self._physical_query(database, 'PRAGMA table_info(' + table + ')'))
            if tuple(row[1] for row in info) != expected:
                raise ValueError('fixed engine columns differ')
            flags = ' OR '.join('length(CAST("' + name + '" AS BLOB))>1048576' for name in expected)
            columns = ','.join('CASE WHEN length(CAST("' + name + '" AS BLOB))<=1048576 '
                'THEN "' + name + '" END' for name in expected)
            rows = []
            for row in self._physical_query(database,
                    'SELECT CASE WHEN ' + flags + ' THEN 1 ELSE 0 END,' + columns + ' FROM ' + table + ' ORDER BY rowid'):
                if row[0]:
                    raise ValueError('oversized fixed engine cell')
                values = tuple(row)[1:]
                for value in values:
                    if type(value) not in (str, bytes, int, float, type(None)) or (
                            isinstance(value, float) and not math.isfinite(value)):
                        raise ValueError('unsupported fixed engine cell')
                    self.bytes += len(value.encode() if isinstance(value, str) else value) if isinstance(value, (str, bytes)) else len(admission.canonical(value))
                    self.check()
                rows.append(values)
            cache[table] = tuple(rows)
        self._unchanged()
        self._cache = MappingProxyType(cache)

    def _owned_rows(self, root):
        if self._root is not None and root != self._root:
            raise ValueError('fixed engine root changed')
        rows = {table: tuple(dict(zip(ENGINE_COLUMNS[table], row)) for row in values)
                for table, values in self._cache.items()}
        runs = rows['runs']
        run_ids = {row['id'] for row in runs}
        attempts = {row['id'] for row in rows['attempts']}
        workers = {row['id'] for row in rows['workers']}
        if (root not in run_ids or any(row['origin_id'] != root for row in runs)
                or [row['run_id'] for row in rows['admission_requests']] != [root]
                or any(row['run_id'] not in run_ids for table in ('attempts', 'workers', 'invocations') for row in rows[table])
                or any(row['attempt_id'] not in attempts for row in rows['action_attempts'])
                or any(row['worker_id'] not in workers for row in rows['messages'])):
            raise ValueError('fixed engine cache contains foreign root or join')
        self._root = root

    def records(self, database, table, where='', args=()):
        if table not in _RECORD_WHERE:
            yield from super().records(database, table, where, args)
            return
        if where != _RECORD_WHERE[table] or len(args) != 2 or args[0] != args[1]:
            raise ValueError('fixed engine record query differs')
        self._load_cache(database)
        self._owned_rows(args[0])
        index = ENGINE_COLUMNS[table].index('record')
        with self._use():
            for row in self._cache[table]:
                self.check()
                raw = row[index]
                if isinstance(raw, str):
                    raw = raw.encode()
                if not isinstance(raw, bytes) or len(raw) > original.MAX_BODY:
                    raise ValueError('oversized SQLite evidence record')
                # The immutable raw record bytes were charged when cached.
                value = admission.load_json(raw)
                self.scan(value)
                yield value

    def query(self, database, sql, args=()):
        table = next((name for name in ENGINE_COLUMNS if sql == 'SELECT * FROM ' + name and not args), None)
        if table is not None:
            self._load_cache(database)
            if self._root is None:
                raise ValueError('fixed engine records must bind the root before terminal rows')
            with self._use():
                for row in self._cache[table]:
                    self.check()
                    yield MappingProxyType(dict(zip(ENGINE_COLUMNS[table], row)))
            return
        known = sql in ('SELECT run_id FROM admission_requests', 'SELECT id FROM runs LIMIT 1',
            'SELECT id FROM runs WHERE origin_id!=? OR origin_id IS NULL LIMIT 1')
        if known:
            self._bind(database)
        elif database in self._connections:
            self._unchanged()
            if not sql.lstrip().upper().startswith('SELECT '):
                raise ValueError('unknown mutable engine query refused')
        if database in self._connections:
            with self._use():
                yield from self._physical_query(database, sql, args)
        else:
            yield from self._physical_query(database, sql, args)
