"""Checklist-history rules against memory values, without workflows or a ledger.

Only the retained artifact read is substituted. The native, source-current,
message, usage and receipt validators all execute their production rules.
"""
import copy
import hashlib
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import tests.dk_pr_fix  # Install the helper import path; no workflow fixtures.
from prfix import ordinary_checklist_history as history
from prfix import ordinary_checklist_source as source
from prfix import runtime_controls as rc


ROOT = Path('/unit/checklist-history')
CLAIM_REFERENCE = 'artifacts/' + '1' * 64 + '.json'


def envelope(round_number=2):
    context = {'run_id': 'a' * 32, 'job_id': 'prepare', 'step_id': 'check', 'iteration': 0,
               'attempt_id': 'round2-attempt', 'attempt': 1, 'generation': 1,
               'operation_key': 'round2-check', 'execution_fingerprint': 'f' * 64}
    owner = {'run_id': 'b' * 32, 'generation': 2}
    return {'protocol': 'action-v1', 'phase': 'execute', 'context': context,
            'runtime_owner': owner, 'task_state': {'socket': '/engine-task-state/rpc.sock', 'token': 'c' * 64},
            'input': {'plan': 'artifacts/' + '2' * 64 + '.json', 'claim': 'original-claim',
                      'agent': 'agent_' + '3' * 32, 'round': round_number, 'publication': ''},
            'caller_deadline': {'version': 1, 'clock': 'linux-clock-monotonic-v1', 'end_ns': 2_000_000_000,
                'scope': {'phase': 'execute', 'context': {k: v for k, v in context.items()
                    if k != 'execution_fingerprint'}, 'runtime_owner': copy.deepcopy(owner)}}}


def history_values():
    """Explicit observations and retained facts at the validator's read boundary."""
    original = envelope()
    action = {k: v for k, v in original['context'].items()
              if k not in ('execution_fingerprint', 'operation_key')}
    before = {'version': 1, 'phase': 'execute',
        'original_action': {'workflow': 'workflows/native.yml', **action},
        'runtime_owner': copy.deepcopy(original['runtime_owner']), 'root_run_id': 'd' * 32,
        'native_plan_identity': 'e' * 64,
        'package': {'name': 'cf-workflows', 'version': '1.0', 'engine_version': 'unit-version',
            'skill': 'dk-pr-fix', 'workflow': 'workflows/main.yml', 'digest': '1' * 64, 'host_digest': '2' * 64},
        'provenance': {'version': 1, 'purpose': 'workflow', 'request_id': 'original-request',
            'request_digest': '3' * 64, 'workspace_digest': '4' * 64, 'source_digest': '5' * 64,
            'host_digest': '2' * 64, 'skill': 'dk-pr-fix'}}
    port = source.CheckPreparePort.from_original_envelope(original)
    context = SimpleNamespace(before_json=rc.go_json(before), port=port)
    common = {'agent': original['input']['agent'], 'session_fingerprint': '6' * 64,
              'definition_sha256': '7' * 64, 'definition_identity': '8' * 64,
              'delivery': {'model': 'unit-model', 'effort': 'high', 'turns': 8}}
    messages = []
    natives = []
    for number in (1, 2):
        message = {'selected_attempt_id': 'selected-' + str(number),
            'message_owner_attempt_id': 'owner-' + str(number), 'invocation_id': 'invocation-' + str(number),
            'sequence': number, 'generation': 1, 'status': 'succeeded',
            'operation_digest': str(number) * 64, 'dispatch_input_digest': str(number + 1) * 64,
            'structured_sha256': str(number + 2) * 64, 'prompt_sha256': str(number + 3) * 64,
            'input_sha256': str(number + 4) * 64, 'output_sha256': str(number + 5) * 64}
        messages.append(message)
        natives.append({**copy.deepcopy(common), **copy.deepcopy(message),
            'message': {key: message[key] for key in ('sequence', 'generation', 'status')},
            'coordinate': 'workflows/native.yml/jobs/checklist/steps/task',
            'current_run': {'original_action': {'run_id': '9' * 32}}})
    parent = {'workflow': 'workflows/task.yml', 'run_id': 'b' * 32, 'job_id': 'checklist', 'iteration': 1}
    facts = {'native_messages': natives, 'claim_reference': CLAIM_REFERENCE,
             'parent': parent, 'source': {'capture_identity': 'c' * 64, 'package_prefix': ''}}
    grant = {'mode': 'read-only', 'provider': 'unit-provider', 'profile': 'read-only-v1', 'native_tools': ['Read']}
    grant_bytes = b'{' + b','.join(rc.go_json(k) + b':' + rc.go_json(grant[k])
        for k in ('mode', 'provider', 'profile', 'native_tools')) + b'}'
    receipt_owner = {'agent': common['agent'], 'invocation_id': messages[-1]['invocation_id'],
        'task_attempt_id': messages[-1]['message_owner_attempt_id'],
        'session_fingerprint': common['session_fingerprint']}
    evidence = {**copy.deepcopy(common), 'version': 1, 'kind': 'helper-native-continuation-v1',
        'execution_authority': 'none', 'current_run': before, 'capture_identity': facts['source']['capture_identity'],
        'parent': {**parent, 'iteration': 2},
        'producer': {'workflow': 'workflows/native.yml', 'run_id': '9' * 32,
            'job_id': 'checklist', 'step_id': 'task', 'iteration': 1},
        'continuation': {'workflow': 'workflows/native.yml', 'run_id': original['context']['run_id'],
            'job_id': 'checklist', 'step_id': 'task', 'iteration': 1},
        'original': copy.deepcopy(messages[0]), 'latest': copy.deepcopy(messages[-1]), 'messages': messages,
        'role': 'reader', 'output_contract_sha256': natives[0]['output_sha256'],
        'native_effort_profile': 'unit-high-v1', 'native_policy_identity': hashlib.sha256(grant_bytes).hexdigest(),
        'worker': {'task_turns': 8, 'remaining_turns': 3, 'status': 'idle'},
        'usage': {'input_tokens': None, 'cached_input_tokens': None, 'output_tokens': None,
            'cost_usd': None, 'known_cost_usd': 0, 'cost_complete': False, 'complete': False,
            'invocations': 2, 'incomplete_invocations': 2},
        'uncertainty': {'active': False, 'uncertain': False, 'failure_class': ''},
        'applied_effort': {**receipt_owner, 'profile': 'unit-high-v1', 'model': 'unit-model',
            'requested': 'high', 'applied': 'high', 'definition_identity': common['definition_identity']},
        'applied_policy': {**receipt_owner, 'grant': grant, 'formatting_tool': True, 'native_role': 'reader'}}
    artifact = {'inspection': {'controls': {'selected_role': 'reader',
        'effective_controls': {'effort_profile': 'unit-high-v1', 'native_tools': ['Read']}}}}
    return context, facts, evidence, artifact


class NativeHistoryRules(unittest.TestCase):
    def setUp(self):
        clock = patch.object(rc.time, 'monotonic_ns', return_value=1_000_000_000)
        clock.start(); self.addCleanup(clock.stop)
        self.context, self.facts, self.evidence, self.artifact = history_values()
        def read(root, reference):
            self.assertEqual((root, reference), (ROOT, CLAIM_REFERENCE))
            return copy.deepcopy(self.artifact)
        reader = patch.object(history.core, 'read_artifact', side_effect=read)
        self.reader = reader.start(); self.addCleanup(reader.stop)

    def validate(self, evidence):
        return history._native(evidence, self.context, self.facts, ROOT)

    def _historical_case(self, path, value):
        injured = copy.deepcopy(self.evidence)
        target = injured
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
        # Match the duplicated projection so the historical owner/digest rule is tested.
        injured['original'] = copy.deepcopy(injured['messages'][0])
        injured['latest'] = copy.deepcopy(injured['messages'][-1])
        self.assertEqual(self.validate(copy.deepcopy(self.evidence)), self.evidence)
        with self.subTest(path=path), self.assertRaises(ValueError):
            self.validate(injured)

    def test_valid_history_reads_only_the_original_claim_artifact(self):
        self.assertEqual(self.validate(copy.deepcopy(self.evidence)), self.evidence)
        self.reader.assert_called_once_with(ROOT, CLAIM_REFERENCE)

    def test_all_historical_messages_parent_child_controls_usage_and_uncertainty_injuries_refuse(self):
        self._historical_case(('messages', 0, 'invocation_id'),'foreign-original')

    def test_historical_messages_1_message_owner_attempt_id_2_refuses(self):
        self._historical_case(('messages', 1, 'message_owner_attempt_id'),'foreign-owner')

    def test_historical_messages_0_operation_digest_3_refuses(self):
        self._historical_case(('messages', 0, 'operation_digest'),'0000000000000000000000000000000000000000000000000000000000000000')

    def test_historical_messages_1_dispatch_input_digest_4_refuses(self):
        self._historical_case(('messages', 1, 'dispatch_input_digest'),'0000000000000000000000000000000000000000000000000000000000000000')

    def test_historical_messages_0_prompt_sha256_5_refuses(self):
        self._historical_case(('messages', 0, 'prompt_sha256'),'0000000000000000000000000000000000000000000000000000000000000000')

    def test_historical_messages_1_structured_sha256_6_refuses(self):
        self._historical_case(('messages', 1, 'structured_sha256'),'0000000000000000000000000000000000000000000000000000000000000000')

    def test_historical_messages_1_generation_7_refuses(self):
        self._historical_case(('messages', 1, 'generation'),99)

    def test_historical_messages_1_selected_attempt_id_8_refuses(self):
        self._historical_case(('messages', 1, 'selected_attempt_id'),'')

    def test_historical_parent_iteration_9_refuses(self):
        self._historical_case(('parent', 'iteration'),3)

    def test_historical_parent_run_id_10_refuses(self):
        self._historical_case(('parent', 'run_id'),'foreign-parent')

    def test_historical_producer_run_id_11_refuses(self):
        self._historical_case(('producer', 'run_id'),'foreign-producer')

    def test_historical_continuation_run_id_12_refuses(self):
        self._historical_case(('continuation', 'run_id'),'foreign-child')

    def test_historical_continuation_iteration_13_refuses(self):
        self._historical_case(('continuation', 'iteration'),True)

    def test_historical_role_14_refuses(self):
        self._historical_case(('role',),'foreign')

    def test_historical_definition_identity_15_refuses(self):
        self._historical_case(('definition_identity',),'0000000000000000000000000000000000000000000000000000000000000000')

    def test_historical_delivery_effort_16_refuses(self):
        self._historical_case(('delivery', 'effort'),'foreign')

    def test_historical_worker_remaining_turns_17_refuses(self):
        self._historical_case(('worker', 'remaining_turns'),0)

    def test_historical_worker_remaining_turns_18_refuses(self):
        self._historical_case(('worker', 'remaining_turns'),9)

    def test_historical_worker_status_19_refuses(self):
        self._historical_case(('worker', 'status'),'closed')

    def test_historical_uncertainty_uncertain_20_refuses(self):
        self._historical_case(('uncertainty', 'uncertain'),True)

    def test_historical_usage_invocations_21_refuses(self):
        self._historical_case(('usage', 'invocations'),1)

    def test_historical_usage_incomplete_invocations_22_refuses(self):
        self._historical_case(('usage', 'incomplete_invocations'),3)

    def test_historical_capture_identity_23_refuses(self):
        self._historical_case(('capture_identity',),'0000000000000000000000000000000000000000000000000000000000000000')


class RoundInputRules(unittest.TestCase):
    def setUp(self):
        clock = patch.object(rc.time, 'monotonic_ns', return_value=1_000_000_000)
        clock.start(); self.addCleanup(clock.stop)

    def _round_case(self, injury):
        original = envelope()
        if injury == 'round3':
            original['input']['round'] = 3
        elif injury == 'round1':
            original['input']['round'] = 1
        else:
            original['caller_deadline']['end_ns'] = 1_000_000_000
        with patch.object(rc, '_rpc', side_effect=AssertionError('unexpected engine read')) as rpc:
            with self.assertRaises(rc.RuntimeUnavailable):
                port = source.CheckPreparePort.from_original_envelope(original)
                history.observe(port, ROOT, object(), {})
        rpc.assert_not_called()

    def test_round3_without_genuine_previous_producer_round1_and_expired_carrier_refuse_before_source(self):
        self._round_case('round3')

    def test_round2_round1_refuses_before_source(self):
        self._round_case('round1')

    def test_round2_expired_refuses_before_source(self):
        self._round_case('expired')
