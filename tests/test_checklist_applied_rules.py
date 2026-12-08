"""Checklist acceptance rules over literal envelopes, delivery and result rows."""
import copy
import hashlib
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import tests.dk_pr_fix  # Helper import path only; no fixture module ancestry.
from prfix import core, native_accept_source as source, ordinary_checklist_applied as applied, runtime_controls as rc
# app.accept imports these before its permit guards; preload rule dependencies.
from prfix import ci_retry, decisions, drafting, splitting, feedback, responses

ROOT = Path('/unit/checklist-applied')


def checklist_values(phase='execute'):
    action = {'run_id': 'a' * 32, 'job_id': 'accept', 'step_id': 'accepted', 'iteration': 0,
        'attempt_id': 'accept-original', 'attempt': 1, 'generation': 1,
        'operation_key': 'accept-operation', 'execution_fingerprint': 'b' * 64}
    owner = {'run_id': 'c' * 32, 'generation': 2}
    report = {'complete': True}
    selected = {'agent': 'agent_' + 'd' * 32, 'report': report, 'status': 'succeeded',
        'error': '', 'failure_class': '', 'unsafe_failure_class': ''}
    wire = {'plan': 'artifacts/' + '1' * 64 + '.json', 'claim': 'claim-original', 'mode': 'checklist',
        'round': 1, 'publication': '', 'results': {'initial': {'status': 'skipped', 'output': {}},
            'retry': {'status': 'skipped', 'output': {}}, 'checklist': {'status': 'succeeded', 'output': selected}}}
    envelope = {'protocol': 'action-v1', 'phase': phase, 'context': action, 'runtime_owner': owner,
        'input': wire, 'task_state': {'socket': '/engine-task-state/rpc.sock', 'token': '2' * 64},
        'caller_deadline': {'version': 1, 'clock': 'linux-clock-monotonic-v1', 'end_ns': 2_000_000_000,
            'scope': {'phase': phase, 'context': {k: v for k, v in action.items()
                if k != 'execution_fingerprint'}, 'runtime_owner': copy.deepcopy(owner)}}}
    before = {'version': 1, 'phase': phase,
        'original_action': {'workflow': 'workflows/native.yml', **{k: v for k, v in action.items()
            if k not in ('execution_fingerprint', 'operation_key')}},
        'runtime_owner': owner, 'root_run_id': '3' * 32, 'native_plan_identity': '4' * 64,
        'package': {'name': 'cf-workflows', 'version': '1.0', 'engine_version': 'unit-version',
            'skill': 'dk-pr-fix', 'workflow': 'workflows/main.yml', 'digest': '5' * 64, 'host_digest': '6' * 64},
        'provenance': {'version': 1, 'purpose': 'workflow', 'request_id': 'request-original',
            'request_digest': '7' * 64, 'workspace_digest': '8' * 64, 'source_digest': '9' * 64,
            'host_digest': '6' * 64, 'skill': 'dk-pr-fix'}}
    port = source.NativeAcceptPort.from_original_envelope(envelope)
    files = {'workflows/native.yml': (0o644, b'{"schemas":{"task-report":{"type":"object"}}}')}
    context = source.NativeAcceptContext(files, {}, {}, {}, before, port, ROOT, 2.0, _seal=source._VALIDATED)
    controls = {'agent': selected['agent'], 'session_fingerprint': 'a' * 64,
        'definition_sha256': 'b' * 64, 'definition_identity': 'c' * 64,
        'delivery': {'model': 'unit-model', 'effort': 'high', 'turns': 8}}
    # Digest inputs are literal protocol bytes, independent of delivery_digests().
    instruction = (b'Structured output contract:\n- Return only valid JSON.\n'
        b'- Do not wrap the JSON in markdown.\n- Do not include prose before or after the JSON.\n'
        b'- The JSON must match this schema:\n{\n  "type": "object"\n}\n')
    prompt_sha = hashlib.sha256(b'helper-native-dependency-prompt-v2\0review prompt\n\n' + instruction).hexdigest()
    input_sha = hashlib.sha256(b'helper-native-dependency-task-input-v2\0{"task":"review"}').hexdigest()
    output_sha = hashlib.sha256(b'helper-native-dependency-output-contract-v2\0{"format":"json","schema":{"type":"object"}}').hexdigest()
    prepared = {'native': {**copy.deepcopy(controls),
        'continuation': {'workflow': 'workflows/native.yml', 'run_id': action['run_id'],
            'job_id': 'checklist', 'step_id': 'task', 'iteration': 1},
        'latest': {'invocation_id': 'first-invocation', 'message_owner_attempt_id': 'first-message-owner', 'sequence': 1},
        'worker': {'task_turns': 8}, 'output_contract_sha256': output_sha},
        'output': {'prompt': 'review prompt', 'task_input': {'task': 'review'}}}
    native = {'version': 2, 'kind': 'helper-native-dependency-v2', 'execution_authority': 'none',
        'current_run': copy.deepcopy(before), 'coordinate': 'workflows/native.yml/jobs/checklist/steps/task',
        'attempt_id': 'selected-recovery', 'selected_attempt_id': 'selected-recovery',
        'task_attempt_id': 'second-message-owner', 'message_owner_attempt_id': 'second-message-owner',
        'invocation_id': 'second-invocation', 'operation_digest': 'd' * 64, 'dispatch_input_digest': 'e' * 64,
        'skill_identity': '', **copy.deepcopy(controls),
        'structured_sha256': hashlib.sha256(b'{"complete":true}').hexdigest(),
        'prompt_sha256': prompt_sha, 'input_sha256': input_sha, 'output_sha256': output_sha,
        'message': {'sequence': 2, 'generation': 1, 'status': 'succeeded'},
        'worker': {'task_turns': 8, 'remaining_turns': 5, 'status': 'idle'}}
    _, inputs = applied._wire(envelope)
    return envelope, context, prepared, native, inputs


class ChecklistAppliedRules(unittest.TestCase):
    def setUp(self):
        clock = patch.object(rc, 'time', SimpleNamespace(monotonic=lambda: 1, monotonic_ns=lambda: 1_000_000_000))
        clock.start();self.addCleanup(clock.stop)
        self.envelope, self.context, self.prepared, self.native, self.inputs = checklist_values()

    def test_valid_wire_and_native_delivery_preserve_original_values_and_remaining(self):
        original = copy.deepcopy(self.envelope)
        wire, inputs = applied._wire(self.envelope)
        self.assertEqual(wire, self.envelope['input']);self.assertFalse(inputs['retried'])
        self.assertIs(applied._native(self.native,self.context,self.prepared,self.inputs), self.native)
        self.assertEqual(self.envelope,original)
        for remaining in (0,8):
            value=copy.deepcopy(self.native);value['worker']['remaining_turns']=remaining
            self.assertEqual(applied._native(value,self.context,self.prepared,self.inputs)['worker']['remaining_turns'],remaining)

    def test_flat_original_wire_refuses_wrappers_wrong_modes_rounds_and_noncanonical_branches_before_source_read(self):
        module=applied;envelope=copy.deepcopy(self.envelope);native=copy.deepcopy(self.native)
        module._wire(envelope)
        for injury in ('wrapped','mode','round0','round2','round-bool','publication','extra','initial-active','retry-active','status','error'):
            value=copy.deepcopy(envelope)
            if injury=='wrapped':value['input']={'operation':'native_accept','payload':value['input']}
            elif injury=='mode':value['input']['mode']='retry'
            elif injury=='round0':value['input']['round']=0
            elif injury=='round2':value['input']['round']=2
            elif injury=='round-bool':value['input']['round']=True
            elif injury=='publication':value['input']['publication']='foreign'
            elif injury=='extra':value['input']['selector']='foreign'
            elif injury=='initial-active':value['input']['results']['initial']['status']='succeeded'
            elif injury=='retry-active':value['input']['results']['retry']['status']='succeeded'
            elif injury=='status':value['input']['results']['checklist']['output']['status']='failed'
            else:value['input']['results']['checklist']['output']['error']='unknown'
            with self.subTest(injury=injury),self.assertRaises(rc.RuntimeUnavailable):module._wire(value)


    def test_native_identity_prompt_contract_scope_and_current_worker_injuries_refuse_before_report_sql(self):
        module=applied;envelope=copy.deepcopy(self.envelope);native=copy.deepcopy(self.native)
        module._native(native,self.context,self.prepared,self.inputs)
        for path,value in ((('coordinate',),'workflows/native.yml/jobs/initial/steps/task'),(('current_run','runtime_owner','generation'),99),
                (('agent',),'agent_'+'0'*32),(('session_fingerprint',),'0'*64),(('definition_identity',),'0'*64),
                (('delivery','effort'),'foreign'),(('delivery','turns'),True),(('message','sequence'),1),
                (('message','generation'),False),(('message','status'),'failed'),(('worker','status'),'closed'),
                (('worker','remaining_turns'),9),(('prompt_sha256',),'0'*64),(('input_sha256',),'0'*64),
                (('output_sha256',),'0'*64),(('structured_sha256',),'0'*64),(('skill_identity',),'foreign')):
            injured=copy.deepcopy(native);target=injured
            for k in path[:-1]:target=target[k]
            target[path[-1]]=value
            with self.subTest(path=path),self.assertRaises(rc.RuntimeUnavailable):
                module._native(injured,self.context,self.prepared,self.inputs)


    def test_original_app_parser_must_preserve_every_authenticated_numeric_token(self):
        module=applied;envelope=copy.deepcopy(self.envelope);native=copy.deepcopy(self.native)
        for raw in (b'{"value":0.1}',b'{"value":1.0}',b'{"value":9007199254740993}'):
            self.assertEqual(rc.go_json(module._application_json(raw)),raw)
        for raw in (b'{"value":1e3}',b'{"value":9007199254740993.0}',b'{"value":-0}',
                    b'{"value":0.10000000000000001}',b'{"value":1,"value":2}',b'{"value":NaN}'):
            with self.subTest(raw=raw),self.assertRaises((ValueError,rc.RuntimeUnavailable)):
                module._application_json(raw)

    def test_unsealed_or_combined_permits_refuse_after_only_the_claim_read(self):
        row={'id':'claim-original','task':'review','state':'incomplete'}
        db=Mock(spec=['execute'])
        def read(sql, parameters=()):
            self.assertEqual((sql,parameters),('SELECT * FROM claims WHERE id=?',('claim-original',)))
            return SimpleNamespace(fetchone=lambda: copy.deepcopy(row))
        db.execute.side_effect=read;ledger=SimpleNamespace(db=db)
        plan={'tasks':[{'id':'review'}]}
        for kwargs in ({'_ordinary_checklist':object()}, {'_ordinary_checklist':object(),'_ordinary_applied':object()},
                {'_ordinary_checklist':object(),'_ordinary_source':object()}):
            with self.subTest(kwargs=kwargs),self.assertRaises(ValueError):
                applied.app.accept(ROOT,None,ledger,plan,self.inputs,**kwargs)
        self.assertEqual(db.execute.call_count,3)

    def test_sealed_permit_binds_original_claim_plan_inputs_root_and_ledger(self):
        ledger=object();plan={'logical_run':'original-run'};claim={'id':'original-claim'}
        intent=applied._Intent(self.context,ROOT,ledger,plan,self.inputs,claim,{},self.prepared,'outer','inner',_seal=applied._SEAL)
        with patch.object(source.native_controls,'_files',return_value={}):
            self.assertIs(applied._validate(intent,ROOT,ledger,plan,self.inputs,claim),intent)
            for args in ((Path('/unit/foreign'),ledger,plan,self.inputs,claim),
                    (ROOT,object(),plan,self.inputs,claim),(ROOT,ledger,{'logical_run':'foreign'},self.inputs,claim),
                    (ROOT,ledger,plan,{**self.inputs,'claim':'foreign'},claim),
                    (ROOT,ledger,plan,self.inputs,{'id':'foreign'})):
                with self.subTest(args=args),self.assertRaises(rc.RuntimeUnavailable):applied._validate(intent,*args)

    def test_result_rows_bind_exact_stored_report_submission_and_accepted_coverage(self):
        assignment={'task':{'kind':'review','checklist':[]},'findings':[]}
        claim={'id':'claim-original','task':'review','report':'artifacts/'+'1'*64+'.json',
            'state':'complete','coverage':'accepted-fingerprint'}
        encoded=core.canonical(self.inputs['report']).decode()
        observed={'report':{'claim':claim['id'],'agent':self.inputs['agent'],'round':1,'report':copy.deepcopy(self.inputs['report'])},
            'submitted':(self.inputs['agent'],encoded),'rejected':None,
            'accepted':('review','review','accepted-fingerprint',self.inputs['agent'],encoded)}
        db=Mock(spec=['execute'])
        def execute(sql,parameters=()):
            self.assertEqual(parameters,(claim['report'],) if 'accepted_reports' in sql else (claim['id'],))
            if sql=='SELECT agent,report,reason FROM report_rejections WHERE claim_id=? AND round=1':key='rejected'
            elif sql=='SELECT agent,report FROM submissions WHERE claim_id=? AND round=1':key='submitted'
            elif sql=='SELECT task,kind,fingerprint,agent,report FROM accepted_reports WHERE reference=?':key='accepted'
            else:raise AssertionError('unexpected SQL: '+sql)
            return SimpleNamespace(fetchone=lambda: observed[key])
        db.execute.side_effect=execute;ledger=SimpleNamespace(db=db)
        result={'claim':claim['id'],'complete':True,'agent':self.inputs['agent'],'settled':True,'report':claim['report'],
            'feedback':{'checklist':[],'prior_report':claim['report'],'original_findings':[]}}
        def read(root,reference):
            self.assertEqual((root,reference),(ROOT,claim['report']));return copy.deepcopy(observed['report'])
        with patch.object(core,'read_artifact',side_effect=read):
            applied._result_rows(ROOT,ledger,claim,assignment,self.inputs,result)
            for injury in ('submission','coverage','result','round','agent'):
                old=copy.deepcopy(observed);changed_result=copy.deepcopy(result)
                if injury=='submission':observed['submitted']=None
                elif injury=='coverage':observed['accepted']=('review','review','foreign',self.inputs['agent'],encoded)
                elif injury=='result':changed_result['complete']=False
                elif injury=='round':observed['report']['round']=True
                else:observed['report']['agent']='foreign'
                with self.subTest(injury=injury),self.assertRaises(rc.RuntimeUnavailable):
                    applied._result_rows(ROOT,ledger,claim,assignment,self.inputs,changed_result)
                observed.clear();observed.update(old)
            observed['report']['contract_error']='invalid checklist';observed['submitted']=None
            observed['rejected']=(self.inputs['agent'],encoded,'invalid checklist')
            rejected_claim={**claim,'state':'incomplete','coverage':''}
            rejected_result={**result,'complete':False,'settled':False,
                'feedback':{**result['feedback'],'contract_error':'invalid checklist'}}
            applied._result_rows(ROOT,ledger,rejected_claim,assignment,self.inputs,rejected_result)
            observed['submitted']=(self.inputs['agent'],encoded)
            with self.assertRaises(rc.RuntimeUnavailable):
                applied._result_rows(ROOT,ledger,rejected_claim,assignment,self.inputs,rejected_result)
