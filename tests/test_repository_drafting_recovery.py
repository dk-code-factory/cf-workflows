"""F14 compiler-owned repository ledgers round-trip without invented PR identities."""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
from unittest.mock import patch

from test_dk_pr_review_findings import Fixture
import test_repository_drafting_prepare as compiler_tests
from prfix import repository_drafting
from prfix.core import Ledger, artifact, canonical, digest, ledger_path, read_artifact
from cf_workflows import dk_pr_fix, recovery


class RepositoryFixture(Fixture):
    request = compiler_tests.RepositoryCompiler.request
    controls = compiler_tests.RepositoryCompiler.controls
    call = compiler_tests.RepositoryCompiler.call
    snapshot = compiler_tests.RepositoryCompiler.snapshot
    changes = compiler_tests.RepositoryCompiler.changes

    def setUp(self):
        super().setUp()
        self.home = self.root.parent / 'state-home'
        self.namespace = self.home / recovery.SUITE_DIR / 'repositories' / ('0' * 32)
        self.namespace.mkdir(parents=True, mode=0o700)
        self.state_dir = str(self.namespace)
        context = patch.dict(os.environ, {'CF_WORKFLOWS_STATE': str(self.namespace)})
        context.start(); self.addCleanup(context.stop)
        self.changes()
        output = self.call(self.snapshot(self.request(logical_run='repository_run')))['result']['output']
        self.reference = output['plan']
        self.plan = read_artifact(self.root, self.reference)
        self.path = ledger_path(self.namespace, self.plan['logical_run'])
        self.backup = self.root.parent / 'backup'

    def check(self):
        return recovery.check_store(self.path, 'run')

    def rows(self, namespace=None):
        with Ledger(self.root, self.plan['logical_run'], None, read_only=True) as ledger:
            return list(ledger.db.iterdump())

    def marker(self, **changes):
        with Ledger(self.root, self.plan['logical_run'], None) as ledger:
            key = digest(['drafting_prepare_binding', self.plan['logical_run']])
            original = dict(ledger.db.execute('SELECT * FROM operations WHERE id=?', (key,)).fetchone())
            value = {**original, **changes}
            with ledger.transaction():
                ledger.db.execute('DELETE FROM operations WHERE id=?', (key,))
                ledger.db.execute('INSERT INTO operations(id,kind,input,state,result) VALUES(?,?,?,?,?)',
                    tuple(value[k] for k in ('id', 'kind', 'input', 'state', 'result')))
        return original


class RoundTrip(RepositoryFixture):
    def test_genuine_compiler_ledger_backup_verify_restore_without_source_checkout(self):
        before = self.rows()
        raw = (self.namespace / self.reference).read_bytes()
        self.assertEqual(self.plan['pr'], None)
        try:
            recovery.backup(self.home, self.backup)
        except recovery.RecoveryError as error:
            print('F14_RECOVERY_CAUSAL ' + json.dumps({'error': str(error), 'marker': 'genuine compiler',
                'groups': 0, 'logical_run': self.plan['logical_run']}), flush=True)
            raise
        recovery.verify(self.backup)
        self.assertEqual(recovery.unsettled(self.backup / 'state'), {})
        moved = self.root.with_name('unavailable-original-checkout')
        self.root.rename(moved)
        self.addCleanup(lambda: moved.rename(self.root))
        shutil.rmtree(self.home)
        with patch.object(repository_drafting, 'capture', side_effect=AssertionError('recovery must not recapture')):
            report = recovery.restore(self.backup, self.home)
        self.assertEqual(report['blocked'], [])
        self.assertEqual((self.namespace / self.reference).read_bytes(), raw)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(list(db.iterdump()), before)
            self.assertEqual(db.execute('SELECT count(*) FROM groups').fetchone()[0], 0)
        self.assertEqual(self.check(), 3)
        self.assertEqual(recovery.upgrade(self.home)['status'], 'applied')
        print('F14_RECOVERY_CAUSAL ' + json.dumps({'roundtrip': True, 'groups': 0,
            'logical_run': self.plan['logical_run'], 'plan_sha256': hashlib.sha256(raw).hexdigest()}), flush=True)

    def test_original_pr_group_and_current_repository_migration_remain_supported(self):
        with Ledger(self.root, 'original_pr', 'https://github.com/o/r/pull/7') as ledger:
            ledger.reserve('fixture', 'retained', 3)
        prpath = ledger_path(self.namespace, 'original_pr')
        self.assertEqual(recovery.check_store(prpath, 'run'), 3)
        before = self.rows()
        recovery._migrate_run(self.path, dk_pr_fix.INSTALL)
        self.assertEqual(self.rows(), before)
        recovery.backup(self.home, self.backup)
        recovery.verify(self.backup)
        self.assertEqual(recovery.unsettled(self.backup / 'state'), {})


class Refusals(RepositoryFixture):
    def test_owner_and_complete_plan_associations_refuse_corruption(self):
        for changes in [{'id': 'foreign'}, {'input': 'foreign'}, {'kind': 'issue_prepare_binding'},
                        {'state': 'uncertain'}, {'result': '/outside/plan.json'}, {'result': '../plan.json'}]:
            original = self.marker(**changes)
            with self.subTest(marker=changes), self.assertRaises(recovery.RecoveryError):
                self.check()
            # Restore only our compiler-created ownership row after each negative corruption.
            with Ledger(self.root, self.plan['logical_run'], None) as ledger:
                with ledger.transaction():
                    ledger.db.execute('DELETE FROM operations')
                    ledger.db.execute('INSERT INTO operations VALUES(?,?,?,?,?)', tuple(original.values()))
        variants = []
        for key, value in [('target', {}), ('logical_run', 'foreign'),
                           ('pr', {'url': 'https://github.com/o/r/pull/7'}), ('kind', 'future-issue'),
                           ('runtime', {'execution_fingerprint': 'foreign'}), ('helper_manifest', {})]:
            variants.append((key, value))
        for key, value in variants:
            bad = {**self.plan, key: value}
            bad['fingerprint'] = digest({k: v for k, v in bad.items() if k != 'fingerprint'})
            ref = artifact(self.root, bad)
            original = self.marker(input=bad['fingerprint'], result=ref)
            with self.subTest(plan=key), self.assertRaises(recovery.RecoveryError):
                self.check()
            self.marker(**original)
        for label, mutate in [
            ('entry', lambda p: p['target'].update(entry='dk-issue')),
            ('request', lambda p: p['target']['request'].update(instructions='foreign')),
            ('capture', lambda p: p['snapshot'].update(head='f' * 40)),
            ('raw-bytes', lambda p: p['snapshot']['drafting']['evidence']['changes']['raw']['untracked'][0]['content'].update(data='Zm9yZWlnbg==')),
            ('raw-path', lambda p: p['snapshot']['drafting']['evidence']['changes']['raw']['untracked'][0].update(path_base64='Li4vZXNjYXBl')),
            ('raw-missing', lambda p: p['snapshot']['drafting']['evidence']['changes'].pop('raw')),
            ('missing', lambda p: p.pop('definitions')),
        ]:
            bad = copy.deepcopy(self.plan); mutate(bad)
            bad['fingerprint'] = digest({k: v for k, v in bad.items() if k != 'fingerprint'})
            original = self.marker(input=bad['fingerprint'], result=artifact(self.root, bad))
            with self.subTest(plan=label), self.assertRaises(recovery.RecoveryError):
                self.check()
            self.marker(**original)

    def test_raw_source_associations_and_self_consistent_forged_archive_refuse(self):
        bad = copy.deepcopy(self.plan)
        source = next(row for row in bad['snapshot']['drafting']['evidence']['sources'] if row['id'] == 'diff:staged')
        source['text'] = 'foreign staged source with a self-consistent text hash'
        source['sha256'] = hashlib.sha256(source['text'].encode()).hexdigest()
        bad['fingerprint'] = digest({k: v for k, v in bad.items() if k != 'fingerprint'})
        original = self.marker(input=bad['fingerprint'], result=artifact(self.root, bad))
        try:
            with self.assertRaises(recovery.RecoveryError): self.check()
        finally:
            self.marker(**original)
        recovery.backup(self.home, self.backup)
        manifest_path = self.backup / 'manifest.json'; manifest = json.loads(manifest_path.read_bytes())
        relative = (self.namespace / self.reference).relative_to(self.home / recovery.SUITE_DIR)
        bad = copy.deepcopy(self.plan)
        bad['snapshot']['drafting']['evidence']['changes']['raw']['untracked'][0]['content']['data'] = 'Zm9yZWlnbg=='
        bad['fingerprint'] = digest({k: v for k, v in bad.items() if k != 'fingerprint'})
        encoded = canonical(bad); reference = 'artifacts/' + hashlib.sha256(encoded).hexdigest() + '.json'
        forged_relative = relative.parent / Path(reference).name
        old = self.backup / 'state' / relative; forged = self.backup / 'state' / forged_relative
        old.unlink(); forged.write_bytes(encoded); forged.chmod(0o600)
        record = manifest['files'].pop(relative.as_posix())
        manifest['files'][forged_relative.as_posix()] = {**record, 'sha256': hashlib.sha256(encoded).hexdigest()}
        run_relative = self.path.relative_to(self.home / recovery.SUITE_DIR)
        run = self.backup / 'state' / run_relative
        with sqlite3.connect(run) as db:
            db.execute('UPDATE operations SET input=?,result=? WHERE kind=?',
                (bad['fingerprint'], reference, 'drafting_prepare_binding'))
        manifest['stores'][run_relative.as_posix()]['sha256'] = hashlib.sha256(run.read_bytes()).hexdigest()
        manifest_path.write_bytes(canonical(manifest))
        with self.assertRaises(recovery.RecoveryError): recovery.verify(self.backup)

    def test_effective_context_is_bound_to_settings_fixed_prompt_and_contract(self):
        variants = [
            ('options', lambda p: p['snapshot']['drafting']['options'].update(max_line_length=900)),
            ('options-shape', lambda p: p['snapshot']['drafting'].update(options=[])),
            ('role-prompt', lambda p: p['snapshot']['drafting'].update(role_prompt='foreign governing role')),
            ('contract', lambda p: p['snapshot']['drafting'].update(contract='foreign report contract')),
            ('unknown-settings', lambda p: p.update(settings={'future': {}})),
            ('foreign-entry', lambda p: p.update(settings={'drafting': {'dk-issue': {}}})),
            ('bool-option', lambda p: p['settings']['drafting']['dk-commit-message'].update(subject_target_length=True)),
            ('zero-option', lambda p: p['settings']['drafting']['dk-commit-message'].update(subject_target_length=0)),
            ('over-option', lambda p: p['settings']['drafting']['dk-commit-message'].update(subject_target_length=1001)),
            ('unknown-option', lambda p: p['settings']['drafting']['dk-commit-message'].update(future=3)),
        ]
        for label, mutate in variants:
            bad = copy.deepcopy(self.plan); mutate(bad)
            bad['snapshot']['settings'] = copy.deepcopy(bad['settings'])
            bad['fingerprint'] = digest({k:v for k,v in bad.items() if k != 'fingerprint'})
            original = self.marker(input=bad['fingerprint'], result=artifact(self.root, bad))
            try:
                with self.subTest(context=label), self.assertRaises(recovery.RecoveryError): self.check()
            finally:
                self.marker(**original)
        # Defaults and boundary integers come from real compiler calls, not a
        # manufactured positive plan or a changed decoder expectation.
        for label, overrides in [('default', {}), ('boundary', {'subject_target_length':1,
                                                   'body_wrap_length':1000,'max_line_length':1000})]:
            controls = self.controls(); controls['settings'] = {'drafting': {'dk-commit-message':overrides}}
            ref = self.call(self.snapshot(self.request(logical_run='context_' + label)), controls,
                            key='context-' + label)['result']['output']['plan']
            plan = read_artifact(self.root, ref)
            self.assertEqual(plan['snapshot']['drafting']['options'],
                {**{'subject_target_length':72,'body_wrap_length':72,'max_line_length':80}, **overrides})
            self.assertEqual(recovery.check_store(ledger_path(self.namespace, plan['logical_run']), 'run'), 3)
        recovery.backup(self.home, self.backup)
        manifest_path = self.backup / 'manifest.json'; manifest = json.loads(manifest_path.read_bytes())
        relative = (self.namespace / self.reference).relative_to(self.home / recovery.SUITE_DIR)
        bad = copy.deepcopy(self.plan); bad['snapshot']['drafting']['options']['max_line_length'] = 900
        bad['fingerprint'] = digest({k:v for k,v in bad.items() if k != 'fingerprint'})
        encoded = canonical(bad); reference = 'artifacts/' + hashlib.sha256(encoded).hexdigest() + '.json'
        forged_relative = relative.parent / Path(reference).name
        old = self.backup / 'state' / relative; forged = self.backup / 'state' / forged_relative
        old.unlink(); forged.write_bytes(encoded); forged.chmod(0o600)
        record = manifest['files'].pop(relative.as_posix())
        manifest['files'][forged_relative.as_posix()] = {**record,'sha256':hashlib.sha256(encoded).hexdigest()}
        run_relative = self.path.relative_to(self.home / recovery.SUITE_DIR); run = self.backup / 'state' / run_relative
        with sqlite3.connect(run) as db:
            db.execute('UPDATE operations SET input=?,result=? WHERE kind=?',
                (bad['fingerprint'], reference, 'drafting_prepare_binding'))
        manifest['stores'][run_relative.as_posix()]['sha256'] = hashlib.sha256(run.read_bytes()).hexdigest()
        manifest_path.write_bytes(canonical(manifest))
        with self.assertRaises(recovery.RecoveryError): recovery.verify(self.backup)
        destination = self.root.parent / 'forged-restore-output'
        with self.assertRaises(recovery.RecoveryError): recovery.restore(self.backup, destination)
        self.assertFalse(destination.exists())

    def test_context_option_equality_cannot_substitute_bool_or_float_for_original_integer(self):
        for label, value, overrides in [('float',72.0,{}), ('bool',True,{'subject_target_length':1})]:
            controls = self.controls(); controls['settings'] = {'drafting': {'dk-commit-message':overrides}}
            ref = self.call(self.snapshot(self.request(logical_run='typed_' + label)), controls,
                            key='typed-' + label)['result']['output']['plan']
            plan = read_artifact(self.root, ref)
            recovery.check_store(ledger_path(self.namespace, plan['logical_run']), 'run')
            # A genuinely prepared integer options object is the independent expectation.
            self.assertIs(type(plan['snapshot']['drafting']['options']['subject_target_length']),int)
            bad = copy.deepcopy(plan);bad['snapshot']['drafting']['options']['subject_target_length']=value
            bad['fingerprint']=digest({k:v for k,v in bad.items() if k!='fingerprint'})
            forged=artifact(self.root,bad);ident=digest(['drafting_prepare_binding',plan['logical_run']])
            with Ledger(self.root,plan['logical_run'],None) as ledger:
                with ledger.transaction():
                    ledger.db.execute('UPDATE operations SET input=?,result=? WHERE id=?',(bad['fingerprint'],forged,ident))
            try:
                with self.subTest(kind=label),self.assertRaises(recovery.RecoveryError):
                    recovery.check_store(ledger_path(self.namespace,plan['logical_run']),'run')
            finally:
                with Ledger(self.root,plan['logical_run'],None) as ledger:
                    with ledger.transaction():
                        ledger.db.execute('UPDATE operations SET input=?,result=? WHERE id=?',(plan['fingerprint'],ref,ident))
            output=self.backup.with_name('typed-archive-' + label);recovery.backup(self.home,output)
            manifest_path=output/'manifest.json';manifest=json.loads(manifest_path.read_bytes())
            relative=(self.namespace/ref).relative_to(self.home/recovery.SUITE_DIR);encoded=canonical(bad)
            archive_ref='artifacts/'+hashlib.sha256(encoded).hexdigest()+'.json'
            forged_relative=relative.parent/Path(archive_ref).name
            (output/'state'/relative).unlink();f=output/'state'/forged_relative;f.write_bytes(encoded);f.chmod(0o600)
            row=manifest['files'].pop(relative.as_posix());manifest['files'][forged_relative.as_posix()]={**row,'sha256':hashlib.sha256(encoded).hexdigest()}
            run_relative=ledger_path(self.namespace,plan['logical_run']).relative_to(self.home/recovery.SUITE_DIR);run=output/'state'/run_relative
            with sqlite3.connect(run) as db:
                db.execute('UPDATE operations SET input=?,result=? WHERE id=?',(bad['fingerprint'],archive_ref,ident))
            manifest['stores'][run_relative.as_posix()]['sha256']=hashlib.sha256(run.read_bytes()).hexdigest()
            manifest_path.write_bytes(canonical(manifest))
            with self.subTest(archive=label),self.assertRaises(recovery.RecoveryError):recovery.verify(output)

    def test_missing_noncanonical_linked_and_unsafe_plan_files_refuse(self):
        path = self.namespace / self.reference
        raw = path.read_bytes(); mode = path.stat().st_mode & 0o777
        outside = self.root.parent / 'outside-plan.json'; outside.write_bytes(raw)
        for kind in ['missing', 'symlink', 'hardlink', 'fifo', 'mode', 'noncanonical', 'oversize']:
            path.unlink()
            if kind == 'symlink': path.symlink_to(outside)
            elif kind == 'hardlink': os.link(outside, path)
            elif kind == 'fifo': os.mkfifo(path, 0o600)
            elif kind != 'missing':
                path.write_bytes(raw + b'\n' if kind == 'noncanonical' else b'x' * ((16 << 20) + 1) if kind == 'oversize' else raw)
                path.chmod(0o666 if kind == 'mode' else mode)
            with self.subTest(file=kind), self.assertRaises(recovery.RecoveryError):
                self.check()
            if os.path.lexists(path): path.unlink()
            path.write_bytes(raw); path.chmod(mode)
        for injury in ['mode-after-read', 'hardlink-after-read', 'ancestor-after-read']:
            read = os.read; injured = []
            directory = path.parent; hidden = directory.with_name('held-artifacts')
            linked = self.root.parent / 'late-hardlink'
            def capture(descriptor, length):
                data = read(descriptor, length)
                if data and not injured:
                    injured.append(True)
                    if injury == 'mode-after-read': path.chmod(0o666)
                    elif injury == 'hardlink-after-read': os.link(path, linked)
                    else:
                        directory.rename(hidden); directory.symlink_to(hidden, target_is_directory=True)
                return data
            try:
                with self.subTest(race=injury), patch.object(recovery.os, 'read', capture), self.assertRaises(recovery.RecoveryError):
                    self.check()
                self.assertEqual(injured, [True])
            finally:
                if injury == 'ancestor-after-read':
                    directory.unlink(); hidden.rename(directory)
                linked.unlink(missing_ok=True); path.chmod(mode)
        directory = path.parent; hidden = directory.with_name('held-artifacts')
        directory.rename(hidden); directory.symlink_to(hidden, target_is_directory=True)
        try:
            with self.assertRaises(recovery.RecoveryError): self.check()
        finally:
            directory.unlink(); hidden.rename(directory)


class Snapshot(RepositoryFixture):
    def test_committed_wal_is_retained_and_uncommitted_rows_are_excluded(self):
        with Ledger(self.root, self.plan['logical_run'], None) as ledger:
            ledger.reserve('fixture', 'committed', 4)
            ledger.db.execute('BEGIN IMMEDIATE')
            ledger.db.execute('INSERT INTO reservations VALUES(?,?,?,?)', ('fixture', 'uncommitted', 1, 4))
            try:
                recovery.backup(self.home, self.backup)
            finally:
                ledger.db.rollback()
        relative = self.path.relative_to(self.home / recovery.SUITE_DIR)
        with sqlite3.connect(self.backup / 'state' / relative) as db:
            self.assertEqual(db.execute('SELECT operation FROM reservations ORDER BY operation').fetchall(), [('committed',)])
            self.assertEqual(db.execute('SELECT kind FROM operations').fetchall(), [('drafting_prepare_binding',)])
        recovery.verify(self.backup)

    def test_cross_cut_change_retries_and_unbound_or_mixed_ledgers_refuse(self):
        calls = []
        # This cross-cut case deliberately exercises supported concurrent WAL
        # commits. Hold its writer before readers acquire their snapshots; do
        # not attempt a DELETE-to-WAL mode change under a retained read lock.
        with Ledger(self.root, self.plan['logical_run'], None, journal_mode='WAL') as writer:
            self.assertEqual(writer.db.execute('PRAGMA journal_mode').fetchone()[0], 'wal')
            def change(index):
                calls.append(index)
                if len(calls) == 1:
                    writer.reserve('fixture', 'committed-after-cut', 4)
            with patch.object(recovery, '_acquired', change):
                recovery.backup(self.home, self.backup, attempts=2)
        self.assertEqual(calls, [0, 0])
        relative = self.path.relative_to(self.home / recovery.SUITE_DIR)
        with sqlite3.connect(self.backup / 'state' / relative) as copied:
            self.assertEqual(copied.execute('SELECT operation FROM reservations').fetchall(),
                             [('committed-after-cut',)])
        with Ledger(self.root, 'unbound', None) as ledger:
            ledger.reserve('fixture', 'unbound', 1)
        with self.assertRaises(recovery.RecoveryError):
            recovery.check_store(ledger_path(self.namespace, 'unbound'), 'run')
        with Ledger(self.root, self.plan['logical_run'], None) as ledger:
            with ledger.transaction():
                ledger.db.execute('INSERT INTO groups VALUES(?,?,?)', (self.plan['logical_run'], 'https://github.com/o/r/pull/7', 0.0))
        with self.assertRaises(recovery.RecoveryError): self.check()

        target = self.root.parent / 'fresh-backup-output'; target.mkdir(mode=0o700)
        namespace = target / 'repositories' / 'owned'; namespace.mkdir(parents=True)
        namespace.chmod(0o775)
        original = (target.stat().st_dev, target.stat().st_ino)
        held = namespace.with_name('held-owned')
        foreign = self.root.parent / 'foreign-namespace'; foreign.mkdir(); foreign.chmod(0o775)
        opened, changed = os.open, []
        def injury(name, flags, *args, **kwargs):
            descriptor = opened(name, flags, *args, **kwargs)
            if name == 'owned' and not changed:
                changed.append(True); namespace.rename(held)
                namespace.symlink_to(foreign, target_is_directory=True)
            return descriptor
        try:
            with patch.object(recovery.os, 'open', injury), self.assertRaises(recovery.RecoveryError):
                recovery._private_run_copy(target, namespace, original)
            self.assertEqual(changed, [True])
            self.assertEqual(foreign.stat().st_mode & 0o777, 0o775)
            self.assertEqual(held.stat().st_mode & 0o777, 0o775)
        finally:
            namespace.unlink(); held.rename(namespace)
