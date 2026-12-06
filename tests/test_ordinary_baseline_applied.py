"""Baseline initial v2/report SQL joins; all engine observations SCRIPTED."""
# Scripted Python provider/RPC seam exercises the unchanged private body; the
# actual public process boundary has its own source/mechanism selectors.
import copy
import hashlib
import importlib
import time
import unittest
from unittest.mock import patch
import test_ordinary_baseline as fixture
import test_runtime_component_controls as wire


class OrdinaryBaselineApplied(unittest.TestCase):
    def setUp(self):
        f=fixture.OrdinaryBaseline('runTest');f.setUp();self.addCleanup(f.doCleanups)
        self.f=f;self.h=f.h;self.rc=f.rc;self.core=f.core;self.ledger=f.ledger;self.plan=f.plan
        self.module=importlib.import_module(f.module.__package__+'.ordinary_baseline_applied')
        selected=f.task
        if self._testMethodName=='test_original_verifier_distinct_role_and_session_accepts_without_inheriting_selected_controls':
            selected=next(t for t in self.plan['tasks'] if t['id']=='finding_verification')
        self.record=self.rc.strict_json(f.claim({**f.inputs,'task':selected['id']}).record_json)
        task=self.record['projection']['original_call']['task_input']['task']
        self.report={'complete':True,'checklist':[{'id':r['id'],'status':'completed','evidence':['source']} for r in task['checklist']],
            'findings':[],'blockers':[],'evidence':[{'id':'source','path':'AGENTS.md','sha256':hashlib.sha256((self.h.repo/'AGENTS.md').read_bytes()).hexdigest()}]}
        self.inputs={'plan':f.inputs['plan'],'claim':self.record['result']['claim'],'agent':'agent_'+'9'*32,'report':self.report,'round':0}
        self.proof=copy.deepcopy(self.h.proof)
        self.proof['current_run']['original_action'].update(workflow='workflows/native.yml',job_id='accept',step_id='accepted',attempt_id='accept-attempt')
        self.proof['helper_capture']['workflow']='workflows/native.yml'
        self.envelope=wire.envelope();self.envelope['context'].update(job_id='accept',step_id='accepted',attempt_id='accept-attempt')
        self.envelope['input']={'plan':f.inputs['plan'],'claim':self.inputs['claim'],'mode':'initial','round':0,'publication':'',
            'results':{'initial':{'status':'succeeded','output':{'agent':self.inputs['agent'],'report':self.report,'status':'succeeded',
                'error':'','failure_class':'','unsafe_failure_class':''}},'retry':{'status':'skipped','output':{}},'checklist':{'status':'skipped','output':{}}}}
        self.end=time.monotonic_ns()+8_000_000_000

    def request(self,phase='execute',checkpoint=None):
        value=copy.deepcopy(self.envelope);value['phase']=phase
        value['caller_deadline']={'version':1,'clock':'linux-clock-monotonic-v1','end_ns':self.end,
            'scope':{'phase':phase,'context':{k:v for k,v in value['context'].items() if k not in ('execution_fingerprint','credential_refs')},
                'runtime_owner':value['runtime_owner']}}
        if checkpoint is not None:value['checkpoint']={'result':checkpoint}
        return value

    def evidence(self):
        call=self.record['projection']['delivery_call'];schema=self.rc.strict_json(self.h.base_files['workflows/native.yml'][1])['schemas']['task-report']
        return {'version':2,'kind':'helper-native-dependency-v2','execution_authority':'none','current_run':copy.deepcopy(self.proof['current_run']),
            'coordinate':'workflows/native.yml/jobs/initial/steps/task','attempt_id':'native-attempt','selected_attempt_id':'native-attempt',
            'task_attempt_id':'original-message-owner','message_owner_attempt_id':'original-message-owner',
            'agent':self.inputs['agent'],'invocation_id':'original-message','operation_digest':'1'*64,'dispatch_input_digest':'2'*64,
            'definition_sha256':self.record['projection']['definition_sha256'],'definition_identity':'3'*64,'skill_identity':'','session_fingerprint':'4'*64,
            'delivery':{'model':'gpt-5.4','effort':'high','turns':8},'structured_sha256':hashlib.sha256(self.rc.go_json(self.report)).hexdigest(),
            **self.module.applied.delivery_digests(call,schema),'message':{'sequence':1,'generation':1,'status':'succeeded'},
            'worker':{'task_turns':8,'remaining_turns':7,'status':'idle'}}

    def rpc(self,descriptor,query,end):
        if query['operation']=='get_current_run':return copy.deepcopy(self.proof['current_run'])
        if query['operation']=='get_current_source_closure_v1':return copy.deepcopy(self.proof)
        self.assertEqual(query,{'operation':'get_current_native_dependency_v2'});return self.evidence()

    def accept(self,rpc=None):
        port=self.module.source.NativeAcceptPort.from_original_envelope(self.request())
        with patch.object(self.rc,'_rpc',side_effect=rpc or self.rpc):
            return self.module.accept(port,self.h.repo,self.ledger,self.plan,self.inputs,
                provider=self.f.f.f.provider,_actions_root=self.h.actions)

    def rows(self,t):return [dict(r) for r in self.ledger.db.execute('SELECT * FROM '+t+' ORDER BY rowid')]

    def test_baseline_original_result_and_same_record_reentry_preserve_all_controls(self):
        value=self.accept();self.assertTrue(self.rc.strict_json(value.result_json)['complete'])
        evidence=self.rc.strict_json(value.evidence_json)
        self.assertEqual(evidence['native']['delivery'],{'model':'gpt-5.4','effort':'high','turns':8})
        self.assertNotIn('native_control',self.record['projection']['original_call']['task_input']['task'])
        before={t:self.rows(t) for t in ('claims','operations','submissions','accepted_reports','reservations')}
        self.assertEqual(self.accept().evidence_json,value.evidence_json)
        self.assertEqual(before,{t:self.rows(t) for t in before})
        with self.assertRaises(ValueError):self.module.app.accept(self.h.repo,self.f.f.f.provider,self.ledger,self.plan,self.inputs)
        with self.assertRaises(ValueError):self.module.app.accept(self.h.repo,self.f.f.f.provider,self.ledger,self.plan,self.inputs,_ordinary_source={})

    def test_v2_source_coordinate_session_values_worker_and_digest_injuries_precede_accept_sql(self):
        for injury in ('coordinate','agent','effort','model','definition','prompt','input','output','report','remaining','message','skill','owner','source'):
            def rpc(descriptor,query,end):
                value=self.rpc(descriptor,query,end)
                if query['operation']=='get_current_native_dependency_v2':
                    if injury=='coordinate':value['coordinate']='workflows/native.yml/jobs/initial_'+'0'*20+'/steps/task'
                    elif injury=='agent':value['agent']='agent_'+'8'*32
                    elif injury in ('model','effort'):value['delivery'][injury]='foreign'
                    elif injury=='definition':value['definition_sha256']='0'*64
                    elif injury in ('prompt','input','output'):value[injury+'_sha256']='0'*64
                    elif injury=='report':value['structured_sha256']='0'*64
                    elif injury=='remaining':value['worker']['remaining_turns']=9
                    elif injury=='message':value['message_owner_attempt_id']='foreign'
                    elif injury=='skill':value['skill_identity']='1'*64
                    elif injury=='owner':value['current_run']['runtime_owner']['generation']+=1
                elif injury=='source' and query['operation']=='get_current_source_closure_v1':value['sources'][0]['data']=''
                return value
            with self.subTest(injury=injury),self.assertRaises(self.rc.RuntimeUnavailable):self.accept(rpc)
            self.assertEqual(self.rows('submissions'),[]);self.assertEqual(self.rows('accepted_reports'),[])
            self.assertEqual(self.rows('claims')[0]['state'],'claimed')

    def test_report_transaction_and_applied_receipt_rollback_together_after_owner_revoke(self):
        saved=[False];real=self.module._Intent.commit
        def commit(intent,*args):saved[0]=True;return real(intent,*args)
        def rpc(descriptor,query,end):
            value=self.rpc(descriptor,query,end)
            if saved[0] and query['operation']=='get_current_run':value['runtime_owner']['generation']+=1
            return value
        with patch.object(self.module._Intent,'commit',commit),self.assertRaises(self.rc.RuntimeUnavailable):self.accept(rpc)
        self.assertEqual(self.rows('accepted_reports'),[]);self.assertEqual(self.rows('submissions'),[])
        self.assertEqual(self.rows('claims')[0]['state'],'claimed')
        self.assertEqual([r['kind'] for r in self.rows('operations')],['ordinary-baseline-claim-v1'])
        self.assertTrue(self.rc.strict_json(self.accept().result_json)['complete'])

    def test_original_report_session_independence_guard_is_preserved(self):
        # A genuine original accepted session for another occurrence must still
        # reject this baseline reviewer, even if its direct v2 proof matches.
        with self.ledger.transaction():
            self.ledger.db.execute("INSERT INTO claims(id,task,fingerprint,state,assignment,agent) VALUES(?,?,?,?,?,?)",
                ('other-claim','other-task','other-fingerprint','complete',self.rows('claims')[0]['assignment'],self.inputs['agent']))
        with self.assertRaises(self.rc.RuntimeUnavailable):self.accept()
        self.assertEqual(self.rows('accepted_reports'),[])

    def test_original_direct_accept_atomic_outer_checkpoint_and_readonly_owner_recovery(self):
        import action
        import shutil
        for name,value in (('app',self.module.app),('Ledger',self.core.Ledger),('__file__',str(self.h.actions/'helpers/action.py'))):
            p=patch.object(action,name,value);p.start();self.addCleanup(p.stop)
        phase=['execute']
        def rpc(descriptor,query,end):
            value=self.rpc(descriptor,query,end)
            if query['operation']=='get_current_run':value['phase']=phase[0]
            else:value['current_run']['phase']=phase[0]
            return value
        def run(value='execute',checkpoint=None):
            phase[0]=value
            with patch.object(self.rc,'_rpc',side_effect=rpc):
                return action._handle('native_accept',self.request(value,checkpoint),self.h.repo,self.f.f.f.provider)
        ordinary_action=importlib.import_module(self.module.__package__+'.ordinary_action')
        real=ordinary_action.completed;observed=[]
        class LostResponse(RuntimeError):pass
        def lost(binding,output):
            value=real(binding,output);observed.append(value);raise LostResponse('joined baseline result lost after commit')
        with patch.object(ordinary_action,'completed',side_effect=lost),self.assertRaises(LostResponse):run()
        self.assertEqual(len(observed),1);result=observed[0]
        self.assertTrue(result['result']['output']['complete'])
        self.assertEqual([r['kind'] for r in self.rows('operations')],['ordinary-baseline-claim-v1','native_accept','ordinary-baseline-applied-v1'])
        before={t:self.rows(t) for t in ('claims','operations','submissions','accepted_reports','reservations')}
        self.envelope['runtime_owner']['generation']+=1;self.proof['current_run']['runtime_owner']=copy.deepcopy(self.envelope['runtime_owner'])
        shutil.rmtree(self.h.clean)
        transaction=self.core.Ledger.transaction
        def guard(ledger):
            if ledger.read_only:raise AssertionError('readonly opened transaction')
            return transaction(ledger)
        with patch.object(self.core.Ledger,'transaction',guard),patch.object(self.core,'artifact',side_effect=AssertionError('readonly wrote artifact')):
            self.assertEqual(run('reconcile')['result'],result['result'])
            self.assertTrue(run('validate_checkpoint',result['result'])['valid'])
        self.assertEqual(before,{t:self.rows(t) for t in before})

    def test_original_verifier_distinct_role_and_session_accepts_without_inheriting_selected_controls(self):
        self.assertEqual(self.record['projection']['base_role'],'verifier')
        value=self.accept();result=self.rc.strict_json(value.result_json)
        self.assertTrue(result['complete'])
        self.assertEqual(self.rows('accepted_reports')[0]['kind'],'verification')
        self.assertEqual(self.record['projection']['delivery_call'],self.record['projection']['original_call'])
        self.assertIsNone(self.record['projection']['requested_model'])

    def test_missing_original_claim_proof_cannot_be_repaired_by_applied_reentry(self):
        self.accept()
        with self.ledger.transaction():self.ledger.db.execute('DELETE FROM operations WHERE kind=?',(self.module.baseline._KIND,))
        before={t:self.rows(t) for t in ('claims','operations','submissions','accepted_reports','reservations')}
        with self.assertRaises(self.rc.RuntimeUnavailable):self.accept()
        self.assertEqual(before,{t:self.rows(t) for t in before})

    def test_foreign_claim_change_after_v2_observation_refuses_original_accept_transaction(self):
        changed=[False]
        def rpc(descriptor,query,end):
            result=self.rpc(descriptor,query,end)
            if query['operation']=='get_current_native_dependency_v2' and not changed[0]:
                changed[0]=True
                with self.ledger.transaction():self.ledger.db.execute("UPDATE claims SET state='superseded' WHERE id=?",(self.inputs['claim'],))
            return result
        with self.assertRaises(self.rc.RuntimeUnavailable):self.accept(rpc)
        self.assertEqual(self.rows('claims')[0]['state'],'superseded')
        self.assertEqual(self.rows('submissions'),[]);self.assertEqual(self.rows('accepted_reports'),[])
