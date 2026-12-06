"""Closed decoder for the pending original assessment handle interface.

The fixed source-only finalizer is held. A decoded response is evidence,
not permission to dispose: engine integration and genuine finalization remain held.
The engine alone selects the original direct-Needs subtree; inputs select nothing.
"""
from dataclasses import dataclass
import re

from . import runtime_controls as runtime

ROOT = 'workflows/issue-alternatives-repository.yml'
JOB, STEP = 'finalize_assessments', 'finalize'
COMMIT_STEP = 'commit_finalization'
DISPOSE_STEP = 'dispose'
STAGE = 'workflows/alternatives-stage.yml'
LIMIT = 8192
TERMINAL = frozenset({'succeeded', 'failed', 'canceled', 'skipped'})
_AGENT = re.compile(r'agent_[0-9a-f]{32}\Z')
_RUN = re.compile(r'[0-9a-f]{32}\Z')


@dataclass(frozen=True)
class Message:
    message_id: str
    sequence: int
    generation: int
    status: str
    session_fingerprint: str
    result_sha256: str
    terminal: bool
    cleanup_confirmed: bool


@dataclass(frozen=True)
class Handle:
    run_id: str
    workflow: str
    job: str
    step: str
    iteration: int
    attempt_id: str
    attempt_status: str
    message_owner_attempt_id: str
    attempt: int
    agent: str
    worker_present: bool
    closed: bool
    messages: tuple


@dataclass(frozen=True)
class Evidence:
    root_run_id: str
    native_plan_identity: str
    scope_digest: str
    capture_identity: str
    finalized: bool
    handles: tuple


def _run(value):
    runtime._require(type(value) is str and _RUN.fullmatch(value))


def _current(current,envelope,original_owner,*,step=STEP):
    """Authenticate only the fixed inline original root, including preadmission."""
    runtime.caller_deadline(envelope)
    runtime._require(step in (STEP,COMMIT_STEP,DISPOSE_STEP))
    runtime._keys(current, ('version','phase','original_action','runtime_owner','root_run_id',
                            'native_plan_identity','package','provenance'))
    runtime._require(type(current['version']) is int and current['version']==1 and
        current['phase']==envelope['phase'] and
        runtime.go_json(current['runtime_owner'])==runtime.go_json(envelope['runtime_owner']))
    # The shared historical _current decoder intentionally requires helper.yml.
    # This independently fixed privileged inline coordinate must never use it.
    action=current['original_action']
    fields=('run_id','job_id','step_id','iteration','attempt_id','attempt','generation')
    runtime._keys(action, ('workflow',*fields))
    runtime._require(action['workflow']==ROOT and action['job_id']==JOB and action['step_id']==step and
        all(type(action[k]) is type(envelope['context'][k]) and action[k]==envelope['context'][k] for k in fields))
    _run(current['root_run_id'])
    runtime._require(action['run_id']==current['root_run_id'] and
        all(runtime.go_json(current[k])==runtime.go_json(original_owner[k])
            for k in ('root_run_id','native_plan_identity','package','provenance')) and
        current['package']['workflow']==ROOT)
    runtime._sha(current['native_plan_identity'])
    return current


def _decode(value, envelope, original_owner):
    """Validate an authenticated read against its original owner and inline hook."""
    runtime.caller_deadline(envelope)  # Reject malformed, foreign or expired scopes.
    runtime.go_json(value)  # Bounded graph/types; never normalize caller objects.
    runtime._keys(value, ('version','kind','execution_authority','current_run','scope_digest',
                          'capture_identity','finalized','handles'))
    runtime._require(type(value['version']) is int and value['version']==1 and
        value['kind']=='helper-native-handles-v1' and value['execution_authority']=='none' and
        type(value['finalized']) is bool)
    for key in ('scope_digest','capture_identity'):runtime._sha(value[key])
    current=_current(value['current_run'],envelope,original_owner)
    return Evidence(current['root_run_id'],current['native_plan_identity'],value['scope_digest'],
                    value['capture_identity'],value['finalized'],_handles(value,current['runtime_owner']['generation']))


def _handles(value,generation):
    runtime._require(type(value['handles']) is list and 0<len(value['handles'])<=LIMIT)
    handles=[];seen_attempts=set();seen_messages=set();previous=None;messages_count=0
    for handle in value['handles']:
        runtime._keys(handle, ('run_id','workflow','job','step','iteration','attempt_id','attempt','agent',
                              'attempt_status','message_owner_attempt_id','worker_present','closed','messages'))
        _run(handle['run_id']);_run(handle['attempt_id']);_run(handle['message_owner_attempt_id'])
        runtime._require(handle['workflow']==STAGE and handle['job']=='native' and handle['step']=='stage' and
            type(handle['agent']) is str and _AGENT.fullmatch(handle['agent']) and
            type(handle['worker_present']) is bool and type(handle['closed']) is bool and
            type(handle['messages']) is list and len(handle['messages'])<=LIMIT)
        runtime._integer(handle['iteration'],1);runtime._integer(handle['attempt'],1)
        runtime._require(type(handle['attempt_status']) is str and
            handle['attempt_status'] in TERMINAL|{'running','needs_attention'})
        coordinate=tuple(handle[k] for k in ('run_id','job','step','iteration','attempt'))
        runtime._require((previous is None or previous<coordinate) and handle['attempt_id'] not in seen_attempts)
        previous=coordinate;seen_attempts.add(handle['attempt_id'])
        runtime._require(handle['worker_present'] or handle['attempt_status']!='succeeded' and
                         handle['closed'] and not handle['messages'])
        messages=[];sequence=0
        for message in handle['messages']:
            messages_count+=1;runtime._require(messages_count<=LIMIT)
            runtime._keys(message, ('message_id','sequence','generation','status','session_fingerprint',
                                   'result_sha256','terminal','cleanup_confirmed'))
            _run(message['message_id']);runtime._integer(message['sequence'],1);runtime._integer(message['generation'])
            runtime._require(message['sequence']>sequence and message['message_id'] not in seen_messages and
                type(message['status']) is str and message['status'] in TERMINAL|{'queued','running','needs_attention','unknown','uncertain'} and
                type(message['terminal']) is bool and type(message['cleanup_confirmed']) is bool)
            runtime._require(not message['terminal'] or message['status'] in TERMINAL)
            runtime._require(message['status']!='succeeded' or message['generation']>0)
            runtime._require(type(message['session_fingerprint']) is str)
            if message['session_fingerprint']:runtime._sha(message['session_fingerprint'])
            runtime._sha(message['result_sha256'])
            sequence=message['sequence'];seen_messages.add(message['message_id']);messages.append(Message(**message))
        if value['finalized']:
            runtime._require(handle['closed'] and all(m.terminal and m.cleanup_confirmed for m in messages))
        handles.append(Handle(**{**handle,'messages':tuple(messages)}))
    by_attempt={handle.attempt_id:handle for handle in handles}
    for handle in handles:
        owner=by_attempt.get(handle.message_owner_attempt_id)
        runtime._require(owner is not None and owner.message_owner_attempt_id==owner.attempt_id and
            all(getattr(handle,key)==getattr(owner,key) for key in
                ('workflow','job','step','iteration','agent','worker_present','closed')))
        # A recovered physical attempt retains its explicit earlier message
        # owner. It never duplicates that owner's message or drops the alias.
        runtime._require(handle.attempt_id==owner.attempt_id or not handle.messages)
        if handle.run_id==owner.run_id and handle.attempt_id!=owner.attempt_id:
            runtime._require(owner.attempt<handle.attempt)
        if value['finalized'] and handle.attempt_status not in TERMINAL:
            runtime._require(handle.attempt_id==owner.attempt_id and handle.messages and
                any(alias.message_owner_attempt_id==handle.attempt_id and alias.attempt_id!=handle.attempt_id and
                    alias.attempt_status=='succeeded' for alias in handles) and
                all(message.generation<generation for message in handle.messages))
    return tuple(handles)


def decode(value, envelope, original_owner):
    try:
        return _decode(value, envelope, original_owner)
    except (KeyError, TypeError, UnicodeError):
        raise runtime.RuntimeUnavailable('invalid original native handle evidence') from None


def decode_observation(value,original_owner,generation):
    """Pure snapshot validation; only authenticated authored dataflow may use it."""
    runtime.go_json(value)
    runtime._keys(value,('root_run_id','native_plan_identity','scope_digest','capture_identity','finalized','handles'))
    runtime._integer(generation,1)
    runtime._require(value['root_run_id']==original_owner['root_run_id'] and
        value['native_plan_identity']==original_owner['native_plan_identity'] and type(value['finalized']) is bool)
    for key in ('native_plan_identity','scope_digest','capture_identity'):runtime._sha(value[key])
    return Evidence(value['root_run_id'],value['native_plan_identity'],value['scope_digest'],
                    value['capture_identity'],value['finalized'],_handles(value,generation))


def _descriptor(envelope):
    """The original capability and deadline select the scope, never payload fields."""
    deadline=runtime.caller_deadline(envelope)
    runtime._require(envelope['protocol']=='action-v1')
    descriptor=envelope['task_state']
    runtime._keys(descriptor, ('socket','token'), ('group',))
    runtime._require(descriptor['socket']=='/engine-task-state/rpc.sock')
    runtime._sha(descriptor['token'])
    if 'group' in descriptor:runtime._text(descriptor['group'])
    return descriptor,deadline


def _request(envelope, original_owner, operation):
    descriptor,deadline=_descriptor(envelope)
    return decode(runtime._rpc(descriptor,{'operation':operation},deadline),envelope,original_owner)


def inspect_current(envelope,original_owner,*,step=STEP):
    """Current source/owner join only; no terminal handle or action-journal claim."""
    descriptor,deadline=_descriptor(envelope)
    return _current(runtime._rpc(descriptor,{'operation':'get_current_run'},deadline),envelope,original_owner,step=step)


def inspect(envelope, original_owner):
    return _request(envelope, original_owner, 'get_current_native_handles_v1')


def finalize(envelope, original_owner):
    # Reconciliation is deliberately read-only even though the engine also
    # permits its finalization operation during that phase.
    runtime._require(envelope['phase']=='execute')
    return _request(envelope, original_owner, 'finalize_current_native_handles_v1')


def require_finalized(evidence, accepted_agents):
    """A future consumer must also account for every retained accepted session."""
    runtime._require(type(evidence) is Evidence and evidence.finalized and
        type(accepted_agents) in (list,tuple,set,frozenset) and
        all(type(agent) is str and _AGENT.fullmatch(agent) for agent in accepted_agents))
    actual={handle.agent for handle in evidence.handles if handle.worker_present and any(
        message.status=='succeeded' and message.generation>0 and message.session_fingerprint for message in handle.messages)}
    runtime._require(set(accepted_agents)<=actual and all(handle.closed and
        all(message.terminal and message.cleanup_confirmed for message in handle.messages) for handle in evidence.handles))
