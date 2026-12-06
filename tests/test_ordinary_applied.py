"""Original application acceptance SQL; engine socket evidence is scripted."""
import copy
import hashlib
import importlib
import json
import time
import unittest
from unittest.mock import patch

import test_ordinary_claim as claim_fixture
import test_runtime_component_controls as wire_fixture


class OrdinaryApplied(unittest.TestCase):
    def setUp(self):
        c=claim_fixture.OrdinaryClaim('runTest');c.setUp();self.addCleanup(c.doCleanups)
        self.c=c;self.f=c.f;self.ledger=c.ledger;self.plan=c.plan;self.core=c.core;self.rc=c.rc
        self.module=importlib.import_module(c.module.__package__+'.ordinary_applied')
        self.source=self.module.source
        claimed=c.claim();self.claim_record=self.rc.strict_json(claimed.record_json)
        self.report={'complete':True,'checklist':[{'id':row['id'],'status':'completed','evidence':['source']}
            for row in self.claim_record['projection']['original_call']['task_input']['task']['checklist']],
            'findings':[],'evidence':[{'id':'source','path':'AGENTS.md','sha256':hashlib.sha256((self.f.f.repo/'AGENTS.md').read_bytes()).hexdigest()}],
            'blockers':[]}
        self.inputs={'plan':c.inputs['plan'],'claim':self.claim_record['result']['claim'],
            'agent':'agent_'+'9'*32,'report':copy.deepcopy(self.report),'round':0}
        self.proof=copy.deepcopy(self.f.f.proof)
        before=self.proof['current_run'];before['original_action'].update(workflow='workflows/native.yml',job_id='accept',step_id='accepted',attempt_id='accept-attempt')
        self.proof['helper_capture']['workflow']='workflows/native.yml'
        value=wire_fixture.envelope();value['input']={'operation':'native_accept','payload':{}}
        value['context'].update(job_id='accept',step_id='accepted',attempt_id='accept-attempt')
        self.caller_end=time.monotonic_ns()+5_000_000_000
        value['caller_deadline']={'version':1,'clock':'linux-clock-monotonic-v1','end_ns':self.caller_end,
            'scope':{'phase':'execute','context':{k:v for k,v in value['context'].items() if k not in ('execution_fingerprint','credential_refs')},
                     'runtime_owner':copy.deepcopy(value['runtime_owner'])}}
        self.envelope=value;self.calls=[]

    def port(self):return self.source.NativeAcceptPort.from_engine_envelope(copy.deepcopy(self.envelope))

    def evidence(self):
        projection=self.claim_record['projection'];call=projection['delivery_call']
        schema=self.rc.strict_json((self.f.f.source/'workflows/native.yml').read_bytes())['schemas']['task-report']
        effective=self.claim_record['inspection']['controls']['effective_controls']
        return {'version':2,'kind':'helper-native-dependency-v2','execution_authority':'none',
            'current_run':copy.deepcopy(self.proof['current_run']),
            'coordinate':projection['prospective_component']['workflow']+'/jobs/'+projection['prospective_component']['job']+'/steps/task',
            'attempt_id':'native-attempt','task_attempt_id':'native-attempt','selected_attempt_id':'native-attempt',
            'message_owner_attempt_id':'native-attempt','agent':self.inputs['agent'],'invocation_id':'original-message',
            'operation_digest':'1'*64,'dispatch_input_digest':'2'*64,'definition_sha256':projection['definition_sha256'],
            'definition_identity':'3'*64,'skill_identity':'','session_fingerprint':'4'*64,
            'delivery':{k:effective[k] for k in ('model','effort','turns')},
            'structured_sha256':hashlib.sha256(self.rc.go_json(self.inputs['report'])).hexdigest(),
            **self.module.delivery_digests(call,schema),'message':{'sequence':1,'generation':1,'status':'succeeded'},
            'worker':{'task_turns':call['turns'],'remaining_turns':call['turns']-1,'status':'idle'}}

    def rpc(self,descriptor,query,end):
        self.calls.append((copy.deepcopy(query),end))
        if query['operation']=='get_current_run':return copy.deepcopy(self.proof['current_run'])
        if query['operation']=='get_current_source_closure_v1':return copy.deepcopy(self.proof)
        self.assertEqual(query,{'operation':'get_current_native_dependency_v2'});return self.evidence()

    def accept(self,*,rpc=None,inputs=None,port=None):
        with patch.object(self.rc,'_rpc',side_effect=rpc or self.rpc):
            return self.module.accept(port or self.port(),self.f.f.repo,self.ledger,self.plan,inputs or self.inputs,
                provider=self.f.provider,_actions_root=self.f.f.actions)

    def rows(self,t):return [dict(row) for row in self.ledger.db.execute('SELECT * FROM '+t+' ORDER BY rowid')]

    def test_actual_original_accept_transaction_and_equal_reentry(self):
        value=self.accept();result=self.rc.strict_json(value.result_json)
        self.assertTrue(result['complete']);self.assertFalse(value.reentry)
        self.assertEqual(len(self.rows('accepted_reports')),1);self.assertEqual(len(self.rows('submissions')),1)
        self.assertEqual(self.rows('claims')[0]['agent'],self.inputs['agent'])
        self.assertEqual(len(self.rows('operations')),2)
        before={t:self.rows(t) for t in ('claims','operations','submissions','accepted_reports','reservations')}
        replay=self.accept();self.assertTrue(replay.reentry);self.assertEqual(replay.result_json,value.result_json)
        self.assertEqual(before,{t:self.rows(t) for t in before})
        self.assertEqual(len({end for query,end in self.calls[:5]}),1)
        with self.assertRaises(ValueError):self.module.app.accept(self.f.f.repo,self.f.provider,self.ledger,self.plan,self.inputs)
        with self.assertRaises(ValueError):self.module.app.accept(self.f.f.repo,self.f.provider,self.ledger,self.plan,self.inputs,_ordinary_applied={})

    def test_exact_augmented_prompt_typed_contract_and_original_number_tokens(self):
        call={'prompt':'Inspect original','task_input':{'n':self.rc.strict_json(b'9007199254740993.0')}}
        schema={'type':'object','properties':{'n':{'type':'number'}}}
        expected=b'Structured output contract:\n- Return only valid JSON.\n- Do not wrap the JSON in markdown.\n- Do not include prose before or after the JSON.\n- The JSON must match this schema:\n{\n  "properties": {\n    "n": {\n      "type": "number"\n    }\n  },\n  "type": "object"\n}\n'
        got=self.module.delivery_digests(call,schema)
        self.assertEqual(got['prompt_sha256'],hashlib.sha256(b'helper-native-dependency-prompt-v2\0Inspect original\n\n'+expected).hexdigest())
        self.assertEqual(got['input_sha256'],hashlib.sha256(b'helper-native-dependency-task-input-v2\0{"n":9007199254740993.0}').hexdigest())
        self.assertEqual(got['output_sha256'],hashlib.sha256(b'helper-native-dependency-output-contract-v2\0{"format":"json","schema":{"properties":{"n":{"type":"number"}},"type":"object"}}').hexdigest())
        changed=copy.deepcopy(call);changed['task_input']['n']=9007199254740993
        self.assertNotEqual(self.module.delivery_digests(changed,schema)['input_sha256'],got['input_sha256'])

    def test_physical_accept_port_and_source_coordinate_are_closed(self):
        for injury in ('operation','job','step','missing-end','expired','token','source-workflow','source-job','source-step','capture'):
            envelope=copy.deepcopy(self.envelope);proof=copy.deepcopy(self.proof)
            if injury=='operation':envelope['input']['operation']='claim'
            elif injury=='job':envelope['context']['job_id']='action'
            elif injury=='step':envelope['context']['step_id']='task'
            elif injury=='missing-end':envelope.pop('caller_deadline')
            elif injury=='expired':envelope['caller_deadline']['end_ns']=1
            elif injury=='token':envelope['task_state']['token']='foreign'
            elif injury=='source-workflow':proof['current_run']['original_action']['workflow']='foreign/workflows/helper.yml'
            elif injury=='source-job':proof['current_run']['original_action']['job_id']='foreign'
            elif injury=='source-step':proof['current_run']['original_action']['step_id']='foreign'
            else:proof['capture_identity']='foreign'
            def rpc(descriptor,query,end):return copy.deepcopy(proof if query['operation']=='get_current_source_closure_v1' else proof['current_run'])
            with self.subTest(injury=injury),patch.object(self.rc,'_rpc',side_effect=rpc),self.assertRaises(ValueError):
                self.source.read(self.source.NativeAcceptPort.from_engine_envelope(envelope),_actions_root=self.f.f.actions)
        self.assertEqual(self.rows('accepted_reports'),[])

    def test_native_delivery_result_message_and_budget_injuries_refuse_before_sql(self):
        for injury in ('kind','version','authority','coordinate','agent','alias','prompt','input','output','definition','model','effort','turns','structured','sequence','generation','message-status','worker-status','remaining','remaining-ceiling','extra','owner'):
            def rpc(descriptor,query,end):
                value=self.rpc(descriptor,query,end)
                if query['operation']!='get_current_native_dependency_v2':return value
                if injury=='kind':value['kind']='helper-native-dependency-v1'
                elif injury=='version':value['version']=True
                elif injury=='authority':value['execution_authority']='accept'
                elif injury=='coordinate':value['coordinate']+='foreign'
                elif injury=='agent':value['agent']='agent_'+'0'*32
                elif injury=='alias':value['message_owner_attempt_id']='foreign'
                elif injury in ('prompt','input','output'):value[injury+'_sha256']='0'*64
                elif injury=='definition':value['definition_sha256']='0'*64
                elif injury in ('model','effort'):value['delivery'][injury]='foreign'
                elif injury=='turns':value['delivery']['turns']+=1
                elif injury=='structured':value['structured_sha256']='0'*64
                elif injury in ('sequence','generation'):value['message'][injury]=0
                elif injury=='message-status':value['message']['status']='needs_attention'
                elif injury=='worker-status':value['worker']['status']='running'
                elif injury=='remaining':value['worker']['remaining_turns']=-1
                elif injury=='remaining-ceiling':value['worker']['remaining_turns']=value['worker']['task_turns']+1
                elif injury=='owner':value['current_run']['runtime_owner']['generation']+=1
                else:value['consumed']=True
                return value
            with self.subTest(injury=injury),self.assertRaises(self.rc.RuntimeUnavailable):self.accept(rpc=rpc)
            self.assertEqual(self.rows('accepted_reports'),[]);self.assertEqual(self.rows('submissions'),[])
            self.assertEqual(len(self.rows('operations')),1)

    def test_original_accept_insert_interruption_rolls_back_receipt_and_coverage(self):
        class Interrupted(RuntimeError):pass
        observed=[]
        def interrupted(intent,result,reference):
            self.assertTrue(self.ledger.db.in_transaction)
            observed.append(self.rows('claims')[0])
            self.assertEqual(len(self.rows('submissions')),1)
            self.assertEqual(len(self.rows('accepted_reports')),1)
            raise Interrupted('after original accept SQL, before receipt and commit')
        reservations=self.rows('reservations')
        with patch.object(self.module._Intent,'commit',new=interrupted),self.assertRaises(Interrupted):self.accept()
        self.assertEqual(len(observed),1)
        self.assertEqual(self.rows('submissions'),[]);self.assertEqual(self.rows('accepted_reports'),[])
        self.assertEqual(len(self.rows('operations')),1);self.assertEqual(self.rows('claims')[0]['state'],'claimed')
        self.assertEqual(self.rows('reservations'),reservations)
        self.assertFalse(self.accept().reentry)
        self.assertEqual(self.rows('claims')[0]['id'],observed[0]['id'])

    def test_owner_revoked_inside_original_accept_transaction_rolls_back_all_acceptance(self):
        saw=[]
        def rpc(descriptor,query,end):
            value=self.rpc(descriptor,query,end)
            if query['operation']=='get_current_run' and self.ledger.db.in_transaction and len(self.rows('operations'))==2:
                saw.append(self.rows('claims')[0]['id']);value['runtime_owner']['generation']+=1
            return value
        with self.assertRaises(self.rc.RuntimeUnavailable):self.accept(rpc=rpc)
        self.assertEqual(len(saw),1)
        self.assertEqual(self.rows('submissions'),[]);self.assertEqual(self.rows('accepted_reports'),[])
        self.assertEqual(len(self.rows('operations')),1);self.assertEqual(self.rows('claims')[0]['state'],'claimed')
        self.assertFalse(self.accept().reentry)

    def test_expiry_inside_original_accept_transaction_cannot_publish_result(self):
        monotonic=self.rc.time.monotonic
        def clock():return self.caller_end/1e9+1 if self.ledger.db.in_transaction else monotonic()
        with patch.object(self.rc.time,'monotonic',side_effect=clock),self.assertRaises(self.rc.RuntimeUnavailable):self.accept()
        self.assertEqual(self.rows('submissions'),[]);self.assertEqual(self.rows('accepted_reports'),[])
        self.assertEqual(len(self.rows('operations')),1);self.assertEqual(self.rows('claims')[0]['state'],'claimed')

    def test_lost_committed_response_fresh_sqlite_recovered_owner_and_retained_source_reentry(self):
        import shutil
        class ResponseLost(RuntimeError):pass
        original=self.module.app.accept;committed=[]
        def lost(*args,**kwargs):
            result=original(*args,**kwargs)
            self.assertFalse(self.ledger.db.in_transaction)
            self.assertEqual(len(self.rows('operations')),2)
            committed.append(copy.deepcopy(result));raise ResponseLost('accepted response lost after original commit')
        with patch.object(self.module.app,'accept',side_effect=lost),self.assertRaises(ResponseLost):self.accept()
        before={t:self.rows(t) for t in ('claims','submissions','accepted_reports','report_rejections','operations','reservations')}
        original_end=self.envelope['caller_deadline']['end_ns']
        original_generation=self.envelope['runtime_owner']['generation']
        self.ledger.close();self.ledger=self.core.Ledger(self.f.f.repo,self.plan['logical_run'],self.plan['pr']['url'])
        self.addCleanup(self.ledger.close)
        owner=self.envelope['runtime_owner'];owner['generation']+=1
        self.envelope['caller_deadline']['scope']['runtime_owner']=copy.deepcopy(owner)
        self.proof['current_run']['runtime_owner']=copy.deepcopy(owner)
        shutil.rmtree(self.f.f.clean)
        replay=self.accept();self.assertTrue(replay.reentry)
        self.assertEqual(self.rc.strict_json(replay.result_json),committed[0])
        self.assertEqual(before,{t:self.rows(t) for t in before})
        self.assertEqual(self.envelope['caller_deadline']['end_ns'],original_end)
        self.assertTrue(all(end<=original_end/1e9 for query,end in self.calls))
        retained=self.rc.strict_json(replay.evidence_json)
        self.assertEqual(retained['native']['message'],{'sequence':1,'generation':1,'status':'succeeded'})
        self.assertEqual(retained['native']['worker']['remaining_turns'],7)
        self.assertEqual(retained['native']['current_run']['runtime_owner']['generation'],original_generation)

    def test_original_report_rejection_and_receipt_commit_together_then_replay(self):
        self.inputs['report']['checklist']=[]
        first=self.accept();result=self.rc.strict_json(first.result_json)
        self.assertFalse(result['complete']);self.assertIn('contract_error',result['feedback'])
        self.assertEqual(self.rows('accepted_reports'),[]);self.assertEqual(self.rows('submissions'),[])
        self.assertEqual(len(self.rows('report_rejections')),1);self.assertEqual(len(self.rows('operations')),2)
        before={t:self.rows(t) for t in ('claims','report_rejections','operations','reservations')}
        replay=self.accept();self.assertTrue(replay.reentry)
        self.assertEqual(first.result_json,replay.result_json)
        self.assertEqual(before,{t:self.rows(t) for t in before})

    def test_original_rejection_owner_revoked_rolls_back_rejection_and_receipt(self):
        self.inputs['report']['checklist']=[]
        saw=[]
        def rpc(descriptor,query,end):
            value=self.rpc(descriptor,query,end)
            if query['operation']=='get_current_run' and self.ledger.db.in_transaction and len(self.rows('operations'))==2:
                saw.append(self.rows('report_rejections'));value['runtime_owner']['generation']+=1
            return value
        with self.assertRaises(self.rc.RuntimeUnavailable):self.accept(rpc=rpc)
        self.assertEqual(len(saw),1);self.assertEqual(len(saw[0]),1)
        self.assertEqual(self.rows('report_rejections'),[]);self.assertEqual(len(self.rows('operations')),1)
        self.assertEqual(self.rows('claims')[0]['state'],'claimed')

    def test_changed_retained_claim_or_lost_receipt_never_repairs_acceptance(self):
        self.accept();claim=self.rows('claims')[0]
        for key,value in (('coverage','foreign'),('state','claimed'),('agent','agent_'+'0'*32),('assignment','artifacts/'+'0'*64+'.json')):
            with self.ledger.transaction():self.ledger.db.execute('UPDATE claims SET '+key+'=? WHERE id=?',(value,claim['id']))
            try:
                with self.subTest(key=key),self.assertRaises(self.rc.RuntimeUnavailable):self.accept()
            finally:
                with self.ledger.transaction():self.ledger.db.execute('UPDATE claims SET '+key+'=? WHERE id=?',(claim[key],claim['id']))
        with self.ledger.transaction():self.ledger.db.execute("DELETE FROM operations WHERE kind='ordinary-applied-v1'")
        before={t:self.rows(t) for t in ('claims','operations','submissions','accepted_reports','reservations')}
        with self.assertRaises(self.rc.RuntimeUnavailable):self.accept()
        self.assertEqual(before,{t:self.rows(t) for t in before})

    def test_current_allowance_is_not_inferred_historical_message_consumption(self):
        context=self.source.read
        with patch.object(self.rc,'_rpc',side_effect=self.rpc):context=context(self.port(),_actions_root=self.f.f.actions)
        for remaining in (0,8):
            value=self.evidence();value['worker']['remaining_turns']=remaining
            self.assertEqual(self.module._evidence(value,context,self.claim_record,self.inputs)['worker']['remaining_turns'],remaining)
        inputs={**self.inputs,'round':1}
        with self.assertRaises(self.rc.RuntimeUnavailable):self.accept(inputs=inputs)
        self.assertEqual(len(self.rows('operations')),1)

    def test_optional_scoped_observations_are_typed_and_bound_without_serving_claim(self):
        with patch.object(self.rc,'_rpc',side_effect=self.rpc):context=self.source.read(self.port(),_actions_root=self.f.f.actions)
        value=self.evidence();value['provider_model_observation']={'version':1,'provider':'codex-app-server',
            'scope':'thread_configuration','source':'thread/start.model','model':value['delivery']['model'],
            'provider_version':'codex_cli_rs/0.172.0','session_fingerprint':value['session_fingerprint'],'turn_id':'original-turn'}
        self.assertIs(self.module._evidence(value,context,self.claim_record,self.inputs),value)
        for injury in ('foreign-session','extra','wrong-scope','wrong-provider','wrong-response','bad-version'):
            changed=copy.deepcopy(value);observation=changed['provider_model_observation']
            if injury=='foreign-session':observation['session_fingerprint']='0'*64
            elif injury=='extra':observation['attested']=True
            elif injury=='wrong-scope':observation['scope']='all_tokens'
            elif injury=='wrong-provider':observation['provider']='foreign'
            elif injury=='wrong-response':observation['response_id']='not-a-codex-observation'
            else:observation['version']=True
            with self.subTest(injury=injury),self.assertRaises(ValueError):self.module._evidence(changed,context,self.claim_record,self.inputs)
        # Cross-binding the optional controller effort evidence is pure parsing;
        # this Codex fixture grants no Claude runtime/profile credit.
        effort={'profile':'claude-sdk@0.3.332/cli-2.1.332/sonnet46-native-high-v1',
            'model':'claude-sonnet-4-6','requested':'high','applied':'high',
            **{key:value[key] for key in ('definition_identity','agent','invocation_id','task_attempt_id','session_fingerprint')}}
        projected={**value,'delivery':{'model':'claude-sonnet-4-6','effort':'high','turns':8},'effort':effort}
        self.module._observations(projected)
        for key in effort:
            changed=copy.deepcopy(projected);changed['effort'][key]='foreign'
            with self.subTest(effort=key),self.assertRaises(ValueError):self.module._observations(changed)

    def test_native_message_owner_alias_is_retained_without_generation_order_guess(self):
        def rpc(descriptor,query,end):
            value=self.rpc(descriptor,query,end)
            if query['operation']=='get_current_native_dependency_v2':
                value.update(attempt_id='physical-recovery-attempt',selected_attempt_id='physical-recovery-attempt',
                    task_attempt_id='original-message-attempt',message_owner_attempt_id='original-message-attempt')
                value['message']['generation']=99
            return value
        first=self.accept(rpc=rpc);replay=self.accept(rpc=rpc)
        self.assertTrue(replay.reentry);self.assertEqual(first.evidence_json,replay.evidence_json)
        retained=self.rc.strict_json(first.evidence_json)['native']
        self.assertEqual(retained['attempt_id'],'physical-recovery-attempt')
        self.assertEqual(retained['task_attempt_id'],'original-message-attempt')
        self.assertEqual(retained['message']['generation'],99)
        self.assertEqual(len(self.rows('accepted_reports')),1)

    def test_claim_changed_before_accept_sql_cannot_be_overwritten_by_old_intent(self):
        original=self.module.app._snapshot;changed=[]
        def snapshot(*args,**kwargs):
            result=original(*args,**kwargs)
            if not changed:
                with self.ledger.transaction():
                    self.ledger.db.execute("UPDATE claims SET state='superseded' WHERE id=?",(self.inputs['claim'],))
                changed.append(True)
            return result
        with patch.object(self.module.app,'_snapshot',side_effect=snapshot),self.assertRaises(self.rc.RuntimeUnavailable):self.accept()
        self.assertEqual(changed,[True]);self.assertEqual(self.rows('claims')[0]['state'],'superseded')
        self.assertEqual(self.rows('submissions'),[]);self.assertEqual(self.rows('accepted_reports'),[])
        self.assertEqual(len(self.rows('operations')),1)

    def test_rehashed_retained_result_and_missing_original_report_sql_refuse(self):
        self.accept();row=self.ledger.db.execute("SELECT * FROM operations WHERE kind='ordinary-applied-v1'").fetchone()
        original=self.core.read_artifact(self.f.f.repo,row['result'])
        for injury in ('result','owner','message','source','claim-row','operation-key'):
            changed=copy.deepcopy(original)
            if injury=='result':changed['result']['complete']=False
            elif injury=='owner':changed['native']['current_run']['runtime_owner']['run_id']='0'*32
            elif injury=='message':changed['native']['message']['sequence']+=1
            elif injury=='source':changed['source']['capture_identity']='0'*64
            elif injury=='claim-row':changed['claim_row']['coverage']='foreign'
            else:changed['accept_operation_key']='foreign'
            reference=self.core.artifact(self.f.f.repo,changed)
            with self.ledger.transaction():self.ledger.db.execute('UPDATE operations SET result=? WHERE id=?',(reference,row['id']))
            try:
                with self.subTest(injury=injury),self.assertRaises(self.rc.RuntimeUnavailable):self.accept()
            finally:
                with self.ledger.transaction():self.ledger.db.execute('UPDATE operations SET result=? WHERE id=?',(row['result'],row['id']))
        with self.ledger.transaction():self.ledger.db.execute('DELETE FROM accepted_reports')
        with self.assertRaises(self.rc.RuntimeUnavailable):self.accept()
        self.assertEqual(self.rows('accepted_reports'),[])
