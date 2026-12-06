"""Original SQL baseline permit; engine observations are scripted only."""
# Scripted Python provider/RPC seam exercises the unchanged private body; the
# actual public process boundary has its own source/mechanism selectors.
import copy
import hashlib
import importlib
import shutil
import unittest
from unittest.mock import patch
import test_ordinary_claim as fixture


class OrdinaryBaseline(unittest.TestCase):
    def setUp(self):
        f=fixture.OrdinaryClaim('runTest');f.setUp();self.addCleanup(f.doCleanups)
        self.f=f;self.h=f.f.f;self.rc=f.rc;self.core=f.core;self.ledger=f.ledger;self.plan=f.plan
        self.module=importlib.import_module(f.module.__package__+'.ordinary_baseline')
        reviews=[t for t in self.plan['tasks'] if t['kind']=='review']
        self.task=next(t for t in reviews if 'agent' not in t)
        self.inputs={**f.inputs,'task':self.task['id']}

    def rpc(self,descriptor,query,end):
        if query['operation']!='inspect_component_controls_v1':return self.f.f.rpc(descriptor,query,end)
        inputs=query['component']['inputs'];raw=self.h.base_files['workflows/agents/'+inputs['definition']+'.yaml'][1]
        contract=self.rc.strict_json(self.h.base_files['workflows/helpers/prfix/native_control_contract.json'][1])
        return {'version':1,'kind':'helper-component-controls-v1','execution_authority':'none','task_payload':'not_validated',
            'current_run':copy.deepcopy(self.h.proof['current_run']),
            'coordinate':query['component']['workflow']+'/jobs/initial/steps/1',
            'component_file_sha256':contract['native_sha256'],'inputs_digest':self.rc._digest(self.rc._QUERY_DOMAIN,self.rc.go_json(inputs)),
            'controls':{'status':'controls_admitted','definition_sha256':hashlib.sha256(raw).hexdigest(),
                'definition_digest':self.rc.definition_digest(raw),'output_digest':self.rc.output_digest({'format':'json','schema':contract['output_contract']}),
                'selected_role':'coder','selected_runtime':'fixture-runtime@1',
                'effective_controls':{'model':'gpt-5.4','effort':'high','native_tools':['read'],'broker_grants':[],
                    'turns':inputs['turns'],'turn_ceiling':16,'formatting_tool':True},
                'scoped':{'version':1,'status':'admitted','skill_status':'none','identity':'6'*64,'runtime_identity':'7'*64,'workspace_identity':'8'*64}}}

    def claim(self,inputs=None,rpc=None,port=None):
        with patch.object(self.rc,'_rpc',side_effect=rpc or self.rpc):
            return self.module.claim(port or self.h.port(operation='claim'),self.h.repo,self.h.request,self.h.controls,
                self.ledger,self.plan,inputs or self.inputs,provider=self.f.f.provider,_actions_root=self.h.actions)

    def rows(self,t):return [dict(r) for r in self.ledger.db.execute('SELECT * FROM '+t+' ORDER BY rowid')]

    def test_original_sibling_and_verifier_keep_none_full_assignment_and_definition(self):
        for task in (self.task,next(t for t in self.plan['tasks'] if t['id']=='finding_verification')):
            port=self.h.port(operation='claim');port._context['operation_key']+='-'+task['id']
            inputs={**self.inputs,'task':task['id'],'_operation':self.core.digest([self.plan['logical_run'],'claim',port._context['operation_key']])}
            value=self.claim(inputs,port=port);record=self.rc.strict_json(value.record_json)
            self.assertNotIn('agent',task);self.assertNotIn('native_control',task)
            self.assertEqual(record['projection']['original_call'],record['projection']['delivery_call'])
            self.assertEqual(record['result']['definition'],task['definition'])
            self.assertEqual(record['result']['task_input']['task'],task)
            self.assertEqual(record['inspection']['controls']['effective_controls']['effort'],'high')
            self.assertEqual(record['projection']['prospective_component']['job'],'initial')
            self.assertEqual(record['result']['task_input'],self.core.read_artifact(self.h.repo,self.rows('claims')[-1]['assignment']))
        self.assertEqual(sum(r['amount'] for r in self.rows('reservations')),1)
        self.assertEqual(len(self.rows('claims')),2)
        with self.assertRaises(ValueError):self.module.app.prepare_claim(self.h.repo,self.f.f.provider,self.ledger,self.plan,self.inputs)
        with self.assertRaises(ValueError):self.module.app.prepare_claim(self.h.repo,self.f.f.provider,self.ledger,self.plan,self.inputs,_ordinary_source={})

    def test_reentry_restored_owner_and_removed_source_keep_original_receipt_budget_and_end(self):
        port=self.h.port(operation='claim');value=self.claim(port=port)
        old={t:self.rows(t) for t in ('operations','claims','review_rounds','reservations')}
        shutil.rmtree(self.h.clean)
        recovered=self.h.port(operation='claim');recovered._caller_end_ns=port._caller_end_ns
        recovered._owner={**recovered._owner,'generation':recovered._owner['generation']+1}
        self.h.proof['current_run']['runtime_owner']=copy.deepcopy(recovered._owner)
        replay=self.claim(port=recovered)
        self.assertTrue(replay.reentry);self.assertEqual(replay.record_json,value.record_json)
        self.assertEqual(old,{t:self.rows(t) for t in old})

    def test_source_compiler_task_owner_model_role_and_deadline_injuries_precede_reserve(self):
        for injury in ('controlled','rehashed-plan','role','effort','source','owner','expired'):
            inputs=copy.deepcopy(self.inputs);original=self.plan
            if injury=='controlled':inputs['task']=self.f.inputs['task']
            elif injury=='rehashed-plan':
                self.plan=copy.deepcopy(self.plan);self.plan['tasks'][-1]['assignment']+=' foreign'
                inputs['plan']=self.core.artifact(self.h.repo,self.plan)
            port=self.h.port(operation='claim')
            if injury=='expired':port._caller_end_ns=1
            def rpc(descriptor,query,end):
                value=self.rpc(descriptor,query,end)
                if query['operation']=='inspect_component_controls_v1':
                    if injury=='role':value['controls']['selected_role']='foreign'
                    elif injury=='effort':value['controls']['effective_controls']['effort']='low'
                    elif injury=='owner':value['current_run']['runtime_owner']['generation']+=1
                elif injury=='source' and query['operation']=='get_current_source_closure_v1':value['sources'][0]['data']=''
                return value
            try:
                with self.subTest(injury=injury),self.assertRaises(self.rc.RuntimeUnavailable):self.claim(inputs,rpc,port)
            finally:self.plan=original
            self.assertEqual(self.rows('claims'),[]);self.assertEqual(self.rows('reservations'),[])

    def test_final_owner_change_rolls_back_claim_receipt_but_retains_original_reservation(self):
        original=self.module._Intent._save
        # Revoke after the inner receipt INSERT while its original claim tx is open.
        def finish(context):
            if context.port is port and context.port._context['operation_key']==port._context['operation_key'] and inserted[0]:
                raise self.rc.RuntimeUnavailable('revoked')
            return real_finish(context)
        inserted=[False];real_finish=self.module.ordinary_inputs.OrdinaryInputContext.finish
        def save_before_finish(intent,result):
            inserted[0]=True
            return original(intent,result)
        port=self.h.port(operation='claim')
        with patch.object(self.module._Intent,'_save',save_before_finish),patch.object(self.module.ordinary_inputs.OrdinaryInputContext,'finish',finish),self.assertRaises(self.rc.RuntimeUnavailable):self.claim(port=port)
        self.assertEqual(self.rows('claims'),[]);self.assertEqual(self.rows('operations'),[])
        reservations=self.rows('reservations');self.assertEqual(len(reservations),1)
        self.claim();self.assertEqual(self.rows('reservations'),reservations)

    def test_missing_or_rehashed_receipt_cannot_repair_or_change_original_delivery(self):
        self.claim();operation=self.rows('operations')[0];record=self.core.read_artifact(self.h.repo,operation['result'])
        for injury in ('result','definition','inspection','source','missing'):
            changed=copy.deepcopy(record)
            if injury=='result':changed['result']['prompt']+=' foreign'
            elif injury=='definition':changed['projection']['delivery_call']['definition']='verifier'
            elif injury=='inspection':changed['inspection']['controls']['effective_controls']['model']='foreign'
            elif injury=='source':changed['source']['authenticated_source']['capture_identity']='0'*64
            with self.ledger.transaction():
                if injury=='missing':self.ledger.db.execute('DELETE FROM operations WHERE id=?',(operation['id'],))
                else:self.ledger.db.execute('UPDATE operations SET result=? WHERE id=?',(self.core.artifact(self.h.repo,changed),operation['id']))
            before={t:self.rows(t) for t in ('claims','reservations','review_rounds')}
            try:
                with self.subTest(injury=injury),self.assertRaises(self.rc.RuntimeUnavailable):self.claim()
            finally:
                with self.ledger.transaction():
                    self.ledger.db.execute('INSERT OR REPLACE INTO operations(id,kind,input,state,result) VALUES(?,?,?,?,?)',tuple(operation.values()))
            self.assertEqual(before,{t:self.rows(t) for t in before})

    def test_original_completed_cache_delivery_unchanged_without_new_review_reservation(self):
        original=self.rc.strict_json(self.claim().record_json);key=original['result']['claim']
        report={'complete':True,'checklist':[{'id':r['id'],'status':'completed','evidence':['source']}
            for r in self.task['checklist']],'findings':[],'blockers':[],
            'evidence':[{'id':'source','path':'AGENTS.md','sha256':hashlib.sha256((self.h.repo/'AGENTS.md').read_bytes()).hexdigest()}]}
        # Only assemble original completed SQL for this cache-only pure test;
        # the separate applied producer tests the derived acceptance permit.
        with patch.object(self.module.native_controls,'inspection_only',return_value=False):
            accepted=self.module.app.accept(self.h.repo,self.f.f.provider,self.ledger,self.plan,
                {'claim':key,'agent':'agent_'+'9'*32,'report':report,'round':0})
        self.assertTrue(accepted['complete'])
        before={t:self.rows(t) for t in ('claims','reservations','review_rounds','accepted_reports','submissions')}
        port=self.h.port(operation='claim');port._context['operation_key']='second-original-cache-lookup'
        inputs={**self.inputs,'_operation':self.core.digest([self.plan['logical_run'],'claim',port._context['operation_key']])}
        value=self.claim(inputs,port=port);record=self.rc.strict_json(value.record_json)
        self.assertEqual(record['result'],{'claim':key,'invoke':False,'complete':True,'definition':'reviewer',
            'prompt':'','task_input':{},'report':self.rows('claims')[0]['report']})
        self.assertEqual(before,{t:self.rows(t) for t in before})
        self.assertEqual(self.claim(inputs,port=port).record_json,value.record_json)
        # Pure fixture feeds the original report SQL directly. This test is
        # cache semantics proof only, never genuine baseline native evidence.

    def test_baseline_selected_scope_flags_cannot_grant_source_permit(self):
        original=self.plan;changed=copy.deepcopy(original)
        controlled=next(t for t in changed['tasks'] if 'agent' in t)
        controlled.pop('agent');controlled.pop('native_control')
        self.plan=changed;inputs={**self.inputs,'task':controlled['id'],'plan':self.core.artifact(self.h.repo,changed)}
        with self.assertRaises(self.rc.RuntimeUnavailable):self.claim(inputs)
        self.assertEqual(self.rows('claims'),[]);self.assertEqual(self.rows('reservations'),[])

    def test_original_action_outer_checkpoint_is_atomic_and_readonly_restorable(self):
        import action
        import test_runtime_component_controls as wire
        import time
        from pathlib import Path
        envelope=wire.envelope();envelope['input']={'operation':'claim','payload':{
            'plan':self.inputs['plan'],'task':self.task['id'],'turns':self.plan['turns'],'cycle':1,'publication':''}}
        end=time.monotonic_ns()+8_000_000_000
        for name,value in (('app',self.module.app),('Ledger',self.core.Ledger),('__file__',str(self.h.actions/'helpers/action.py'))):
            p=patch.object(action,name,value);p.start();self.addCleanup(p.stop)
        def run(phase='execute',checkpoint=None):
            value=copy.deepcopy(envelope);value['phase']=phase
            value['caller_deadline']={'version':1,'clock':'linux-clock-monotonic-v1','end_ns':end,
                'scope':{'phase':phase,'context':{k:v for k,v in value['context'].items() if k not in ('execution_fingerprint','credential_refs')},
                    'runtime_owner':copy.deepcopy(value['runtime_owner'])}}
            if checkpoint is not None:value['checkpoint']={'result':checkpoint}
            def rpc(descriptor,query,deadline):
                result=self.rpc(descriptor,query,deadline)
                if query['operation']=='get_current_run':result['phase']=phase
                elif 'current_run' in result:result['current_run']['phase']=phase
                return result
            with patch.object(self.rc,'_rpc',side_effect=rpc):return action._handle('invoke',value,self.h.repo,self.f.f.provider)
        completed=run();self.assertTrue(completed['result']['output']['invoke'])
        self.assertEqual([(r['kind'],r['state']) for r in self.rows('operations')],[('claim','complete'),('ordinary-baseline-claim-v1','complete')])
        before={t:self.rows(t) for t in ('claims','operations','reservations','review_rounds')}
        shutil.rmtree(self.h.clean)
        envelope['runtime_owner']['generation']+=1
        self.h.proof['current_run']['runtime_owner']=copy.deepcopy(envelope['runtime_owner'])
        transaction=self.core.Ledger.transaction
        def guard(ledger):
            if ledger.read_only:raise AssertionError('read-only baseline replay opened transaction')
            return transaction(ledger)
        with patch.object(self.core.Ledger,'transaction',guard),patch.object(self.core,'artifact',side_effect=AssertionError('read-only replay wrote artifact')):
            self.assertEqual(run('reconcile')['result'],completed['result'])
            self.assertTrue(run('validate_checkpoint',completed['result'])['valid'])
        self.assertEqual(before,{t:self.rows(t) for t in before})
