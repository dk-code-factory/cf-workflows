"""Original fresh-ledger semantic provenance. No claim or execution authority."""
import copy
from contextlib import closing
from dataclasses import dataclass
import os
from pathlib import Path
import sqlite3
import stat

from . import acceptance, admission, derived_package, dk_pr_fix, semantic, skills, validator_binding
from . import installed_selected_state as state
from .installed_semantics import DeferredLedger, SemanticTransport
from .validator_binding import BindingError

_SEAL = object()


def _require(value, message):
    if not value:
        raise BindingError(message)


@dataclass(frozen=True, init=False)
class OriginalLedgerInputs:
    """A closed historical semantic association, never a current claim permit."""
    content: bytes

    def __init__(self, value, *, _seal=None):
        _require(_seal is _SEAL, 'original ledger inputs require the canonical producer')
        object.__setattr__(self, 'content', admission.canonical(value))

    def document(self):
        return admission.load_json(self.content)


@dataclass(frozen=True, init=False)
class _CapturedAssessment:
    """Original plan bytes sealed at the actual canonical planning boundary."""
    content: bytes

    def __init__(self, value, *, _seal=None):
        _require(_seal is _SEAL, 'assessment requires its original planning boundary')
        object.__setattr__(self, 'content', admission.canonical(value))


def bind(transport, ledger):
    """Called only at the canonical original preflight boundary; no eager open."""
    from .selected_claim_inputs import SelectedClaimTransport
    _require(type(transport) is SelectedClaimTransport, 'foreign original ledger transport')
    transport._selected_original_ledger = None
    transport._selected_assessment = None
    transport._selected_ledger_inputs = None
    transport._selected_claim_inputs = None
    if ledger is not None:
        if type(ledger) is DeferredLedger:
            opener = ledger.opener
            _require(getattr(opener, '__self__', None) is transport and
                getattr(opener, '__func__', None) is SemanticTransport.open_ledger,
                'original ledger opener differs')
        else:
            _require(type(ledger) is acceptance.Ledger, 'original ledger type differs')
    transport._selected_original_ledger = ledger
    transport._selected_ledger_inputs = None


def _ledger(transport):
    bound = transport._selected_original_ledger
    if type(bound) is DeferredLedger:
        _require(getattr(bound.opener, '__self__', None) is transport and
            getattr(bound.opener, '__func__', None) is SemanticTransport.open_ledger,
            'original deferred ledger opener changed')
    ledger = bound.ledger if type(bound) is DeferredLedger else bound
    _require(type(ledger) is acceptance.Ledger and not ledger.db.in_transaction,
             'original ledger is unavailable or in a transaction')
    path = Path(acceptance.locations()['ledger'])
    _require(path.is_absolute() and ledger.path == path, 'original canonical ledger location differs')
    dk_pr_fix._state_directory_chain(path.parent)
    SemanticTransport._database_path(path)
    before = path.stat(follow_symlinks=False)
    _require(stat.S_ISREG(before.st_mode) and stat.S_IMODE(before.st_mode) == 0o600 and
             before.st_uid == os.getuid() and before.st_nlink == 1, 'unsafe original ledger')
    parent = path.parent.stat(follow_symlinks=False)
    _require(parent.st_uid == os.getuid() and stat.S_IMODE(parent.st_mode) == 0o700,
             'original ledger namespace is not private')
    _require(ledger.db.execute('PRAGMA user_version').fetchone()[0] == acceptance.SCHEMA_VERSION and
        dict(ledger.db.execute('SELECT key,value FROM meta').fetchall()) ==
        {'suite':admission.SUITE,'kind':acceptance.KIND}, 'original ledger scope/version changed')
    for protected in (transport.install, transport.roots['repository']):
        protected = Path(protected).resolve()
        _require(path.parent != protected and protected not in path.parent.parents and
                 path.parent not in protected.parents, 'original ledger overlaps protected source')
    databases = ledger.db.execute('PRAGMA database_list').fetchall()
    _require([(row[1], row[2]) for row in databases] == [('main', str(path))],
             'original ledger connection names another database')
    return ledger, path, (before.st_dev, before.st_ino)


def _scope(transport):
    transport.check_enclosing_scope()
    raw = state.raw_inputs(transport.context)
    proposal = {name:copy.deepcopy(raw[name]) for name in ('configuration','invocation')}
    key = state.proposal_key(transport.context['scope'], raw, proposal, None)
    return raw, proposal, key


def _location(transport):
    raw, proposal, key = _scope(transport)
    stem = admission.digest({'scope':transport.context['scope'], 'proposal_key':key,
                             'raw_request':transport.context['request']})
    return 'selected-ledger-plans/' + stem, raw, proposal, key


def _capture_assessment_split(transport, ledger, admitted, proposal, request_id, clarifications, split):
    # This is the ACTUAL canonical plan result, copied before any I/O. Neither
    # before-send nor observation may regenerate its invalidated reasons.
    original = copy.deepcopy(split)
    if transport._selected_original_ledger is None:
        return  # Historical noncanonical callers retain their old behavior.
    _require(ledger is transport._selected_original_ledger, 'assessment uses another original ledger')
    if original['reused'] or not original['subjects'] or clarifications:
        return  # U1/mixed/revised are deliberately unqualified.
    actual, path, identity = _ledger(transport)
    stem, raw, initial, key = _location(transport)
    record = transport._selected_record
    _require(record['key'] == key and record['revision'] is None and proposal == initial and
             admitted == transport._selected_structural and request_id == admitted['admission']['request_id'],
             'original ledger assessment proposal differs')
    units = acceptance.units(admitted)  # Pure source projection, NEVER a replan.
    _require(original['units'] == units and original['subjects'] == units and
             set(original['invalidated']) == {unit['identity'] for unit in units},
             'original ledger split is not the complete fresh assessment')
    task = semantic.assignment(admitted, request_id, clarifications, original)
    correlation = 'cfg-validation-' + admission.digest({'claim':task['claim'], 'answers':[]})[:40]
    value = {'version':2, 'kind':'selected-original-assessment-split-v2',
        'scope':copy.deepcopy(transport.context['scope']), 'raw_request':copy.deepcopy(transport.context['request']),
        'proposal_key':key, 'proposal':copy.deepcopy(proposal), 'prepared_digest':record['prepared_digest'],
        'ledger':str(path), 'correlation':correlation, 'application_request':request_id,
        'split':original, 'assignment':task}
    value['key'] = admission.digest(value)
    captured = _CapturedAssessment(value, _seal=_SEAL)
    parent = derived_package.safe_directory(transport.retained_root/'selected-ledger-plans')
    receipt, reservation = stem+'.json', stem+'.reserved'
    with state.lock(parent/(Path(stem).name+'.lock')):
        present = [os.path.lexists(transport.retained_root/name) for name in (receipt,reservation)]
        if any(present):
            _require(all(present), 'partial original planning receipt; restore retained evidence')
            _require(state.read(transport.retained_root,reservation) == {'key':value['key']} and
                     state.read(transport.retained_root,receipt) == value,
                     'original planning split changed; restore its original association')
        else:
            _require(not any(row['attempted'] and row['session']['correlation_key'] == correlation
                for row in transport._selected_slots()), 'attempted assessment lacks original planning receipt')
            derived_package.write(transport.retained_root/reservation, {'key':value['key']})
            derived_package.write(transport.retained_root/receipt, value)
    _require(_ledger(transport)[2] == identity, 'original ledger file changed during planning capture')
    transport._selected_assessment = captured


def _planning(transport):
    stem, raw, proposal, key = _location(transport)
    value = state.read(transport.retained_root,stem+'.json')
    fields = ('version','kind','scope','raw_request','proposal_key','proposal','prepared_digest',
              'ledger','correlation','application_request','split','assignment','key')
    admission.fields(value,'original planning',fields)
    _require(type(value['version']) is int and value['version'] == 2 and
        value['kind'] == 'selected-original-assessment-split-v2' and
        value['key'] == admission.digest({k:v for k,v in value.items() if k!='key'}) and
        state.read(transport.retained_root,stem+'.reserved') == {'key':value['key']} and
        value['scope'] == transport.context['scope'] and value['raw_request'] == transport.context['request'] and
        value['proposal_key'] == key and value['proposal'] == proposal,
        'original planning identity differs')
    return value


def _typed_inputs(task, legacy, plan):
    _require(task == plan['assignment'], 'original assessment task differs')
    result = copy.deepcopy(legacy)
    result['input']['original_assessment'] = {
        'version':2, 'kind':'selected-original-assessment-input-v2', 'planning_key':plan['key']}
    _require(len(admission.canonical(result)) <= validator_binding.MAILBOX - validator_binding.MAILBOX_RESERVE,
             'validator assignment exceeds the engine task mailbox')
    return result


def assessment_inputs(transport, task, legacy):
    """Exact canonical validator input, BEFORE original pure/configured inspection."""
    from .selected_claim_inputs import SelectedClaimTransport
    _require(type(transport) is SelectedClaimTransport, 'foreign assessment input transport')
    if transport._selected_original_ledger is None:
        return legacy  # Historical no-ledger input remains byte-exact.
    captured = transport._selected_assessment
    _require(type(captured) is _CapturedAssessment, 'assessment lacks its original captured split')
    plan = _planning(transport)
    _require(captured.content == admission.canonical(plan), 'original captured assessment bytes changed')
    _require(plan['ledger'] == str(_ledger(transport)[1]), 'original planning ledger differs')
    return _typed_inputs(task, legacy, plan)


def check_inputs(transport, task, inputs):
    """Strict new v2 path; the original v1 parser is called on exact legacy input."""
    from .installed_selected_semantics import SelectedSemanticTransport
    plan = _planning(transport)
    admission.fields(inputs, 'original assessment inputs', ('prompt','input'))
    admission.fields(inputs['input'], 'original assessment input', ('assignment','files','original_assessment'))
    marker = inputs['input']['original_assessment']
    admission.fields(marker, 'original assessment binding', ('version','kind','planning_key'))
    _require(type(marker['version']) is int and marker['version'] == 2 and
             marker['kind'] == 'selected-original-assessment-input-v2' and
             type(marker['planning_key']) is str and bool(admission.SHA256.fullmatch(marker['planning_key'])) and
             marker['planning_key'] == plan['key'], 'original assessment input binding differs')
    legacy = validator_binding.validate_inputs(task, transport.roots, _reader=transport._selected_readable)
    SelectedSemanticTransport._check_original_task(transport, task, legacy)
    _require(inputs == _typed_inputs(task, legacy, plan), 'original typed assessment inputs differ')


def before_send(transport, session):
    if transport._selected_original_ledger is None or session['purpose'] != 'validation':
        return
    value = _planning(transport)
    _require(value['correlation'] == session['correlation_key'] and value['assignment'] ==
        session['intent']['inputs']['input']['assignment'], 'original planning assignment differs')
    _require(value['ledger'] == str(_ledger(transport)[1]), 'original planning ledger differs')
    check_inputs(transport, value['assignment'], session['intent']['inputs'])


def _rows(database, value):
    # Only the real original committed assessment is projected, not a global
    # ledger serialization. Exact raw JSON tokens and seq remain in this proof.
    _require(not database.in_transaction, 'original ledger read cannot nest a transaction')
    reference = value['reference']
    database.execute('BEGIN')  # Finite readonly snapshot; original Ledger stays unchanged.
    try:
        accepted = [dict(row) for row in database.execute(
            'SELECT * FROM acceptances WHERE evidence_id=? AND request_id=? AND result_ref=? ORDER BY seq',
            (value['evidence'],value['request'],reference))]
        assessed = [dict(row) for row in database.execute(
            'SELECT * FROM assessments WHERE evidence_id=? AND result_ref=? ORDER BY seq',
            (value['evidence'],reference))]
        return {'acceptances':accepted,'assessments':assessed}
    finally:
        database.execute('ROLLBACK')  # No semantic writes, reacceptance or commit.



def _committed(transport, plan, task, validator):
    ledger,path,identity = _ledger(transport)
    association = {'reference':validator['result_ref'],'evidence':task['evidence_id'],'request':task['request_id']}
    rows = _rows(ledger.db,association)
    # A stale connection to a replaced path cannot authenticate the current file.
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as current:
        current.row_factory = sqlite3.Row
        _require(current.execute('PRAGMA user_version').fetchone()[0] == acceptance.SCHEMA_VERSION and
            dict(current.execute('SELECT key,value FROM meta').fetchall()) ==
            {'suite':admission.SUITE,'kind':acceptance.KIND}, 'current ledger scope/version differs')
        _require(_rows(current,association) == rows, 'original ledger connection/file contents differ')
    _check_committed_rows(rows,plan,validator)
    _require(_ledger(transport)[2] == identity, 'original ledger file changed during observation')
    return rows


def _check_committed_rows(rows,plan,validator):
    """Compare authenticated original row contents without reopening storage."""
    expected = {unit['key']:unit for unit in plan['split']['subjects']}
    _require(len(rows['acceptances']) == len(expected) and len(rows['assessments']) == 1,
             'original accepted assessment rows are missing or duplicated')
    for row in rows['acceptances']:
        admission.fields(row,'original acceptance',('seq','unit','identity','components','requires',
            'evidence_id','request_id','result_ref','session_id','answers'))
        unit = expected.pop(row['unit'],None)
        _require(unit is not None and row['identity'] == unit['identity'] and
            row['components'] == acceptance.dumps(unit['components']) and row['requires'] == '[]' and
            row['answers'] == '[]' and row['session_id'] == validator['session_id'],
            'original acceptance differs from its actual assessment')
    row = rows['assessments'][0]
    admission.fields(row,'original assessment',('seq','evidence_id','result_ref','units','requires'))
    _require(not expected and row['units'] == acceptance.dumps(sorted(unit['key'] for unit in plan['split']['units']))
        and row['requires'] == '[]', 'original judged units differ')


def _check_plan_source(plan,record,structural):
    split = plan['split']
    _require(record['revision'] is None and record['prepared_digest'] == plan['prepared_digest'] and
        split['units'] == acceptance.units(structural) and split['subjects'] == split['units'] and
        split['reused'] == [] and set(split['invalidated']) == {unit['identity'] for unit in split['units']} and
        plan['assignment'] == semantic.assignment(structural,structural['admission']['request_id'],[],split),
        'original captured split differs from canonical source')


def _check_correlation(plan,task):
    _require(plan['application_request'] == task['request_id'] and plan['correlation'] ==
        'cfg-validation-' + admission.digest({'claim':task['claim'],'answers':[]})[:40],
        'original planning physical correlation differs')


def _check_slot_run(slot,plan):
    _require(slot['attempted'] and slot['application_request'] == plan['application_request'] and
             type(slot['run_id']) is str and bool(slot['run_id']), 'original assessment has no retained run')


def _check_slot_proposal(slot,receipt,key,task):
    _require(receipt['proposal_key'] == key and
        slot['session']['intent']['inputs']['input']['assignment'] == task,
        'original assessment belongs to another canonical proposal')


def _accepted_result(result,task):
    reference,session_id,verdict = semantic.check_session(result,task,set())
    _require(verdict['verdict'] == 'accepted', 'original ledger validator did not accept')
    return reference,session_id,verdict


def observe(transport, admitted=None, projection=None):
    """Read the committed ORIGINAL assessment, never reaccept or retry it."""
    from .selected_claim_inputs import SelectedClaimTransport
    _require(type(transport) is SelectedClaimTransport and not transport.inspect_only,
             'original ledger observer requires its exact canonical producer')
    plan = _planning(transport)
    key = plan['proposal_key']
    transport._restore_selected(key)
    record = copy.deepcopy(transport._selected_record)
    structural = copy.deepcopy(transport._selected_structural)
    split = plan['split']
    admission.fields(split,'original captured split',('units','reused','subjects','invalidated'))
    _require(plan['ledger'] == str(_ledger(transport)[1]), 'original planning ledger differs')
    _check_plan_source(plan,record,structural)
    task = plan['assignment']
    _check_correlation(plan,task)
    matches = []
    for slot in transport._selected_slots():
        if slot['session']['correlation_key'] != plan['correlation']:
            continue
        _check_slot_run(slot,plan)
        receipt = transport._receipt(slot)
        _check_slot_proposal(slot,receipt,key,task)
        transport._check_original_task(task,slot['session']['intent']['inputs'])
        result = SemanticTransport._validator_result(transport,task,slot['session'],
            receipt['pure_report'],{'run_id':slot['run_id']})
        reference,session_id,verdict = _accepted_result(result,task)
        validator = {'role':task['role'],'definition_sha256':task['definition_sha256'],'agent':task['agent'],
                     'session_id':session_id,'result_ref':reference,'claim':task['claim']}
        outcome = semantic.outcome(structural,plan['proposal'],task['request_id'],verdict,[],validator,split=split)
        if admitted is not None:
            _require(outcome == admitted, 'actual original ledger outcome differs from captured split')
        rows = _committed(transport,plan,task,validator)
        matches.append({'slot':slot,'receipt':receipt,'observed_result':result,'committed':rows})
    _require(len(matches) == 1, 'original ledger needs one actual accepted validator slot')
    # Reuse the original selected projection validator, not a fabricated context.
    from .installed_selected_semantics import SelectedSemanticTransport
    original_projection = SelectedSemanticTransport._selected_specialization(transport,outcome,
        inputs=dk_pr_fix.prepared_projection(transport._selected_prepared['prepared'])['inputs'],entry='workflows/main.yml')
    _require(projection is None or projection == original_projection, 'original ledger projection differs')
    _require(_planning(transport) == plan and transport._selected_record == record and
        _committed(transport,plan,task,validator) == matches[0]['committed'],
        'original semantic ledger association changed')
    value = {'version':3,'kind':'cf-selected-original-ledger-inputs-v3','execution_authority':'none',
        'mode':'original-fresh-ledger','scope':copy.deepcopy(transport.context['scope']),
        'raw_request':copy.deepcopy(transport.context['request']),'planning':plan,
        'original_outcome':outcome,'semantic':matches[0],'source_proposal':record,
        'projection':original_projection,'sessions':skills.prepared_session_plan(transport._selected_prepared['prepared']),
        'claim_authority':'not_granted','current_reuse_authority':'not_granted','response_acknowledgement':'not_attested'}
    value['key'] = admission.digest(value)
    _require(len(admission.canonical(value)) <= 1<<20, 'original ledger proof exceeds fixed bound')
    return OriginalLedgerInputs(value,_seal=_SEAL)
