"""Actual original U0 journals/SQL, SCRIPTED engine and supplied SOURCE carrier."""
import ast
import copy
import hashlib
import importlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import threading
import time
import unittest
from contextlib import closing
from unittest.mock import patch

from cf_workflows import acceptance, admission, component_controls, semantic, recovery
from cf_workflows import installed_selected_state as state, retained_selected_result as legacy
from cf_workflows import retained_original_ledger_result as reader
from cf_workflows.installed_selected_semantics import SelectedSemanticTransport
from cf_workflows.installed_semantics import SemanticTransport
from cf_workflows.validator_binding import BindingError
import test_retained_sdk_epoch as epoch
import test_selected_original_ledger_inputs as original

FIXTURE = Path(__file__).parent/'fixtures/retained_original_ledger_result'


class TypedOriginalLedger(unittest.TestCase):
    def setUp(self):
        self.f=original.OriginalLedger('runTest');self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.acc=acceptance;self.sem=semantic
        self.claim=importlib.import_module('cf_workflows.selected_claim_inputs')
        self.dk=importlib.import_module('cf_workflows.dk_pr_fix')
        self.end=time.clock_gettime_ns(time.CLOCK_MONOTONIC)+15_000_000_000
        self.carrier=None;self.proof=None

    def producer(self,name,*,model='gpt-5.4'):
        f=self.f;base,args=f.producer(name,model=model)
        port=(epoch.Original332Port if self.sem is not semantic else epoch.OriginalPort)(f.install,f.repo)
        root=f.ledger.path.parent/'installed-sessions'/admission.digest({
            'workspace':str(f.repo),'request_id':name,'skill':'dk-pr-fix'})
        root.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.assertEqual(root.stat().st_mode&0o777,0o700)
        return self.claim.SelectedClaimTransport(copy.deepcopy(base.context),port,roots=f.roots,
            install=f.install,retained_root=root),args

    def configure(self,old=True):
        f=self.f
        if old:
            self.sem,_=epoch.original_modules(self)
            self.claim=importlib.import_module(self.sem.__package__+'.selected_claim_inputs')
            self.dk=importlib.import_module(self.sem.__package__+'.dk_pr_fix')
            self.acc=importlib.import_module(self.sem.__package__+'.acceptance')
            f.ledger.close();f.ledger=self.acc.Ledger(f.ledger.path,create=False);self.addCleanup(f.ledger.close)
        f.transport,f.arguments=self.producer('typed-original')

    def preflight(self,transport=None,args=None,ledger=None):
        f=self.f
        return self.dk.preflight(**(args or f.arguments),repository=f.repo,install=f.install,
            transport=transport or f.transport,ledger=ledger or f.ledger,
            roots={k:v for k,v in f.roots.items() if k not in ('repository',self.dk.INSTALL_ROOT)},home=f.base/'home')

    def produce(self,*,old=True,lost=False,race=False,commit_lost=False):
        self.configure(old);f=self.f
        captured={};planner=self.sem.acceptance.plan;accept=self.acc.Ledger.accept;calls=[]
        if race:
            earlier,args=self.producer('earlier',model='gpt-5.4')
            self.assertEqual(self.preflight(earlier,args)['preflight'],'admitted')
            f.transport,f.arguments=self.producer('typed-original',model='gpt-5.4-mini')
            writer,args=self.producer('concurrent-prior',model='gpt-5.4-mini')
        def plan(admitted,ledger):
            result=planner(admitted,ledger)
            if ledger is f.ledger:
                calls.append(True)
                if race and len(calls)==2:
                    captured['original']=copy.deepcopy(result);errors=[]
                    def writing():
                        other=self.acc.Ledger(ledger.path,create=False)
                        try:self.assertEqual(self.preflight(writer,args,other)['preflight'],'admitted')
                        except BaseException as error:errors.append(error)
                        finally:other.close()
                    thread=threading.Thread(target=writing);thread.start();thread.join(5)
                    self.assertFalse(thread.is_alive())
                    if errors:raise errors[0]
                    captured['later']=planner(admitted,ledger)
                    self.assertNotEqual(result['invalidated'],captured['later']['invalidated'])
            return result
        def committing(ledger,*args,**kwargs):
            result=accept(ledger,*args,**kwargs)
            if ledger is f.ledger and commit_lost:raise OSError('original typed acceptance ACK lost AFTER commit')
            return result
        f.transport.engine.lost=lost
        with patch.object(self.sem.acceptance,'plan',side_effect=plan),patch.object(self.acc.Ledger,'accept',committing):
            if commit_lost:
                with self.assertRaisesRegex(OSError,'AFTER commit'):self.preflight()
            else:
                value=self.preflight();self.assertEqual(value['preflight'],'waiting' if lost else 'admitted',value)
        if not lost:self.proof=f.transport._original_ledger_inputs().document()
        if race:
            self.assertEqual(calls,[True,True]);self.assertEqual(self.proof['planning']['split'],captured['original'])
            self.assertNotEqual(self.proof['planning']['split']['invalidated'],captured['later']['invalidated'])
        f.ledger.path.chmod(0o600);f.ledger.path.parent.chmod(0o700);self.reopen()
        return self.proof

    def reopen(self):
        f=self.f;context=copy.deepcopy(f.transport.context)
        context.update(package_digest=context['scope']['original_digest'],host_digest=context['scope']['host_digest'])
        self.carrier={'version':1,'clock':'linux-clock-monotonic-v1','end_ns':self.end,'scope':copy.deepcopy(context['scope'])}
        context['caller_deadline']=copy.deepcopy(self.carrier)
        self.transport=SelectedSemanticTransport(context,f.transport.engine,roots=f.roots,install=f.install,
            retained_root=f.transport.retained_root)

    def snapshot(self):
        f=self.f
        files={str(p.relative_to(f.transport.retained_root)):p.read_bytes()
            for p in f.transport.retained_root.rglob('*') if p.is_file()}
        rows={name:[tuple(row) for row in f.ledger.db.execute('SELECT * FROM '+name+' ORDER BY 1')]
            for(name,)in f.ledger.db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")}
        return files,rows

    def retained_snapshot(self,home):
        # Backup retains classified data, not transient locks or SQLite headers.
        found=recovery._collect(home);files={};stores={}
        for relative in sorted(found['files']):
            path=found['paths'][relative]
            files[relative]=(path.read_bytes(),path.stat().st_mode&0o777)
        for relative in sorted(found['stores']):
            path=found['paths'][relative]
            with closing(sqlite3.connect(path.absolute().as_uri()+'?mode=ro',uri=True))as database:
                schema=list(database.execute('SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name'))
                rows={name:list(database.execute('SELECT * FROM "'+name.replace('"','""')+'" ORDER BY rowid'))
                    for(kind,name,_,_)in schema if kind=='table'}
                stores[relative]={'mode':path.stat().st_mode&0o777,'schema':schema,'rows':rows}
        return files,stores

    def observe(self):
        f=self.f;before=self.snapshot();starts=len(f.transport.engine.started)
        try:
            with patch.object(admission,'_finish',side_effect=AssertionError('historical admission forbidden')), \
                 patch.object(SemanticTransport,'_send',side_effect=AssertionError('historical send forbidden')), \
                 patch.object(acceptance,'plan',side_effect=AssertionError('historical replan forbidden')), \
                 patch.object(self.acc,'plan',side_effect=AssertionError('historical original replan forbidden')), \
                 patch.object(acceptance.Ledger,'accept',side_effect=AssertionError('historical acceptance forbidden')), \
                 patch.object(self.acc.Ledger,'accept',side_effect=AssertionError('historical original acceptance forbidden')), \
                 patch.object(f.transport.engine,'start_session',side_effect=AssertionError('historical start forbidden')), \
                 patch.object(f.transport.engine,'inspect_plan',side_effect=AssertionError('historical configure forbidden')), \
                 patch.object(f.transport.engine,'inspect_plan_pure_v1',side_effect=AssertionError('historical inspect forbidden')):
                value=reader.observe(self.transport).document()
        finally:
            self.assertEqual(self.snapshot(),before);self.assertEqual(len(f.transport.engine.started),starts)
        self.assertEqual(value['execution_authority'],'none');self.assertEqual(value['claim_authority'],'not_granted')
        self.assertEqual(value['current_reuse_authority'],'not_granted')
        self.assertEqual(value['response_acknowledgement'],'not_attested')
        self.assertEqual(self.transport.caller_end_ns(),self.end)
        self.assertIsNone(self.transport._selected_structural)
        return value

    def plan_paths(self):
        [path]=(self.f.transport.retained_root/'selected-ledger-plans').glob('*.json')
        return path,path.with_suffix('.reserved')

    def rehash_plan(self,change):
        path,reserved=self.plan_paths();value=admission.load_json(path.read_bytes());change(value)
        value['key']=admission.digest({k:v for k,v in value.items()if k!='key'})
        path.chmod(0o600);path.write_bytes(admission.canonical(value));reserved.chmod(0o600)
        reserved.write_bytes(admission.canonical({'key':value['key']}))
        self.assertEqual(admission.load_json(path.read_bytes()),value)
        return value

    def test_current334_original_typed_u0_is_historical_only(self):
        proof=self.produce(old=False);value=self.observe()
        self.assertEqual(value['status'],'committed');self.assertEqual(value['original']['planning'],proof['planning'])
        self.assertEqual(value['committed'],proof['semantic']['committed'])
        self.assertEqual(value['result']['policy']['grant']['profile'],semantic.VALIDATOR_POLICY_PROFILE)
        self.assertNotIn('usage',value['result'])

    def test_original332_original_typed_u0_is_historical_only(self):
        proof=self.produce();value=self.observe()
        self.assertEqual(value['status'],'committed');self.assertEqual(value['original']['planning'],proof['planning'])
        self.assertEqual(value['committed'],proof['semantic']['committed'])
        self.assertEqual(value['result']['policy']['grant']['profile'],'claude-sdk@0.3.332/native-task-read-only-v1')
        self.assertEqual(semantic.VALIDATOR_POLICY_PROFILE,'claude-sdk@0.3.334/native-task-read-only-v1')

    def test_original332_real_prior_version_race_keeps_captured_invalidated(self):
        proof=self.produce(race=True);value=self.observe()
        self.assertEqual(value['original']['planning']['split']['invalidated'],proof['planning']['split']['invalidated'])
        self.assertEqual(value['status'],'committed')

    def test_original332_postcommit_lost_ack_keeps_captured_invalidated(self):
        proof=self.produce(race=True,commit_lost=True);value=self.observe()
        self.assertEqual(value['original']['planning'],proof['planning']);self.assertEqual(value['status'],'committed')
        self.assertEqual(value['response_acknowledgement'],'not_attested')

    def test_original332_start_ack_loss_is_unknown_without_slot_repair(self):
        self.produce(lost=True);value=self.observe()
        self.assertEqual(value['reason'],'native-result-without-application');self.assertIsNone(value['committed'])
        self.assertIsNone(value['original']['slot']['run_id']);self.assertEqual(value['run']['run_id'],'original-1')

    def test_original332_full_suite_loss_restore_keeps_bytes_budgets_and_unknown(self):
        self.produce();f=self.f;first=self.observe()
        from cf_workflows import dk_pr_fix
        import dk_pr_fix as helper_paths
        from prfix.core import Ledger,state_directory
        home=f.transport.retained_root.parents[2];namespace=dk_pr_fix.state_namespace(home,f.repo)
        namespace.mkdir(parents=True,exist_ok=True)
        with patch.dict(os.environ,{'CF_WORKFLOWS_STATE':str(namespace)}):
            state_directory(f.repo,create=True)
            with Ledger(f.repo,'typed-original-budget',f.request['pr']) as budget:
                self.assertEqual(budget.reserve('review_cycles','original',1),1)
                self.assertEqual(budget.deadline('original',120,start=100),220)
        before=self.retained_snapshot(home)
        backup=f.base/'typed-original-backup';recovery.backup(home,backup);recovery.verify(backup)
        f.ledger.close();shutil.rmtree(home);recovery.restore(backup,home)
        f.ledger=self.acc.Ledger(f.ledger.path,create=False);self.addCleanup(f.ledger.close)
        self.reopen();self.assertEqual(self.retained_snapshot(home),before);after=self.observe()
        self.assertEqual(after['committed'],first['committed'])
        self.assertEqual({k:v for k,v in after['original'].items()if k!='index_identity'},
            {k:v for k,v in first['original'].items()if k!='index_identity'})
        self.assertEqual(tuple(after['original']['index_identity']),
            legacy._private_file(self.transport.retained_root/'semantic/sessions.sqlite3'))
        with patch.dict(os.environ,{'CF_WORKFLOWS_STATE':str(namespace)}):
            with Ledger(f.repo,'typed-original-budget',f.request['pr']) as budget:
                self.assertEqual(budget.reserve('review_cycles','original',999),1)
                self.assertEqual(budget.deadline('original',86400,start=999),220)

    def test_actual_two_file_rehash_refuses_before_lookup(self):
        self.produce();port=self.f.transport.engine;original_rows=self.snapshot()[1]
        self.rehash_plan(lambda v:v['split']['invalidated'].update({'skill:lint-skill':['content']}))
        with self.assertRaises(BindingError):self.observe()
        self.assertEqual(port.looked,[]);self.assertEqual(self.snapshot()[1],original_rows)

    def rewrite_input(self,change,*,configured=None):
        t=self.f.transport;_,index=t._index();saved=t._load_index(index)
        [slot]=saved['slots'];session=copy.deepcopy(slot['session']);change(session['intent']['inputs'])
        bare={k:v for k,v in session.items()if k not in ('expected_identity','expected_pure_identity')}
        scope=session['intent']['scope']
        report_scope={'original_package_digest':scope['original_digest'],
            'derived_package_digest':session['intent']['derived_digest'],'host_digest':scope['host_digest'],
            'request_digest':scope['request_digest'],'workspace_digest':hashlib.sha256(scope['workspace'].encode()).hexdigest()}
        report,binding=t._inspect_semantic(bare,report_scope)
        session['expected_pure_identity']=report['identity']
        if configured is not None:session['expected_identity']=configured
        slot['session']=session;t._write_index(index,saved)
        [path]=(t.retained_root/'selected-semantic').glob('*.json')
        receipt=state.read(t.retained_root,path.relative_to(t.retained_root).as_posix())
        receipt.update(session={k:v for k,v in session.items()if k!='expected_identity'},
            pure_report=report,binding=binding,
            inputs_digest=component_controls.digest(session['intent']['inputs'],'dispatcher-pure-v1'))
        path.chmod(0o600);path.write_bytes(admission.canonical(receipt))
        self.assertEqual(t._load_index(index)['slots'][0]['session'],session)
        self.assertEqual(admission.load_json(path.read_bytes()),receipt)

    def test_stronger_actual_slot_receipt_input_rehash_cannot_borrow_result(self):
        self.produce();port=self.f.transport.engine;before_rows=self.snapshot()[1]
        value=self.rehash_plan(lambda v:v['split']['invalidated'].update({'skill:lint-skill':['content']}))
        self.rewrite_input(lambda inputs:inputs['input']['original_assessment'].update(planning_key=value['key']),
            configured='e'*64)
        result=self.observe();self.assertEqual(result['status'],'unknown');self.assertEqual(result['reason'],'lookup-BindingError')
        self.assertEqual(self.snapshot()[1],before_rows);self.assertEqual(len(port.started),1)

    def test_rehashed_float_marker_version_refuses_before_lookup(self):
        self.produce();self.rewrite_input(lambda inputs:inputs['input']['original_assessment'].update(version=2.0))
        with self.assertRaises(BindingError):self.observe()
        self.assertEqual(self.f.transport.engine.looked,[])

    def test_rehashed_extra_marker_field_refuses_before_lookup(self):
        self.produce();self.rewrite_input(lambda inputs:inputs['input']['original_assessment'].update(extra=True))
        with self.assertRaises((BindingError,ValueError)):self.observe()
        self.assertEqual(self.f.transport.engine.looked,[])

    def test_missing_planning_half_is_never_recreated(self):
        self.produce();path,reserved=self.plan_paths();reserved.unlink()
        with self.assertRaises((BindingError,OSError,ValueError)):self.observe()
        self.assertFalse(reserved.exists());self.assertTrue(path.exists())

    def test_wrong_original_planning_task_or_units_refuses(self):
        self.produce();self.rehash_plan(lambda v:v['assignment'].update(publication=True))
        with self.assertRaises(BindingError):self.observe()
        self.assertEqual(self.f.transport.engine.looked,[])

    def test_old_v1_and_typed_readers_remain_disjoint(self):
        self.produce()
        with self.assertRaises(BindingError):legacy.observe(self.transport)
        from test_retained_selected_result import HistoricalResult
        fixture=HistoricalResult('runTest');fixture.setUp();self.addCleanup(fixture.doCleanups);fixture.produce()
        self.assertEqual(fixture.observe()['status'],'committed')
        with self.assertRaises((BindingError,OSError,ValueError)):reader.observe(fixture.transport)

    def test_absent_original_typed_session_stays_unknown(self):
        self.produce();self.f.transport.engine.found=False
        self.assertEqual(self.observe()['reason'],'original-session-absent')

    def test_pending_original_typed_result_stays_unknown(self):
        self.produce();port=self.f.transport.engine;get=port.session_result
        def pending(**kwargs):
            result=get(**kwargs);result['ready']=False;result['session']['status']='running';return result
        with patch.object(port,'session_result',side_effect=pending):self.assertEqual(self.observe()['reason'],'original-result-pending')

    def test_foreign_build_or_source_is_not_migrated(self):
        self.produce();port=self.f.transport.engine
        with patch.object(port,'lookup_session',side_effect=BindingError('foreign Build/source')):
            self.assertEqual(self.observe()['reason'],'lookup-BindingError')
        with patch.object(port,'session_result',side_effect=BindingError('foreign source')):
            self.assertEqual(self.observe()['reason'],'result-BindingError')

    def test_changed_result_policy_or_attempt_refuses(self):
        self.produce();port=self.f.transport.engine;get=port.session_result
        def changed(**kwargs):
            result=get(**kwargs);result['policy']['grant']['profile']=semantic.VALIDATOR_POLICY_PROFILE;return result
        with patch.object(port,'session_result',side_effect=changed),self.assertRaises(BindingError):self.observe()

    def test_corrupt_or_partial_committed_rows_refuse(self):
        self.produce();self.f.ledger.db.execute("UPDATE assessments SET units='[]'")
        with self.assertRaises(BindingError):self.observe()

    def test_changed_original_scope_source_or_request_refuses(self):
        self.produce();path=Path(self.f.transport._selected_target['root'])/'workflows/native.yml'
        raw=path.read_bytes()+b'\n# actual source injury\n';path.chmod(0o600);path.write_bytes(raw)
        self.assertEqual(path.read_bytes(),raw)
        with self.assertRaises((BindingError,ValueError)):self.observe()
        self.assertEqual(self.f.transport.engine.looked,[])

    def test_original_end_expiry_during_lookup_or_final_planning_cannot_seal(self):
        self.produce();get=reader.planning._planning;calls=[]
        def expired(*args,**kwargs):
            result=get(*args,**kwargs);calls.append(True)
            if len(calls)==2:self.transport._caller_deadline['end_ns']=1
            return result
        with patch.object(reader.planning,'_planning',side_effect=expired),self.assertRaises(admission.AdmissionError):self.observe()
        self.assertEqual(calls,[True,True]);self.assertEqual(len(self.f.transport.engine.started),1)

    def test_old_u0_v3_and_new_typed_seals_are_not_interchangeable(self):
        self.produce();value=self.observe()
        from cf_workflows import selected_semantic_ledger as u0
        with self.assertRaises(BindingError):reader.HistoricalOriginalLedgerResult(self.proof)
        with self.assertRaises(BindingError):u0.OriginalLedgerInputs(value)
        with self.assertRaises(BindingError):reader._OriginalView(value)
        self.assertNotIn('original_outcome',value);self.assertNotIn('projection',value)

    def test_original_reader_factor_inverse_is_complete(self):
        raw=(FIXTURE/'retained_selected_result_bb.py.txt').read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),'664cffefc73f40029897c6637d8696a49c7724f60b6b2d4f50ca689b0f36c520')
        old=ast.parse(raw);new=ast.parse(Path(legacy.__file__).read_bytes())
        funcs=lambda t:{n.name:n for n in t.body if isinstance(n,ast.FunctionDef)}
        a,b=funcs(old),funcs(new)
        load=copy.deepcopy(b['_load']);prefix=copy.deepcopy(b['_source_facts'])
        self.assertEqual(ast.unparse(prefix.body[-1]),'return (saved, slot, receipt, binding, units, task, path, identity, expected, request)')
        self.assertEqual(ast.unparse(load.body[1]),"session = slot['session']")
        load.body=prefix.body[:-1]+load.body[2:]
        self.assertEqual(ast.dump(load),ast.dump(a['_load']))
        committed=copy.deepcopy(b['_committed']);rows=copy.deepcopy(b['_committed_rows'])
        class Units(ast.NodeTransformer):
            def visit_Name(self,node):
                if node.id=='units':return ast.parse("view.facts['units']",mode='eval').body
                return node
        committed.body=committed.body[:-1]+[Units().visit(n) for n in rows.body]
        self.assertEqual(ast.dump(committed),ast.dump(a['_committed']))
        new.body=[load if isinstance(n,ast.FunctionDef) and n.name=='_load' else committed if isinstance(n,ast.FunctionDef) and n.name=='_committed' else n for n in new.body
            if not isinstance(n,ast.FunctionDef) or n.name not in ('_source_facts','_committed_rows')]
        self.assertEqual(ast.dump(old),ast.dump(new))
