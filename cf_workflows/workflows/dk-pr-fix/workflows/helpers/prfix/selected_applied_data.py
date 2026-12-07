"""Pure selected initial-result DATA validation; no acceptance authority.

`expected` is untrusted data here. A future caller must independently bind it
to the genuine claim, current native source and original dispatch. In particular
operation/dispatch/definition identities do not come from a helper-input hash.
No port, sealed permit, application call, journal read or native turn is granted.
"""
import copy
from decimal import Decimal
import hashlib
import re

from . import ordinary_applied, runtime_controls as rc

_FIELDS = ('version', 'kind', 'execution_authority', 'capture_identity', 'dependency',
           'skill', 'evidence', 'children', 'native_policy', 'usage', 'uncertainty')
_SKILL = ('binding_identity', 'source_digest', 'profile', 'entry_content_sha256',
          'manifest_sha256', 'occurrence_sha256', 'arguments_sha256', 'resources_sha256',
          'effective_tools_sha256', 'children_contract_sha256', 'resolved_effort')
_EXPECTED = ('current_run', 'capture_identity', 'coordinate', 'agent', 'operation_digest',
             'dispatch_input_digest', 'definition_sha256', 'definition_identity', 'delivery',
             'call', 'schema', 'report_json', 'skill')
_CODEX = 'codex-app-server@0.173.0/local-skill-no-delegation-v1'
_LOCAL = 'claude-sdk@0.3.334/local-skill-v1'
_CHILD = 'claude-sdk@0.3.334/sonnet46-one-read-child-v1'
_CHILD_KINDS = ('permit', 'start', 'stop', 'message', 'task', 'result', 'parent_terminal')


def _same(left, right):
    rc._require(rc.go_json(left) == rc.go_json(right))


def _current(value, expected):
    _same(value, expected)
    rc._keys(value, ('version', 'phase', 'original_action', 'runtime_owner', 'root_run_id',
                    'native_plan_identity', 'package', 'provenance'))
    rc._require(value['phase'] in ('execute', 'reconcile', 'validate_checkpoint'))
    action = value['original_action']
    rc._keys(action, ('workflow', 'run_id', 'job_id', 'step_id', 'iteration', 'attempt_id', 'attempt', 'generation'))
    workflow = action['workflow']
    rc._require(rc._local_ref(workflow) and
        (workflow == 'workflows/native.yml' or workflow.endswith('/workflows/native.yml')) and
        action.get('job_id') == 'accept' and action.get('step_id') == 'accepted')
    normalized = copy.deepcopy(value)
    normalized['original_action']['workflow'] = 'workflows/helper.yml'
    # Reuse the DATA schema validator only; this does not authenticate an owner.
    rc._current(normalized, action, value['runtime_owner'], value['phase'])
    for name in ('iteration', 'attempt', 'generation'):
        rc._integer(action[name], 0 if name == 'iteration' else 1)
    for run in (action['run_id'], value['runtime_owner']['run_id']):
        rc._require(type(run) is str and re.fullmatch('[a-f0-9]{32}', run))
    rc._text(action['attempt_id'], 256)
    rc._integer(value['runtime_owner']['generation'], 1)


def _observations(dependency, skill):
    if 'provider_model_observation' not in dependency:
        return
    value = dependency['provider_model_observation']
    rc._keys(value, ('version', 'provider', 'scope', 'source', 'model', 'provider_version',
                     'session_fingerprint'), ('turn_id', 'response_id'))
    rc._require(type(value['version']) is int and value['version'] == 1 and
        value['session_fingerprint'] == dependency['session_fingerprint'])
    rc._text(value['model'], 512); rc._text(value['provider_version'], 256)
    if skill['profile'] == _CODEX:
        rc._require(value['provider'] == 'codex-app-server' and value['scope'] == 'thread_configuration' and
            value['source'] in ('thread/start.model', 'thread/resume.model') and
            value['provider_version'] == 'codex_cli_rs/0.173.0' and 'response_id' not in value)
        rc._text(value.get('turn_id'), 256)
    else:
        rc._require(value['provider'] == 'claude-sdk' and value['scope'] == 'last_parent_response' and
            value['source'] == 'sdk.assistant.message.model' and
            value['provider_version'] == 'claude-agent-sdk@0.3.334' and 'turn_id' not in value)
        rc._text(value.get('response_id'), 256)
    # An observation remains its original provider scope, not serving attestation.


def _evidence(value, dependency, skill):
    rc._keys(value, ('basis', 'message_id', 'session_fingerprint', 'ledger_sha256',
        'observation_count', 'observation_kind_counts', 'invocation_complete', 'complete', 'observations'))
    rc._require(value['basis'] == 'original-initial-message' and
        value['message_id'] == dependency['invocation_id'] and
        value['session_fingerprint'] == dependency['session_fingerprint'] and
        value['invocation_complete'] is True and value['complete'] is True)
    rc._sha(value['ledger_sha256']); rc._integer(value['observation_count'], 1)
    rows = value['observations']; counts = value['observation_kind_counts']
    rc._require(type(rows) is list and len(rows) == value['observation_count'] <= 128 and type(counts) is dict)
    actual = {}; keys = set(); calls = set(); results = set(); consumed = False
    for row in rows:
        rc._keys(row, ('kind', 'key_sha256', 'session_fingerprint', 'raw_sha256'),
                 ('turn_id_sha256', 'call_id_sha256', 'body_sha256'))
        kind = row['kind']
        rc._require(type(kind) is str and (kind in ('consumption', 'invocation', 'result') or
            kind in tuple('child/' + k for k in _CHILD_KINDS)))
        for key in row:
            if key.endswith('sha256') or key == 'session_fingerprint': rc._sha(row[key])
        key = (kind.startswith('child/'), row['key_sha256'])
        rc._require(row['session_fingerprint'] == dependency['session_fingerprint'] and key not in keys)
        keys.add(key); actual[kind] = actual.get(kind, 0) + 1
        if kind == 'consumption':
            rc._require('turn_id_sha256' in row and row.get('body_sha256') == skill['entry_content_sha256'])
            consumed = True
        elif kind in ('invocation', 'result'):
            rc._require('call_id_sha256' in row)
            (calls if kind == 'invocation' else results).add(row['call_id_sha256'])
        else: rc._require('call_id_sha256' in row)
    for number in counts.values(): rc._integer(number, 1)
    _same(actual, counts)
    rc._require(consumed or bool(calls & results))
    return rows, actual


def _children(value, rows, counts, dependency, skill):
    rc._require(type(value) is list)
    if skill['profile'] != _CHILD:
        rc._require(value == [] and not any(k.startswith('child/') for k in counts))
        return
    rc._require(len(value) == 1)
    child = value[0]
    rc._keys(child, ('contract_sha256', 'invocation_id', 'parent_call_fingerprint', 'child_id_fingerprint',
        'permit_fingerprint', 'status', 'result_sha256', 'evidence_sha256', 'complete'))
    for key in ('contract_sha256', 'parent_call_fingerprint', 'child_id_fingerprint',
                'permit_fingerprint', 'result_sha256', 'evidence_sha256'): rc._sha(child[key])
    rc._require(child['contract_sha256'] == skill['children_contract_sha256'] and
        child['invocation_id'] == dependency['invocation_id'] and child['status'] == 'completed' and child['complete'] is True)
    for kind in ('permit', 'start', 'stop', 'result', 'parent_terminal'):
        rc._require(counts.get('child/' + kind) == 1)
    rc._require(counts.get('child/task', 0) >= 2 and counts.get('child/message', 0) >= 1)
    # call-id and parent-call fingerprints have DISTINCT engine digest domains;
    # they cannot be equated from projected hashes alone. Original engine replay
    # closes that association; retain both, without inventing a new equality.
    rc._require(len({r['call_id_sha256'] for r in rows if r['kind'].startswith('child/')}) == 1)


def _usage(value):
    rc._keys(value, ('input_tokens', 'cached_input_tokens', 'output_tokens', 'cost_usd', 'known_cost_usd',
        'cost_complete', 'complete', 'invocations', 'incomplete_invocations'), ('overflow',))
    for key in ('input_tokens', 'cached_input_tokens', 'output_tokens'):
        if value[key] is not None: rc._integer(value[key])
    for key in ('cost_usd', 'known_cost_usd'):
        number = value[key]
        if number is not None:
            rc._require(type(number) in (int, float, rc._Number))
            number = Decimal(str(number))
            rc._require(number.is_finite() and 0 <= number <= Decimal('1.7976931348623157e308'))
    for key in ('cost_complete', 'complete'): rc._require(type(value[key]) is bool)
    rc._require('overflow' not in value or type(value['overflow']) is bool)
    rc._integer(value['invocations'], 1); rc._integer(value['incomplete_invocations'])
    rc._require(value['invocations'] == 1 and value['incomplete_invocations'] <= 1 and
        (not value['complete'] or value['incomplete_invocations'] == 0) and
        (not value.get('overflow', False) or not value['complete']))
    if value['cost_complete']:
        rc._require(value['cost_usd'] is not None and value['known_cost_usd'] is not None)
        _same(value['cost_usd'], value['known_cost_usd'])
    else: rc._require(value['cost_usd'] is None)
    # Unknown usage/cost stays unknown. This does not prove missing native final
    # rows, child lifecycle or execution completeness from nullable counters.


def validate(value, *, expected):
    """Validate supplied engine-shaped data, returning a detached dictionary.

    Neither argument is authenticated by this function. The caller still owes
    the genuine claim, typed current source, original dispatch and SQL permit.
    """
    rc._keys(expected, _EXPECTED); rc._keys(expected['skill'], _SKILL)
    rc._keys(expected['call'], ('prompt', 'task_input'))
    rc._require(type(expected['call']['prompt']) is str and type(expected['schema']) is dict)
    raw = expected['report_json']; report = rc.strict_json(raw)
    rc._require(type(report) is dict and rc.go_json(report) == raw)
    value = rc.strict_json(rc.go_json(value))  # detached, bounded, token preserving
    rc._keys(value, _FIELDS)
    rc._require(type(value['version']) is int and value['version'] == 1 and
        value['kind'] == 'helper-selected-native-dependency-v1' and value['execution_authority'] == 'none')
    rc._sha(value['capture_identity']); _same(value['capture_identity'], expected['capture_identity'])
    dependency = value['dependency']; skill = value['skill']
    rc._keys(dependency, ordinary_applied._FIELDS, ('provider_model_observation',))
    rc._require(type(dependency['version']) is int and dependency['version'] == 2 and
        dependency['kind'] == 'helper-native-dependency-v2' and dependency['execution_authority'] == 'none')
    _current(dependency['current_run'], expected['current_run'])
    rc._require(rc._local_ref(dependency['coordinate']) and
        type(dependency['agent']) is str and re.fullmatch('agent_[a-f0-9]{32}', dependency['agent']))
    for key in ('coordinate', 'agent', 'operation_digest', 'dispatch_input_digest', 'definition_sha256', 'definition_identity'):
        _same(dependency[key], expected[key])
    for key in ('operation_digest', 'dispatch_input_digest', 'definition_sha256', 'definition_identity',
                'skill_identity', 'session_fingerprint', 'structured_sha256', 'prompt_sha256', 'input_sha256', 'output_sha256'):
        rc._sha(dependency[key])
    for key in ('attempt_id', 'task_attempt_id', 'selected_attempt_id', 'message_owner_attempt_id', 'invocation_id'):
        rc._text(dependency[key], 256)
    rc._require(dependency['attempt_id'] == dependency['selected_attempt_id'] and
        dependency['task_attempt_id'] == dependency['message_owner_attempt_id'])
    rc._keys(dependency['delivery'], ('model', 'effort', 'turns'))
    _same(dependency['delivery'], expected['delivery'])
    rc._text(dependency['delivery']['model'], 512); rc._integer(dependency['delivery']['turns'], 1)
    rc._require(dependency['delivery']['effort'] == '')
    for key, digest in ordinary_applied.delivery_digests(expected['call'], expected['schema']).items():
        rc._require(dependency[key] == digest)
    rc._require(dependency['structured_sha256'] == hashlib.sha256(raw).hexdigest())
    rc._keys(dependency['message'], ('sequence', 'generation', 'status'))
    rc._keys(dependency['worker'], ('task_turns', 'remaining_turns', 'status'))
    rc._integer(dependency['message']['sequence'], 1); rc._integer(dependency['message']['generation'], 1)
    rc._integer(dependency['worker']['task_turns'], 1); rc._integer(dependency['worker']['remaining_turns'])
    rc._require(dependency['message']['sequence'] == 1 and dependency['message']['status'] == 'succeeded' and
        dependency['worker']['status'] in ('idle', 'closed') and
        dependency['worker']['task_turns'] == dependency['delivery']['turns'] and
        dependency['worker']['remaining_turns'] <= dependency['worker']['task_turns'])
    rc._keys(skill, (*_SKILL, 'identity', 'invocation_id'))
    for key in _SKILL: _same(skill[key], expected['skill'][key])
    for key in skill:
        if key not in ('profile', 'resolved_effort'): rc._sha(skill[key])
    rc._require(skill['identity'] == dependency['skill_identity'] and skill['profile'] in (_CODEX, _LOCAL, _CHILD) and
        skill['resolved_effort'] == ('high' if skill['profile'] == _CHILD else ''))
    if skill['profile'] == _CHILD: rc._require(dependency['delivery']['model'] == 'claude-sonnet-4-6')
    _observations(dependency, skill)
    rows, counts = _evidence(value['evidence'], dependency, skill)
    _children(value['children'], rows, counts, dependency, skill)
    _same(value['native_policy'], {'native_effort_profile': '', 'native_policy_identity': '', 'task_policy': None})
    _same(value['uncertainty'], {'active': False, 'selected_turn_uncertain': False, 'uncertain_attempts': 0,
                              'unsafe_failure': False, 'failure_class': ''})
    rc._require(type(value['uncertainty']['uncertain_attempts']) is int)
    _usage(value['usage'])
    return value
