"""Registry capture policy executes over literal descriptor and SQL read ports."""
from contextlib import nullcontext
from copy import deepcopy
import hashlib
import io
import json
import os
from pathlib import Path
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tests import dk_pr_fix  # noqa: F401 (installed helper imports)
from tests import installed_feedback_evidence as original
from prfix import registry


OBSERVATIONS = ('repository', 'head', 'workflow', 'job', 'test', 'outcome', 'run_id', 'job_id',
                'attempt', 'completed', 'lines', 'logs_sha256', 'source', 'recorded')
READS = ('repository', 'run_id', 'job_id', 'attempt', 'wanted', 'recorded')
SCHEMA_ROWS = [
    ('index', 'sqlite_autoindex_observations_1', 'observations', None),
    ('index', 'sqlite_autoindex_reads_1', 'reads', None),
    ('table', 'observations', 'observations',
     'CREATE TABLE observations(repository TEXT NOT NULL, head TEXT NOT NULL,\n'
     ' workflow TEXT NOT NULL, job TEXT NOT NULL, test TEXT NOT NULL, outcome TEXT NOT NULL,\n'
     ' run_id TEXT NOT NULL, job_id TEXT NOT NULL, attempt INTEGER NOT NULL, completed TEXT NOT NULL,\n'
     ' lines TEXT NOT NULL, logs_sha256 TEXT NOT NULL, source TEXT NOT NULL, recorded REAL NOT NULL,\n'
     ' PRIMARY KEY(repository, run_id, attempt, job_id, test, outcome))'),
    ('table', 'reads', 'reads',
     'CREATE TABLE reads(repository TEXT NOT NULL, run_id TEXT NOT NULL, job_id TEXT NOT NULL,\n'
     ' attempt INTEGER NOT NULL, wanted TEXT NOT NULL, recorded REAL NOT NULL,\n'
     ' PRIMARY KEY(repository, run_id, attempt, job_id, wanted))')]
INDEXES = {'observations': [(0, 'sqlite_autoindex_observations_1', 1, 'pk', 0)],
           'reads': [(0, 'sqlite_autoindex_reads_1', 1, 'pk', 0)]}
KEYS = {'observations': [(0, 0, 'repository'), (1, 6, 'run_id'), (2, 8, 'attempt'),
                         (3, 7, 'job_id'), (4, 4, 'test'), (5, 5, 'outcome')],
        'reads': [(0, 0, 'repository'), (1, 1, 'run_id'), (2, 3, 'attempt'), (3, 2, 'job_id'), (4, 4, 'wanted')]}
REPOSITORY = 'github.com/fixture/one-leaf'
OBSERVATION = (REPOSITORY, 'a' * 40, '.github/workflows/unit.yml', 'unit-tests', 'TestUnit', 'fail',
    '101', '201', 1, '2000-01-01T00:00:00Z', '["unit failure"]', 'c' * 64,
    'https://github.com/fixture/one-leaf/pull/17', 1.0)
READ = (REPOSITORY, '102', '202', 2, 'd' * 64, 2.0)
RAW = b'SQLite format 3\0\0\0\x02\x02literal registry bytes'


class Cursor:
    def __init__(self, rows):
        self.rows = list(rows)

    def __iter__(self):
        return iter(self.rows)

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows

    def close(self):
        pass


class MemoryFile:
    def __init__(self, raw):
        self.stream = io.BytesIO(raw)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.stream.close()

    def fileno(self):
        return 17

    def read(self, count):
        return self.stream.read(count)


class Snapshot:
    def __init__(self, raw):
        self.raw = raw
        self.size = len(raw)

    def __str__(self):
        return '/unit/capture/registry-ci-tests.sqlite'

    def as_uri(self):
        return 'file:///unit/capture/registry-ci-tests.sqlite'

    def stat(self):
        return SimpleNamespace(st_size=self.size)

    def open(self, mode):
        assert mode == 'rb'
        return MemoryFile(self.raw)


class RegistryInputs:
    def __init__(self):
        self.namespace = Path('/unit/namespace')
        self.main = self.namespace / registry.NAME
        self.entries = [self.main]
        self.raw = RAW
        self.size = len(RAW)
        self.snapshot = Snapshot(RAW)
        self.schema = deepcopy(SCHEMA_ROWS)
        self.version = 0
        self.indexes, self.keys = deepcopy(INDEXES), deepcopy(KEYS)
        self.rows = {'observations': [OBSERVATION], 'reads': [READ]}
        self.capture = object.__new__(original.Closure)
        self.capture.__dict__.update(base=Path('/unit'), namespace=self.namespace, target=Path('/unit/capture'),
            deadline=5.0, bytes=0, nodes=0, rows=0, files={}, pending=[], references=set(),
            preparations=set(), logical_runs=set(), snapshot_requests=set(), request_coordinates={},
            ledger_producer_seen=False)
        self.capture.known_directory = Mock(side_effect=lambda path, **kwargs: list(self.entries))
        self.capture.registry_directory = Mock(side_effect=lambda path: nullcontext(17))
        self.capture.backup = Mock(return_value=self.snapshot)
        self.expected = self.database(expected=True)
        self.actual = self.database(expected=False)

    def database(self, *, expected):
        db = Mock(spec=['execute', 'executescript', 'set_progress_handler', 'close'])
        def execute(sql, args=()):
            if sql.startswith('SELECT type,name,tbl_name,'):
                rows = SCHEMA_ROWS if expected else self.schema
            elif sql == 'PRAGMA user_version': rows = [(self.version,)]
            elif sql.startswith('PRAGMA table_info('):
                name = sql[len('PRAGMA table_info('):-1]
                rows = [(i, field, 'TEXT', 0, None, 0) for i, field in enumerate(
                    OBSERVATIONS if name == 'observations' else READS)]
            elif sql.startswith('PRAGMA index_list('):
                name = sql[len('PRAGMA index_list('):-1]
                rows = INDEXES[name] if expected else self.indexes[name]
            elif sql.startswith('PRAGMA index_info(sqlite_autoindex_'):
                name = sql[len('PRAGMA index_info(sqlite_autoindex_'):-3]
                rows = KEYS[name] if expected else self.keys[name]
            elif sql.startswith('SELECT CASE WHEN '):
                name = sql.rsplit(' FROM ', 1)[1].split(' ORDER BY ')[0]
                rows = self.rows[name]
            else: raise AssertionError('unexpected registry SQL read port: ' + sql)
            return Cursor(rows)
        db.execute.side_effect = execute
        return db

    def run(self):
        info = SimpleNamespace(st_dev=1, st_ino=2, st_uid=os.getuid(), st_gid=os.getgid(),
            st_mode=stat.S_IFREG | 0o600, st_nlink=1, st_size=self.size, st_mtime_ns=3, st_ctime_ns=4)
        def descriptor(path, base):
            assert path in self.entries and base == Path('/unit')
            return 17
        def connect(path, **options):
            if path == ':memory:':
                assert not options
                return self.expected
            assert path == self.snapshot.as_uri() + '?mode=ro' and options == {'uri': True, 'timeout': 0}
            return self.actual
        def source_file(descriptor, mode):
            assert descriptor == 17 and mode == 'rb'
            return MemoryFile(self.raw)
        with patch.object(original, 'owned_descriptor', side_effect=descriptor), \
                patch.object(original.os, 'fstat', return_value=info), \
                patch.object(original.os, 'close'), \
                patch.object(original.os, 'fdopen', side_effect=source_file), \
                patch.object(original.sqlite3, 'connect', side_effect=connect):
            return self.capture.ci_registry()


class RegistryCaptureRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('registry capture rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        clock = patch('time.monotonic', return_value=1.0)
        clock.start(); self.addCleanup(clock.stop)

    def test_literal_snapshot_keeps_rows_coordinates_and_exact_bytes(self):
        values = RegistryInputs()
        result = values.run()
        self.assertEqual(result, {'source': 'registry/ci-tests.sqlite',
            'source_coordinate': {'device': 1, 'inode': 2, 'uid': os.getuid(), 'gid': os.getgid(),
                                  'mode': 0o600, 'links': 1}, 'sidecars': {},
            'snapshot': '/unit/capture/registry-ci-tests.sqlite', 'sha256': hashlib.sha256(RAW).hexdigest(),
            'bytes': len(RAW), 'schema_version': 0, 'counts': {'observations': 1, 'reads': 1},
            'observations': [dict(zip(OBSERVATIONS, OBSERVATION))], 'reads': [dict(zip(READS, READ))]})
        values.capture.backup.assert_called_once_with(values.main, 'registry-ci-tests.sqlite',
            immutable=True, registry_directory=17)
        values.expected.executescript.assert_called_once_with(registry.SCHEMA)
        values.expected.close.assert_called_once(); values.actual.close.assert_called_once()

    def test_exact_schema_version_columns_objects_and_PK_order_refuse(self):
        for injury in ('version', 'missing', 'column', 'view', 'index', 'primary-key'):
            values = RegistryInputs()
            if injury == 'version': values.version = 1
            elif injury == 'missing': values.schema.pop()
            elif injury == 'column': values.schema[-1] = (*values.schema[-1][:3], 'CREATE TABLE reads (extra TEXT)')
            elif injury == 'view': values.schema.append(('view', 'foreign_view', 'foreign_view', 'CREATE VIEW foreign_view'))
            elif injury == 'index': values.schema.append(('index', 'foreign_index', 'reads', 'CREATE INDEX foreign_index'))
            else: values.keys['reads'] = list(reversed(values.keys['reads']))
            with self.subTest(injury=injury), self.assertRaisesRegex(ValueError, 'CI registry schema'):
                values.run()

    def test_directory_selection_and_absence_refuse_before_backup(self):
        absent = RegistryInputs(); absent.entries = []
        self.assertIsNone(absent.run()); absent.capture.backup.assert_not_called()
        for entries, message in ((['unknown'], 'unexpected CI registry'),
                                  (['ci-tests.sqlite-journal'], 'CI registry main missing')):
            values = RegistryInputs(); values.entries = [values.main.parent / name for name in entries]
            with self.subTest(entries=entries), self.assertRaisesRegex(ValueError, message): values.run()
            values.capture.backup.assert_not_called()

    def test_incomplete_WAL_companions_refuse_before_backup_without_creation(self):
        for suffix in ('-wal', '-shm', '-journal'):
            values = RegistryInputs(); values.entries.append(Path(str(values.main) + suffix))
            with self.subTest(suffix=suffix), self.assertRaisesRegex(ValueError, 'CI registry incomplete WAL companions'):
                values.run()
            values.capture.backup.assert_not_called()

    def test_complete_WAL_and_DELETE_orphans_choose_the_original_backup_mode(self):
        for wal in (True, False):
            values = RegistryInputs()
            values.entries.extend(Path(str(values.main) + suffix) for suffix in ('-wal', '-shm', '-journal'))
            if not wal:
                values.raw = RAW[:18] + b'\x01\x01' + RAW[20:]
            with self.subTest(wal=wal):
                result = values.run()
            self.assertEqual(set(result['sidecars']), {'ci-tests.sqlite-wal', 'ci-tests.sqlite-shm', 'ci-tests.sqlite-journal'})
            values.capture.backup.assert_called_once_with(values.main, 'registry-ci-tests.sqlite',
                immutable=False, registry_directory=17)

    def test_registry_main_aggregate_byte_limit_refuses_before_backup(self):
        values = RegistryInputs(); values.size = (8 << 20) + 1
        with self.assertRaisesRegex(ValueError, 'CI registry main byte limit'): values.run()
        values.capture.backup.assert_not_called()

    def test_oversized_projected_cells_cumulative_rows_and_snapshot_bytes_refuse(self):
        values = RegistryInputs(); values.rows['reads'] = [(*READ[:4], None, READ[5])]
        with self.assertRaisesRegex(ValueError, 'oversized CI registry cell'): values.run()
        values = RegistryInputs(); values.rows['reads'] = [READ] * 513
        with self.assertRaisesRegex(ValueError, 'closure byte/node/row limit'): values.run()
        for size in (len(RAW) + 1, (8 << 20) + 1):
            values = RegistryInputs(); values.snapshot.size = size
            with self.subTest(size=size), self.assertRaises(ValueError): values.run()

    def test_existing_backup_deadline_is_not_extended_by_the_progress_callback(self):
        values = RegistryInputs(); values.capture.deadline = 1.0
        source = Mock(spec=['backup', 'close']); destination = Mock(spec=['close'])
        def progress(other, **kwargs):
            self.assertIs(other, destination)
            self.assertEqual((kwargs['pages'], kwargs['sleep']), (64, .01))
            kwargs['progress'](0, 1, 2)
        source.backup.side_effect = progress
        with patch.object(original, 'owned_file', return_value=values.main), \
                patch.object(original.sqlite3, 'connect', side_effect=(source, destination)), \
                self.assertRaisesRegex(TimeoutError, 'read-only SQLite backup deadline'):
            original.Closure.backup(values.capture, values.main, 'bounded.sqlite', immutable=True)
        source.close.assert_called_once(); destination.close.assert_called_once()
