"""Actual original action.handle/SQL; engine observations are scripted only."""
# Scripted Python provider/RPC seam exercises the unchanged private body; the
# actual public process boundary has its own source/mechanism selectors.
import copy
import hashlib
import importlib
from pathlib import Path
import time
import unittest
from unittest.mock import patch

import dk_pr_fix  # Fixed original helper path for isolated piece startup.
import action
import test_ordinary_claim as fixture
import test_runtime_component_controls as wire


class OrdinaryActionRoute(unittest.TestCase):
    def setUp(self):
        c=fixture.OrdinaryClaim('runTest');c.setUp();self.addCleanup(c.doCleanups)
        self.c=c;self.f=c.f;self.h=c.f.f;self.core=c.core;self.rc=c.rc;self.plan=c.plan;self.ledger=c.ledger
        self.module=importlib.import_module(c.module.__package__+'.ordinary_action')
        self.proof=self.h.proof;self.native_report=None;self.inner=None;self.calls=[]
        self.command='invoke';self.envelope=wire.envelope();self.envelope['input']={'operation':'claim','payload':{
            'plan':c.inputs['plan'],'task':c.inputs['task'],'turns':self.plan['turns'],'cycle':1,'publication':''}}
        self.end=time.monotonic_ns()+8_000_000_000
        for name,value in (('app',c.module.app),('Ledger',self.core.Ledger),('__file__',str(self.h.actions/'helpers/action.py'))):
            p=patch.object(action,name,value);p.start();self.addCleanup(p.stop)

    def request(self,phase='execute',checkpoint=None):
        request=copy.deepcopy(self.envelope);request['phase']=phase
        request['caller_deadline']={'version':1,'clock':'linux-clock-monotonic-v1','end_ns':self.end,
            'scope':{'phase':phase,'context':{k:v for k,v in request['context'].items() if k not in ('execution_fingerprint','credential_refs')},
                'runtime_owner':copy.deepcopy(request['runtime_owner'])}}
        if checkpoint is not None:request['checkpoint']={'result':copy.deepcopy(checkpoint)}
        return request

    def rpc(self,descriptor,query,end):
        self.calls.append((copy.deepcopy(query),end))
        if query['operation']=='get_current_native_dependency_v2':value=self.native_evidence()
        else:value=self.f.rpc(descriptor,query,end)
        if query['operation']=='get_current_run':value['phase']=self.phase
        elif 'current_run' in value:value['current_run']['phase']=self.phase
        return value

    def handle(self,phase='execute',checkpoint=None,rpc=None):
        self.phase=phase
        with patch.object(self.rc,'_rpc',side_effect=rpc or self.rpc):
            return action._handle(self.command,self.request(phase,checkpoint),self.h.repo,self.f.provider)

    def rows(self,t):return [dict(row) for row in self.ledger.db.execute('SELECT * FROM '+t+' ORDER BY rowid')]

    def claim(self):
        result=self.handle();row=next(r for r in self.rows('operations') if r['kind']=='ordinary-claim-source-v1')
        self.inner=self.core.read_artifact(self.h.repo,row['result']);return result

    def native(self):
        self.claim()
        task=self.inner['projection']['original_call']['task_input']['task']
        self.native_report={'complete':True,'checklist':[{'id':r['id'],'status':'completed','evidence':['source']} for r in task['checklist']],
            'findings':[],'evidence':[{'id':'source','path':'AGENTS.md','sha256':hashlib.sha256((self.h.repo/'AGENTS.md').read_bytes()).hexdigest()}],'blockers':[]}
        outputs={'agent':'agent_'+'9'*32,'report':self.native_report,'status':'succeeded','error':'','failure_class':'','unsafe_failure_class':''}
        selected=self.inner['projection']['prospective_component']['job']
        results={name:{'status':'skipped','output':{}} for name in ('initial','retry','checklist',selected)}
        results[selected]={'status':'succeeded','output':outputs}
        # Derive actual argv and flat input from the authored specialized
        # native.yml declaration, not the helper.yml invoke convention.
        native=self.rc.strict_json((self.h.source/'workflows/native.yml').read_bytes())
        step=native['jobs']['accept']['steps'][0]
        declared=native['step-definitions'][step['use-definition']]['step']
        self.assertEqual(declared['argv'][:3],['python3','-B','/actions/helpers/action.py'])
        self.assertEqual(declared['argv'][3],'${{ parameters.operation }}')
        self.assertEqual(declared['input'],'${{ parameters.payload }}')
        self.command=step['with']['operation']
        self.assertEqual(self.command,'native_accept')
        values={'plan':self.c.inputs['plan'],'claim':self.inner['result']['claim'],
            'mode':'initial','round':0,'publication':''}
        def render(value):
            if type(value) is dict:return {key:render(item) for key,item in value.items()}
            self.assertTrue(type(value) is str and value.startswith('${{ ') and value.endswith(' }}'))
            pieces=value[4:-3].split('.')
            if pieces[0]=='inputs':
                self.assertEqual(len(pieces),2);return copy.deepcopy(values[pieces[1]])
            self.assertEqual(pieces[0],'needs');self.assertEqual(len(pieces),3)
            return copy.deepcopy(results[pieces[1]][{'status':'status','outputs':'output'}[pieces[2]]])
        self.envelope['input']=render(step['with']['payload'])
        self.assertEqual(set(self.envelope['input']),{'plan','claim','mode','round','publication','results'})
        self.envelope['context'].update(job_id='accept',step_id='accepted',attempt_id='accept-attempt')
        self.proof['current_run']['original_action'].update(workflow='workflows/native.yml',job_id='accept',step_id='accepted',attempt_id='accept-attempt')
        self.proof['helper_capture']['workflow']='workflows/native.yml'

    def native_evidence(self):
        projection=self.inner['projection'];effective=self.inner['inspection']['controls']['effective_controls'];call=projection['delivery_call']
        schema=self.rc.strict_json((self.h.source/'workflows/native.yml').read_bytes())['schemas']['task-report']
        return {'version':2,'kind':'helper-native-dependency-v2','execution_authority':'none','current_run':copy.deepcopy(self.proof['current_run']),
            'coordinate':projection['prospective_component']['workflow']+'/jobs/'+projection['prospective_component']['job']+'/steps/task',
            'attempt_id':'native-attempt','task_attempt_id':'native-attempt','selected_attempt_id':'native-attempt',
            'message_owner_attempt_id':'native-attempt','agent':'agent_'+'9'*32,'invocation_id':'original-message',
            'operation_digest':'1'*64,'dispatch_input_digest':'2'*64,'definition_sha256':projection['definition_sha256'],
            'definition_identity':'3'*64,'skill_identity':'','session_fingerprint':'4'*64,
            'delivery':{k:effective[k] for k in ('model','effort','turns')},'structured_sha256':hashlib.sha256(self.rc.go_json(self.native_report)).hexdigest(),
            **self.module.ordinary_applied.delivery_digests(call,schema),'message':{'sequence':1,'generation':1,'status':'succeeded'},
            'worker':{'task_turns':8,'remaining_turns':7,'status':'idle'}}

    def test_original_handle_claim_and_outer_checkpoint_commit_with_original_claim(self):
        result=self.claim();checkpoint=result['result'];self.assertEqual(checkpoint['output'],self.inner['result'])
        self.assertEqual([(r['kind'],r['state']) for r in self.rows('operations')],[('claim','complete'),('ordinary-claim-source-v1','complete')])
        self.assertEqual(len(self.rows('claims')),1);self.assertEqual(sum(r['amount'] for r in self.rows('reservations')),1)
        outer=self.rows('operations')[0];inner=self.rows('operations')[1]
        self.assertEqual(inner['id'],'ordinary_claim_'+outer['id'])
        self.assertEqual(outer['id'],self.core.digest([self.plan['logical_run'],'claim',self.envelope['context']['operation_key']]))
        self.assertEqual(self.handle()['result'],checkpoint)
        self.assertEqual(self.handle('reconcile')['result'],checkpoint)
        self.assertTrue(self.handle('validate_checkpoint',checkpoint)['valid'])
        self.assertEqual(len(self.rows('claims')),1)

    def test_original_native_result_selection_and_acceptance_join_the_outer_checkpoint(self):
        self.native();result=self.handle();output=result['result']['output']
        self.assertTrue(output['complete']);self.assertFalse(output['checklist']);self.assertFalse(output['retry'])
        self.assertEqual(output['native_report'],self.native_report);self.assertNotIn('feedback',output)
        self.assertEqual([(r['kind'],r['state']) for r in self.rows('operations')],
            [('claim','complete'),('ordinary-claim-source-v1','complete'),('native_accept','complete'),('ordinary-applied-v1','complete')])
        self.assertEqual(len(self.rows('accepted_reports')),1);self.assertEqual(len(self.rows('submissions')),1)
        self.assertEqual(self.handle()['result'],result['result'])
        self.assertEqual(self.handle('reconcile')['result'],result['result'])
        self.assertTrue(self.handle('validate_checkpoint',result['result'])['valid'])

    def test_claim_final_fence_rolls_back_inner_outer_completion_and_preserves_original_reservation(self):
        save=self.module._save;observed=[]
        def save_then_revoke(binding,*args):
            result=save(binding,*args)
            observed.append([tuple(r) for r in binding.ledger.db.execute('SELECT kind,state FROM operations ORDER BY rowid')]);return result
        def rpc(descriptor,query,end):
            value=self.rpc(descriptor,query,end)
            if observed and query['operation']=='get_current_run':value['runtime_owner']['generation']+=1
            return value
        with patch.object(self.module,'_save',side_effect=save_then_revoke),self.assertRaises(self.rc.RuntimeUnavailable):self.handle(rpc=rpc)
        self.assertEqual(observed,[[('claim','complete'),('ordinary-claim-source-v1','complete')]])
        self.assertEqual([(r['kind'],r['state']) for r in self.rows('operations')],[('claim','uncertain')])
        self.assertEqual(self.rows('claims'),[]);reservations=self.rows('reservations');self.assertEqual(len(reservations),1)
        self.assertEqual(self.handle('reconcile')['outcome'],'no_effect')
        self.claim();self.assertEqual(self.rows('reservations'),reservations)

    def test_accept_final_fence_rolls_back_inner_outer_receipt_and_original_report_sql(self):
        self.native();save=self.module._save;observed=[]
        def save_then_revoke(binding,*args):
            result=save(binding,*args);observed.append(True);return result
        def rpc(descriptor,query,end):
            value=self.rpc(descriptor,query,end)
            if observed and query['operation']=='get_current_run':value['runtime_owner']['generation']+=1
            return value
        with patch.object(self.module,'_save',side_effect=save_then_revoke),self.assertRaises(self.rc.RuntimeUnavailable):self.handle(rpc=rpc)
        self.assertEqual(observed,[True]);self.assertEqual(self.rows('accepted_reports'),[]);self.assertEqual(self.rows('submissions'),[])
        self.assertEqual(self.rows('claims')[0]['state'],'claimed')
        self.assertEqual(self.rows('operations')[-1]['state'],'uncertain')
        self.assertEqual(self.handle('reconcile')['outcome'],'no_effect')
        self.assertTrue(self.handle()['result']['output']['complete'])

    def test_response_lost_after_atomic_claim_completion_replays_same_original_after_owner_restore(self):
        import shutil
        class ResponseLost(RuntimeError):pass
        completed=self.module.completed;observed=[]
        def lost(binding,output):
            result=completed(binding,output)
            self.assertFalse(binding.ledger.db.in_transaction)
            observed.append(copy.deepcopy(result));raise ResponseLost('original joined action response lost')
        with patch.object(self.module,'completed',side_effect=lost),self.assertRaises(ResponseLost):self.handle()
        self.assertEqual(len(observed),1)
        before={t:self.rows(t) for t in ('claims','operations','reservations','review_rounds')}
        shutil.rmtree(self.h.clean)
        owner=self.envelope['runtime_owner'];owner['generation']+=1
        self.proof['current_run']['runtime_owner']=copy.deepcopy(owner)
        self.assertEqual(self.handle()['result'],observed[0]['result'])
        self.assertEqual(self.handle('reconcile')['result'],observed[0]['result'])
        self.assertEqual(before,{t:self.rows(t) for t in before})
        self.assertTrue(all(end<=self.end/1e9 for query,end in self.calls))

    def test_response_lost_after_atomic_accept_completion_has_readonly_fresh_owner_replay(self):
        import shutil
        self.native()
        class ResponseLost(RuntimeError):pass
        completed=self.module.completed;observed=[]
        def lost(binding,output):
            result=completed(binding,output);observed.append(copy.deepcopy(result));raise ResponseLost('joined accept response lost')
        with patch.object(self.module,'completed',side_effect=lost),self.assertRaises(ResponseLost):self.handle()
        before={t:self.rows(t) for t in ('claims','operations','reservations','submissions','accepted_reports')}
        self.envelope['runtime_owner']['generation']+=1
        self.proof['current_run']['runtime_owner']=copy.deepcopy(self.envelope['runtime_owner'])
        shutil.rmtree(self.h.clean)
        transaction=self.core.Ledger.transaction;artifact=self.core.artifact;readonly=[]
        def guard(ledger):
            if ledger.read_only:raise AssertionError('read-only recovery tried to open an application transaction')
            return transaction(ledger)
        def no_artifact(*args,**kwargs):raise AssertionError('read-only recovery tried to create an artifact')
        with patch.object(self.core.Ledger,'transaction',new=guard),patch.object(self.core,'artifact',side_effect=no_artifact):
            replay=self.handle('reconcile');self.assertEqual(replay['result'],observed[0]['result'])
            self.assertTrue(self.handle('validate_checkpoint',observed[0]['result'])['valid'])
        self.assertEqual(before,{t:self.rows(t) for t in before})
        self.assertEqual(len(self.rows('accepted_reports')),1)

    def test_original_report_rejection_is_also_atomic_and_checklist_continuation_stays_held(self):
        self.native();self.native_report['checklist']=[]
        wire_report=self.envelope['input']['results'][self.inner['projection']['prospective_component']['job']]['output']['report']
        wire_report['checklist']=[]
        result=self.handle();output=result['result']['output']
        self.assertFalse(output['complete']);self.assertTrue(output['checklist']);self.assertFalse(output['retry'])
        self.assertEqual(len(self.rows('report_rejections')),1);self.assertEqual(self.rows('accepted_reports'),[])
        self.assertEqual(self.handle('reconcile')['result'],result['result'])
        self.envelope['input'].update(mode='checklist',round=1)
        with self.assertRaises(ValueError):self.handle()
        self.assertEqual(len(self.rows('report_rejections')),1)

    def test_partial_loss_of_either_join_is_unknown_without_repair_or_effect_replay(self):
        first=self.claim();inner=next(row for row in self.rows('operations') if row['kind']=='ordinary-claim-source-v1')
        with self.ledger.transaction():self.ledger.db.execute('DELETE FROM operations WHERE id=?',(inner['id'],))
        before={t:self.rows(t) for t in ('claims','operations','reservations')}
        self.assertEqual(self.handle('reconcile')['outcome'],'unknown')
        self.assertFalse(self.handle('validate_checkpoint',first['result'])['valid'])
        with self.assertRaises(ValueError):self.handle()
        self.assertEqual(before,{t:self.rows(t) for t in before})

    def test_original_wire_payload_and_scope_injuries_refuse_without_claim_or_budget(self):
        original=copy.deepcopy(self.envelope)
        for injury in ('publication','cycle','turns','extra','missing'):
            self.envelope=copy.deepcopy(original);inputs=self.envelope['input']['payload']
            if injury=='publication':inputs['publication']='audience'
            elif injury=='cycle':inputs['cycle']=0
            elif injury=='turns':inputs['turns']=True
            elif injury=='extra':inputs['payload']={}
            else:inputs.pop('cycle')
            with self.subTest(injury=injury),self.assertRaises(ValueError):self.handle()
            self.assertEqual(self.rows('claims'),[]);self.assertEqual(self.rows('reservations'),[]);self.assertEqual(self.rows('operations'),[])
        self.envelope=original
        with self.assertRaises(ValueError):self.module.ActionBinding(None,None,None,None,None,None,None,None,None)
        self.assertEqual(self.rows('operations'),[])

    def test_recovery_source_owner_checkpoint_and_phase_injuries_never_validate(self):
        first=self.claim();original=copy.deepcopy(self.proof)
        before={t:self.rows(t) for t in ('claims','operations','reservations')}
        for injury in ('owner','source','family','checkpoint'):
            def rpc(descriptor,query,end):
                value=self.rpc(descriptor,query,end)
                if injury=='owner':
                    current=value if query['operation']=='get_current_run' else value.get('current_run')
                    if current:current['runtime_owner']['generation']+=1
                elif injury=='source' and query['operation']=='get_current_source_closure_v1':value['sources'][0]['data']=''
                elif injury=='family':
                    current=value if query['operation']=='get_current_run' else value.get('current_run')
                    if current:current['root_run_id']='0'*32
                return value
            checkpoint=copy.deepcopy(first['result'])
            if injury=='checkpoint':checkpoint['output']['definition']='foreign'
            with self.subTest(injury=injury):self.assertFalse(self.handle('validate_checkpoint',checkpoint,rpc=rpc)['valid'])
            self.assertEqual(before,{t:self.rows(t) for t in before})
        self.proof.clear();self.proof.update(original)
        request=self.request('reconcile');request.pop('caller_deadline')
        with patch.object(self.rc,'_rpc',side_effect=self.rpc):
            result=action._handle('invoke',request,self.h.repo,self.f.provider)
        self.assertEqual(result['outcome'],'unknown');self.assertEqual(before,{t:self.rows(t) for t in before})

    def test_selected_original_native_branch_must_match_the_exact_applied_coordinate(self):
        self.native();results=self.envelope['input']['results'];selected=self.inner['projection']['prospective_component']['job']
        outputs=results[selected]['output'];results[selected]={'status':'skipped','output':{}}
        results['initial_'+'0'*20]={'status':'succeeded','output':outputs}
        with self.assertRaises(self.rc.RuntimeUnavailable):self.handle()
        self.assertEqual(self.rows('accepted_reports'),[]);self.assertEqual(self.rows('submissions'),[])
        self.assertEqual(self.rows('claims')[0]['agent'],'');self.assertEqual(self.rows('claims')[0]['state'],'claimed')

    def test_foreign_uncertain_outer_record_refuses_before_original_budget(self):
        wire=self.envelope['input']['payload'];ident=self.core.digest([self.plan['logical_run'],'claim',self.envelope['context']['operation_key']])
        fingerprint=self.core.digest([self.plan['fingerprint'],wire])
        with self.ledger.transaction():
            self.ledger.db.execute('INSERT INTO operations(id,kind,input,state,result) VALUES(?,?,?,?,?)',
                (ident,'claim',fingerprint,'uncertain','artifacts/'+'0'*64+'.json'))
        before=self.rows('operations')
        with self.assertRaises(ValueError):self.handle()
        self.assertEqual(self.rows('claims'),[]);self.assertEqual(self.rows('reservations'),[])
        self.assertEqual(self.rows('operations'),before)

    def test_native_direct_wire_refuses_invoke_wrapping_and_wrong_command_without_sql(self):
        self.native();flat=copy.deepcopy(self.envelope['input'])
        before={t:self.rows(t) for t in ('claims','operations','reservations','submissions','accepted_reports')}
        for command,payload in (('invoke',{'operation':'native_accept','payload':flat}),
                                ('native_accept',{'operation':'native_accept','payload':flat}),
                                ('claim',flat)):
            self.command=command;self.envelope['input']=copy.deepcopy(payload)
            with self.subTest(command=command),self.assertRaises(ValueError):self.handle()
            self.assertEqual(before,{t:self.rows(t) for t in before})
        self.command='native_accept';self.envelope['input']=flat
        self.assertTrue(self.handle()['result']['output']['complete'])

    def test_direct_native_readonly_injuries_do_not_validate_or_repair(self):
        self.native();result=self.handle();original=copy.deepcopy(self.envelope)
        before={t:self.rows(t) for t in ('claims','operations','reservations','submissions','accepted_reports')}
        for injury in ('wrapped','foreign-coordinate','deadline','payload','checkpoint'):
            self.envelope=copy.deepcopy(original)
            if injury=='wrapped':self.envelope['input']={'operation':'native_accept','payload':copy.deepcopy(original['input'])}
            elif injury=='foreign-coordinate':self.envelope['context']['step_id']='foreign'
            elif injury=='payload':self.envelope['input']['claim']='claim_foreign'
            request=self.request('validate_checkpoint',result['result'])
            if injury=='deadline':request.pop('caller_deadline')
            elif injury=='checkpoint':request['checkpoint']['result']['output']['native_report']={}
            with self.subTest(injury=injury),patch.object(self.rc,'_rpc',side_effect=self.rpc):
                if injury in ('wrapped','payload'):
                    with self.assertRaises(ValueError):action._handle(self.command,request,self.h.repo,self.f.provider)
                else:self.assertFalse(action._handle(self.command,request,self.h.repo,self.f.provider)['valid'])
            self.assertEqual(before,{t:self.rows(t) for t in before})
        self.envelope=original
        self.assertTrue(self.handle('validate_checkpoint',result['result'])['valid'])

    def test_separate_native_original_parser_preserves_private_wrapped_parser_strictness(self):
        self.native();value=self.request();cls=self.module.native_accept_source.NativeAcceptPort
        direct=cls.from_original_envelope(value)
        self.assertEqual(direct._operation,'native_accept')
        self.assertEqual(direct._caller_end_ns,self.end)
        with self.assertRaises(ValueError):cls.from_engine_envelope(value)
        wrapped=copy.deepcopy(value);wrapped['input']={'operation':'native_accept','payload':value['input']}
        cls.from_engine_envelope(wrapped)
        with self.assertRaises(ValueError):cls.from_original_envelope(wrapped)
        for injury in ('missing','extra','coordinate','expired'):
            changed=copy.deepcopy(value)
            if injury=='missing':changed['input'].pop('results')
            elif injury=='extra':changed['input']['operation']='native_accept'
            elif injury=='coordinate':changed['context']['job_id']='foreign'
            else:changed['caller_deadline']['end_ns']=1
            with self.subTest(injury=injury),self.assertRaises(ValueError):cls.from_original_envelope(changed)
