"""Registry recovery rules using acquired SQL catalog and archive read ports.

Real SQLite DDL/constraints, WAL snapshots, cross-store cuts, backup/restore and
upgrade persistence stay in the integration suite.
"""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import patch

import tests.dk_pr_fix
from prfix import registry
from cf_workflows import admission, dk_pr_fix, recovery

LIBRARY = 'repositories/' + '1' * 32
MOUNTED = 'mounted/' + 'a' * 64
ARCHIVE = Path('/unit/backup')


class Rows:
    def __init__(self, rows): self.rows = rows
    def __iter__(self): return iter(copy.deepcopy(self.rows))
    def fetchall(self): return copy.deepcopy(self.rows)
    def fetchone(self): return copy.deepcopy(self.rows[0]) if self.rows else None


class SchemaRead:
    """Already acquired schema-zero sqlite_master/PRAGMA observations."""
    def __init__(self):
        statements = [row.strip().replace(' IF NOT EXISTS', '') for row in registry.SCHEMA.split(';') if row.strip()]
        self.objects = [('table', name, name, sql) for name, sql in zip(('observations', 'reads'), statements)]
        self.objects += [('index', 'sqlite_autoindex_' + name + '_1', name, None) for name in ('observations', 'reads')]
        self.keys = {'observations': ['repository', 'run_id', 'attempt', 'job_id', 'test', 'outcome'],
                     'reads': ['repository', 'run_id', 'attempt', 'job_id', 'wanted']}
        self.indexes = {name: [(0, 'sqlite_autoindex_' + name + '_1', 1, 'pk', 0)] for name in self.keys}
        self.version, self.closed, self.queries = 0, False, []

    def execute(self, query):
        self.queries.append(query)
        if query == 'PRAGMA integrity_check': return Rows([('ok',)])
        if query == 'PRAGMA foreign_key_check': return Rows([])
        if query == 'PRAGMA user_version': return Rows([(self.version,)])
        if query == "SELECT name FROM sqlite_master WHERE type='table'":
            return Rows([(name,) for kind, name, _, _ in self.objects if kind == 'table'])
        if query == 'SELECT type,name,tbl_name,sql FROM sqlite_master': return Rows(self.objects)
        for name in self.keys:
            if query == 'PRAGMA index_list(' + name + ')': return Rows(self.indexes[name])
            if query == 'PRAGMA index_info(sqlite_autoindex_' + name + '_1)':
                columns = {'observations': {'repository': 0, 'run_id': 6, 'attempt': 8, 'job_id': 7, 'test': 4, 'outcome': 5},
                           'reads': {'repository': 0, 'run_id': 1, 'job_id': 2, 'attempt': 3, 'wanted': 4}}
                return Rows([(index, columns[name][value], value) for index, value in enumerate(self.keys[name])])
        raise AssertionError('unexpected schema read: ' + query)

    def close(self): self.closed = True


class Scratch:
    def __enter__(self): return '/unit/scratch'
    def __exit__(self, *args): return False


def archive_values(prefix=LIBRARY):
    relative = prefix + '/' + registry.NAME
    marker = prefix + '/' + dk_pr_fix.STATE_MARKER
    blobs = {relative: b'acquired committed SQLite bytes', marker: admission.canonical({'format': dk_pr_fix.STATE_FORMAT})}
    manifest = {'format': recovery.FORMAT, 'suite': admission.SUITE, 'installation': {},
        'engine': None, 'configuration': None, 'directories': {},
        'stores': {relative: {'store': 'ci_registry', 'schema_version': 0, 'sha256': hashlib.sha256(blobs[relative]).hexdigest()}},
        'files': {marker: {'file': 'marker', 'sha256': hashlib.sha256(blobs[marker]).hexdigest()}}}
    found = {'stores': {relative: 'ci_registry'}, 'files': {marker: 'marker'}, 'directories': {}, 'skipped': []}
    return manifest, found, blobs


class RegistryRecoveryRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('registry recovery attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)

    def check(self, db):
        path = Path('/unit/state') / LIBRARY / registry.NAME
        with patch.object(recovery, '_connect', return_value=db) as connect:
            result = recovery.check_store(path, 'ci_registry', LIBRARY + '/' + registry.NAME)
        connect.assert_called_once_with(path)
        self.assertTrue(db.closed)
        return result

    def test_unknown_schema_objects_columns_constraints_and_versions_refuse(self):
        self.assertEqual(self.check(SchemaRead()), 0)
        for injury in ('missing-table', 'extra-table', 'extra-column', 'extra-index', 'trigger', 'view',
                       'newer-version', 'nullable', 'pk-order', 'missing-column'):
            db = SchemaRead()
            if injury == 'missing-table': db.objects = [row for row in db.objects if row[2] != 'reads']
            elif injury == 'extra-table': db.objects.append(('table', 'transcript', 'transcript', 'CREATE TABLE transcript(body TEXT)'))
            elif injury == 'extra-column':
                db.objects[1] = (*db.objects[1][:3], db.objects[1][3].replace('recorded REAL', 'extra TEXT, recorded REAL'))
            elif injury == 'extra-index': db.objects.append(('index', 'foreign_index', 'reads', 'CREATE INDEX foreign_index ON reads(repository)'))
            elif injury == 'trigger': db.objects.append(('trigger', 'foreign_trigger', 'reads', 'CREATE TRIGGER foreign_trigger AFTER INSERT ON reads BEGIN DELETE FROM observations; END'))
            elif injury == 'view': db.objects.append(('view', 'foreign_view', 'foreign_view', 'CREATE VIEW foreign_view AS SELECT * FROM reads'))
            elif injury == 'newer-version': db.version = 1
            elif injury == 'nullable': db.objects[1] = (*db.objects[1][:3], db.objects[1][3].replace('repository TEXT NOT NULL', 'repository TEXT'))
            elif injury == 'pk-order':
                db.objects[1] = (*db.objects[1][:3], db.objects[1][3].replace('repository, run_id, attempt, job_id, wanted', 'repository, job_id, attempt, run_id, wanted'))
            else: db.objects[1] = ('table', 'reads', 'reads', 'CREATE TABLE reads(repository TEXT PRIMARY KEY)')
            with self.subTest(injury=injury), self.assertRaises(recovery.RecoveryError): self.check(db)
            self.assertTrue(db.closed)

    def test_primary_key_metadata_must_match_even_when_sql_text_is_original(self):
        db = SchemaRead()
        db.objects = [(kind, name, table, ' \n '.join(sql.lower().split()) if sql else sql)
                      for kind, name, table, sql in db.objects]
        self.assertEqual(self.check(db), 0)
        for injury in ('missing-index', 'nonunique', 'foreign-origin', 'partial', 'reordered', 'missing-key'):
            db = SchemaRead()
            if injury == 'missing-index': db.indexes['reads'] = []
            elif injury == 'nonunique': db.indexes['reads'] = [(0, 'sqlite_autoindex_reads_1', 0, 'pk', 0)]
            elif injury == 'foreign-origin': db.indexes['reads'] = [(0, 'sqlite_autoindex_reads_1', 1, 'u', 0)]
            elif injury == 'partial': db.indexes['reads'] = [(0, 'sqlite_autoindex_reads_1', 1, 'pk', 1)]
            elif injury == 'reordered': db.keys['reads'][1], db.keys['reads'][3] = db.keys['reads'][3], db.keys['reads'][1]
            else: db.keys['reads'].pop()
            with self.subTest(injury=injury), self.assertRaisesRegex(recovery.RecoveryError, 'primary-key index differs'):
                self.check(db)
            self.assertTrue(db.closed)

    def test_exact_paths_and_links_refuse_without_reading_outside(self):
        for prefix in (LIBRARY, MOUNTED):
            self.assertEqual(recovery.classify(prefix + '/' + registry.NAME), ('store', 'ci_registry'))
        for path in ('registry/ci-tests.sqlite', LIBRARY + '/registry/other.sqlite', LIBRARY + '/nested/' + registry.NAME,
                     'repositories/' + '1' * 31 + '/' + registry.NAME, 'mounted/' + 'a' * 63 + '/' + registry.NAME,
                     LIBRARY + '/registry/../ci-tests.sqlite', '/' + LIBRARY + '/' + registry.NAME):
            with self.subTest(path=path), self.assertRaises(recovery.RecoveryError): recovery.classify(path)

    def verify(self, manifest, found, blobs):
        self.hash_reads, self.copies, self.databases = [], [], []
        def digest(path):
            relative = str(path.relative_to(ARCHIVE / 'state'))
            self.assertIn(relative, blobs); self.hash_reads.append(relative)
            return hashlib.sha256(blobs[relative]).hexdigest()
        def read(path):
            relative = str(path.relative_to(ARCHIVE / 'state'))
            self.assertTrue(relative.endswith(dk_pr_fix.STATE_MARKER))
            return blobs[relative]
        def copy_file(source, destination):
            self.assertEqual(source, ARCHIVE / 'state' / next(iter(found['stores'])))
            self.assertEqual(destination, Path('/unit/scratch/ci-tests.sqlite'))
            self.copies.append((source, destination))
        def connect(path):
            self.assertEqual(path, Path('/unit/scratch/ci-tests.sqlite'))
            db = SchemaRead(); self.databases.append(db); return db
        def manifest_exists(path):
            self.assertEqual(path, ARCHIVE / 'manifest.json')
            return True
        def manifest_read(path):
            self.assertEqual(path, ARCHIVE / 'manifest.json')
            return copy.deepcopy(manifest)
        def inventory(path, *, archive):
            self.assertEqual(path, ARCHIVE / 'state'); self.assertIs(archive, True)
            return copy.deepcopy(found)
        with patch.object(Path, 'is_file', new=manifest_exists), \
                patch.object(Path, 'read_bytes', new=read), \
                patch.object(recovery, '_json', side_effect=manifest_read), \
                patch.object(recovery, 'audit', side_effect=inventory), \
                patch.object(recovery, '_sha256', side_effect=digest), \
                patch.object(recovery.tempfile, 'TemporaryDirectory', side_effect=Scratch), \
                patch.object(recovery.shutil, 'copyfile', side_effect=copy_file), \
                patch.object(recovery, '_connect', side_effect=connect):
            return recovery.verify(ARCHIVE)

    def test_archive_path_escape_and_legacy_mounted_registry_refuse(self):
        for prefix in (LIBRARY, MOUNTED):
            manifest, found, blobs = archive_values(prefix)
            self.assertEqual(self.verify(manifest, found, blobs), manifest)
            self.assertEqual(len(self.copies), 1); self.assertTrue(self.databases[0].closed)
            relative = prefix + '/' + registry.NAME
            escaped = copy.deepcopy(manifest)
            escaped['stores'][prefix + '/registry/../../outside.sqlite'] = escaped['stores'].pop(relative)
            with self.assertRaisesRegex(recovery.RecoveryError, 'files differ'): self.verify(escaped, found, blobs)
            self.assertEqual(self.hash_reads, []); self.assertEqual(self.copies, [])
            for format_ in (recovery.LEGACY_FORMAT, recovery.PREVIOUS_FORMAT):
                value = copy.deepcopy(manifest); value['format'] = format_
                if prefix == MOUNTED and format_ == recovery.LEGACY_FORMAT:
                    with self.assertRaisesRegex(recovery.RecoveryError, 'legacy backup format cannot contain mounted'):
                        self.verify(value, found, blobs)
                    self.assertEqual(self.hash_reads, []); self.assertEqual(self.copies, [])
                else: self.assertEqual(self.verify(value, found, blobs), value)
