"""Fixed current-capsule action journal; no profile option or new native authority."""
import copy
from dataclasses import dataclass
from pathlib import Path
import sqlite3

from . import (app, capture, core, ordinary_action as original, runtime_controls as rc,
               selected_claim, selected_current_claim as claim_source,
               selected_mounted_inputs, selected_runtime, selected_applied,
               selected_native_accept_source, native_accept_source)

_SEAL = object()
_KIND = 'cf-selected-current-action-join-v1'
_CAPSULE = 'helpers/prfix/selected_current_input_capsule.json'


def present(actions_root):
    return (Path(actions_root) / _CAPSULE).exists()


def process_selected(operation, envelope):
    if type(envelope) is not dict or envelope.get('phase') not in ('bindings','execute','reconcile','validate_checkpoint'):
        return False
    if operation == 'invoke':
        value = envelope.get('input')
        return type(value) is dict and value.get('operation') == 'claim'
    return operation in ('native_accept','check_prepare')


def owns(plan, ledger, inputs, operation, *, saved=None):
    if operation == 'claim':
        task = app._task(plan, inputs['task'])
    elif operation == 'native_accept':
        inner = 'selected_current_applied_'+core.digest([inputs['claim'],0])
        if ledger.db.execute('SELECT 1 FROM operations WHERE id=?',(inner,)).fetchone():
            return True
        if saved is not None and saved['state'] == 'complete':
            retained = core.read_artifact(ledger.root,saved['result'])
            if 'selected' in retained['result']['evidence']:
                return True
        claim = app._claim(ledger,inputs['claim'])
        assignment = core.read_artifact(ledger.root,claim['assignment'])
        task = app._task(plan,assignment['task']['id'])
        invocation = assignment['invocation']
        # Replacement assignment content must retain the original claim's task
        # coordinate, even when every selected journal record has been lost.
        rc._require(type(invocation) is int and invocation >= 0 and
            assignment['claim'] == claim['id'] and claim['task'] == task['id'] and
            assignment['task'] == task and claim['id'] == 'claim_'+core.digest(
                [plan['logical_run'],task['id'],claim['fingerprint'],invocation]))
    else:
        return False
    return bool(task.get('supplied_skill'))


@dataclass(frozen=True, init=False)
class ActionBinding:
    original: object
    connection: object
    envelope_json: bytes
    context: object
    sql_json: object

    def __init__(self, binding, envelope, *, _seal=None):
        rc._require(_seal is _SEAL and type(binding) is original.ActionBinding)
        object.__setattr__(self, 'original', binding)
        object.__setattr__(self, 'connection', binding.ledger.db)
        object.__setattr__(self, 'envelope_json', rc.go_json(envelope))
        object.__setattr__(self, 'context', None)
        object.__setattr__(self, 'sql_json', None)


def _target(binding):
    rc._require(type(binding) is ActionBinding)
    b = binding.original
    rc._require(type(b.ledger) is core.Ledger and not b.ledger.read_only and
        b.ledger.db is binding.connection and b.port._caller_end_ns is not None and
        rc.time.monotonic_ns() < b.port._caller_end_ns)
    selected_claim._ledger_target(b.root, b.ledger, core.read_artifact(b.root, rc.strict_json(b.wire_json)['plan']))
    if binding.context is not None:
        rc._require(rc.time.monotonic() < binding.context.deadline and
            binding.context.caller_end_ns == b.port._caller_end_ns)
    return b


def bind(envelope, root, ledger, plan, inputs, ident, fingerprint, *, operation):
    rc._require(owns(plan, ledger, inputs, operation))
    if operation=='native_accept' and inputs.get('mode')=='checklist':
        from . import selected_checklist_applied
        b=selected_checklist_applied.action_bind(envelope,root,ledger,plan,inputs,ident,fingerprint)
    else:
        b = original.bind(envelope, root, ledger, plan, inputs, ident, fingerprint, operation=operation)
    inner = ('selected_current_claim_'+ident if operation == 'claim' else
        'selected_current_applied_'+core.digest([rc.strict_json(b.normalized_json)['claim'],rc.strict_json(b.normalized_json)['round']]))
    if ledger.db.execute('SELECT 1 FROM operations WHERE id=?',(inner,)).fetchone():
        saved = ledger.db.execute('SELECT state FROM operations WHERE id=?',(ident,)).fetchone()
        # A partial journal is uncertainty, never permission to recreate the
        # outer effect record or repair a completed inner operation.
        rc._require(saved is not None and saved['state'] == 'complete')
    result = ActionBinding(b, envelope, _seal=_SEAL)
    _target(result)
    return result


def attach(binding, context):
    b = _target(binding)
    expected = claim_source.source.CurrentSelectedMountedInputContext if b.operation == 'claim' else selected_native_accept_source.CurrentSelectedNativeAcceptContext
    rc._require(type(context) is expected and (binding.context is None or binding.context is context))
    original._same_context(b, context)
    object.__setattr__(binding, 'context', context)
    _target(binding)


def _save(binding, context, output, kind, reference):
    b = _target(binding)
    rc._require(binding.context is context and b.ledger.db.in_transaction)
    original._same_context(b, context)
    row = b.ledger.db.execute('SELECT kind,input,state,result FROM operations WHERE id=?', (b.ident,)).fetchone()
    rc._require(row is not None and tuple(row) == (b.operation, b.fingerprint, 'uncertain', ''))
    capsule = rc.strict_json(context.capsule_json)
    proof = {'version':1, 'kind':_KIND, 'inner_kind':kind, 'inner_reference':reference,
        'capsule_key':capsule['key'], 'wire_inputs_sha256':core.digest(rc.strict_json(b.wire_json))}
    result = {'output':output, 'evidence':{'operation':b.ident, 'input':b.fingerprint, 'selected':proof}}
    artifact = core.artifact(b.root, {'operation':b.ident, 'input':b.fingerprint, 'result':result})
    b.ledger.db.execute("UPDATE operations SET state='complete',result=? WHERE id=?", (artifact,b.ident))
    rc._require(binding.sql_json is None)
    object.__setattr__(binding, 'sql_json', rc.go_json(_sql_rows(binding)))
    _target(binding)


def commit_claim(binding, context, reference):
    b = _target(binding)
    rc._require(b.operation == 'claim')
    record = core.read_artifact(b.root, reference)
    rc._require(record['kind'] == 'cf-selected-current-claimed-delivery-v1' and
        record['projection']['original_call']['plan'] == rc.strict_json(b.normalized_json)['plan'] and
        record['projection']['task'] == rc.strict_json(b.normalized_json)['task'])
    _save(binding, context, record['result'], 'selected-current-claim-source-v1', reference)


def commit_accept(binding, context, reference, result):
    if _target(binding).selected_job=='checklist':
        from . import selected_checklist_applied
        return selected_checklist_applied.action_commit(binding,context,reference,result)
    b = _target(binding)
    rc._require(b.operation == 'native_accept')
    record = core.read_artifact(b.root, reference); normalized = rc.strict_json(b.normalized_json)
    claim = app._claim(b.ledger, normalized['claim'])
    task = app._task(core.read_artifact(b.root, normalized['plan']), claim['task'])
    expected = {**normalized, 'skill_binding':task['supplied_skill']['binding']}
    rc._require(record['kind'] == selected_applied._RECORD and record['inputs'] == expected and
        record['result'] == result and record['native']['dependency']['coordinate'].split('/jobs/',1)[1].split('/steps/',1)[0] == b.selected_job)
    _save(binding, context, original._shape(normalized,result), selected_applied._KIND, reference)


def final(binding):
    if _target(binding).selected_job=='checklist':
        from . import selected_checklist_applied
        return selected_checklist_applied.action_final(binding)
    b = _target(binding)
    row = b.ledger.db.execute('SELECT kind,input,state,result FROM operations WHERE id=?', (b.ident,)).fetchone()
    rc._require(row is not None and tuple(row)[:3] == (b.operation,b.fingerprint,'complete'))
    value = core.read_artifact(b.root,row['result'])
    rc._require(value['operation'] == b.ident and value['input'] == b.fingerprint)
    evidence = value['result']['evidence']; proof = evidence['selected']
    rc._require(evidence['operation'] == b.ident and evidence['input'] == b.fingerprint and proof['kind'] == _KIND and
        proof['capsule_key'] == rc.strict_json(binding.context.capsule_json)['key'] and
        proof['wire_inputs_sha256'] == core.digest(rc.strict_json(b.wire_json)))
    inner = core.read_artifact(b.root,proof['inner_reference'])
    if b.operation == 'claim':
        ident = 'selected_current_claim_'+b.ident
        expected = inner['result']
    else:
        ident = 'selected_current_applied_'+core.digest([rc.strict_json(b.normalized_json)['claim'],0])
        expected = original._shape(rc.strict_json(b.normalized_json),inner['result'])
    saved = b.ledger.db.execute('SELECT kind,state,result FROM operations WHERE id=?',(ident,)).fetchone()
    rc._require(saved is not None and tuple(saved) == (proof['inner_kind'],'complete',proof['inner_reference']) and
        value['result']['output'] == expected)
    rc._require(binding.sql_json is not None and rc.go_json(_sql_rows(binding)) == binding.sql_json)
    _target(binding)
    return row,value


def claim(binding, root, provider, ledger, plan, inputs, *, actions_root):
    b = _target(binding)
    rc._require(b.root == Path(root) and b.ledger is ledger and b.operation == 'claim' and rc.go_json(inputs) == b.wire_json)
    capsule = rc.strict_json((Path(actions_root)/_CAPSULE).read_bytes())
    normalized = rc.strict_json(b.normalized_json)
    plan,normalized = selected_claim._preclaim(root,b.port,ledger,plan,normalized,provider)
    context = claim_source.source.read(b.port,capsule['original']['raw_request'],_actions_root=actions_root)
    attach(binding,context)
    result = selected_claim._claim_context(context,b.port,root,ledger,plan,normalized,provider=provider,_action_binding=binding)
    return rc.strict_json(result.record_json)['result']


def accept(binding, root, provider, ledger, plan, inputs, selected, turn_inputs, *, actions_root):
    if _target(binding).selected_job=='checklist':
        from . import selected_checklist_applied
        return selected_checklist_applied.action_accept(binding,root,provider,ledger,plan,inputs,selected,turn_inputs,actions_root=actions_root)
    b = _target(binding);normalized = rc.strict_json(b.normalized_json)
    rc._require(b.root == Path(root) and b.ledger is ledger and b.operation == 'native_accept' and
        rc.go_json(inputs) == b.wire_json and selected['accept_operation'] == 'turn_result' and
        turn_inputs == {**normalized,'publication':'','status':'succeeded','error':'','failure_class':'','unsafe_failure_class':'','retried':False})
    result = selected_applied._accept_action(binding,rc.strict_json(binding.envelope_json),root,ledger,plan,
        provider=provider,_actions_root=actions_root)
    return original._shape(normalized,rc.strict_json(result.result_json))


def completed(binding, output):
    b = _target(binding);row,value = final(binding)
    rc._require(not b.ledger.db.in_transaction and value['result']['output'] == output)
    result = value['result'];result['evidence']['artifact'] = row['result']
    return {'result':result}


@dataclass(frozen=True, init=False)
class ClaimReadPort:
    _descriptor: dict
    _context: dict
    _owner: dict
    _phase: str
    _operation: str
    _caller_end_ns: int

    def __init__(self, envelope, *, _seal=None):
        rc._require(_seal is _SEAL)
        old = original._read_port(envelope,'claim')
        for key in ('_descriptor','_context','_owner','_phase','_operation','_caller_end_ns'):
            object.__setattr__(self,key,copy.deepcopy(getattr(old,key)))

    def _inspection_deadline(self, timeout, *, require_caller=False):
        rc._require(timeout == 2.0 and require_caller is True)
        return rc._read_deadline(self._caller_end_ns,2.0,required=True)


def current_claim_port(port):
    if type(port) is rc.RuntimeComponentPort:
        selected_mounted_inputs._claim_port(port)
    else:
        rc._require(type(port) is ClaimReadPort and port._phase in ('reconcile','validate_checkpoint') and
            port._operation == 'claim' and type(port._caller_end_ns) is int and rc.time.monotonic_ns() < port._caller_end_ns)


def retained_phase(old, new, context):
    rc._require(type(context.port) is ClaimReadPort)
    for left,right in ((old['source']['current_run'],new['source']['current_run']),
                       (old['inspection']['current_run'],new['inspection']['current_run'])):
        rc._require(left['phase'] == 'execute' and right['phase'] == context.port._phase and
            context.port._phase in ('reconcile','validate_checkpoint'))
        # Copies used only for retained-data equality; live context is untouched.
        left['phase'] = right['phase']


def _claim_rows(root, ledger, ident):
    inner = ledger.db.execute('SELECT * FROM operations WHERE id=?',('selected_current_claim_'+ident,)).fetchone()
    rc._require(inner is not None)
    record = core.read_artifact(root,inner['result']);claim = app._claim(ledger,record['result']['claim'])
    plan = record['plan']
    rc._require(core.read_artifact(root,'artifacts/'+core.digest(plan)+'.json') == plan)
    assignment = record['result']['task_input'];task = app._task(plan,claim['task'])
    rc._require(claim['assignment'] == 'artifacts/'+core.digest(assignment)+'.json' and
        core.read_artifact(root,claim['assignment']) == assignment and assignment['invocation'] == 0 and
        assignment['task'] == task and assignment['payload'] == {})
    fingerprint = core.digest([app._fingerprint(plan['snapshot'],task,ledger),0])
    rc._require(claim['fingerprint'] == fingerprint and claim['id'] ==
        'claim_'+core.digest([plan['logical_run'],task['id'],fingerprint,0]))
    rounds = [dict(r) for r in ledger.db.execute('SELECT * FROM review_rounds WHERE claim_id=?',(claim['id'],))]
    basis = core.digest([plan['review_contract'],[app._fingerprint(plan['snapshot'],review)
        for review in sorted(plan['tasks'],key=lambda t:t['id']) if review['kind']=='review']])
    rc._require(len(rounds) == 1 and rounds[0]['task'] == task['id'] and rounds[0]['basis'] == basis)
    reservation = ledger.db.execute('SELECT * FROM reservations WHERE name=? AND operation=?',
        ('review_cycles',core.digest([rounds[0]['basis'],0]))).fetchone()
    rc._require(reservation is not None and reservation['amount'] == 1 and
        reservation['limit_value'] == plan['limits']['review_cycles'])
    claims = [dict(r) for r in ledger.db.execute('SELECT * FROM claims WHERE task=? ORDER BY id',(claim['task'],))]
    rc._require(claims == [claim])
    return {'inner':dict(inner),'record':record,'claim':claim,'claims':claims,'assignment':core.read_artifact(root,claim['assignment']),
        'rounds':rounds,'reservation':dict(reservation) if reservation else None}


def _sql_rows(binding):
    b = binding.original
    if b.operation == 'claim':return _claim_rows(b.root,b.ledger,b.ident)
    inputs = rc.strict_json(b.normalized_json)
    claim = app._claim(b.ledger,inputs['claim'])
    claims = [dict(r) for r in b.ledger.db.execute('SELECT * FROM claims WHERE task=? ORDER BY id',(claim['task'],))]
    rc._require(claims == [claim])
    return {'claim':claim,'claims':claims,'assignment':core.read_artifact(b.root,claim['assignment']),
        'submissions':[dict(r) for r in b.ledger.db.execute('SELECT * FROM submissions WHERE claim_id=? ORDER BY round',(claim['id'],))],
        'rejections':[dict(r) for r in b.ledger.db.execute('SELECT * FROM report_rejections WHERE claim_id=? ORDER BY round',(claim['id'],))],
        'accepted':[dict(r) for r in b.ledger.db.execute('SELECT * FROM accepted_reports WHERE reference=?',(claim['report'],))]}


def replay(envelope, root, ledger, plan, inputs, ident, fingerprint, *, operation, actions_root):
    if operation=='native_accept' and inputs.get('mode')=='checklist':
        from . import selected_checklist_applied
        return selected_checklist_applied.action_replay(envelope,root,ledger,plan,inputs,ident,fingerprint,actions_root=actions_root)
    rc._require(type(ledger) is core.Ledger and not ledger.db.in_transaction and
        rc.go_json(original._original_input(envelope,operation)) == rc.go_json(inputs) and
        ident == core.digest([plan['logical_run'],operation,envelope['context']['operation_key']]) and
        fingerprint == core.digest([plan['fingerprint'],inputs]))
    selected_claim._ledger_target(root,ledger,plan);connection = ledger.db
    if operation == 'claim':
        port = rc.RuntimeComponentPort.from_engine_envelope(envelope) if envelope['phase'] == 'execute' else ClaimReadPort(envelope,_seal=_SEAL)
        normalized = original._claim_inputs(inputs,ident)
        capsule = rc.strict_json((Path(actions_root)/_CAPSULE).read_bytes())
        context = claim_source.source.read(port,capsule['original']['raw_request'],_actions_root=actions_root)
    else:
        port = native_accept_source.NativeAcceptPort.from_original_envelope(envelope) if envelope['phase'] == 'execute' else native_accept_source.NativeAcceptPort.from_original_replay_envelope(envelope)
        normalized,_ = original._native_inputs(inputs)
        context = selected_native_accept_source.read(port,_actions_root=actions_root) if envelope['phase'] == 'execute' else selected_native_accept_source.read_replay(port,_actions_root=actions_root)
    with capture._read_deadline(context.deadline):
        outer = ledger.db.execute('SELECT * FROM operations WHERE id=?',(ident,)).fetchone()
        rc._require(outer is not None and (outer['kind'],outer['input'],outer['state']) == (operation,fingerprint,'complete'))
        value = core.read_artifact(root,outer['result'])
        rc._keys(value,('operation','input','result'));rc._require(value['operation'] == ident and value['input'] == fingerprint)
        result = value['result'];rc._keys(result,('output','evidence'))
        evidence = result['evidence'];rc._keys(evidence,('operation','input','selected'))
        proof = evidence['selected'];rc._keys(proof,('version','kind','inner_kind','inner_reference','capsule_key','wire_inputs_sha256'))
        rc._require(proof['version'] == 1 and type(proof['version']) is int and proof['kind'] == _KIND and
            proof['capsule_key'] == rc.strict_json(context.capsule_json)['key'] and proof['wire_inputs_sha256'] == core.digest(inputs) and
            evidence['operation'] == ident and evidence['input'] == fingerprint)
        if operation == 'claim':
            before = _claim_rows(root,ledger,ident)
            bound = selected_claim._bound(context,root,port,normalized,plan)
            actual = selected_claim._historical(context,root,ledger,plan,normalized,bound)
            record = rc.strict_json(actual.record_json)
            rc._require(record['result'] == result['output'] and proof['inner_kind'] == 'selected-current-claim-source-v1' and
                proof['inner_reference'] == 'artifacts/'+core.digest(record)+'.json' and _claim_rows(root,ledger,ident) == before)
        else:
            actual = selected_applied._historical(context,root,ledger,plan,inputs)
            record = rc.strict_json(actual.record_json)
            rc._require(proof['inner_kind'] == selected_applied._KIND and proof['inner_reference'] == 'artifacts/'+core.digest(record)+'.json' and
                original._shape(normalized,record['result']) == result['output'])
        final_row = ledger.db.execute('SELECT * FROM operations WHERE id=?',(ident,)).fetchone()
        rc._require(final_row is not None and dict(final_row) == dict(outer) and
            core.read_artifact(root,final_row['result']) == value and ledger.db is connection)
        selected_claim._ledger_target(root,ledger,plan)
        rc._require(rc.time.monotonic() < context.deadline)
        result['evidence']['artifact'] = outer['result']
        return result


def replay_execute(binding, root, ledger, plan, inputs, *, actions_root):
    b = _target(binding)
    return replay(rc.strict_json(binding.envelope_json),root,ledger,plan,inputs,b.ident,b.fingerprint,
        operation=b.operation,actions_root=actions_root)


def recover(envelope, root, ledger, plan, inputs, ident, fingerprint, *, operation, checkpoint=None, actions_root):
    phase = envelope.get('phase')
    try:
        rc._require(type(ledger) is core.Ledger and ledger.read_only and phase in ('reconcile','validate_checkpoint'))
        result = replay(envelope,root,ledger,plan,inputs,ident,fingerprint,operation=operation,actions_root=actions_root)
        return {'valid':result == checkpoint} if phase == 'validate_checkpoint' else {'outcome':'completed','proof':{'selected_current_action':ident},'result':result}
    except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,rc.http.client.HTTPException):
        return {'valid':False} if phase == 'validate_checkpoint' else {'outcome':'unknown','proof':{'selected_current_action_unresolved':ident}}
