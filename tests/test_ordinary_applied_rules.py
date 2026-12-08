"""Applied native delivery rules against literal source, message and claim values."""
import copy
import hashlib
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import tests.dk_pr_fix  # Import path only; no external workflow fixture ancestry.
from prfix import capture, core, native_accept_source as source, ordinary_applied as applied, runtime_controls as rc

ROOT = Path('/unit/ordinary-applied')
DEFINITION = (b'name: "reviewer"\ndescription: "Review the assignment."\n'
    b'instructions: "Read and report."\nmodel: "unit-model"\nreasoning-effort: "low"\n')


def applied_values():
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
    record = {'projection': {'delivery_call': call, 'requested_model': 'unit-model',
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
        'delivery': {'model': 'unit-model', 'effort': 'low', 'turns': 8},
        'structured_sha256': hashlib.sha256(b'{"complete":true}').hexdigest(),
        'prompt_sha256': hashlib.sha256(b'helper-native-dependency-prompt-v2\0Review original\n\n' + instruction).hexdigest(),
        'input_sha256': hashlib.sha256(b'helper-native-dependency-task-input-v2\0{"task":"review"}').hexdigest(),
        'output_sha256': hashlib.sha256(b'helper-native-dependency-output-contract-v2\0{"format":"json","schema":{"type":"object"}}').hexdigest(),
        'message': {'sequence': 1, 'generation': 1, 'status': 'succeeded'},
        'worker': {'task_turns': 8, 'remaining_turns': 7, 'status': 'idle'}}
    return envelope, context, record, inputs, evidence


class OrdinaryAppliedRules(unittest.TestCase):
    def setUp(self):
        clock = patch.object(rc, 'time', SimpleNamespace(monotonic=lambda: 100, monotonic_ns=lambda: 100_000_000_000))
        clock.start();self.addCleanup(clock.stop)
        self.envelope, self.context, self.claim_record, self.inputs, self.evidence = applied_values()

    def test_valid_native_delivery_and_recovery_alias_preserve_message_and_remaining(self):
        value = copy.deepcopy(self.evidence)
        self.assertIs(applied._evidence(value, self.context, self.claim_record, self.inputs), value)
        value['attempt_id'] = value['selected_attempt_id'] = 'physical-recovery-attempt'
        value['message']['generation'] = 99
        self.assertIs(applied._evidence(value, self.context, self.claim_record, self.inputs), value)
        self.assertEqual(value['task_attempt_id'], 'message-owner')
        self.assertEqual(value['worker']['remaining_turns'], 7)

    def test_exact_augmented_prompt_typed_contract_and_original_number_tokens(self):
        call={'prompt':'Inspect original','task_input':{'n':rc.strict_json(b'9007199254740993.0')}}
        schema={'type':'object','properties':{'n':{'type':'number'}}}
        expected=b'Structured output contract:\n- Return only valid JSON.\n- Do not wrap the JSON in markdown.\n- Do not include prose before or after the JSON.\n- The JSON must match this schema:\n{\n  "properties": {\n    "n": {\n      "type": "number"\n    }\n  },\n  "type": "object"\n}\n'
        got=applied.delivery_digests(call,schema)
        self.assertEqual(got['prompt_sha256'],hashlib.sha256(b'helper-native-dependency-prompt-v2\0Inspect original\n\n'+expected).hexdigest())
        self.assertEqual(got['input_sha256'],hashlib.sha256(b'helper-native-dependency-task-input-v2\0{"n":9007199254740993.0}').hexdigest())
        self.assertEqual(got['output_sha256'],hashlib.sha256(b'helper-native-dependency-output-contract-v2\0{"format":"json","schema":{"properties":{"n":{"type":"number"}},"type":"object"}}').hexdigest())
        changed=copy.deepcopy(call);changed['task_input']['n']=9007199254740993
        self.assertNotEqual(applied.delivery_digests(changed,schema)['input_sha256'],got['input_sha256'])

    def test_native_delivery_result_message_and_budget_injuries_refuse_before_sql(self):
        applied._evidence(copy.deepcopy(self.evidence),self.context,self.claim_record,self.inputs)
        for injury in ('kind','version','authority','coordinate','agent','alias','prompt','input','output','definition','model','effort','turns','structured','sequence','generation','message-status','worker-status','remaining','remaining-ceiling','extra','owner'):
            value=copy.deepcopy(self.evidence)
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
            with self.subTest(injury=injury),self.assertRaises(rc.RuntimeUnavailable):applied._evidence(value,self.context,self.claim_record,self.inputs)

    def test_current_allowance_is_not_inferred_historical_message_consumption(self):
        context=self.context
        for remaining in (0,8):
            value=copy.deepcopy(self.evidence);value['worker']['remaining_turns']=remaining
            self.assertEqual(applied._evidence(value,context,self.claim_record,self.inputs)['worker']['remaining_turns'],remaining)

    def test_optional_scoped_observations_are_typed_and_bound_without_serving_claim(self):
        context=self.context
        value=copy.deepcopy(self.evidence);value['provider_model_observation']={'version':1,'provider':'codex-app-server',
            'scope':'thread_configuration','source':'thread/start.model','model':value['delivery']['model'],
            'provider_version':'codex_cli_rs/0.172.0','session_fingerprint':value['session_fingerprint'],'turn_id':'original-turn'}
        self.assertIs(applied._evidence(value,context,self.claim_record,self.inputs),value)
        for injury in ('foreign-session','extra','wrong-scope','wrong-provider','wrong-response','bad-version'):
            changed=copy.deepcopy(value);observation=changed['provider_model_observation']
            if injury=='foreign-session':observation['session_fingerprint']='0'*64
            elif injury=='extra':observation['attested']=True
            elif injury=='wrong-scope':observation['scope']='all_tokens'
            elif injury=='wrong-provider':observation['provider']='foreign'
            elif injury=='wrong-response':observation['response_id']='not-a-codex-observation'
            else:observation['version']=True
            with self.subTest(injury=injury),self.assertRaises(ValueError):applied._evidence(changed,context,self.claim_record,self.inputs)
        # Cross-binding the optional controller effort evidence is pure parsing;
        # this Codex fixture grants no Claude runtime/profile credit.
        effort={'profile':'claude-sdk@0.3.332/cli-2.1.332/sonnet46-native-high-v1',
            'model':'claude-sonnet-4-6','requested':'high','applied':'high',
            **{key:value[key] for key in ('definition_identity','agent','invocation_id','task_attempt_id','session_fingerprint')}}
        projected={**value,'delivery':{'model':'claude-sonnet-4-6','effort':'high','turns':8},'effort':effort}
        applied._observations(projected)
        for key in effort:
            changed=copy.deepcopy(projected);changed['effort'][key]='foreign'
            with self.subTest(effort=key),self.assertRaises(ValueError):applied._observations(changed)

    def test_physical_accept_port_and_current_source_coordinate_are_closed(self):
        port = source.NativeAcceptPort.from_engine_envelope(self.envelope)
        self.assertEqual(source.current(rc.strict_json(self.context.before_json), port), '')
        for injury in ('operation', 'job', 'step', 'missing-end', 'expired', 'token'):
            envelope = copy.deepcopy(self.envelope)
            if injury == 'operation':envelope['input']['operation'] = 'claim'
            elif injury == 'job':envelope['context']['job_id'] = 'action'
            elif injury == 'step':envelope['context']['step_id'] = 'task'
            elif injury == 'missing-end':del envelope['caller_deadline']
            elif injury == 'expired':envelope['caller_deadline']['end_ns'] = 1
            else:envelope['task_state']['token'] = 'foreign'
            with self.subTest(injury=injury), self.assertRaises(ValueError):
                source.NativeAcceptPort.from_engine_envelope(envelope)
        for key, value in (('workflow', 'foreign/workflows/helper.yml'), ('job_id', 'foreign'), ('step_id', 'foreign')):
            before = rc.strict_json(self.context.before_json);before['original_action'][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):source.current(before, port)

    def test_nonzero_round_refuses_before_any_source_artifact_or_database_read(self):
        ledger = object.__new__(core.Ledger);ledger.read_only = False
        ledger.db = Mock(spec=['execute', 'in_transaction']);ledger.db.in_transaction = False
        provider = object.__new__(capture.GitHub)
        with patch.object(core, 'read_artifact', side_effect=AssertionError('unexpected artifact read')) as read, \
                patch.object(rc, '_rpc', side_effect=AssertionError('unexpected engine read')) as rpc:
            for round_number in (1, True, -1):
                inputs = {**self.inputs, 'round': round_number}
                with self.subTest(round=round_number), self.assertRaises(rc.RuntimeUnavailable):
                    applied.accept(self.context.port, ROOT, ledger, {}, inputs, provider=provider)
        read.assert_not_called();rpc.assert_not_called();ledger.db.execute.assert_not_called()

    def test_applied_result_is_sealed_and_detaches_original_result_and_evidence(self):
        with self.assertRaises(ValueError):applied.AppliedResult({}, {}, False)
        result = {'claim': 'original'};evidence = {'kind': 'observed'}
        value = applied.AppliedResult(result, evidence, True, _seal=applied._VALIDATED)
        result['claim'] = 'foreign';evidence['kind'] = 'foreign'
        self.assertEqual(rc.strict_json(value.result_json), {'claim': 'original'})
        self.assertEqual(rc.strict_json(value.evidence_json), {'kind': 'observed'})
        self.assertTrue(value.reentry)
