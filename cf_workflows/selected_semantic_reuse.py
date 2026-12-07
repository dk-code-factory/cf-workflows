"""Closed original all-reused semantic provenance; no execution authority.

The original fast plan is observed once. Later reads compare independently
committed U0 evidence and original eligibility predicates, never replan history.
"""
import copy
from contextlib import closing
from dataclasses import dataclass
import os
from pathlib import Path
import sqlite3

from . import acceptance, admission, derived_package, dk_pr_fix, semantic, skills
from . import installed_selected_state as state
from . import selected_semantic_ledger as original
from .installed_selected_semantics import SelectedSemanticTransport
from .validator_binding import BindingError

_SEAL = object()
_FIELDS = ('version','kind','scope','raw_request','proposal_key','proposal','prepared_digest',
    'ledger','prior_u0_key','prior_planning_key','split','committed','original_return','key')


def _require(value, message):
    if not value:
        raise BindingError(message)


@dataclass(frozen=True, init=False)
class SelectedReuseInputs:
    """Original planning provenance, never a received ACK, claim or turn grant."""
    content: bytes

    def __init__(self, value, *, _seal=None):
        _require(_seal is _SEAL, 'reuse inputs require the canonical original fast path')
        object.__setattr__(self, 'content', admission.canonical(value))

    def document(self):
        return admission.load_json(self.content)


@dataclass(frozen=True, init=False)
class _CapturedReuse:
    content: bytes
    end_ns: int

    def __init__(self, value, end_ns, *, _seal=None):
        _require(_seal is _SEAL, 'reuse split requires the original planning boundary')
        object.__setattr__(self, 'content', admission.canonical(value))
        object.__setattr__(self, 'end_ns', end_ns)


def _transport(transport):
    from .selected_claim_inputs import SelectedClaimTransport
    _require(type(transport) is SelectedClaimTransport and not transport.inspect_only,
             'reuse requires its exact canonical producer')


def _end(transport, expected):
    _require(transport.caller_end_ns() == expected, 'original reuse caller end changed')


def _location(transport):
    # No mutable source or Ledger read precedes the stable partial-loss check.
    raw = state.raw_inputs(transport.context)
    proposal = {name:copy.deepcopy(raw[name]) for name in ('configuration','invocation')}
    key = state.proposal_key(transport.context['scope'],raw,proposal,None)
    stem = admission.digest({'scope':transport.context['scope'],'proposal_key':key,
                             'raw_request':transport.context['request']})
    return 'selected-ledger-reuse/'+stem, proposal, key


def _present(transport, stem):
    present = [os.path.lexists(transport.retained_root/(stem+suffix)) for suffix in ('.json','.reserved')]
    _require(all(present) or not any(present), 'partial original reuse receipt; restore retained evidence')
    return all(present)


def _read(transport, stem):
    _require(_present(transport,stem), 'original reuse planning receipt is missing')
    value = state.read(transport.retained_root,stem+'.json')
    admission.fields(value,'original reuse planning',_FIELDS)
    _require(type(value['version']) is int and value['version'] == 1 and
        value['kind'] == 'selected-original-reuse-plan-v1' and value['original_return'] == 'not_attested' and
        value['key'] == admission.digest({k:v for k,v in value.items() if k!='key'}) and
        state.read(transport.retained_root,stem+'.reserved') == {'key':value['key']},
        'original reuse planning identity differs')
    return value


def _selected_rows(database, committed):
    result = {}
    for table in ('acceptances','assessments'):
        result[table] = []
        for row in committed[table]:
            _require(type(row['seq']) is int and row['seq'] > 0, 'original reuse row sequence differs')
            rows = [dict(item) for item in database.execute('SELECT * FROM '+table+' WHERE seq=?',(row['seq'],))]
            _require(rows == [row], 'original reuse selected raw row changed')
            result[table].extend(rows)
    return result



def _candidate_rows(database, present):
    # Ephemeral raw read-set association, not a second eligibility algorithm or
    # a global log hash. Selection still uses the ORIGINAL Ledger methods.
    marks = ','.join('?' for _ in present)
    accepted = [dict(row) for row in database.execute(
        'SELECT * FROM acceptances WHERE unit IN ('+marks+') ORDER BY seq',tuple(sorted(present)))]
    assessed = [dict(row) for row in database.execute('SELECT * FROM assessments ORDER BY seq')
        if present.intersection(admission.load_json(row['units']))]
    return {'acceptances':accepted,'assessments':assessed}


def _eligibility(transport, seed, split, end):
    ledger,path,identity = original._ledger(transport)
    committed = seed['semantic']['committed']
    present = {unit['key'] for unit in split['units']}
    expected = {unit['key']:unit['record'] for unit in split['reused']}
    ledger.db.execute('BEGIN')
    try:
        _selected_rows(ledger.db,committed)
        candidates = _candidate_rows(ledger.db,present)
        _require(ledger.together(present) == present and
            all(ledger.acceptance(key,present) == reference for key,reference in expected.items()),
            'original reuse is no longer the saved eligible acceptance')
    finally:
        ledger.db.execute('ROLLBACK')
    # A replaced current path cannot authenticate an old open connection.
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as current:
        current.row_factory = sqlite3.Row
        _require(current.execute('PRAGMA user_version').fetchone()[0] == acceptance.SCHEMA_VERSION and
            dict(current.execute('SELECT key,value FROM meta').fetchall()) ==
            {'suite':admission.SUITE,'kind':acceptance.KIND}, 'current reuse ledger scope/version differs')
        current.execute('BEGIN')
        try:
            _selected_rows(current,committed)
            _require(_candidate_rows(current,present) == candidates,
                     'original reuse eligibility connection/file read-set differs')
        finally:
            current.execute('ROLLBACK')
    _require(original._ledger(transport)[2] == identity, 'original reuse ledger file changed')
    _end(transport,end)


def _expected(transport, end):
    _end(transport,end)
    seed = original.observe(transport).document()  # Exact typed U0v3, never a supplied accepted dictionary.
    plan = seed['planning']; record = seed['source_proposal']
    stem,proposal,key = _location(transport)
    units = acceptance.units(transport._selected_structural)  # Pure source projection, not a plan.
    _require(seed['version'] == 3 and seed['kind'] == 'cf-selected-original-ledger-inputs-v3' and
        seed['raw_request'] == transport.context['request'] and record['revision'] is None and
        record['key'] == key and record['proposal'] == proposal and plan['proposal'] == proposal and
        units and plan['split']['units'] == units and plan['split']['subjects'] == units and
        plan['split']['reused'] == [] and seed['original_outcome']['clarifications'] == [],
        'reuse needs the same complete unrevised genuine U0 proposal')
    rows = {row['unit']:row for row in seed['semantic']['committed']['acceptances']}
    _require(len(rows) == len(units), 'reuse original unit rows differ')
    split = {'units':copy.deepcopy(units),'reused':[], 'subjects':[], 'invalidated':{}}
    for unit in units:
        row = rows[unit['key']]
        _require(row['requires'] == '[]' and row['answers'] == '[]', 'clarified reuse remains separate')
        split['reused'].append({**copy.deepcopy(unit),'record':{name:row[name] for name in
            ('result_ref','session_id','evidence_id','request_id')}})
    _eligibility(transport,seed,split,end)
    value = {'version':1,'kind':'selected-original-reuse-plan-v1',
        'scope':copy.deepcopy(transport.context['scope']),'raw_request':copy.deepcopy(transport.context['request']),
        'proposal_key':key,'proposal':proposal,'prepared_digest':record['prepared_digest'],
        'ledger':plan['ledger'],'prior_u0_key':seed['key'],'prior_planning_key':plan['key'],
        'split':split,'committed':copy.deepcopy(seed['semantic']['committed']),'original_return':'not_attested'}
    value['key'] = admission.digest(value)
    _end(transport,end)
    return stem,value,seed


def _capture_reused_split(transport, ledger, admitted, proposal, request_id, split):
    # Deepcopy the ACTUAL first canonical plan before I/O. There is no later plan.
    captured = copy.deepcopy(split)
    _transport(transport)
    if transport._selected_original_ledger is None or transport._caller_deadline is None:
        return  # Historical timeless/noncanonical callers remain held, unchanged.
    end = transport.caller_end_ns()
    stem,initial,key = _location(transport)
    _present(transport,stem)  # Orphan refusal precedes mutable source/native/row observation.
    _require(ledger is transport._selected_original_ledger and proposal == initial and
        transport._selected_record['key'] == key and admitted == transport._selected_structural and
        request_id == admitted['admission']['request_id'], 'original fast reuse context differs')
    _,value,seed = _expected(transport,end)
    _require(captured == value['split'], 'actual original fast split differs from genuine U0 evidence')
    parent = derived_package.safe_directory(transport.retained_root/'selected-ledger-reuse')
    with state.lock(parent/(Path(stem).name+'.lock')):
        if _present(transport,stem):
            _require(_read(transport,stem) == value, 'retained original reuse observation changed')
        else:
            _end(transport,end)
            derived_package.write(transport.retained_root/(stem+'.reserved'),{'key':value['key']})
            _end(transport,end)  # Reservation I/O cannot renew time for receipt publication.
            derived_package.write(transport.retained_root/(stem+'.json'),value)
    _eligibility(transport,seed,captured,end)
    _require(_read(transport,stem) == value, 'original reuse publication changed')
    _end(transport,end)
    transport._selected_reuse_capture = _CapturedReuse(value,end,_seal=_SEAL)


def observe(transport, admitted=None, projection=None):
    """Readonly exact historical association with fresh original observations."""
    _transport(transport)
    end = transport.caller_end_ns()
    stem,_,_ = _location(transport)
    retained = _read(transport,stem)
    _,expected,seed = _expected(transport,end)
    _require(retained == expected, 'reuse record differs from independent original input/native/row evidence')
    outcome = semantic.outcome(transport._selected_structural,retained['proposal'],
        transport._selected_structural['admission']['request_id'],semantic.REUSED,[],split=retained['split'])
    if admitted is not None:
        captured = transport._selected_reuse_capture
        _require(type(captured) is _CapturedReuse and captured.end_ns == end and
            captured.content == admission.canonical(retained) and admitted == outcome,
            'reuse lacks its actual canonical fast outcome')
    result = SelectedSemanticTransport._selected_specialization(transport,outcome,
        inputs=dk_pr_fix.prepared_projection(transport._selected_prepared['prepared'])['inputs'],entry='workflows/main.yml')
    _require(result == seed['projection'] and (projection is None or projection == result),
             'original reused source projection changed')
    _eligibility(transport,seed,retained['split'],end)
    _require(_read(transport,stem) == retained, 'original reuse receipt changed during observation')
    value = {'version':1,'kind':'cf-selected-reused-ledger-inputs-v1','execution_authority':'none',
        'mode':'original-same-proposal-reused-only','scope':copy.deepcopy(transport.context['scope']),
        'raw_request':copy.deepcopy(transport.context['request']),'planning':retained,
        'original_outcome':outcome,'prior_evidence':seed,'projection':result,
        'sessions':skills.prepared_session_plan(transport._selected_prepared['prepared']),
        'claim_authority':'not_granted','current_reuse_authority':'not_granted',
        'response_acknowledgement':'not_attested'}
    value['key'] = admission.digest(value)
    _require(len(admission.canonical(value)) <= 1<<20, 'complete original reused proof exceeds fixed bound')
    _end(transport,end)
    return SelectedReuseInputs(value,_seal=_SEAL)
