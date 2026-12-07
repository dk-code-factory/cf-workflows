"""Read original attempted selected validation; no admission, repair or start."""
import copy
from contextlib import closing
from dataclasses import dataclass
import os
from pathlib import Path
import sqlite3
import stat
import time

from . import acceptance, admission, component_controls, dk_pr_fix, semantic, validator_binding
from . import installed_selected_state as state
from .installed_selected_semantics import SelectedSemanticTransport
from .installed_semantics import SemanticTransport, _validator_result_header, _validator_result_attempt, _validator_result_observation
from .installed_sessions import EngineTransport
from .selected_semantic_ledger import _rows
from .validator_binding import BindingError

_SEAL = object()


def _require(value, message):
    if not value:
        raise BindingError(message)


def _end(transport, end):
    _require(transport.caller_end_ns() == end, 'original historical caller end changed')


@dataclass(frozen=True, init=False)
class _HistoricalView:
    facts: dict

    def __init__(self, facts, *, _seal=None):
        _require(_seal is _SEAL, 'historical view requires original owned source')
        object.__setattr__(self, 'facts', copy.deepcopy(facts))


@dataclass(frozen=True, init=False)
class HistoricalSelectedResult:
    """Historical evidence only, with no current admission or execution grant."""
    content: bytes

    def __init__(self, value, *, _seal=None):
        _require(_seal is _SEAL, 'historical result requires its original observation')
        raw = admission.canonical(value)
        _require(len(raw) <= 1 << 20, 'historical result exceeds the fixed bound')
        object.__setattr__(self, 'content', raw)

    def document(self):
        return admission.load_json(self.content)


def _private_file(path):
    dk_pr_fix._state_directory_chain(path.parent)
    SemanticTransport._database_path(path)
    before = path.lstat()
    _require(stat.S_ISREG(before.st_mode) and stat.S_IMODE(before.st_mode) == 0o600 and
        before.st_uid == os.getuid() and before.st_nlink == 1, 'unsafe historical database')
    parent = path.parent.lstat()
    _require(parent.st_uid == os.getuid() and stat.S_IMODE(parent.st_mode) == 0o700,
        'historical database parent is not private')
    with path.open('rb') as stream:
        header = stream.read(20)
    _require(header[:16] == b'SQLite format 3\x00' and header[18:20] == b'\x01\x01',
        'historical database needs stopped rollback-journal recovery')
    _require(not any(os.path.lexists(str(path) + suffix) for suffix in ('-journal','-wal','-shm')),
        'historical database has unresolved sidecars')
    return before.st_dev, before.st_ino


def _source_facts(transport, end):
    _require(type(transport) is SelectedSemanticTransport and not transport.inspect_only,
        'historical reader requires its exact selected transport')
    _end(transport, end)
    transport.check_enclosing_scope()
    raw = state.raw_inputs(transport.context)
    proposal = {name:copy.deepcopy(raw[name]) for name in ('configuration','invocation')}
    key = state.proposal_key(transport.context['scope'], raw, proposal, None)
    saved, prepared, target, bundle, refs = state.load(transport.retained_root, key,
        transport.context['scope'], raw)
    _require(saved['revision'] is None, 'historical revised result remains separate')
    _require(saved['preparation_inputs']['roots'] == {name:str(Path(path).resolve())
        for name,path in transport.roots.items()}, 'historical original roots differ')
    readables = state._audit_structure(transport.retained_root, saved, prepared, target, bundle)
    _require(set(saved['readables']) == set(readables), 'historical readable set differs')
    for name, sha in readables.items():
        state.readable(transport.retained_root, saved, target, refs, name, sha)
    path = transport.retained_root / 'semantic/sessions.sqlite3'
    identity = _private_file(path)
    slots = transport._selected_slots()
    _require(len(slots) == 1 and slots[0]['attempted'],
        'historical reader needs one original attempted validation')
    slot = slots[0]; session = slot['session']
    _require(session['purpose'] == 'validation', 'historical question result remains separate')
    state.digest(session['expected_identity'])
    receipt = state.semantic_record(transport.retained_root, key, session['correlation_key'])
    _require(receipt['application_request'] == slot['application_request'] and receipt['session'] ==
        {name:value for name,value in session.items() if name != 'expected_identity'},
        'historical original slot/input receipt differs')
    binding = state._audit_pure_binding(transport.retained_root, transport.context['scope'], target,
        saved['structural']['config_sha256'], receipt['session'], receipt['pure_report'])
    _require(binding == receipt['binding'] and receipt['inputs_digest'] ==
        component_controls.digest(session['intent']['inputs'], 'dispatcher-pure-v1') and
        binding['selected_runtime'] == saved['structural']['validator_binding']['selected_runtime'],
        'historical original pure/configured input differs')
    snapshot, data, request, _, _, capability = admission._preparation_data(prepared,
        saved['structural']['capabilities'])
    units = acceptance._units_data(data, snapshot, capability)
    _require(bool(units), 'historical initial assessment has no subjects')
    task = semantic._assignment_data(snapshot, data, request, [], {'subjects':units, 'reused':[]})
    expected = validator_binding.validate_inputs(task, transport.roots,
        _reader=lambda name,sha:state.readable(transport.retained_root,saved,target,refs,name,sha))
    return saved, slot, receipt, binding, units, task, path, identity, expected, request


def _load(transport, end):
    saved, slot, receipt, binding, units, task, path, identity, expected, request = _source_facts(transport, end)
    session = slot['session']
    _require(session['intent']['inputs'] == expected and slot['application_request'] == request and
        session['correlation_key'] == 'cfg-validation-' + admission.digest({'claim':task['claim'],'answers':[]})[:40],
        'historical full original task differs')
    _require(_private_file(path) == identity, 'historical original index file changed')
    _end(transport, end)
    view = _HistoricalView({'saved':saved, 'slot':slot, 'receipt':receipt, 'binding':binding,
        'units':units, 'task':task, 'index_identity':identity}, _seal=_SEAL)
    _end(transport, end)
    return view


def _policy(view, policy, agent):
    _require(type(view) is _HistoricalView, 'historical policy lacks original saved context')
    binding = view.facts['binding']
    pair = (binding['selected_runtime'], binding['occurrence']['runtime_policy']['profile'])
    _require(pair in (
        ('claude-sdk@0.3.332','claude-sdk@0.3.332/native-task-read-only-v1'),
        ('claude-sdk@0.3.334','claude-sdk@0.3.334/native-task-read-only-v1')),
        'unsupported historical runtime/policy pair')
    task = view.facts['task']; at = 'validator.observation.tool_policy'
    grant = semantic._tool_policy_prefix(policy, task, at)
    _require(task['provider'] == admission.CLAUDE_PROVIDER and grant == {'mode':'read-only',
        'provider':admission.CLAUDE_PROVIDER, 'profile':pair[1], 'native_tools':[]},
        'historical result policy differs from its original saved pair')
    semantic._tool_policy_tail(policy, agent, at, 'validator')


def _committed(transport, view, observed, end):
    task = view.facts['task']; reference, session_id, verdict = observed
    _require(verdict['verdict'] == 'accepted', 'historical committed reader requires actual acceptance')
    return _committed_rows(transport, task, view.facts['units'], reference, session_id, end)


def _committed_rows(transport, task, units, reference, session_id, end):
    path = Path(acceptance.locations()['ledger'])
    _require(path.is_absolute() and path == transport.retained_root.parents[1] / 'configuration.sqlite3',
        'historical ledger differs from the original owned request namespace')
    for protected in (transport.install, transport.roots['repository']):
        protected = Path(protected).resolve()
        _require(path.parent != protected and protected not in path.parent.parents and
            path.parent not in protected.parents, 'historical ledger overlaps protected source')
    identity = _private_file(path)
    association = {'reference':reference, 'evidence':task['evidence_id'], 'request':task['request_id']}
    _end(transport, end)
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, isolation_level=None, timeout=0)) as db:
        db.row_factory = sqlite3.Row
        db.set_progress_handler(lambda: int(time.clock_gettime_ns(time.CLOCK_MONOTONIC) >= end), 100)
        _require(db.execute('PRAGMA user_version').fetchone()[0] == acceptance.SCHEMA_VERSION and
            dict(db.execute('SELECT key,value FROM meta').fetchall()) ==
            {'suite':admission.SUITE, 'kind':acceptance.KIND}, 'historical ledger scope/version differs')
        rows = _rows(db, association)
    _require(_private_file(path) == identity, 'historical ledger file changed')
    _end(transport, end)
    if not rows['acceptances'] and not rows['assessments']:
        return None  # Native completion is not a committed application or ACK.
    expected = {unit['key']:unit for unit in units}
    _require(len(rows['acceptances']) == len(expected) and len(rows['assessments']) == 1,
        'historical committed rows are partial, missing or duplicated')
    for row in rows['acceptances']:
        admission.fields(row, 'historical.acceptance', ('seq','unit','identity','components','requires',
            'evidence_id','request_id','result_ref','session_id','answers'))
        unit = expected.pop(row['unit'], None)
        _require(type(row['seq']) is int and row['seq'] > 0 and unit is not None and
            row['identity'] == unit['identity'] and row['components'] == acceptance.dumps(unit['components']) and
            row['requires'] == '[]' and row['answers'] == '[]' and row['session_id'] == session_id,
            'historical committed acceptance differs from its original canonical unit')
    row = rows['assessments'][0]
    admission.fields(row, 'historical.assessment', ('seq','evidence_id','result_ref','units','requires'))
    _require(type(row['seq']) is int and row['seq'] > 0 and not expected and
        row['units'] == acceptance.dumps(sorted(unit['key'] for unit in units)) and row['requires'] == '[]',
        'historical committed assessment differs from its original units')
    return rows


def _finish_read(transport, view, end, *, status, reason, run=None, result=None, committed=None):
    _require(_load(transport,end).facts == view.facts, 'historical original facts changed during lookup')
    if committed is not None:
        _validator_result_attempt(result, result['policy'])
        normalized = _validator_result_observation(view.facts['task'], result,
            EngineTransport._result_reference(view.facts['slot']['session'],result), result['policy'])
        reference, observation = semantic._session_observation(normalized,view.facts['task'])
        checked = semantic._policy_verdict(normalized,view.facts['task'],set(),reference,observation)
        _require(_committed(transport,view,checked,end) == committed,
            'historical committed rows changed during lookup')
    _end(transport,end)
    observed = HistoricalSelectedResult({'version':1, 'kind':'cf-retained-selected-result-v1',
        'execution_authority':'none', 'claim_authority':'not_granted', 'current_reuse_authority':'not_granted',
        'response_acknowledgement':'not_attested', 'status':status, 'reason':reason,
        'original':view.facts, 'run':run, 'result':result, 'committed':committed}, _seal=_SEAL)
    _end(transport, end)
    return observed


def observe(transport):
    """Observe an attempted original initial result; never retry or repair."""
    end = transport.caller_end_ns(); view = _load(transport,end)
    session = view.facts['slot']['session']
    try:
        found = transport.engine.lookup_session(session=copy.deepcopy(session))
    except Exception as failure:
        return _finish_read(transport,view,end,status='unknown',reason='lookup-'+type(failure).__name__)
    _end(transport,end)
    _require(isinstance(found,dict) and type(found.get('found')) is bool, 'historical lookup is malformed')
    if not found['found']:
        return _finish_read(transport,view,end,status='unknown',reason='original-session-absent')
    run = found['retained']
    _require(isinstance(run,dict) and type(run.get('run_id')) is str and bool(run['run_id']) and
        (view.facts['slot']['run_id'] is None or view.facts['slot']['run_id'] == run['run_id']),
        'historical lookup names another original run')
    try:
        result = EngineTransport._session_result(transport,session,run['run_id'])
    except Exception as failure:
        return _finish_read(transport,view,end,status='unknown',reason='result-'+type(failure).__name__,run=run)
    _end(transport,end)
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
