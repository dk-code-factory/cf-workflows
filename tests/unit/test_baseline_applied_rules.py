"""Baseline applied permits and native observations through memory read/write ports."""
import copy
import hashlib
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import tests.dk_pr_fix  # Import path only, without integration fixture ancestry.
from prfix import core, native_accept_source as source, ordinary_baseline_applied as baseline, runtime_controls as rc

ROOT = Path('/unit/baseline-applied')
DEFINITION = (b'name: "reviewer"\ndescription: "Review the assignment."\n'
    b'instructions: "Read and report."\nmodel: "unit-model"\nreasoning-effort: "high"\n')


def baseline_values():
    action = {'run_id': 'a' * 32, 'job_id': 'accept', 'step_id': 'accepted', 'iteration': 0,
        'attempt_id': 'accept-attempt', 'attempt': 1, 'generation': 1,
        'operation_key': 'accept-original', 'execution_fingerprint': 'b' * 64}
    owner = {'run_id': 'c' * 32, 'generation': 2}
    envelope = {'protocol': 'action-v1', 'phase': 'execute', 'context': action, 'runtime_owner': owner,
        'input': {'operation': 'native_accept', 'payload': {}},
        'task_state': {'socket': '/engine-task-state/rpc.sock', 'token': 'd' * 64},
        'caller_deadline': {'version': 1, 'clock': 'linux-clock-monotonic-v1', 'end_ns': 102_000_000_000,
            'scope': {'phase': 'execute', 'context': {k: v for k, v in action.items()
                if k != 'execution_fingerprint'}, 'runtime_owner': copy.deepcopy(owner)}}}
    port = source.NativeAcceptPort.from_engine_envelope(envelope)
    before = {'version': 1, 'phase': 'execute',
        'original_action': {'workflow': 'workflows/native.yml', **{k: v for k, v in action.items()
            if k not in ('execution_fingerprint', 'operation_key')}},
        'runtime_owner': owner, 'root_run_id': 'e' * 32, 'native_plan_identity': 'f' * 64,
        'package': {'name': 'cf-workflows', 'version': '1.0', 'engine_version': 'unit-version',
            'skill': 'dk-pr-fix', 'workflow': 'workflows/main.yml', 'digest': '1' * 64, 'host_digest': '2' * 64},
        'provenance': {'version': 1, 'purpose': 'workflow', 'request_id': 'request-original',
            'request_digest': '3' * 64, 'workspace_digest': '4' * 64, 'source_digest': '5' * 64,
            'host_digest': '2' * 64, 'skill': 'dk-pr-fix'}}
    files = {'workflows/native.yml': (0o644, b'{"schemas":{"task-report":{"type":"object"}}}'),
        'workflows/agents/reviewer.yaml': (0o644, DEFINITION)}
    context = source.NativeAcceptContext(files, {}, {}, {'package_prefix': ''}, before, port, ROOT, 102, _seal=source._VALIDATED)
    call = {'prompt': 'Review original', 'task_input': {'task': 'review'}, 'turns': 8}
    record = {'projection': {'delivery_call': call, 'requested_model': None,
        'prospective_component': {'workflow': 'workflows/native.yml', 'job': 'initial'},
        'definition_sha256': hashlib.sha256(DEFINITION).hexdigest(), 'definition_path': 'workflows/agents/reviewer.yaml'}}
    inputs = {'plan': 'artifacts/' + '6' * 64 + '.json', 'claim': 'claim-original',
        'agent': 'agent_' + '7' * 32, 'report': {'complete': True}, 'round': 0}
    instruction = (b'Structured output contract:\n- Return only valid JSON.\n'
        b'- Do not wrap the JSON in markdown.\n- Do not include prose before or after the JSON.\n'
        b'- The JSON must match this schema:\n{\n  "type": "object"\n}\n')
    evidence = {'version': 2, 'kind': 'helper-native-dependency-v2', 'execution_authority': 'none',
        'current_run': copy.deepcopy(before), 'coordinate': 'workflows/native.yml/jobs/initial/steps/task',
        'attempt_id': 'selected-attempt', 'selected_attempt_id': 'selected-attempt',
        'task_attempt_id': 'message-owner', 'message_owner_attempt_id': 'message-owner',
        'agent': inputs['agent'], 'invocation_id': 'original-message', 'operation_digest': '8' * 64,
        'dispatch_input_digest': '9' * 64, 'definition_sha256': hashlib.sha256(DEFINITION).hexdigest(),
        'definition_identity': 'a' * 64, 'skill_identity': '', 'session_fingerprint': 'b' * 64,
        'delivery': {'model': 'unit-model', 'effort': 'high', 'turns': 8},
        'structured_sha256': hashlib.sha256(b'{"complete":true}').hexdigest(),
        'prompt_sha256': hashlib.sha256(b'helper-native-dependency-prompt-v2\0Review original\n\n' + instruction).hexdigest(),
        'input_sha256': hashlib.sha256(b'helper-native-dependency-task-input-v2\0{"task":"review"}').hexdigest(),
        'output_sha256': hashlib.sha256(b'helper-native-dependency-output-contract-v2\0{"format":"json","schema":{"type":"object"}}').hexdigest(),
        'message': {'sequence': 1, 'generation': 1, 'status': 'succeeded'},
        'worker': {'task_turns': 8, 'remaining_turns': 7, 'status': 'idle'}}
    return envelope, context, record, inputs, evidence

class BaselineAppliedRules(unittest.TestCase):
    def setUp(self):
        clock = patch.object(rc, 'time', SimpleNamespace(monotonic=lambda: 100, monotonic_ns=lambda: 100_000_000_000))
        clock.start();self.addCleanup(clock.stop)
        self.envelope,self.context,self.record,self.inputs,self.native=baseline_values()
        self.current=rc.strict_json(self.context.before_json)
        self.plan={'logical_run':'run-original','tasks':[{'id':'review','kind':'review','definition':'reviewer','writes':False}]}
        self.original={'id':self.inputs['claim'],'task':'review','fingerprint':'original-fingerprint',
            'assignment':'artifacts/'+'1'*64+'.json','state':'claimed','agent':'','report':''}
        self.row=copy.deepcopy(self.original);self.other_session=None;self.existing=None
        self.db=Mock(spec=['execute','in_transaction']);self.db.in_transaction=False
        def execute(sql,parameters=()):
            if sql=='SELECT * FROM claims WHERE id=?':
                self.assertEqual(parameters,(self.inputs['claim'],));result=copy.deepcopy(self.row)
            elif sql=='SELECT 1 FROM claims WHERE agent=? AND task!=? LIMIT 1':
                self.assertEqual(parameters,(self.inputs['agent'],'review'));result=self.other_session
            elif sql=='SELECT 1 FROM operations WHERE id=?':
                self.assertEqual(parameters,('baseline-accept-operation',));result=self.existing
            elif sql=='INSERT INTO operations(id,kind,input,state,result) VALUES(?,?,?,?,?)':return None
            else:raise AssertionError('unexpected SQL: '+sql)
            return SimpleNamespace(fetchone=lambda:result)
        self.db.execute.side_effect=execute;self.ledger=SimpleNamespace(db=self.db)
        self.base={'claim_record':'artifacts/'+'2'*64+'.json','kind':'original-baseline'}
        self.intent=baseline._Intent(self.context,ROOT,self.ledger,self.plan,self.inputs,self.original,self.base,
            'baseline-accept-operation',None,None,_seal=baseline._SEAL)
        def rpc(descriptor,query,end):
            self.assertEqual((descriptor,query,end),(self.context.port._descriptor,{'operation':'get_current_run'},102))
            return copy.deepcopy(self.current)
        transport=patch.object(rc,'_rpc',side_effect=rpc);self.rpc=transport.start();self.addCleanup(transport.stop)
        mounted=patch.object(source.native_controls,'_files',return_value={})
        self.mounted=mounted.start();self.addCleanup(mounted.stop)
        def artifact(root,value):
            self.assertEqual(root,ROOT);return 'artifacts/'+core.digest(value)+'.json'
        writer=patch.object(core,'artifact',side_effect=artifact)
        self.artifact=writer.start();self.addCleanup(writer.stop)

    def test_valid_baseline_delivery_uses_original_definition_controls_and_no_requested_override(self):
        self.assertIsNone(self.record['projection']['requested_model'])
        self.assertEqual(self.native['delivery'],{'model':'unit-model','effort':'high','turns':8})
        self.assertIs(baseline.applied._evidence(self.native,self.context,self.record,self.inputs),self.native)

    def test_v2_source_coordinate_session_values_worker_and_digest_injuries_precede_accept_sql(self):
        baseline.applied._evidence(copy.deepcopy(self.native),self.context,self.record,self.inputs)
        for injury in ('coordinate','agent','effort','model','definition','prompt','input','output','report','remaining','message','skill','owner'):
            value=copy.deepcopy(self.native)
            if injury=='coordinate':value['coordinate']='workflows/native.yml/jobs/initial_'+'0'*20+'/steps/task'
            elif injury=='agent':value['agent']='agent_'+'8'*32
            elif injury in ('model','effort'):value['delivery'][injury]='foreign'
            elif injury=='definition':value['definition_sha256']='0'*64
            elif injury in ('prompt','input','output'):value[injury+'_sha256']='0'*64
            elif injury=='report':value['structured_sha256']='0'*64
            elif injury=='remaining':value['worker']['remaining_turns']=9
            elif injury=='message':value['message_owner_attempt_id']='foreign'
            elif injury=='skill':value['skill_identity']='1'*64
            else:value['current_run']['runtime_owner']['generation']+=1
            with self.subTest(injury=injury),self.assertRaises(rc.RuntimeUnavailable):
                baseline.applied._evidence(value,self.context,self.record,self.inputs)
        self.db.execute.assert_not_called();self.artifact.assert_not_called()

    def test_session_independence_reads_exact_original_agent_and_excludes_own_task(self):
        baseline._independent(self.ledger,self.original,self.inputs)
        self.db.execute.assert_called_once_with('SELECT 1 FROM claims WHERE agent=? AND task!=? LIMIT 1',
            (self.inputs['agent'],'review'))
        self.other_session=(1,)
        with self.assertRaises(rc.RuntimeUnavailable):baseline._independent(self.ledger,self.original,self.inputs)

    def test_permit_binding_requires_exact_ledger_root_plan_inputs_and_original_claim(self):
        with self.assertRaises(rc.RuntimeUnavailable):
            baseline._Intent(self.context,ROOT,self.ledger,self.plan,self.inputs,self.original,self.base,
                'baseline-accept-operation',None,None)
        self.assertIs(baseline._validate(self.intent,ROOT,self.ledger,self.plan,self.inputs,self.original),self.intent)
        for args in ((Path('/unit/foreign'),self.ledger,self.plan,self.inputs,self.original),
                (ROOT,object(),self.plan,self.inputs,self.original),
                (ROOT,self.ledger,{'logical_run':'foreign'},self.inputs,self.original),
                (ROOT,self.ledger,self.plan,{**self.inputs,'agent':'foreign'},self.original),
                (ROOT,self.ledger,self.plan,self.inputs,{**self.original,'state':'complete'})):
            with self.subTest(args=args),self.assertRaises(rc.RuntimeUnavailable):baseline._validate(self.intent,*args)
        with self.assertRaises(rc.RuntimeUnavailable):baseline._validate({},ROOT,self.ledger,self.plan,self.inputs,self.original)

    def test_before_update_requires_owned_transaction_unchanged_claim_and_independent_session(self):
        with self.assertRaises(rc.RuntimeUnavailable):self.intent.before_update()
        self.db.in_transaction=True;self.intent.before_update()
        self.row['state']='superseded'
        with self.assertRaises(rc.RuntimeUnavailable):self.intent.before_update()
        self.row=copy.deepcopy(self.original);self.other_session=(1,)
        with self.assertRaises(rc.RuntimeUnavailable):self.intent.before_update()
        self.artifact.assert_not_called()

    def terminal_row(self,state='complete'):
        return {**self.original,'state':state,'agent':self.inputs['agent'],'report':'artifacts/'+'3'*64+'.json'}

    def test_commit_writes_exact_terminal_claim_result_receipt_and_operation(self):
        self.db.in_transaction=True
        for state in ('complete','incomplete','optional_failed'):
            self.row=self.terminal_row(state);self.db.execute.reset_mock();self.artifact.reset_mock()
            result={'complete':state=='complete'}
            self.intent.commit(result,self.row['report'])
            expected={**self.base,'result':result,'report_reference':self.row['report'],'claim_row':self.row}
            self.artifact.assert_called_once_with(ROOT,expected)
            self.db.execute.assert_any_call('INSERT INTO operations(id,kind,input,state,result) VALUES(?,?,?,?,?)',
                ('baseline-accept-operation',baseline._KIND,core.digest(self.base),'complete',
                    'artifacts/'+core.digest(expected)+'.json'))

    def test_commit_refuses_wrong_transaction_assignment_task_fingerprint_agent_report_or_state_before_writes(self):
        with self.assertRaises(rc.RuntimeUnavailable):self.intent.commit({},'reference')
        self.db.in_transaction=True
        for key,value in (('assignment','foreign'),('task','foreign'),('fingerprint','foreign'),
                ('agent','foreign'),('report','foreign'),('state','claimed')):
            self.row=self.terminal_row();self.row[key]=value
            self.db.execute.reset_mock();self.artifact.reset_mock()
            with self.subTest(key=key),self.assertRaises(rc.RuntimeUnavailable):
                self.intent.commit({},'artifacts/'+'3'*64+'.json')
            self.artifact.assert_not_called()
            self.assertFalse(any(call.args[0].startswith('INSERT') for call in self.db.execute.call_args_list))

    def test_duplicate_operation_does_not_insert_a_second_receipt(self):
        self.db.in_transaction=True;self.row=self.terminal_row();self.existing=(1,)
        with self.assertRaises(rc.RuntimeUnavailable):self.intent.commit({},self.row['report'])
        self.assertFalse(any(call.args[0].startswith('INSERT') for call in self.db.execute.call_args_list))

    def test_owner_revocation_refuses_the_real_before_update_freshness_fence(self):
        self.db.in_transaction=True;self.current['runtime_owner']['generation']+=1
        with self.assertRaises(rc.RuntimeUnavailable):self.intent.before_update()
        self.artifact.assert_not_called()
