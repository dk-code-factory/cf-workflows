"""Original planning retention: actual journals/SQL, SCRIPTED engine ports only."""
import copy
import fcntl
import importlib
import os
from pathlib import Path
import shutil
import sqlite3
import stat
from contextlib import closing
import threading
import unittest
from unittest.mock import patch

from cf_workflows import acceptance, admission, semantic, recovery, installed_recovery
from cf_workflows import installed_selected_state as state, selected_ledger_recovery as retained
from cf_workflows import selected_semantic_ledger as original
from cf_workflows.validator_binding import BindingError
import test_retained_sdk_epoch as epoch
import test_selected_original_ledger_inputs as fixture


class PlanningRetention(unittest.TestCase):
    def setUp(self):
        self.f=fixture.OriginalLedger('runTest');self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.sem=semantic;self.acc=acceptance
        self.claim=importlib.import_module('cf_workflows.selected_claim_inputs')
        self.dk=importlib.import_module('cf_workflows.dk_pr_fix')

    def producer(self,name,model='gpt-5.4'):
        f=self.f;base,args=f.producer(name,model=model)
        port=(epoch.Original332Port if self.sem is not semantic else epoch.OriginalPort)(f.install,f.repo)
        root=f.ledger.path.parent/'installed-sessions'/admission.digest({
            'workspace':str(f.repo),'request_id':name,'skill':'dk-pr-fix'})
        root.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.assertEqual(root.stat().st_mode&0o777,0o700)
        return self.claim.SelectedClaimTransport(copy.deepcopy(base.context),port,roots=f.roots,
            install=f.install,retained_root=root),args

    def preflight(self,transport=None,args=None,ledger=None):
        f=self.f
        return self.dk.preflight(**(args or f.arguments),repository=f.repo,install=f.install,
            transport=transport or f.transport,ledger=ledger or f.ledger,
            roots={k:v for k,v in f.roots.items()if k not in ('repository',self.dk.INSTALL_ROOT)},home=f.base/'home')

    def produce(self,old=True,lost=False):
        f=self.f
        if old:
            self.sem,_=epoch.original_modules(self)
            self.claim=importlib.import_module(self.sem.__package__+'.selected_claim_inputs')
            self.dk=importlib.import_module(self.sem.__package__+'.dk_pr_fix')
            self.acc=importlib.import_module(self.sem.__package__+'.acceptance')
            f.ledger.close();f.ledger=self.acc.Ledger(f.ledger.path,create=False);self.addCleanup(f.ledger.close)
        f.transport,f.arguments=self.producer('planning-retention');f.transport.engine.lost=lost
        value=self.preflight();self.assertEqual(value['preflight'],'waiting'if lost else'admitted',value)
        f.ledger.path.chmod(0o600);f.ledger.path.parent.chmod(0o700)
        self.root=f.transport.retained_root
        [self.plan]=(self.root/retained.CONTAINER).glob('*.json');self.reserved=self.plan.with_suffix('.reserved')
        self.assertEqual(retained.check_file(self.plan,retained.PLAN)['key'],retained.check_file(self.reserved,retained.RESERVATION)['key'])

    def snapshot(self):
        f=self.f
        raw={p.relative_to(self.root).as_posix():(p.read_bytes(),p.stat().st_mode&0o777)
             for p in self.root.rglob('*')if p.is_file()}
        rows={name:[tuple(row)for row in f.ledger.db.execute('SELECT * FROM '+name+' ORDER BY 1')]
              for(name,)in f.ledger.db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")}
        return raw,rows

    def audit(self):
        f=self.f;before=self.snapshot();port=f.transport.engine
        calls=tuple(map(len,(port.started,port.looked,port.pures,port.configured)))
        try:
            with patch.object(admission,'_finish',side_effect=AssertionError('offline admission')), \
                 patch.object(acceptance,'plan',side_effect=AssertionError('offline replan')), \
                 patch.object(port,'start_session',side_effect=AssertionError('offline start')), \
                 patch.object(port,'lookup_session',side_effect=AssertionError('offline lookup')), \
                 patch.object(port,'session_result',side_effect=AssertionError('offline result')):
                installed_recovery.audit(self.root)
                scope,receipts,_=state.audit(self.root,f.transport.context['scope'])
                return retained.audit(self.root,scope,receipts)
        finally:
            self.assertEqual(self.snapshot(),before)
            self.assertEqual(tuple(map(len,(port.started,port.looked,port.pures,port.configured))),calls)

    def logical_stores(self,home):
        # Only this fixture's owned stores; snapshot every retained table/schema.
        # backup/verify/restore and audit below exercise the full recovery readers.
        # This additional SQL comparison needs their catalog membership only.
        roots={'':Path(home)/recovery.SUITE_DIR}
        roots.update({'mounted/'+ident+'/':root for ident,root in recovery.mounted_namespaces(home).items()})
        paths={};result={}
        def failed(error):raise error
        for prefix,root in roots.items():
            recovery.dk_pr_fix._state_directory_chain(root)
            for directory,names,files in os.walk(root,onerror=failed):
                for name in sorted(names+files):
                    path=Path(directory)/name;mode=path.lstat().st_mode
                    self.assertFalse(stat.S_ISLNK(mode),str(path))
                    if stat.S_ISDIR(mode):continue
                    self.assertTrue(stat.S_ISREG(mode),str(path))
                    relative=prefix+path.relative_to(root).as_posix()
                    if recovery.classify(relative)[0]=='store':paths[relative]=path
        for relative,path in sorted(paths.items()):
            with closing(sqlite3.connect(path.absolute().as_uri()+'?mode=ro',uri=True))as database:
                schema=list(database.execute('SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name'))
                rows={name:list(database.execute('SELECT * FROM "'+name.replace('"','""')+'" ORDER BY rowid'))
                    for(kind,name,_,_)in schema if kind=='table'}
                result[relative]={'schema':schema,'rows':rows}
        return result

    def restored(self):
        f=self.f;raw,rows=self.snapshot()
        # Dispatcher locks/staging are deliberately not retained by the original catalog.
        kinds={name:recovery.classify('installed-sessions/'+self.root.name+'/'+name)[0]for name in raw}
        stores={name:value[1]for name,value in raw.items()if kinds[name]=='store'}
        raw={name:value for name,value in raw.items()if kinds[name]=='file'}
        slots=copy.deepcopy(f.transport._selected_slots())
        home=self.root.parents[2];backup=f.base/'planning-backup'
        logical=self.logical_stores(home)
        recovery.backup(home,backup);recovery.verify(backup)
        f.ledger.close();shutil.rmtree(home);recovery.restore(backup,home)
        f.ledger=self.acc.Ledger(f.ledger.path,create=False);self.addCleanup(f.ledger.close)
        after,after_rows=self.snapshot()
        after_kinds={name:recovery.classify('installed-sessions/'+self.root.name+'/'+name)[0]for name in after}
        self.assertEqual({name:value[1]for name,value in after.items()if after_kinds[name]=='store'},stores)
        after={name:value for name,value in after.items()if after_kinds[name]=='file'}
        self.assertEqual(set(after),set(raw))
        for name,value in raw.items():self.assertEqual(after[name],value,name)
        self.assertEqual(after_rows,rows);self.assertEqual(f.transport._selected_slots(),slots)
        self.assertEqual(self.logical_stores(home),logical);self.audit()
        return backup

    def rewrite(self,change):
        value=admission.load_json(self.plan.read_bytes());change(value)
        value['key']=admission.digest({k:v for k,v in value.items()if k!='key'})
        self.plan.write_bytes(admission.canonical(value));self.reserved.write_bytes(admission.canonical({'key':value['key']}))
        self.assertEqual(admission.load_json(self.plan.read_bytes()),value)

    def refuses(self):
        with self.assertRaises((ValueError,OSError,BindingError)):self.audit()

    def test_original332_complete_pair_is_data_only(self):
        self.produce();self.assertEqual(set(self.audit().values()),{'retained-data-only'})
        self.assertEqual(len(self.f.transport.engine.started),1)

    def test_current334_complete_pair_is_data_only(self):
        self.produce(old=False);self.assertEqual(set(self.audit().values()),{'retained-data-only'})
        self.assertEqual(semantic.VALIDATOR_POLICY_PROFILE,'claude-sdk@0.3.334/native-task-read-only-v1')

    def test_actual_full_suite_loss_restore_keeps_bytes_sql_and_original_budget(self):
        self.produce();f=self.f
        import dk_pr_fix as helper_paths  # Establish the original helper package path.
        from prfix.core import Ledger,state_directory
        namespace=self.dk.state_namespace(self.root.parents[2],f.repo);namespace.mkdir(parents=True,exist_ok=True)
        with patch.dict(os.environ,{'CF_WORKFLOWS_STATE':str(namespace)}):
            state_directory(f.repo,create=True)
            with Ledger(f.repo,'planning-budget',f.request['pr'])as budget:
                self.assertEqual(budget.reserve('review_cycles','original',1),1)
                self.assertEqual(budget.deadline('original',120,start=100),220)
        # Independently compare inventory membership with the full original
        # reader, including the actual mounted helper budget store.
        expected=set(recovery._collect(self.root.parents[2])['stores'])
        self.assertTrue(any(name.startswith('mounted/') for name in expected))
        self.assertEqual(set(self.logical_stores(self.root.parents[2])),expected)
        self.restored()
        with patch.dict(os.environ,{'CF_WORKFLOWS_STATE':str(namespace)}):
            with Ledger(f.repo,'planning-budget',f.request['pr'])as budget:
                self.assertEqual(budget.reserve('review_cycles','original',999),1)
                self.assertEqual(budget.deadline('original',86400,start=999),220)

    def test_start_ack_loss_keeps_original_attempt_none_without_engine_calls(self):
        self.produce(lost=True);[slot]=self.f.transport._selected_slots()
        self.assertTrue(slot['attempted']);self.assertIsNone(slot['run_id']);self.restored()
        self.assertIsNone(self.f.transport._selected_slots()[0]['run_id'])
        self.assertEqual(len(self.f.transport.engine.started),1)

    def test_real_postcommit_lost_ack_prior_version_race_keeps_invalidated(self):
        self.produce(old=False);f=self.f
        f.transport,f.arguments=self.producer('race-current','gpt-5.4-mini')
        writer,args=self.producer('race-prior','gpt-5.4-mini')
        planner=acceptance.plan;accept=acceptance.Ledger.accept;calls=[];captured={}
        def plan(admitted,ledger):
            value=planner(admitted,ledger)
            if ledger is f.ledger:
                calls.append(True)
                if len(calls)==2:
                    captured['original']=copy.deepcopy(value);errors=[]
                    def writing():
                        other=acceptance.Ledger(ledger.path,create=False)
                        try:self.assertEqual(self.preflight(writer,args,other)['preflight'],'admitted')
                        except BaseException as error:errors.append(error)
                        finally:other.close()
                    thread=threading.Thread(target=writing);thread.start();thread.join(5)
                    self.assertFalse(thread.is_alive())
                    if errors:raise errors[0]
                    captured['later']=planner(admitted,ledger)
                    self.assertNotEqual(value['invalidated'],captured['later']['invalidated'])
            return value
        def committed(ledger,*args,**kwargs):
            value=accept(ledger,*args,**kwargs)
            if ledger is f.ledger:raise OSError('lost ACK AFTER genuine commit')
            return value
        with patch.object(acceptance,'plan',side_effect=plan),patch.object(acceptance.Ledger,'accept',committed):
            with self.assertRaisesRegex(OSError,'AFTER genuine commit'):self.preflight()
        self.assertEqual(calls,[True,True]);self.root=f.transport.retained_root
        [self.plan]=(self.root/retained.CONTAINER).glob('*.json');self.reserved=self.plan.with_suffix('.reserved')
        self.assertEqual(admission.load_json(self.plan.read_bytes())['split'],captured['original'])
        before=self.plan.read_bytes();self.restored();self.assertEqual(self.plan.read_bytes(),before)

    def test_actual_reservation_first_publication_failure_is_retained_without_start(self):
        f=self.f;f.transport,f.arguments=self.producer('actual-partial')
        from cf_workflows import derived_package
        write=derived_package.write;cuts=[]
        def interrupted(path,value):
            if path.parent.name==retained.CONTAINER and path.suffix=='.json':
                self.assertTrue(path.with_suffix('.reserved').is_file());cuts.append(True)
                raise OSError('original reservation published before plan write')
            return write(path,value)
        with patch.object(derived_package,'write',side_effect=interrupted):
            with self.assertRaisesRegex(OSError,'reservation published'):self.preflight()
        self.assertEqual(cuts,[True]);self.assertEqual(len(f.transport.engine.started),0)
        self.root=f.transport.retained_root
        [self.reserved]=(self.root/retained.CONTAINER).glob('*.reserved');self.plan=self.reserved.with_suffix('.json')
        f.ledger.path.chmod(0o600);f.ledger.path.parent.chmod(0o700)
        self.assertEqual(set(self.audit().values()),{'orphan-reservation-unproven'});self.restored()
        self.assertFalse(self.plan.exists());self.assertEqual(len(f.transport.engine.started),0)
        with self.assertRaises((ValueError,OSError,BindingError)):original._planning(f.transport)

    def test_orphan_reservation_restores_uncertainty_without_repair(self):
        self.produce();self.plan.unlink();before=self.reserved.read_bytes()
        self.assertEqual(set(self.audit().values()),{'orphan-reservation-unproven'});self.restored()
        self.assertFalse(self.plan.exists());self.assertEqual(self.reserved.read_bytes(),before)
        with self.assertRaises((ValueError,OSError,BindingError)):original._planning(self.f.transport)
        self.assertFalse(self.plan.exists())

    def test_orphan_plan_restores_uncertainty_without_repair(self):
        self.produce();self.reserved.unlink();before=self.plan.read_bytes()
        self.assertEqual(set(self.audit().values()),{'partial-plan-unproven'});self.restored()
        self.assertFalse(self.reserved.exists());self.assertEqual(self.plan.read_bytes(),before)
        with self.assertRaises((ValueError,OSError,BindingError)):original._planning(self.f.transport)
        self.assertFalse(self.reserved.exists())

    def test_missing_source_is_retained_as_existing_uncertainty(self):
        self.produce();saved=self.f.transport._selected_record
        target=Path(self.f.transport._selected_target['root'])
        # Lose an actually retained source file, not the external source.
        path=next(p for p in target.rglob('*')if p.is_file()and p.name=='rules.md')
        lost=path.read_bytes();path.unlink();self.assertFalse(path.exists())
        self.assertEqual(set(self.audit().values()),{'source-missing-unproven'});self.restored()
        self.assertFalse(path.exists());self.assertTrue(lost)

    def test_changed_pair_key_is_refused(self):
        self.produce();self.reserved.write_bytes(admission.canonical({'key':'e'*64}));self.refuses()

    def test_changed_stem_is_refused(self):
        self.produce();target=self.plan.with_name('e'*64+'.json');self.plan.rename(target);self.plan=target;self.refuses()

    def test_rehashed_scope_and_request_are_refused(self):
        self.produce();self.rewrite(lambda v:v['scope'].update(request_id='foreign'));self.refuses()

    def test_rehashed_proposal_is_refused(self):
        self.produce();self.rewrite(lambda v:v['proposal'].update(invocation={}));self.refuses()

    def test_rehashed_prepared_digest_is_refused(self):
        self.produce();self.rewrite(lambda v:v.update(prepared_digest='e'*64));self.refuses()

    def test_rehashed_task_is_refused(self):
        self.produce();self.rewrite(lambda v:v['assignment'].update(publication=True));self.refuses()

    def test_rehashed_units_are_refused(self):
        self.produce();self.rewrite(lambda v:v['split']['units'][0].update(key='e'*64));self.refuses()

    def test_closed_version_and_unknown_field_refuse(self):
        self.produce();before=self.plan.read_bytes()
        self.rewrite(lambda v:v.update(version=2.0));self.refuses();self.plan.write_bytes(before)
        key=admission.load_json(before)['key'];self.reserved.write_bytes(admission.canonical({'key':key}))
        self.rewrite(lambda v:v.update(extra=True));self.refuses()

    def test_actual_permissions_links_and_extra_leaf_refuse(self):
        self.produce();self.plan.chmod(0o644);self.assertEqual(self.plan.stat().st_mode&0o777,0o644);self.refuses()
        self.plan.chmod(0o600);other=self.plan.with_suffix('.other');os.link(self.plan,other)
        self.assertEqual(self.plan.stat().st_nlink,2);self.refuses();other.unlink()
        other.write_bytes(b'{}');self.assertTrue(other.exists());self.refuses()

    def test_container_mode_symlink_and_fifo_refuse(self):
        self.produce();container=self.plan.parent;container.chmod(0o755)
        self.assertEqual(container.stat().st_mode&0o777,0o755);self.refuses();container.chmod(0o700)
        raw=self.plan.read_bytes();self.plan.unlink();self.plan.symlink_to(self.reserved)
        with self.assertRaises((ValueError,OSError,BindingError)):retained.check_file(self.plan,retained.PLAN)
        self.plan.unlink();os.mkfifo(self.plan,0o600)
        with self.assertRaises((ValueError,OSError,BindingError)):retained.check_file(self.plan,retained.PLAN)
        self.plan.unlink();self.plan.write_bytes(raw);self.plan.chmod(0o600)

    def test_actual_same_bytes_replacement_during_read_is_refused(self):
        self.produce();raw=self.plan.read_bytes();replacement=self.plan.with_suffix('.replacement')
        replacement.write_bytes(raw);replacement.chmod(0o600)
        fdopen=state.os.fdopen;changed=[]
        class Reading:
            def __init__(inner,stream):inner.stream=stream
            def __enter__(inner):inner.stream.__enter__();return inner
            def __exit__(inner,*args):return inner.stream.__exit__(*args)
            def __getattr__(inner,name):return getattr(inner.stream,name)
            def read(inner,*args):
                value=inner.stream.read(*args)
                if not changed:os.replace(replacement,self.plan);changed.append(True)
                return value
        with patch.object(state.os,'fdopen',side_effect=lambda *a,**k:Reading(fdopen(*a,**k))):
            with self.assertRaises((ValueError,OSError,BindingError)):retained.check_file(self.plan,retained.PLAN)
        self.assertEqual(changed,[True]);self.assertEqual(self.plan.read_bytes(),raw)

    def test_existing_lock_contention_fails_without_wait_or_new_lock(self):
        self.produce();lock=self.plan.with_suffix('.lock');before=set(lock.parent.iterdir())
        with lock.open('rb')as stream:
            fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaisesRegex(ValueError,'stop installed dispatcher'):
                with installed_recovery.locks(self.root.parents[2]):pass
        self.assertEqual(set(lock.parent.iterdir()),before)

    def test_typed_marker_cannot_lose_both_planning_files(self):
        self.produce();self.plan.unlink();self.reserved.unlink();self.refuses()

    def test_exact_classifier_rejects_other_names_and_nested_paths(self):
        self.produce();base='installed-sessions/'+self.root.name+'/selected-ledger-plans/'
        self.assertEqual(recovery.classify(base+self.plan.name),('file',retained.PLAN))
        self.assertEqual(recovery.classify(base+self.reserved.name),('file',retained.RESERVATION))
        for leaf in ('other.json','a'*64+'.txt','nested/'+self.plan.name):
            with self.assertRaises(recovery.RecoveryError):recovery.classify(base+leaf)
