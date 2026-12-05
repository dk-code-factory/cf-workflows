"""Genuine helper Registry capture; minimal empty engine linkage, no runtime proof."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import signal
import sqlite3
import time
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
    def test_exact_schema_version_columns_objects_and_PK_order_refuse(self):
        self.observe()
        original = self.path.read_bytes()
        for sql in ('PRAGMA user_version=1','DROP TABLE reads','ALTER TABLE reads ADD COLUMN extra TEXT',
                    'CREATE VIEW foreign_view AS SELECT * FROM reads','CREATE INDEX foreign_index ON reads(repository)',
                    'DROP TABLE reads; CREATE TABLE reads(repository TEXT NOT NULL,run_id TEXT NOT NULL,job_id TEXT NOT NULL,attempt INTEGER NOT NULL,wanted TEXT NOT NULL,recorded REAL NOT NULL,PRIMARY KEY(repository,job_id,attempt,run_id,wanted))'):
            self.path.write_bytes(original)
            with closing(sqlite3.connect(self.path)) as db:
                db.executescript(sql);db.commit()
            with self.subTest(sql=sql), self.assertRaisesRegex(ValueError,'CI registry schema'):
                self.collect()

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
                target=backup(source,name,**options)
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

    def test_incomplete_WAL_companions_refuse_before_backup_without_creation(self):
        self.observe()
        for suffix in ('-wal','-shm','-journal'):
            sidecar=Path(str(self.path)+suffix);sidecar.write_bytes(b'');sidecar.chmod(0o600)
            closure=Closure(self.base,self.namespace,self.base / ('incomplete'+suffix),time.monotonic()+1.5)
            before={path.name:path.read_bytes() for path in self.path.parent.iterdir()}
            with patch.object(closure,'backup',side_effect=AssertionError('must refuse before SQLite')):
                with self.assertRaisesRegex(ValueError,'CI registry incomplete WAL companions'):
                    closure.ci_registry()
            self.assertEqual(before,{path.name:path.read_bytes() for path in self.path.parent.iterdir()})
            sidecar.unlink()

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

    def test_genuine_registry_main_aggregate_bytes_refuse_without_backup(self):
        self.observe()
        value=registry.Registry(self.root)
        for n in range(10):
            value.mark_read('github.com/fixture/one-leaf',str(1000+n),'802',1,'x'*900000)
        value.close()
        self.assertGreater(self.path.stat().st_size,8*1024*1024)
        closure=Closure(self.base,self.namespace,self.base/'main-byte-bound',time.monotonic()+1.5)
        with patch.object(closure,'backup',side_effect=AssertionError('must refuse before backup')):
            with self.assertRaisesRegex(ValueError,'CI registry main byte limit'):closure.ci_registry()

    def test_oversized_cells_rows_and_expired_original_deadline_refuse(self):
        self.observe()
        original=self.path.read_bytes()
        value=registry.Registry(self.root)
        value.mark_read('github.com/fixture/one-leaf','702','802',1,'x'*(1048576+1));value.close()
        with self.assertRaisesRegex(ValueError,'oversized CI registry cell'):self.collect()
        self.path.write_bytes(original);self.path.chmod(0o600)
        value=registry.Registry(self.root)
        for n in range(513):value.mark_read('github.com/fixture/one-leaf',str(1000+n),'802',1,'witness')
        value.close()
        with self.assertRaisesRegex(ValueError,'closure byte/node/row limit'):self.collect()
        with self.assertRaisesRegex(TimeoutError,'read-only SQLite backup deadline'):self.collect(seconds=-1)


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
