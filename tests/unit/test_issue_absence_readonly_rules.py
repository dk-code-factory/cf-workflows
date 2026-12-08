"""Disposition-key and source-file policies over memory inventory/stat ports."""
from contextlib import contextmanager
from pathlib import Path
import os
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.request import pathname2url  # Preload the stdlib dependency of Path.as_uri.

from cf_workflows import admission, issue_assessment_recovery as host

ROOT = Path('/unit/absence')


class Inventory:
    def __init__(self, files): self.files = files
    def __truediv__(self, part):
        if part != 'runs': raise AssertionError(part)
        return self
    def glob(self, pattern):
        if pattern != '*.sqlite': raise AssertionError(pattern)
        return self.files


class AbsenceKeyRules(unittest.TestCase):
    def setUp(self):
        self.records = {'a' * 64 + '.sqlite': {'operations': True, 'keys': ['b' * 64]}}
        self.names = list(self.records); self.reads = []; self.queries = []; self.closed = []
        def inventory(root):
            self.assertEqual(root, ROOT)
            return Inventory([ROOT / 'runs' / name for name in self.names])
        port = patch.object(host, 'Path', side_effect=inventory); port.start(); self.addCleanup(port.stop)
        @contextmanager
        def copied(path):
            self.assertEqual(path.parent, ROOT / 'runs'); self.reads.append(path.name)
            yield Path('/unit/private') / path.name
        port = patch.object(host, '_absence_copy', side_effect=copied); port.start(); self.addCleanup(port.stop)
        def connect(database, **kwargs):
            self.assertEqual(kwargs, {'uri': True}); name = database.rsplit('/', 1)[-1].removesuffix('?mode=ro')
            self.assertEqual(database, (Path('/unit/private') / name).as_uri() + '?mode=ro')
            def execute(sql):
                self.queries.append((name, sql)); record = self.records[name]
                if sql == 'PRAGMA query_only=ON': return None
                if sql == "SELECT 1 FROM sqlite_master WHERE type='table' AND name='operations'":
                    return SimpleNamespace(fetchone=lambda: (1,) if record['operations'] else None)
                self.assertEqual(sql, "SELECT input FROM operations WHERE kind='issue_assessment_disposition'")
                return [(value,) for value in record['keys']]
            return SimpleNamespace(execute=execute, close=lambda: self.closed.append(name))
        port = patch.object(host.sqlite3, 'connect', side_effect=connect); port.start(); self.addCleanup(port.stop)

    def test_only_canonical_run_files_are_read_and_disposition_keys_are_deduplicated(self):
        self.names += ['foreign.sqlite', 'A' * 64 + '.sqlite', 'c' * 63 + '.sqlite']
        self.records['a' * 64 + '.sqlite']['keys'] += ['b' * 64, 'c' * 64]
        self.assertEqual(host._absence_keys(ROOT), {'b' * 64, 'c' * 64})
        self.assertEqual(self.reads, ['a' * 64 + '.sqlite']); self.assertEqual(self.closed, self.reads)
        self.assertEqual(self.queries[0][1], 'PRAGMA query_only=ON')

    def test_legacy_store_without_operations_has_no_disposition_authority(self):
        self.records['a' * 64 + '.sqlite']['operations'] = False
        self.assertEqual(host._absence_keys(ROOT), set())
        self.assertEqual(len(self.queries), 2); self.assertEqual(self.closed, self.reads)

    def test_disposition_owner_keys_require_exact_lowercase_sha256_strings(self):
        self.assertEqual(host._absence_keys(ROOT), {'b' * 64})
        for value in ('wrong', 'A' * 64, 'a' * 63, True, None, b'a' * 64):
            self.records['a' * 64 + '.sqlite']['keys'] = [value]
            with self.subTest(value=value), self.assertRaisesRegex(admission.AdmissionError, 'invalid disposition owner key'):
                host._absence_keys(ROOT)


class PrivateCopyBoundary(BaseException):
    pass


class SourceFileRules(unittest.TestCase):
    def setUp(self):
        self.path = ROOT / 'runs' / ('a' * 64 + '.sqlite'); self.closed = []
        self.regular = {'st_dev': 1, 'st_ino': 3, 'st_mode': stat.S_IFREG | 0o600, 'st_uid': 1000,
            'st_gid': 1000, 'st_nlink': 1, 'st_size': 10, 'st_mtime_ns': 1, 'st_ctime_ns': 1}
        self.files = {self.path.name: SimpleNamespace(**self.regular)}
        parent = SimpleNamespace(st_dev=1, st_ino=2, st_mode=stat.S_IFDIR | 0o700, st_uid=1000, st_gid=1000)
        def opened(path, flags):
            self.assertEqual((path, flags), (self.path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)); return 42
        def observed(name, **kwargs):
            self.assertEqual(kwargs, {'dir_fd': 42, 'follow_symlinks': False})
            if name not in self.files: raise FileNotFoundError(name)
            return self.files[name]
        def fstat(fd): self.assertEqual(fd, 42); return parent
        source_os = SimpleNamespace(O_RDONLY=os.O_RDONLY, O_DIRECTORY=os.O_DIRECTORY, O_NOFOLLOW=os.O_NOFOLLOW,
            open=opened, fstat=fstat, stat=observed, close=lambda fd: self.closed.append(fd))
        port = patch.object(host, 'os', source_os); port.start(); self.addCleanup(port.stop)
        def private(prefix): self.assertEqual(prefix, 'cf-issue-discovery-'); raise PrivateCopyBoundary
        port = patch.object(host, 'tempfile', SimpleNamespace(TemporaryDirectory=private)); port.start(); self.addCleanup(port.stop)

    def admitted_before_copy(self):
        with self.assertRaises(PrivateCopyBoundary):
            with host._absence_copy(self.path): self.fail('copy boundary was bypassed')
        self.assertEqual(self.closed[-1], 42)

    def test_every_source_coordinate_requires_a_regular_single_link_file(self):
        self.admitted_before_copy()
        for suffix in ('', '-wal', '-shm', '-journal'):
            for field, value in (('st_mode', stat.S_IFLNK | 0o777), ('st_mode', stat.S_IFIFO | 0o600), ('st_nlink', 2)):
                self.files = {self.path.name: SimpleNamespace(**self.regular)}
                self.files[self.path.name + suffix] = SimpleNamespace(**{**self.regular, field: value})
                with self.subTest(suffix=suffix, field=field), self.assertRaisesRegex(admission.AdmissionError, 'regular unlinked'):
                    with host._absence_copy(self.path): self.fail('unsafe source reached copy')
                self.assertEqual(self.closed[-1], 42)

    def test_missing_database_and_nonempty_rollback_journal_refuse_before_private_copy(self):
        self.admitted_before_copy(); self.files[self.path.name + '-journal'] = SimpleNamespace(**{**self.regular, 'st_size': 0})
        self.admitted_before_copy()
        self.files = {}
        with self.assertRaisesRegex(admission.AdmissionError, 'database missing'):
            with host._absence_copy(self.path): self.fail('missing source reached copy')
        self.files = {self.path.name: SimpleNamespace(**self.regular), self.path.name + '-journal': SimpleNamespace(**self.regular)}
        with self.assertRaisesRegex(admission.AdmissionError, 'rollback journal recovery'):
            with host._absence_copy(self.path): self.fail('hot journal reached copy')
