"""Observe original typed U0 history; no admission, reuse, repair or start."""
import copy
from dataclasses import dataclass
from pathlib import Path

from . import acceptance, admission, semantic, validator_binding
from . import retained_selected_result as original
from . import selected_semantic_ledger as planning
from .installed_semantics import _validator_result_header, _validator_result_attempt, _validator_result_observation
from .installed_sessions import EngineTransport
from .validator_binding import BindingError

_SEAL = object()


def _require(value, message):
    if not value:
        raise BindingError(message)


@dataclass(frozen=True, init=False)
class _OriginalView:
    facts: dict

    def __init__(self, facts, *, _seal=None):
        _require(_seal is _SEAL, 'typed history requires original owned input and planning')
        object.__setattr__(self, 'facts', copy.deepcopy(facts))


@dataclass(frozen=True, init=False)
class HistoricalOriginalLedgerResult:
    """Original historical association only, never an original U0v3 permit."""
    content: bytes

    def __init__(self, value, *, _seal=None):
        _require(_seal is _SEAL, 'typed historical result requires its original observation')
        raw = admission.canonical(value)
        _require(len(raw) <= 1 << 20, 'typed historical result exceeds the fixed bound')
        object.__setattr__(self, 'content', raw)

    def document(self):
        return admission.load_json(self.content)


def _load(transport, end):
    saved, slot, receipt, binding, units, task, path, identity, legacy, request = original._source_facts(transport, end)
    plan = planning._planning(transport)
    split = plan['split']
    admission.fields(split, 'historical original split', ('units','reused','subjects','invalidated'))
    _require(type(split['invalidated']) is dict and split['units'] == units and
        split['subjects'] == units and split['reused'] == [] and
        set(split['invalidated']) == {unit['identity'] for unit in units} and
        all(type(reasons) is list and bool(reasons) and all(type(reason) is str and
            0 < len(reason) <= 256 for reason in reasons) for reasons in split['invalidated'].values()) and
        len(admission.canonical(split)) <= validator_binding.MAILBOX - validator_binding.MAILBOX_RESERVE,
        'historical original split is not the complete fresh assessment')
    session = slot['session']
    inputs = session['intent']['inputs']
    admission.fields(inputs, 'historical original inputs', ('prompt','input'))
    admission.fields(inputs['input'], 'historical original input', ('assignment','files','original_assessment'))
    marker = inputs['input']['original_assessment']
    admission.fields(marker, 'historical original marker', ('version','kind','planning_key'))
    _require(type(marker['version']) is int and marker['version'] == 2 and
        marker['kind'] == 'selected-original-assessment-input-v2' and
        type(marker['planning_key']) is str and bool(admission.SHA256.fullmatch(marker['planning_key'])) and
        marker['planning_key'] == plan['key'], 'historical original marker differs')
    ledger = Path(acceptance.locations()['ledger'])
    _require(plan['prepared_digest'] == saved['prepared_digest'] and
        ledger.is_absolute() and ledger == transport.retained_root.parents[1] / 'configuration.sqlite3' and
        plan['ledger'] == str(ledger) and plan['assignment'] == task and
        plan['application_request'] == slot['application_request'] == request and
        plan['correlation'] == session['correlation_key'] ==
            'cfg-validation-' + admission.digest({'claim':task['claim'],'answers':[]})[:40] and
        session['intent']['inputs'] == planning._typed_inputs(task, legacy, plan),
        'historical original planning/native input association differs')
    _require(original._private_file(path) == identity, 'typed historical original index file changed')
    original._end(transport, end)
    view = _OriginalView({'saved':saved, 'slot':slot, 'receipt':receipt, 'binding':binding,
        'units':units, 'task':task, 'index_identity':identity, 'planning':plan}, _seal=_SEAL)
    original._end(transport, end)
    return view


def _policy(view, policy, agent):
    _require(type(view) is _OriginalView, 'typed historical policy lacks original saved context')
    binding = view.facts['binding']
    pair = (binding['selected_runtime'], binding['occurrence']['runtime_policy']['profile'])
    _require(pair in (
        ('claude-sdk@0.3.332','claude-sdk@0.3.332/native-task-read-only-v1'),
        ('claude-sdk@0.3.334','claude-sdk@0.3.334/native-task-read-only-v1')),
        'unsupported typed historical runtime/policy pair')
    task = view.facts['task']; at = 'validator.observation.tool_policy'
    grant = semantic._tool_policy_prefix(policy, task, at)
    _require(task['provider'] == admission.CLAUDE_PROVIDER and grant == {'mode':'read-only',
        'provider':admission.CLAUDE_PROVIDER, 'profile':pair[1], 'native_tools':[]},
        'typed historical result policy differs from its original saved pair')
    semantic._tool_policy_tail(policy, agent, at, 'validator')


def _committed(transport, view, observed, end):
    _require(type(view) is _OriginalView, 'typed committed lookup lacks original saved context')
    reference, session_id, verdict = observed
    _require(verdict['verdict'] == 'accepted', 'typed committed reader requires actual acceptance')
    return original._committed_rows(transport, view.facts['task'], view.facts['units'], reference, session_id, end)


def _finish_read(transport, view, end, *, status, reason, run=None, result=None, committed=None):
    _require(_load(transport,end).facts == view.facts, 'typed original facts changed during lookup')
    if committed is not None:
        _validator_result_attempt(result, result['policy'])
        normalized = _validator_result_observation(view.facts['task'], result,
            EngineTransport._result_reference(view.facts['slot']['session'],result), result['policy'])
        reference, observation = semantic._session_observation(normalized,view.facts['task'])
        checked = semantic._policy_verdict(normalized,view.facts['task'],set(),reference,observation)
        _require(_committed(transport,view,checked,end) == committed,
            'typed historical committed rows changed during lookup')
    original._end(transport,end)
    observed = HistoricalOriginalLedgerResult({'version':1, 'kind':'cf-retained-original-ledger-result-v1',
        'execution_authority':'none', 'claim_authority':'not_granted', 'current_reuse_authority':'not_granted',
        'response_acknowledgement':'not_attested', 'status':status, 'reason':reason,
        'original':view.facts, 'run':run, 'result':result, 'committed':committed}, _seal=_SEAL)
    original._end(transport,end)
    return observed


def observe(transport):
    """Read an attempted original typed validator, without new execution."""
    end = transport.caller_end_ns(); view = _load(transport,end)
    session = view.facts['slot']['session']
    try:
        found = transport.engine.lookup_session(session=copy.deepcopy(session))
    except Exception as failure:
        return _finish_read(transport,view,end,status='unknown',reason='lookup-'+type(failure).__name__)
    original._end(transport,end)
    _require(isinstance(found,dict) and type(found.get('found')) is bool, 'typed historical lookup is malformed')
    if not found['found']:
        return _finish_read(transport,view,end,status='unknown',reason='original-session-absent')
    run = found['retained']
    _require(isinstance(run,dict) and type(run.get('run_id')) is str and bool(run['run_id']) and
        (view.facts['slot']['run_id'] is None or view.facts['slot']['run_id'] == run['run_id']),
        'typed historical lookup names another original run')
    try:
        result = EngineTransport._session_result(transport,session,run['run_id'])
    except Exception as failure:
        return _finish_read(transport,view,end,status='unknown',reason='result-'+type(failure).__name__,run=run)
    original._end(transport,end)
    try:
        policy = _validator_result_header(session,view.facts['receipt']['pure_report'],run,result)
    except semantic.SessionPending:
        return _finish_read(transport,view,end,status='unknown',reason='original-result-pending',run=run,result=result)
    _policy(view,policy,result.get('agent'))
    _validator_result_attempt(result,policy)
    normalized = _validator_result_observation(view.facts['task'],result,
        EngineTransport._result_reference(session,result),policy)
    reference, observed = semantic._session_observation(normalized,view.facts['task'])
    checked = semantic._policy_verdict(normalized,view.facts['task'],set(),reference,observed)
    committed = _committed(transport,view,checked,end)
    return _finish_read(transport,view,end,status='committed' if committed is not None else 'unknown',
        reason='original-accepted-application' if committed is not None else 'native-result-without-application',
        run=run,result=result,committed=committed)
