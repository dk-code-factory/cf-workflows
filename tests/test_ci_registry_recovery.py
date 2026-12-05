"""Real helper registry/ledger recovery; fake GitHub, no engine or native runtime."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dk_pr_fix as helper_fixtures  # noqa: F401 (checked-in helper imports)
from prfix import ci, core, registry
from cf_workflows import admission, dk_pr_fix, recovery
from test_ci_skills import CIGitHub, PR


def dump(path):
    with sqlite3.connect(path) as db:
        return '\n'.join(db.iterdump())


def outcome(index=1):
    return {'head': 'a' * 40, 'workflow': '.github/workflows/test.yml', 'job': 'Test',
            'test': 'TestOriginal', 'outcome': 'fail' if index == 1 else 'pass',
            'run_id': '7', 'job_id': str(index), 'attempt': index,
            'completed': '2026-12-01T00:0' + str(index) + ':00Z',
            'lines': ['original diagnostic'] if index == 1 else [], 'logs_sha256': 'b' * 64}


class RegistryCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='cf-ci-registry-')
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.home = self.base / 'state'
        self.root = self.base / 'repository'
        self.root.mkdir()
        self.handles = []
        self.addCleanup(self.close)

    def close(self):
        for handle in self.handles:
            handle.close()
        self.handles.clear()

    def namespace(self, mounted=False):
        if mounted:
            self.ns = dk_pr_fix.state_namespace(self.home.absolute(), self.root)
            self.relative = 'mounted/' + self.ns.parents[1].name
        else:
            self.relative = 'repositories/' + '1' * 32
            self.ns = self.home / recovery.SUITE_DIR / self.relative
        self.ns.mkdir(parents=True)
        (self.ns / dk_pr_fix.STATE_MARKER).write_bytes(admission.canonical({'format': dk_pr_fix.STATE_FORMAT}))
        environment = patch.dict(os.environ, {'CF_WORKFLOWS_STATE': str(self.ns)})
        environment.start()
        self.addCleanup(environment.stop)
        self.ledger = core.Ledger(self.root, 'original', PR['url'])
        self.handles.append(self.ledger)
        self.path = self.ns / registry.NAME
        return self.ledger

    def observe(self):
        provider = CIGitHub()
        provider.checks = [{'id': '9', 'name': 'Test', 'status': 'in_progress', 'conclusion': None,
                            'run_id': '', 'job_id': '', 'attempt': 0}]
        plan = {'pr': PR, 'logical_run': 'original', 'snapshot': {'author_id': 999},
                'options': {'ci': {'timeout_seconds': 120, 'pending_extension_seconds': 600,
                                   'max_pending_extensions': 1}}}
        with patch('prfix.ci.time.time', return_value=1000):
            first = ci.observe(provider, plan, self.ledger, 'initial')
        with patch('prfix.ci.time.time', return_value=1121):
            extended = ci.observe(provider, plan, self.ledger, 'extended')
        self.assertEqual((first['deadline'], extended['deadline'], extended['original_deadline']), (1120, 1720, 1120))
        self.assertEqual(provider.calls['observe_ci'], 2)

    def populated(self):
        value = registry.Registry(self.root)
        self.handles.append(value)
        with patch('prfix.registry.time.time', return_value=1234):
            self.assertEqual(value.record(PR['repository'], PR['url'], [outcome(), outcome(2)]), 2)
            value.mark_read(PR['repository'], '7', '2', 2, 'c' * 64)
        return value

    def backup(self, name='backup', **kwargs):
        target = self.base / name
        manifest = recovery.backup(self.home, target, **kwargs)
        return target, manifest

    def restore(self, backup):
        had_registry = self.path.exists()
        self.close()
        shutil.rmtree(self.home)
        recovery.restore(backup, self.home)
        stores = recovery.audit(self.ns, prefix=self.relative + '/')['stores']
        self.assertEqual(stores.get(self.relative + '/' + registry.NAME), 'ci_registry' if had_registry else None)


class RegistryRoundTrip(RegistryCase):
    def roundtrip(self, mounted, populated):
        self.namespace(mounted)
        self.observe()  # Genuine ci.observe creates even an empty registry.
        if populated:
            self.populated()
        ledger_path = core.ledger_path(self.ns, 'original')
        before = (dump(self.path), dump(ledger_path))
        with sqlite3.connect(ledger_path) as db:
            clocks = db.execute('SELECT name,value,started FROM deadlines ORDER BY name').fetchall()
            reservations = db.execute('SELECT * FROM reservations ORDER BY name,operation').fetchall()
        self.assertEqual(len(clocks), 2)
        self.assertEqual(len(reservations), 1)
        backup, manifest = self.backup()
        relative = self.relative + '/' + registry.NAME
        self.assertEqual(manifest['stores'][relative]['schema_version'], 0)
        self.assertEqual(manifest['stores'][relative]['store'], 'ci_registry')
        recovery.audit(backup / 'state', archive=True)
        self.assertEqual(recovery.verify(backup), manifest)
        self.restore(backup)
        self.assertEqual((dump(self.path), dump(ledger_path)), before)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        value = registry.Registry(self.root, read_only=True)
        try:
            self.assertEqual(value.page(PR['repository'])['total'], 2 if populated else 0)
            self.assertEqual(value.was_read(PR['repository'], '7', '2', 2, 'c' * 64), populated)
            history = value.history(PR['repository'], {key: outcome()[key] for key in registry.CONTEXT}, 'original diagnostic')
            self.assertEqual(history is not None, populated)
        finally:
            value.close()
        self.assertEqual((dump(self.path), dump(ledger_path)), before)

    def test_empty_library_registry_created_by_observe_survives_backup_restore(self):
        self.roundtrip(False, False)

    def test_populated_mounted_registry_and_original_clocks_survive_backup_restore(self):
        self.roundtrip(True, True)


class RegistryRefusal(RegistryCase):
    def test_unknown_schema_objects_columns_constraints_and_versions_refuse(self):
        self.namespace()
        self.populated()
        original = dump(self.path)
        self.close()
        changes = {
            'missing-table': 'DROP TABLE reads', 'extra-table': 'CREATE TABLE transcript(body TEXT)',
            'extra-column': 'ALTER TABLE reads ADD COLUMN extra TEXT',
            'extra-index': 'CREATE INDEX foreign_index ON reads(repository)',
            'trigger': 'CREATE TRIGGER foreign_trigger AFTER INSERT ON reads BEGIN DELETE FROM observations; END',
            'view': 'CREATE VIEW foreign_view AS SELECT * FROM reads',
            'newer-version': 'PRAGMA user_version=1',
            'nullable': 'DROP TABLE reads; CREATE TABLE reads(repository TEXT,run_id TEXT NOT NULL,job_id TEXT NOT NULL,attempt INTEGER NOT NULL,wanted TEXT NOT NULL,recorded REAL NOT NULL,PRIMARY KEY(repository,run_id,attempt,job_id,wanted))',
            'pk-order': 'DROP TABLE reads; CREATE TABLE reads(repository TEXT NOT NULL,run_id TEXT NOT NULL,job_id TEXT NOT NULL,attempt INTEGER NOT NULL,wanted TEXT NOT NULL,recorded REAL NOT NULL,PRIMARY KEY(repository,job_id,attempt,run_id,wanted))',
            'missing-column': 'DROP TABLE reads; CREATE TABLE reads(repository TEXT PRIMARY KEY)',
        }
        for name, sql in changes.items():
            with self.subTest(change=name):
                self.path.unlink()
                with sqlite3.connect(self.path) as db:
                    db.executescript(original)
                    db.executescript(sql)
                target = self.base / ('refused-' + name)
                with self.assertRaises(recovery.RecoveryError):
                    recovery.backup(self.home, target)
                self.assertFalse(target.exists())

    def test_rehashed_foreign_archive_schema_refuses_before_restore(self):
        self.namespace(True)
        self.populated()
        backup, manifest = self.backup()
        relative = self.relative + '/' + registry.NAME
        captured = backup / 'state' / relative
        with sqlite3.connect(captured) as db:
            db.execute('CREATE VIEW foreign_view AS SELECT * FROM reads')
        manifest['stores'][relative]['sha256'] = hashlib.sha256(captured.read_bytes()).hexdigest()
        (backup / 'manifest.json').write_bytes(admission.canonical(manifest))
        target = self.base / 'refused-restore'
        with self.assertRaises(recovery.RecoveryError):
            recovery.restore(backup, target)
        self.assertFalse(target.exists())

    def test_exact_paths_and_links_refuse_without_reading_outside(self):
        self.namespace()
        for path in ('registry/ci-tests.sqlite', self.relative + '/registry/other.sqlite',
                     self.relative + '/nested/' + registry.NAME, 'repositories/' + '1' * 31 + '/' + registry.NAME,
                     'mounted/' + 'a' * 63 + '/' + registry.NAME,
                     self.relative + '/registry/../ci-tests.sqlite', '/' + self.relative + '/' + registry.NAME):
            with self.subTest(path=path), self.assertRaises(recovery.RecoveryError):
                recovery.classify(path)
        outside = self.base / 'outside'
        outside.mkdir()
        (outside / 'ci-tests.sqlite').write_bytes(b'outside must stay unread')
        directory = self.ns / 'registry'
        directory.symlink_to(outside)
        with patch.object(recovery, '_connect', side_effect=AssertionError('outside read')):
            with self.assertRaisesRegex(recovery.RecoveryError, 'links'):
                recovery.backup(self.home, self.base / 'linked-directory')
        directory.unlink()
        directory.mkdir()
        (directory / 'ci-tests.sqlite').symlink_to(outside / 'ci-tests.sqlite')
        with patch.object(recovery, '_connect', side_effect=AssertionError('outside read')):
            with self.assertRaisesRegex(recovery.RecoveryError, 'links'):
                recovery.backup(self.home, self.base / 'linked-database')

    def test_archive_path_escape_and_legacy_mounted_registry_refuse(self):
        self.namespace(True)
        self.observe()
        backup, manifest = self.backup()
        original = json.loads(json.dumps(manifest))
        relative = self.relative + '/' + registry.NAME
        manifest['stores'][self.relative + '/registry/../../outside.sqlite'] = manifest['stores'].pop(relative)
        (backup / 'manifest.json').write_bytes(admission.canonical(manifest))
        real_hash = recovery._sha256
        def guarded(path):
            self.assertTrue(Path(path).resolve().is_relative_to(backup.resolve()), 'outside archive read')
            return real_hash(path)
        with patch.object(recovery, '_sha256', guarded):
            with self.assertRaisesRegex(recovery.RecoveryError, 'files differ'):
                recovery.verify(backup)
        original['format'] = recovery.LEGACY_FORMAT
        (backup / 'manifest.json').write_bytes(admission.canonical(original))
        with self.assertRaisesRegex(recovery.RecoveryError, 'legacy backup format cannot contain mounted'):
            recovery.verify(backup)

    def test_backup_without_registry_and_existing_older_format_limits_remain(self):
        self.namespace()
        backup, manifest = self.backup()
        original = dump(core.ledger_path(self.ns, 'original'))
        for format_ in (recovery.LEGACY_FORMAT, recovery.PREVIOUS_FORMAT):
            manifest['format'] = format_
            (backup / 'manifest.json').write_bytes(admission.canonical(manifest))
            self.assertEqual(recovery.verify(backup)['format'], format_)
        self.restore(backup)
        self.assertEqual(dump(core.ledger_path(self.ns, 'original')), original)
        self.assertFalse(self.path.exists())


class RegistryConsistency(RegistryCase):
    def test_committed_wal_and_reads_survive_without_uncommitted_write_or_checkpoint(self):
        self.namespace(True)
        self.observe()
        value = self.populated()
        value.db.execute('PRAGMA wal_autocheckpoint=0')
        value.db.execute('BEGIN IMMEDIATE')
        value.db.execute("INSERT INTO reads VALUES(?,?,?,?,?,?)", (PR['repository'], '8', '8', 1, 'uncommitted', 999))
        wal = Path(str(self.path) + '-wal')
        before_wal = wal.read_bytes()
        backup, _ = self.backup()
        self.assertEqual(wal.read_bytes(), before_wal)
        self.assertEqual(value.db.execute('PRAGMA journal_mode').fetchone()[0], 'wal')
        value.db.rollback()
        expected = dump(self.path)
        self.restore(backup)
        self.assertEqual(dump(self.path), expected)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT wanted FROM reads').fetchall(), [('c' * 64,)])
            self.assertEqual(db.execute('SELECT count(*) FROM observations').fetchone()[0], 2)

    def test_cross_store_commit_retries_one_cut_and_keeps_original_clocks(self):
        self.namespace()
        self.observe()
        value = self.populated()
        before = self.ledger.db.execute('SELECT * FROM deadlines ORDER BY name').fetchall()
        acquired = []
        def writer(index):
            acquired.append(index)
            if len(acquired) == 1:
                self.ledger.reserve('paired', 'parent', 1)
                value.mark_read(PR['repository'], '9', '9', 1, 'paired-child')
        with patch.object(recovery, '_acquired', writer):
            backup, _ = self.backup()
        self.assertGreater(len(acquired), 2)
        self.restore(backup)
        with sqlite3.connect(core.ledger_path(self.ns, 'original')) as db:
            self.assertEqual(db.execute("SELECT operation FROM reservations WHERE name='paired'").fetchall(), [('parent',)])
            self.assertEqual(db.execute('SELECT * FROM deadlines ORDER BY name').fetchall(), [tuple(r) for r in before])
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT wanted FROM reads WHERE wanted='paired-child'").fetchall(), [('paired-child',)])

    def test_changing_writer_exhausts_existing_bound_without_partial_backup(self):
        self.namespace()
        value = self.populated()
        counter = []
        def writer(index):
            counter.append(index)
            value.mark_read(PR['repository'], '9', '9', 1, str(len(counter)))
        target = self.base / 'unstable'
        with patch.object(recovery, '_acquired', writer):
            with self.assertRaisesRegex(recovery.RecoveryError, 'kept changing'):
                recovery.backup(self.home, target, attempts=2)
        self.assertFalse(target.exists())

    def test_upgrade_preserves_zero_schema_and_absent_registry_without_migration(self):
        self.namespace()
        self.observe()
        self.populated()
        expected = dump(self.path)
        with patch.object(recovery, '_migrate_run', side_effect=AssertionError('registry migration')):
            result = recovery.upgrade(self.home)
        self.assertEqual(result['status'], 'applied')
        self.assertEqual(dump(self.path), expected)
        self.close()
        self.path.unlink()
        with patch.object(recovery, '_migrate_run', side_effect=AssertionError('registry migration')):
            self.assertEqual(recovery.upgrade(self.home)['status'], 'applied')
        self.assertFalse(self.path.exists())
        self.populated()
        with sqlite3.connect(self.path) as db:
            db.execute('PRAGMA user_version=1')
        before = dump(self.path)
        with self.assertRaises(recovery.RecoveryError):
            recovery.upgrade(self.home)
        self.assertEqual(dump(self.path), before)
