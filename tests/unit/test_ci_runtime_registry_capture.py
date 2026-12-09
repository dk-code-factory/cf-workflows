"""Genuine helper Registry capture; minimal empty engine linkage, no runtime proof."""
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import signal
import sqlite3
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests.test_ci_grant_fixture import Fixture, HEAD, URL, WORKFLOW, policy
from tests.test_ci_grant_witness import Fixture as WitnessFixture
from tests.installed_feedback_evidence import Closure
from tests.installed_session_component import Leaf
from cf_workflows import admission
import action
from prfix import ci, registry
from prfix.core import state_directory


def empty_engine(workspace):
    """Only empty collector linkage, never fabricated acceptance/run/action records."""
    path = workspace / '.agent-workflow/state.db'; path.parent.mkdir(exist_ok=True)
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE runs(id TEXT)')
        db.execute('CREATE TABLE admission_requests(run_id TEXT)')
    return path


def observed_registry_backup(closure, backup, source, name, **options):
    """Retain finite timeout context for this swap probe without changing backup."""
    connect = sqlite3.connect
    started = time.monotonic()
    observed = {'calls': 0, 'last': None}
    callback = None
    descriptor = options.get('registry_directory')
    prefix = Path('/proc/self/fd/' + str(descriptor) + '/ci-tests.sqlite').as_uri() + '?'

    class Source(sqlite3.Connection):
        def backup(self, *args, progress=None, **kwargs):
            nonlocal callback
            callback = progress
            def record(status, remaining, total):
                observed['calls'] += 1
                observed['last'] = [status, remaining, total]
                if progress is not None:
                    return progress(status, remaining, total)
            return super().backup(*args, progress=record, **kwargs)

    def source_connection(database, *args, **kwargs):
        if str(database).startswith(prefix) and 'factory' not in kwargs:
            kwargs['factory'] = Source
        return connect(database, *args, **kwargs)

    try:
        with patch.object(sqlite3, 'connect', new=source_connection):
            return backup(source, name, **options)
    except TimeoutError as error:
        try:
            note = {'progress': observed, 'immutable': options.get('immutable'), 'backup_end': 'unknown'}
            try:
                note.update(closure_end=closure.deadline, elapsed_seconds=time.monotonic() - started)
                # The real progress closure owns this end; never infer a fresh one.
                cells = dict(zip(callback.__code__.co_freevars, callback.__closure__ or ())) if callback else {}
                if 'until' in cells and type(cells['until'].cell_contents) in (float, int):
                    note['backup_end'] = cells['until'].cell_contents
                def coordinate(value):
                    return [value.st_dev, value.st_ino, value.st_uid, value.st_gid,
                            value.st_mode, value.st_nlink, value.st_size, value.st_mtime_ns, value.st_ctime_ns]
                note['held_directory'] = coordinate(os.fstat(descriptor))
                entries = {}
                for entry in ('ci-tests.sqlite', 'ci-tests.sqlite-wal', 'ci-tests.sqlite-shm', 'ci-tests.sqlite-journal'):
                    pair = {}
                    for kind in ('held', 'pathname'):
                        try:
                            info = (os.stat(entry, dir_fd=descriptor, follow_symlinks=False) if kind == 'held'
                                    else (Path(source).parent / entry).lstat())
                            pair[kind] = coordinate(info)
                        except FileNotFoundError:
                            pair[kind] = None
                    entries[entry] = pair
                note['entries'] = entries
            except BaseException as diagnostic_error:
                note['diagnostic_error'] = type(diagnostic_error).__name__[:80]
            text = json.dumps(note, sort_keys=True)
            if len(text) > 3500:
                text = json.dumps({'diagnostic_error': 'note exceeded bound', 'progress': observed})
            error.add_note('REGISTRY_BACKUP_TIMEOUT ' + text)
        except BaseException as diagnostic_error:
            try:
                error.add_note('REGISTRY_BACKUP_TIMEOUT diagnostic failure: ' + type(diagnostic_error).__name__[:80])
            except BaseException:
                pass
        raise


class RegistryBackupDiagnostics(unittest.TestCase):
    @contextmanager
    def original(self, progress):
        with tempfile.TemporaryDirectory(prefix='registry-backup-diagnostic-') as temporary:
            root = Path(temporary); source = root / 'ci-tests.sqlite'; target = root / 'copied.sqlite'
            with closing(sqlite3.connect(source)) as db:
                db.execute('CREATE TABLE original(value TEXT)'); db.commit()
            descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                closure = SimpleNamespace(deadline=time.monotonic() + 1.5)
                def backup(source, name, **options):
                    uri = Path('/proc/self/fd/' + str(options['registry_directory']) + '/ci-tests.sqlite').as_uri()
                    with closing(sqlite3.connect(uri + '?mode=ro&immutable=1', uri=True, timeout=0)) as db, \
                            closing(sqlite3.connect(target)) as copied:
                        db.backup(copied, pages=1, progress=progress, sleep=.01)
                    return target
                yield closure, backup, source, {'immutable': True, 'registry_directory': descriptor}
            finally:
                os.close(descriptor)

    def test_actual_callback_preserves_original_timeout_identity_and_end(self):
        expected = TimeoutError('original backup deadline'); calls = []
        until = time.monotonic() + .4
        def progress(*values):
            calls.append(values)
            if until > 0:
                raise expected
        with self.original(progress) as (closure, backup, source, options):
            original_end = closure.deadline
            with self.assertRaises(TimeoutError) as caught:
                observed_registry_backup(closure, backup, source, 'copied.sqlite', **options)
            self.assertIs(caught.exception, expected)
            self.assertEqual(closure.deadline, original_end)
            self.assertEqual(len(calls), 1)
            self.assertEqual(len(calls[0]), 3)
            self.assertTrue(all(type(value) is int for value in calls[0]))
            note, = expected.__notes__
            value = json.loads(note.removeprefix('REGISTRY_BACKUP_TIMEOUT '))
            self.assertEqual(value['progress'], {'calls': 1, 'last': list(calls[0])})
            self.assertEqual(value['backup_end'], until)
            self.assertEqual(value['closure_end'], original_end)
            self.assertTrue(value['immutable'])
            self.assertEqual(len(value['entries']), 4)
            self.assertLessEqual(len(note), 3524)

    def test_collection_failure_retains_primary_timeout_and_finite_note(self):
        expected = TimeoutError('original backup deadline')
        def progress(*values):
            raise expected
        with self.original(progress) as (closure, backup, source, options), \
                patch.object(os, 'fstat', side_effect=OSError('private diagnostic detail')):
            with self.assertRaises(TimeoutError) as caught:
                observed_registry_backup(closure, backup, source, 'copied.sqlite', **options)
        self.assertIs(caught.exception, expected)
        note, = expected.__notes__
        value = json.loads(note.removeprefix('REGISTRY_BACKUP_TIMEOUT '))
        self.assertEqual(value['diagnostic_error'], 'OSError')
        self.assertEqual(value['backup_end'], 'unknown')
        self.assertNotIn('private diagnostic detail', note)
        self.assertLessEqual(len(note), 3524)

    def test_serialization_and_add_note_errors_preserve_original_timeout(self):
        serialize = json.dumps
        class NoteFailure(TimeoutError):
            def add_note(self, text):
                raise RuntimeError('note failure')
        for expected in (TimeoutError('original'), NoteFailure('original')):
            def progress(*values):
                raise expected
            with self.subTest(kind=type(expected).__name__), self.original(progress) as (closure, backup, source, options), \
                    patch.object(json, 'dumps', side_effect=(ValueError('serialization failure')
                                 if type(expected) is TimeoutError else serialize)):
                with self.assertRaises(TimeoutError) as caught:
                    observed_registry_backup(closure, backup, source, 'copied.sqlite', **options)
                self.assertIs(caught.exception, expected)

    def test_success_keeps_connect_arguments_and_avoids_diagnostic_reads(self):
        calls, connections = [], []
        connect = sqlite3.connect
        def tracked(database, *args, **kwargs):
            connections.append((str(database), args, kwargs.copy()))
            return connect(database, *args, **kwargs)
        with self.original(lambda *values: calls.append(values)) as (closure, backup, source, options), \
                patch.object(sqlite3, 'connect', new=tracked), \
                patch.object(os, 'fstat', side_effect=AssertionError('success diagnostic read forbidden')):
            target = observed_registry_backup(closure, backup, source, 'copied.sqlite', **options)
            self.assertTrue(target.is_file())
        self.assertTrue(calls)
        self.assertEqual(calls[-1][0], sqlite3.SQLITE_DONE)
        self.assertEqual(len(connections), 2)
        uri, args, options = connections[0]
        self.assertTrue(uri.endswith('?mode=ro&immutable=1'))
        self.assertEqual(args, ())
        factory = options.pop('factory')
        self.assertTrue(issubclass(factory, sqlite3.Connection))
        self.assertEqual(options, {'uri': True, 'timeout': 0})
        self.assertEqual(connections[1][1:], ((), {}))


class CaptureCase(Fixture):
    def setUp(self):
        super().setUp()
        self.state_dir = str(self.base / 'state'); Path(self.state_dir).mkdir(mode=0o700)
        self.mount = patch.dict(os.environ, {'CF_WORKFLOWS_STATE':self.state_dir})
        self.mount.start(); self.addCleanup(self.mount.stop)
        state_directory(self.root, create=True)
        self.log = Path(self.state_dir) / 'fixture-observations/gh.jsonl'
        self.log.parent.mkdir(mode=0o700); self.log.write_bytes(b''); self.log.chmod(0o600)

    def observe(self, *, failed=False, selected=None):
        self.world('ci-failure-v1' if failed else 'ci-success-v1')
        _, self.actual_plan, self.ledger = self.plan(selected=selected)
        self.observation = action.dispatch('ci', self.root, self.provider, self.ledger,
            self.actual_plan, {'_operation':'registry-capture-real-ci'})
        self.namespace = Path(self.state_dir)
        self.path = self.namespace / registry.NAME
        self.engine = empty_engine(self.root)
        self.capture_number = 0
        return self.observation

    def collect(self, *, seconds=1.5):
        self.capture_number += 1
        return Closure(self.base, self.namespace, self.base / ('capture-' + str(self.capture_number)),
                       time.monotonic() + seconds).capture(self.engine)


class RegistryCapture(CaptureCase):
    def test_actual_failed_ci_registry_is_captured_with_original_ledger_association(self):
        observed = self.observe(failed=True)
        result = self.collect()
        self.assertIn('registry', result, 'actual CI Registry omitted from stopped Closure')
        saved = result['registry']; self.assertEqual(saved['schema_version'], 0)
        self.assertEqual(saved['source'], 'registry/ci-tests.sqlite')
        self.assertEqual(saved['counts'], {'observations':1, 'reads':0})
        row, = saved['observations']
        logs = 'fixture-tests\ttest\t--- FAIL: TestFixture (0.00s)\nfixture-tests\ttest\tfixture assertion failed\n'
        self.assertEqual(tuple(row[k] for k in ('repository','head','workflow','job','run_id','job_id','attempt','test','logs_sha256','source')),
            ('github.com/fixture/one-leaf',HEAD,WORKFLOW,'fixture-tests','702','802',1,'TestFixture',ci.digest(logs),URL))
        self.assertEqual((observed['head'],observed['checks'][0]['run_id'],observed['checks'][0]['job_id'],observed['checks'][0]['attempt']),
            (row['head'],row['run_id'],row['job_id'],row['attempt']))
        retained = json.loads(self.ledger.db.execute('SELECT result FROM ci_observations').fetchone()[0])
        self.assertEqual(retained, observed)
        snapshot = Path(saved['snapshot']); self.assertEqual(snapshot.parent, Path(result['directory']))
        self.assertEqual(saved['sha256'], hashlib.sha256(snapshot.read_bytes()).hexdigest())
        self.assertEqual(saved['bytes'], snapshot.stat().st_size)
        self.assertEqual(saved['source_coordinate']['inode'], self.path.stat().st_ino)
        with sqlite3.connect(snapshot) as db:
            self.assertEqual(db.execute('SELECT head,run_id,job_id,attempt,logs_sha256 FROM observations').fetchall(),
                [(row['head'],row['run_id'],row['job_id'],row['attempt'],row['logs_sha256'])])
        self.assertEqual(observed['outcome'], 'failure'); self.assertFalse(observed['ready'])
        # Keep one genuine malformed-schema path through the real backup/SQLite
        # reader. Version, object, column and PK permutations run over literal ports.
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript('DROP TABLE reads; CREATE TABLE reads(repository TEXT NOT NULL,run_id TEXT NOT NULL,job_id TEXT NOT NULL,attempt INTEGER NOT NULL,wanted TEXT NOT NULL,recorded REAL NOT NULL,PRIMARY KEY(repository,job_id,attempt,run_id,wanted))')
            db.commit()
        with self.assertRaisesRegex(ValueError, 'CI registry schema'):
            self.collect()

    def test_empty_success_and_exception_are_real_empty_stores_not_missing(self):
        self.observe()
        self.assertEqual(self.collect()['registry']['counts'], {'observations':0,'reads':0})
        self.assertTrue(self.path.exists())
        # A configured exception bypasses default learning; the underlying check stays failed.
        _, plan, ledger = self.plan(selected=policy())
        self.world('ci-failure-v1')
        result = action.dispatch('ci',self.root,self.provider,ledger,plan,{'_operation':'registry-exception'})
        self.assertEqual(result['outcome'], 'accepted_exceptions')
        self.assertEqual(result['checks'][0]['conclusion'], 'failure')
        self.assertEqual(self.collect()['registry']['counts'], {'observations':0,'reads':0})

    def test_absent_registry_keeps_legacy_closure_shape(self):
        self.observe(); self.path.unlink(); self.path.parent.rmdir()
        self.assertNotIn('registry',self.collect())
        self.path.parent.mkdir(mode=0o700)
        self.assertNotIn('registry',self.collect())

    def test_live_committed_WAL_snapshot_excludes_uncommitted_genuine_write(self):
        self.observe(failed=True)
        value = registry.Registry(self.root); self.addCleanup(value.close)
        original = value.failed_at('github.com/fixture/one-leaf', HEAD)[0]
        pending = {**original,'run_id':'703','job_id':'803','attempt':2,'lines':json.loads(original['lines'])}
        self.assertEqual(value.record(original['repository'], original['source'], [pending]),1)
        value.mark_read(original['repository'],'703','803',2,'c'*64)
        # Registry API emits the INSERT; only its commit is suppressed for the transaction injury.
        value.db.execute('BEGIN IMMEDIATE')
        value.mark_read(original['repository'],'704','804',3,'d'*64)
        self.assertTrue(Path(str(self.path)+'-wal').exists())
        before = (self.path.read_bytes(),Path(str(self.path)+'-wal').read_bytes())
        saved = self.collect()['registry']
        self.assertEqual(saved['counts'],{'observations':2,'reads':1})
        self.assertEqual([r['run_id'] for r in saved['reads']],['703'])
        self.assertEqual(before,(self.path.read_bytes(),Path(str(self.path)+'-wal').read_bytes()))
        self.assertTrue(value.db.in_transaction); value.db.rollback()
        # Historical head/PR records remain captured state, never current-check authority.
        history = {**original,'head':'b'*40,'run_id':'705','attempt':3,'lines':json.loads(original['lines'])}
        value.record(original['repository'],'https://github.com/fixture/one-leaf/pull/18',[history])
        saved = self.collect()['registry']
        self.assertIn('b'*40,[row['head'] for row in saved['observations']])
        self.assertNotEqual(history['head'],self.observation['head'])


class RegistryRefusal(CaptureCase):

    def test_every_recognized_sidecar_and_main_require_owned_private_regular_files(self):
        self.observe()
        with closing(sqlite3.connect(self.path)) as db: db.execute('PRAGMA journal_mode=DELETE')
        original = self.path.read_bytes()
        for suffix in ('','-wal','-shm','-journal'):
            source = Path(str(self.path)+suffix)
            for injury in ('symlink','hardlink','fifo','mode'):
                with self.subTest(suffix=suffix,injury=injury):
                    if source.exists(): source.unlink()
                    outside = self.base / 'outside'; outside.write_bytes(original); outside.chmod(0o600)
                    if injury=='symlink': source.symlink_to(outside)
                    elif injury=='hardlink': os.link(outside,source)
                    elif injury=='fifo': os.mkfifo(source)
                    else: source.write_bytes(original); source.chmod(0o644)
                    with self.assertRaises((OSError,ValueError)): self.collect()
                    self.assertEqual(outside.read_bytes(),original)
                    source.unlink()
                    self.path.write_bytes(original); self.path.chmod(0o600)
            if suffix: source.write_bytes(b'');source.chmod(0o600)
        # All three owned DELETE-mode orphan sidecars are accepted without copying their bytes.
        saved=self.collect()['registry']; self.assertEqual(saved['counts'],{'observations':0,'reads':0})

    def test_unknown_directory_orphan_sidecar_and_replaced_source_refuse(self):
        self.observe()
        unknown=self.path.parent/'unknown';unknown.write_bytes(b'keep original unknown')
        with self.assertRaisesRegex(ValueError,'unexpected CI registry'): self.collect()
        self.assertEqual(unknown.read_bytes(),b'keep original unknown');unknown.unlink()
        sidecar=Path(str(self.path)+'-journal');sidecar.write_bytes(b'');sidecar.chmod(0o600)
        self.path.unlink()
        with self.assertRaisesRegex(ValueError,'CI registry main missing'):self.collect()

    def test_immutable_window_rejects_new_WAL_main_changes_and_replacement(self):
        self.observe()
        for injury in ('live-WAL','closed-main-change','replacement'):
            writers=[]
            self.capture_number += 1
            closure = Closure(self.base,self.namespace,self.base / ('race-' + str(self.capture_number)),time.monotonic()+1.5)
            backup = closure.backup; modes=[]
            def raced(source,name,**options):
                modes.append(options.get('immutable'))
                copied = backup(source,name,**options)
                if injury=='replacement':
                    other=self.path.parent/'replacement';other.write_bytes(self.path.read_bytes());other.chmod(0o600)
                    os.replace(other,self.path)
                else:
                    value=registry.Registry(self.root)
                    value.mark_read('github.com/fixture/one-leaf','702','802',1,injury)
                    if injury=='live-WAL':writers.append(value);self.addCleanup(value.close)
                    else:value.close()
                return copied
            with self.subTest(injury=injury),patch.object(closure,'backup',side_effect=raced):
                with self.assertRaisesRegex(ValueError,'CI registry source coordinate or main changed'):
                    closure.ci_registry()
            self.assertEqual(modes,[True])
            # Release the live writer before the next checkpointed no-sidecar window.
            for writer in writers:writer.close()

    def test_transient_registry_directory_swap_refuses_real_backup_source_misattribution(self):
        self.observe()
        original=self.path.read_bytes();directory=self.path.parent
        alternate=directory.with_name('alternate-registry');alternate.mkdir(mode=0o700)
        # A second genuine Registry carries a distinguishable, schema-valid row.
        other_namespace=self.base/'alternate-state';other_namespace.mkdir(mode=0o700)
        with patch.dict(os.environ,{'CF_WORKFLOWS_STATE':str(other_namespace)}):
            state_directory(self.root,create=True);value=registry.Registry(self.root)
            value.mark_read('github.com/fixture/one-leaf','777','888',9,'alternate-original-api-row');value.close()
        (alternate/'ci-tests.sqlite').write_bytes((other_namespace/registry.NAME).read_bytes())
        (alternate/'ci-tests.sqlite').chmod(0o600)
        closure=Closure(self.base,self.namespace,self.base/'transient-swap',time.monotonic()+1.5)
        backup=closure.backup;kept=directory.with_name('original-registry');copied=[]
        def swapped(source,name,**options):
            if Path(source)!=self.path:return backup(source,name,**options)
            directory.rename(kept);alternate.rename(directory)
            try:
                target=observed_registry_backup(closure,backup,source,name,**options)
                with closing(sqlite3.connect(target)) as db:
                    copied.extend(db.execute('SELECT wanted FROM reads').fetchall())
                return target
            finally:
                directory.rename(alternate);kept.rename(directory)
        with patch.object(closure,'backup',side_effect=swapped):
            with self.assertRaisesRegex(ValueError,'CI registry directory.*changed'):
                closure.capture(self.engine)
        self.assertEqual(self.path.read_bytes(),original)
        self.assertTrue((alternate/'ci-tests.sqlite').is_file())
        # The held directory, rather than the temporary pathname substitute, feeds SQLite.
        self.assertEqual(copied,[])


    def test_foreign_owner_and_registry_directory_links_refuse_before_SQLite(self):
        self.observe();info=self.path.stat();original=os.fstat
        def foreign(fd):
            value=original(fd)
            if value.st_ino==info.st_ino and value.st_dev==info.st_dev:
                fields=list(value);fields[4]=os.getuid()+1;return os.stat_result(fields)
            return value
        with patch('tests.installed_feedback_evidence.os.fstat',side_effect=foreign),self.assertRaisesRegex(ValueError,'owned regular file'):
            self.collect()
        directory=self.path.parent;moved=directory.with_name('real-registry');directory.rename(moved)
        directory.symlink_to(moved,target_is_directory=True)
        with self.assertRaisesRegex(ValueError,'owned evidence directory'):self.collect()
        directory.unlink();moved.rename(directory)

    def test_actual_SQLite_progress_obeys_existing_backup_cap(self):
        self.observe()
        closure=Closure(self.base,self.namespace,self.base/'backup-cap',time.monotonic()+1.5)
        now=time.monotonic();times=iter([now,now+.5])
        with patch('tests.installed_feedback_evidence.time.monotonic',side_effect=lambda:next(times,now+.5)):
            with self.assertRaisesRegex(TimeoutError,'read-only SQLite backup deadline'):
                closure.backup(self.path,'bounded.sqlite',immutable=True)


    def test_oversized_cells_rows_and_expired_original_deadline_refuse(self):
        self.observe()
        value=registry.Registry(self.root)
        value.mark_read('github.com/fixture/one-leaf','702','802',1,'x'*(1048576+1));value.close()
        with self.assertRaisesRegex(ValueError,'oversized CI registry cell'):self.collect()
        # Row-count and deadline permutations execute directly in rule tests.


class RegistryOrdering(WitnessFixture):
    def test_inherited_final_registry_capture_precedes_verdict_and_disposition(self):
        c=self.make();self.stopped(c);empty_engine(c.workspace)
        with patch.dict(os.environ,{'CF_WORKFLOWS_STATE':str(c.namespace)}):
            value=registry.Registry(c.workspace);value.close()
        events=[];capture=Closure.capture;verdict=c.verdict;immutable=c.immutable
        def stable(closure,*args,**kwargs):
            self.assertTrue(c.reservation['log'].exists());result=capture(closure,*args,**kwargs)
            self.assertIn('registry',result);events.append('registry');return result
        def exact(record):events.append('verdict');return verdict(record)
        def retained(name,raw):
            if name=='fixture-gh-disposition.json':events.append('disposition')
            return immutable(name,raw)
        with patch.object(Leaf,'leftovers',return_value=[]),patch.object(Closure,'capture',stable), \
                patch.object(c,'verdict',side_effect=exact),patch.object(c,'immutable',side_effect=retained):
            self.assertEqual(c.leftovers(),[])
        self.assertEqual(events,['registry','verdict','disposition']);self.assertTrue(c.eligible)
        self.assertFalse(c.reservation['log'].exists())

    def test_registry_capture_failure_preserves_primary_work_base_and_witness(self):
        class PrimaryCase(unittest.TestCase):
            def runTest(inner):inner.fail('original Registry work failure')
        inner=PrimaryCase();c=self.make(inner);self.stopped(c);c.work_failed=True;empty_engine(c.workspace)
        with patch.dict(os.environ,{'CF_WORKFLOWS_STATE':str(c.namespace)}):
            value=registry.Registry(c.workspace);value.close()
        unknown=c.namespace/'registry/unknown';unknown.write_bytes(b'original unknown')
        result=unittest.TestResult()
        with patch.object(Leaf,'leftovers',return_value=[]),patch.object(c,'verdict',side_effect=AssertionError('must not reach verdict')):
            inner.run(result)
        self.assertEqual(result.errors,[]);self.assertEqual(len(result.failures),1)
        self.assertIn('original Registry work failure',result.failures[0][1])
        self.assertTrue(c.base.exists());self.assertTrue(c.reservation['log'].exists())
        self.assertEqual(unknown.read_bytes(),b'original unknown');self.assertFalse(c.temp.allowed)
        self.assertEqual(c.receipt['final_stable_capture']['status'],'error')
