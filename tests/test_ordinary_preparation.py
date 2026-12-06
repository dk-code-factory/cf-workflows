"""Actual original compiler/call readers; scripted observations grant no runtime credit."""
import copy
import hashlib
import importlib
import os
from pathlib import Path
import time
import unittest
from unittest.mock import patch

import test_ordinary_input_capsule as capsule_fixture
from test_dk_pr_fix import git
from cf_workflows import dk_pr_fix


class OrdinaryPreparation(unittest.TestCase):
    def setUp(self):
        f=capsule_fixture.OrdinaryInputCapsule('runTest');f.setUp();self.addCleanup(f.doCleanups)
        self.f=f;self.module=importlib.import_module(f.module.__package__+'.ordinary_prepare')
        self.rc=f.rc;self.core=self.module.core
        self.state=f.base/'ordinary-prepared-state';self.state.mkdir(mode=0o700)
        env=patch.dict(os.environ,CF_WORKFLOWS_STATE=str(self.state));env.start();self.addCleanup(env.stop)
        self.head=git(f.repo,'rev-parse','HEAD')
        self.tasks=[row['occurrence'] for row in f.capsule['occurrences']]
        f.proof['current_run']['provenance']['native_role']='coder'
        test=self
        class Remote:
            def capture(self,pr):
                test.assertEqual(pr['url'],f.request['pr'])
                repo=pr['owner']+'/'+pr['name']
                return {'metadata':{'html_url':pr['url'],'number':pr['number'],'state':'open','merged':False,'draft':False,
                    'title':'Original ordinary fixture','body':'Deterministic remote response only.',
                    'user':{'id':1,'login':'fixture-owner'},
                    'head':{'sha':test.head,'ref':'fixture-head','repo':{'full_name':repo}},
                    'base':{'sha':test.head,'ref':'fixture-base','repo':{'full_name':repo}}},
                    'viewer':{'id':1,'login':'fixture-owner'},'comments':[],'reviews':[],'inline':[],'threads':[]}
        remote=Remote()
        self.provider=self.module.capture.GitHub(f.repo)
        observed=remote.capture(self.module.capture.identity(f.request['pr']))
        route='repos/'+self.module.capture.identity(f.request['pr'])['owner']+'/'+self.module.capture.identity(f.request['pr'])['name']+'/pulls/7'
        def request(method,path,payload=None):
            if path==route:return copy.deepcopy(observed['metadata'])
            if path=='user':return copy.deepcopy(observed['viewer'])
            if path=='graphql':return {'data':{'repository':{'pullRequest':{'reviewThreads':{
                'nodes':[],'totalCount':0,'pageInfo':{'hasNextPage':False,'endCursor':None}}}}}}
            return []
        transport=patch.object(self.provider,'request',side_effect=request)
        transport.start();self.addCleanup(transport.stop)
        self.calls=[]

    def evidence(self,query):
        component=query['component'];inputs=component['inputs']
        files=self.f.base_files
        contract=self.rc.strict_json(files['workflows/helpers/prfix/native_control_contract.json'][1])
        raw=files['workflows/agents/'+inputs['definition']+'.yaml'][1]
        definition=self.module.prepare.agent_definition(raw)
        binding=next(row for row in contract['bindings'] if row['selector']==inputs['definition'])
        return {'version':1,'kind':'helper-component-controls-v1','execution_authority':'none','task_payload':'not_validated',
            'current_run':copy.deepcopy(self.f.proof['current_run']),
            'coordinate':component['workflow']+'/jobs/'+component['job']+'/steps/'+str(component['step']),
            'component_file_sha256':contract['native_sha256'],'inputs_digest':self.rc._digest(self.rc._QUERY_DOMAIN,self.rc.go_json(inputs)),
            'controls':{'status':'controls_admitted','definition_sha256':hashlib.sha256(raw).hexdigest(),
                'definition_digest':self.rc.definition_digest(raw),
                'output_digest':self.rc.output_digest({'format':'json','schema':contract['output_contract']}),
                'selected_role':'coder','selected_runtime':'fixture-runtime@1',
                'effective_controls':{'model':binding['model'] or definition.get('model','gpt-5.4'),'effort':definition.get('reasoning-effort',''),
                    'native_tools':['read'],'broker_grants':[],'turns':inputs['turns'],'turn_ceiling':16,'formatting_tool':True},
                'scoped':{'version':1,'status':'admitted','skill_status':'none','identity':'6'*64,
                    'runtime_identity':'7'*64,'workspace_identity':'8'*64}}}

    def rpc(self,descriptor,query,end):
        self.calls.append((copy.deepcopy(query),end))
        if query['operation']=='get_current_source_closure_v1':return copy.deepcopy(self.f.proof)
        if query['operation']=='get_current_run':return copy.deepcopy(self.f.proof['current_run'])
        self.assertEqual(query['operation'],'inspect_component_controls_v1')
        return self.evidence(query)

    def prepare(self,task=None,port=None,request=None,controls=None,rpc=None):
        with patch.object(self.rc,'_rpc',side_effect=rpc or self.rpc):
            return self.module.prepare_initial(port or self.f.port(),self.f.repo,
                self.f.request if request is None else request,self.f.controls if controls is None else controls,
                task=task or self.tasks[1],provider=self.provider,_actions_root=self.f.actions)

    def test_original_high_and_model_low_calls_preserve_sibling_verifier_and_claim_hold(self):
        for task in self.tasks:
            self.calls.clear();port=self.f.port();value=self.prepare(task,port)
            self.assertIs(type(value),self.module.OrdinaryPreparedInitial)
            candidate=self.rc.strict_json(value.candidate_json)
            projection=self.rc.strict_json(value.initial_evidence.projection_json)
            evidence=self.rc.strict_json(value.initial_evidence.evidence_json)
            source=self.rc.strict_json(value.initial_evidence.source_json)
            self.assertEqual(candidate['task']['id'],task)
            self.assertEqual(candidate['task']['agent'],
                next(row['native_control']['requested'] for row in self.f.capsule['occurrences'] if row['occurrence']==task))
            self.assertEqual(projection['original_call'],candidate['call'])
            self.assertEqual(projection['delivery_call']['task_input'],candidate['assignment'])
            self.assertEqual(projection['delivery_call']['definition'],candidate['task']['native_control']['selector'])
            self.assertEqual(source['ordinary_inputs'],candidate['ordinary_inputs'])
            self.assertEqual(candidate['execution_authority'],source['execution_authority'])
            reviews=[row for row in candidate['plan']['tasks'] if row['kind']=='review']
            self.assertEqual(reviews[0]['agent'],{'reasoning_effort':'high'})
            self.assertEqual(reviews[1]['agent'],{'model':'gpt-5.4-mini','reasoning_effort':'low'})
            self.assertNotIn('agent',reviews[2]);self.assertNotIn('native_control',reviews[2])
            verifier=next(row for row in candidate['plan']['tasks'] if row['id']=='finding_verification')
            self.assertNotIn('agent',verifier);self.assertNotIn('native_control',verifier)
            self.assertEqual([q['operation'] for q,end in self.calls],['get_current_run','get_current_source_closure_v1',
                'get_current_run','inspect_component_controls_v1','get_current_run'])
            self.assertEqual(len({end for q,end in self.calls}),1)
            self.assertLessEqual(self.calls[0][1],port._caller_end_ns/1_000_000_000)
            self.assertFalse(hasattr(value,'claim_allowed'));self.assertFalse(hasattr(value,'reuse_allowed'))
            with self.core.Ledger(self.f.repo,candidate['plan']['logical_run'],candidate['plan']['pr']['url']) as ledger:
                for table in ('claims','accepted_reports'):self.assertEqual(ledger.db.execute('SELECT count(*) FROM '+table).fetchone()[0],0)
            with self.assertRaises(ValueError):
                self.module.app.prepare_claim(self.f.repo,object(),None,candidate['plan'],{'task':task})

    def test_input_occurrence_deadline_and_source_refusals_precede_original_compiler(self):
        for injury in ('request','controls','sibling','foreign-task','baseline-task','missing-deadline','wrong-operation','source','unbounded-provider'):
            request,controls=copy.deepcopy((self.f.request,self.f.controls));task=self.tasks[1]
            port=self.f.port(carried=injury!='missing-deadline',operation='claim' if injury=='wrong-operation' else 'prepare')
            if injury=='request':request['instructions']+=' foreign'
            elif injury=='controls':controls['reviewers'][1]['agent']['reasoning_effort']='high'
            elif injury=='sibling':controls['reviewers'][2]={'task':'review','agent':{'model':'foreign'}}
            elif injury=='foreign-task':task='foreign'
            elif injury=='baseline-task':task='task_'+('0'*24)
            proof=copy.deepcopy(self.f.proof)
            if injury=='unbounded-provider':self.provider=object()
            if injury=='source':proof['capture_identity']='0'*64;proof['sources'][0]['data']=''
            def rpc(descriptor,query,end):
                if query['operation']=='get_current_source_closure_v1':return proof
                return self.rpc(descriptor,query,end)
            with self.subTest(injury=injury),patch.object(self.module.prepare,'prepare',side_effect=AssertionError('compiler before capsule binding')),\
                    self.assertRaises(self.rc.RuntimeUnavailable):
                self.prepare(task,port,request,controls,rpc)

    def test_configured_control_and_family_currentness_injuries_refuse_without_claims(self):
        for injury in ('model','effort','definition','input-hash','family','owner','skill','authority','coordinate','role','final-owner','final-source'):
            self.calls.clear()
            path=self.f.actions/'helpers/prfix/ordinary_input_capsule.json';raw=path.read_bytes()
            def rpc(descriptor,query,end):
                result=self.rpc(descriptor,query,end)
                if query['operation']=='inspect_component_controls_v1':
                    if injury=='model':result['controls']['effective_controls']['model']='foreign'
                    elif injury=='effort':result['controls']['effective_controls']['effort']='high'
                    elif injury=='definition':result['controls']['definition_sha256']='0'*64
                    elif injury=='input-hash':result['inputs_digest']='0'*64
                    elif injury=='family':result['current_run']['native_plan_identity']='0'*64
                    elif injury=='owner':result['current_run']['runtime_owner']['generation']+=1
                    elif injury=='skill':result['controls']['scoped']['skill_status']='admitted'
                    elif injury=='authority':result['execution_authority']='execute'
                    elif injury=='coordinate':result['coordinate']+='foreign'
                    elif injury=='role':result['controls']['selected_role']='foreign'
                if len(self.calls)==5:
                    if injury=='final-owner':result['runtime_owner']['generation']+=1
                    elif injury=='final-source':path.chmod(0o644);path.write_bytes(raw+b'\n');path.chmod(0o444)
                return result
            try:
                with self.subTest(injury=injury),self.assertRaises(self.rc.RuntimeUnavailable):self.prepare(rpc=rpc)
            finally:path.chmod(0o644);path.write_bytes(raw);path.chmod(0o444)
        # Read the actual initialized original ledger; no synthetic claim rows.
        result=self.prepare();candidate=self.rc.strict_json(result.candidate_json)
        with self.core.Ledger(self.f.repo,candidate['plan']['logical_run'],candidate['plan']['pr']['url']) as ledger:
            self.assertEqual(ledger.db.execute('SELECT count(*) FROM claims').fetchone()[0],0)
            self.assertEqual(ledger.db.execute('SELECT count(*) FROM accepted_reports').fetchone()[0],0)

    def test_fresh_owner_reentry_keeps_original_values_and_read_end_is_not_refreshed(self):
        original_port=self.f.port()
        original=self.prepare(port=original_port);candidate=self.rc.strict_json(original.candidate_json)
        value=capsule_fixture.control_fixture.envelope();value['input']['operation']='prepare'
        value['runtime_owner']['generation']+=1
        value['caller_deadline']={'version':1,'clock':'linux-clock-monotonic-v1',
            'end_ns':original_port._caller_end_ns,'scope':{'phase':value['phase'],
                'context':{k:v for k,v in value['context'].items() if k not in ('execution_fingerprint','credential_refs')},
                'runtime_owner':value['runtime_owner']}}
        port=self.rc.RuntimeComponentPort.from_engine_envelope(value)
        self.f.proof['current_run']['runtime_owner']=copy.deepcopy(value['runtime_owner'])
        self.calls.clear();again=self.prepare(port=port)
        replay=self.rc.strict_json(again.candidate_json)
        self.assertEqual(replay,candidate)
        self.assertEqual(port._caller_end_ns,original_port._caller_end_ns)
        self.assertEqual(len({end for q,end in self.calls}),1)
        def expired(descriptor,query,end):
            result=self.rpc(descriptor,query,end)
            if query['operation']=='inspect_component_controls_v1':
                self.rc.time.monotonic=lambda:end+1
            return result
        before=self.rc.time.monotonic
        try:
            with self.assertRaises(self.rc.RuntimeUnavailable):self.prepare(port=port,rpc=expired)
        finally:self.rc.time.monotonic=before

    def test_seal_requires_authenticated_context_and_v2_wrapper_stays_strict(self):
        with self.assertRaises(ValueError):self.module.OrdinaryPreparedInitial({},object())
        with self.assertRaises(ValueError):self.module.native_controls._validate_v2(self.module.native_controls._files(self.f.source))
