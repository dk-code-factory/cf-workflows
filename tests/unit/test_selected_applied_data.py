"""Engine535 producer-shaped DATA goldens and injuries; no native execution.

Fields follow HelperSelectedNativeDependencyEvidence and its actual projection
and ledger in engine5356881. Values below are controlled data, not an attested
RPC transcript, application claim, provider event or acceptance permit.
"""
import copy
import hashlib
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'cf_workflows/workflows/dk-pr-fix/workflows/helpers'))
from prfix import selected_applied_data as data


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def golden(profile=data._CODEX):
    rc = data.rc
    current = {'version': 1, 'phase': 'execute', 'original_action': {
        'workflow': 'workflows/native.yml', 'run_id': 'a' * 32, 'job_id': 'accept',
        'step_id': 'accepted', 'iteration': 1, 'attempt_id': 'helper-attempt', 'attempt': 1, 'generation': 1},
        'runtime_owner': {'run_id': 'b' * 32, 'generation': 3}, 'root_run_id': 'c' * 32,
        'native_plan_identity': digest('native-plan'), 'package': {'name': 'cf-workflows', 'version': '1.0',
        'engine_version': '0.2.16', 'skill': 'dk-pr-fix', 'workflow': 'workflows/main.yml',
        'digest': digest('package'), 'host_digest': digest('host')}, 'provenance': {'version': 1,
        'purpose': 'workflow', 'request_id': 'original-request', 'request_digest': digest('request'),
        'workspace_digest': digest('workspace'), 'source_digest': digest('source'),
        'host_digest': digest('host'), 'skill': 'dk-pr-fix'}}
    skill = {key: digest(key) for key in data._SKILL if key not in ('profile', 'resolved_effort')}
    skill.update(profile=profile, resolved_effort='high' if profile == data._CHILD else '')
    call = {'prompt': 'Inspect <original> & café', 'task_input': {'n': rc.strict_json(b'9007199254740993.0')}}
    schema = {'type': 'object', 'properties': {'n': {'type': 'number'}}}
    expected = {'current_run': current, 'capture_identity': digest('capture'),
        'coordinate': 'workflows/native.yml/jobs/initial_0123456789abcdefabcd/steps/task',
        'agent': 'agent_' + 'd' * 32, 'operation_digest': digest('native-dispatch-operation'),
        'dispatch_input_digest': digest('native-dispatch-input'), 'definition_sha256': digest('definition-bytes'),
        'definition_identity': digest('actual-definition-object'), 'delivery': {
        'model': 'gpt-5.4' if profile == data._CODEX else 'claude-sonnet-4-6', 'effort': '', 'turns': 8},
        'call': call, 'schema': schema, 'report_json': b'{"complete":true,"n":9007199254740993.0}', 'skill': skill}
    dependency = {'version': 2, 'kind': 'helper-native-dependency-v2', 'execution_authority': 'none',
        'current_run': copy.deepcopy(current), **{key: copy.deepcopy(expected[key]) for key in
        ('coordinate', 'agent', 'operation_digest', 'dispatch_input_digest', 'definition_sha256', 'definition_identity', 'delivery')},
        'attempt_id': 'selected-attempt', 'task_attempt_id': 'original-message-owner',
        'selected_attempt_id': 'selected-attempt', 'message_owner_attempt_id': 'original-message-owner',
        'invocation_id': 'message-invocation', 'skill_identity': digest('actual-skill-object'),
        'session_fingerprint': digest('actual-session'),
        'structured_sha256': hashlib.sha256(expected['report_json']).hexdigest(),
        **data.ordinary_applied.delivery_digests(call, schema), 'message': {'sequence': 1, 'generation': 1, 'status': 'succeeded'},
        'worker': {'task_turns': 8, 'remaining_turns': 7, 'status': 'idle'}}
    actual_skill = {**skill, 'identity': dependency['skill_identity'], 'invocation_id': digest('skill-plan-id')}
    observation = {'kind': 'consumption', 'key_sha256': digest('consumption-key'),
        'session_fingerprint': dependency['session_fingerprint'], 'turn_id_sha256': digest('original-turn'),
        'body_sha256': skill['entry_content_sha256'], 'raw_sha256': digest('original-native-event')}
    value = {'version': 1, 'kind': 'helper-selected-native-dependency-v1', 'execution_authority': 'none',
        'capture_identity': expected['capture_identity'], 'dependency': dependency, 'skill': actual_skill,
        'evidence': {'basis': 'original-initial-message', 'message_id': dependency['invocation_id'],
        'session_fingerprint': dependency['session_fingerprint'], 'ledger_sha256': digest('raw-ledger'),
        'observation_count': 1, 'observation_kind_counts': {'consumption': 1},
        'invocation_complete': True, 'complete': True, 'observations': [observation]}, 'children': [],
        'native_policy': {'native_effort_profile': '', 'native_policy_identity': '', 'task_policy': None},
        'usage': {'input_tokens': None, 'cached_input_tokens': None, 'output_tokens': None,
        'cost_usd': None, 'known_cost_usd': 0, 'cost_complete': False, 'complete': False,
        'invocations': 1, 'incomplete_invocations': 1},
        'uncertainty': {'active': False, 'selected_turn_uncertain': False, 'uncertain_attempts': 0,
                        'unsafe_failure': False, 'failure_class': ''}}
    if profile == data._CHILD:
        # The engine requires a complete final child usage observation. Nullable
        # counters/cost still remain unknown in the aggregate projection.
        value['usage'].update(complete=True, incomplete_invocations=0)
        for kind in ('permit', 'start', 'task', 'message', 'task', 'stop', 'result', 'parent_terminal'):
            index = len(value['evidence']['observations'])
            value['evidence']['observations'].append({'kind': 'child/' + kind, 'key_sha256': digest(str(index)),
                'session_fingerprint': dependency['session_fingerprint'], 'call_id_sha256': digest('child-call-id'),
                'raw_sha256': digest('original-child-event-' + str(index))})
        value['children'] = [{'contract_sha256': skill['children_contract_sha256'],
            'invocation_id': dependency['invocation_id'], 'parent_call_fingerprint': digest('parent-call-domain'),
            'child_id_fingerprint': digest('child-id-domain'), 'permit_fingerprint': digest('actual-permit'),
            'status': 'completed', 'result_sha256': digest('original-child-result'),
            'evidence_sha256': digest('original-child-ledger'), 'complete': True}]
        recount(value)
    return value, expected


def recount(value):
    evidence = value['evidence']; counts = {}
    for row in evidence['observations']: counts[row['kind']] = counts.get(row['kind'], 0) + 1
    evidence['observation_count'] = len(evidence['observations']); evidence['observation_kind_counts'] = counts


class SelectedAppliedData(unittest.TestCase):
    def reject(self, value, expected):
        before = data.rc.go_json(value)
        with self.assertRaises(data.rc.RuntimeUnavailable): data.validate(value, expected=expected)
        self.assertEqual(data.rc.go_json(value), before)

    def test_three_upstream_producer_shaped_profiles_return_detached_data_only(self):
        for profile in (data._CODEX, data._LOCAL, data._CHILD):
            value, expected = golden(profile); original = data.rc.go_json(value)
            result = data.validate(data.rc.strict_json(original), expected=expected)
            self.assertIs(type(result), dict); self.assertEqual(data.rc.go_json(result), original)
            result['dependency']['worker']['remaining_turns'] = 0
            self.assertEqual(value['dependency']['worker']['remaining_turns'], 7)
            self.assertEqual(expected['delivery']['turns'], 8)

    def test_raw_report_tokens_and_each_delivery_digest_are_not_normalized(self):
        value, expected = golden()
        for field in ('structured_sha256', 'prompt_sha256', 'input_sha256', 'output_sha256'):
            changed = copy.deepcopy(value); changed['dependency'][field] = digest('foreign'); self.reject(changed, expected)
        changed = copy.deepcopy(expected); changed['report_json'] = b'{"complete":true,"n":9007199254740993}'
        self.reject(value, changed)
        changed = copy.deepcopy(expected); changed['call']['task_input']['n'] = 9007199254740993
        self.reject(value, changed)
        for raw in (b'{"complete":true,"complete":true}', b'{"n":NaN}', b'{ "complete":true}'):
            changed = copy.deepcopy(expected); changed['report_json'] = raw; self.reject(value, changed)

    def test_exact_envelope_nested_v2_and_expected_field_sets_refuse_extensions(self):
        value, expected = golden()
        for key in ('version', 'kind', 'execution_authority'):
            changed = copy.deepcopy(value); changed[key] = 'foreign'; self.reject(changed, expected)
            changed = copy.deepcopy(value); changed['dependency'][key] = 'foreign'; self.reject(changed, expected)
        for changed in (dict(value, extra=True), {k: v for k, v in value.items() if k != 'children'}): self.reject(changed, expected)
        for key in expected:
            changed = copy.deepcopy(expected); changed.pop(key); self.reject(value, changed)
        changed = dict(expected, port={}); self.reject(value, changed)

    def test_current_source_capture_coordinate_and_dispatch_identities_are_exact(self):
        value, expected = golden()
        changed = copy.deepcopy(value); changed['capture_identity'] = digest('foreign'); self.reject(changed, expected)
        for field in ('coordinate', 'agent', 'operation_digest', 'dispatch_input_digest', 'definition_sha256', 'definition_identity'):
            changed = copy.deepcopy(value); changed['dependency'][field] = digest('foreign'); self.reject(changed, expected)
        for field in ('native_plan_identity', 'runtime_owner', 'package', 'original_action'):
            changed = copy.deepcopy(value); changed['dependency']['current_run'][field] = {}; self.reject(changed, expected)

    def test_self_consistent_expected_data_does_not_authenticate_a_claim_or_owner(self):
        value, expected = golden()
        value['dependency']['current_run']['runtime_owner']['generation'] = 4
        expected['current_run']['runtime_owner']['generation'] = 4
        result = data.validate(value, expected=expected)
        self.assertEqual(result['dependency']['current_run']['runtime_owner']['generation'], 4)
        self.assertIs(type(result), dict)  # no permit/seal/port to pass into app

    def test_attempt_aliases_preserve_original_owner_without_generation_order_guess(self):
        value, expected = golden(); data.validate(value, expected=expected)
        for field in ('selected_attempt_id', 'message_owner_attempt_id'):
            changed = copy.deepcopy(value); changed['dependency'][field] = 'foreign'; self.reject(changed, expected)
        changed = copy.deepcopy(value); changed['dependency']['message']['generation'] = 9
        data.validate(changed, expected=expected)
        for field, bad in (('sequence', 2), ('generation', 0), ('status', 'running')):
            changed = copy.deepcopy(value); changed['dependency']['message'][field] = bad; self.reject(changed, expected)

    def test_worker_remaining_is_observed_not_inferred_from_sequence(self):
        value, expected = golden()
        for remaining in (0, 5, 8):
            value['dependency']['worker']['remaining_turns'] = remaining
            data.validate(value, expected=expected)
        value['dependency']['worker']['status'] = 'closed'; data.validate(value, expected=expected)
        for field, bad in (('remaining_turns', -1), ('remaining_turns', 9), ('task_turns', 7), ('status', 'running')):
            changed = copy.deepcopy(value); changed['dependency']['worker'][field] = bad; self.reject(changed, expected)

    def test_all_current_skill_source_digests_profiles_and_skill_identity_are_bound(self):
        value, expected = golden()
        for key in data._SKILL:
            changed = copy.deepcopy(value); changed['skill'][key] = digest('foreign'); self.reject(changed, expected)
        for profile in ('codex-app-server@0.172.0/local-skill-no-delegation-v1', 'claude-sdk@0.3.332/local-skill-v1'):
            changed = copy.deepcopy(value); wanted = copy.deepcopy(expected)
            changed['skill']['profile'] = wanted['skill']['profile'] = profile; self.reject(changed, wanted)
        changed = copy.deepcopy(value); changed['dependency']['skill_identity'] = digest('foreign'); self.reject(changed, expected)

    def test_actual_consumption_or_original_invocation_result_pair_is_required(self):
        value, expected = golden(); value['evidence']['observations'] = []
        for kind in ('invocation', 'result'):
            value['evidence']['observations'].append({'kind': kind, 'key_sha256': digest(kind),
                'session_fingerprint': value['dependency']['session_fingerprint'],
                'call_id_sha256': digest('same-call'), 'raw_sha256': digest('raw-' + kind)})
        recount(value); data.validate(value, expected=expected)
        changed = copy.deepcopy(value); changed['evidence']['observations'][1]['call_id_sha256'] = digest('other-call')
        self.reject(changed, expected)
        value, expected = golden(); value['evidence']['observations'][0]['body_sha256'] = digest('wrong-entry')
        self.reject(value, expected)

    def test_evidence_count_session_raw_hash_completion_and_128_bound_refuse(self):
        value, expected = golden()
        for field, bad in (('complete', False), ('invocation_complete', False), ('message_id', 'foreign'),
                           ('session_fingerprint', digest('foreign')), ('observation_count', 2),
                           ('observation_kind_counts', {'result': 1})):
            changed = copy.deepcopy(value); changed['evidence'][field] = bad; self.reject(changed, expected)
        for field in ('session_fingerprint', 'raw_sha256', 'turn_id_sha256'):
            changed = copy.deepcopy(value); changed['evidence']['observations'][0][field] = ''; self.reject(changed, expected)
        value['evidence']['observations'] *= 129; recount(value); self.reject(value, expected)

    def test_local_profiles_refuse_child_rows_and_child_metadata(self):
        local, expected = golden(data._LOCAL); child, _ = golden(data._CHILD)
        local['children'] = child['children']; self.reject(local, expected)
        local, expected = golden(data._LOCAL)
        local['evidence']['observations'] += child['evidence']['observations'][1:]; recount(local); self.reject(local, expected)

    def test_required_child_complete_shape_contract_parent_message_and_lifecycle_counts(self):
        value, expected = golden(data._CHILD); data.validate(value, expected=expected)
        for field, bad in (('complete', False), ('status', 'running'), ('contract_sha256', digest('foreign')),
                           ('invocation_id', 'foreign'), ('permit_fingerprint', '')):
            changed = copy.deepcopy(value); changed['children'][0][field] = bad; self.reject(changed, expected)
        for kind in data._CHILD_KINDS:
            changed = copy.deepcopy(value)
            changed['evidence']['observations'] = [r for r in changed['evidence']['observations'] if r['kind'] != 'child/' + kind]
            recount(changed); self.reject(changed, expected)
        changed = copy.deepcopy(value); changed['evidence']['observations'][2]['call_id_sha256'] = digest('foreign')
        self.reject(changed, expected)

    def test_required_child_model_and_effort_remain_fixed(self):
        value, expected = golden(data._CHILD)
        changed = copy.deepcopy(value); wanted = copy.deepcopy(expected)
        changed['dependency']['delivery']['model'] = wanted['delivery']['model'] = 'foreign-model'; self.reject(changed, wanted)
        changed = copy.deepcopy(value); wanted = copy.deepcopy(expected)
        changed['skill']['resolved_effort'] = wanted['skill']['resolved_effort'] = ''; self.reject(changed, wanted)
        changed = copy.deepcopy(value); wanted = copy.deepcopy(expected)
        changed['dependency']['delivery']['effort'] = wanted['delivery']['effort'] = 'high'; self.reject(changed, wanted)

    def test_uncertainty_and_native_policy_never_become_selected_authority(self):
        value, expected = golden()
        for field in value['uncertainty']:
            changed = copy.deepcopy(value); changed['uncertainty'][field] = 'foreign' if field == 'failure_class' else 1
            self.reject(changed, expected)
        for field in value['native_policy']:
            changed = copy.deepcopy(value); changed['native_policy'][field] = {}; self.reject(changed, expected)
        changed = copy.deepcopy(value); changed['dependency']['effort'] = {}; self.reject(changed, expected)

    def test_usage_unknowns_are_preserved_and_false_completeness_negative_or_overflow_injuries_refuse(self):
        value, expected = golden(); result = data.validate(value, expected=expected)
        self.assertIsNone(result['usage']['input_tokens']); self.assertIsNone(result['usage']['cost_usd'])
        self.assertFalse(result['usage']['complete']); self.assertEqual(result['usage']['incomplete_invocations'], 1)
        for field, bad in (('input_tokens', -1), ('cost_usd', -1), ('known_cost_usd', True),
                           ('cost_complete', True), ('complete', True), ('invocations', 0), ('incomplete_invocations', 2)):
            changed = copy.deepcopy(value); changed['usage'][field] = bad; self.reject(changed, expected)
        value['usage'].update(input_tokens=10, cached_input_tokens=1, output_tokens=2,
            cost_usd=data.rc.strict_json(b'0.012'), known_cost_usd=data.rc.strict_json(b'0.012'),
            cost_complete=True, complete=True, incomplete_invocations=0)
        data.validate(value, expected=expected)
        value['usage']['overflow'] = True; self.reject(value, expected)

    def test_optional_current_provider_scopes_are_bound_without_serving_attestation(self):
        for profile in (data._CODEX, data._LOCAL):
            value, expected = golden(profile)
            observation = {'version': 1, 'model': 'observed-provider-model',
                'session_fingerprint': value['dependency']['session_fingerprint']}
            if profile == data._CODEX:
                observation.update(provider='codex-app-server', scope='thread_configuration', source='thread/start.model',
                    provider_version='codex_cli_rs/0.173.0', turn_id='turn-id')
            else:
                observation.update(provider='claude-sdk', scope='last_parent_response', source='sdk.assistant.message.model',
                    provider_version='claude-agent-sdk@0.3.334', response_id='response-id')
            value['dependency']['provider_model_observation'] = observation
            data.validate(value, expected=expected)
            for field in ('provider', 'scope', 'source', 'provider_version', 'session_fingerprint'):
                changed = copy.deepcopy(value); changed['dependency']['provider_model_observation'][field] = 'foreign'
                self.reject(changed, expected)

