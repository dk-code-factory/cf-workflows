"""Current selected initial native result -> original report transaction.

Private capability/source/claim joins only. No public route, execution, repair,
continuation or reused-invocation authority is granted by this module.
"""
import copy
from dataclasses import dataclass
import hashlib
from pathlib import Path
import re
import sqlite3

from . import (app, capture, core, initial_candidate, native_accept_source, native_controls,
    ordinary_action, ordinary_applied, prepare, runtime_controls as rc, selected_claim,
    selected_runtime, selected_source, selected_native_accept_source as source,
    selected_applied_evidence as native)

_SEAL = object()
_KIND = 'selected-current-applied-v1'
_RECORD = 'cf-selected-current-applied-native-v1'
_BASIS = ('record', 'reference', 'row', 'claim', 'assignment', 'contract', 'task')


def _target(root, ledger, plan, connection):
    rc._require(ledger.db is connection)
    selected_claim._ledger_target(root, ledger, plan)


def _wire(value):
    normalized, job = ordinary_action._native_inputs(value)
    rc._require(job != 'initial' and all(row['output'] == {} for row in value['results'].values()
        if row['status'] == 'skipped'))
    raw = rc.go_json(normalized['report'])
    rc._require(type(normalized['report']) is dict and
        rc.go_json(rc.strict_json(core.canonical(normalized['report']))) == raw)
    return normalized, job, raw


def _report_result(root, ledger, claim, assignment, inputs, result):
    # Keep the original ordinary report verifier unchanged. This selected
    # initial receipt also rejects false accepted coverage on incomplete data.
    ordinary_applied._retained_result(root, ledger, claim, assignment, inputs, result)
    if not result['complete']:
        rc._require(not ledger.db.execute('SELECT 1 FROM accepted_reports WHERE reference=?',
            (claim['report'],)).fetchone())


def _selection(context, root, ledger, plan, inputs, wire, job):
    original = context.original_inputs()
    rc._require(Path(root).resolve(strict=True) == Path(original['scope']['workspace']).resolve(strict=True))
    files = {p: (m, b) for p, m, b in context.files}
    contract, selected = selected_source.validate(files)
    rc._require(len(selected) == 1 and selected[0]['job'] == job and
        set(wire['results']) == {'initial', 'retry', 'checklist'} | {row['job'] for row in selected})
    task = app._task(plan, selected[0]['id'])
    rc._require(task['kind'] == 'review' and task['writes'] is False and task.get('supplied_skill') ==
        contract['specialization']['bindings'][task['id']] and
        not any('agent' in row or 'native_control' in row for row in plan['tasks']) and
        initial_candidate.validate_plan(plan) == 'legacy')
    request = copy.deepcopy(original['workflow_projection']['request_document'])
    rc._require(contract['inputs']['request'] == 'requests/' + core.digest(request) + '.json' and
        not request.get('continuations') and plan['instructions'] == request['instructions'] and
        plan['logical_run'] == request['logical_run'] and
        plan['execution_fingerprint'] == context.port._context['execution_fingerprint'] and
        inputs['plan'] == 'artifacts/' + core.digest(plan) + '.json')
    definitions = {role: files['workflows/agents/' + role + '.yaml'][1]
        for role in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')}
    rc._require(plan['definitions'] == {role: hashlib.sha256(raw).hexdigest() for role, raw in definitions.items()} and
        plan['helper_manifest'] == {p.removeprefix('helpers/'): hashlib.sha256(raw).hexdigest()
            for p, _, raw in context.mounted if p.startswith('helpers/')})
    controls = {k: copy.deepcopy(v) for k, v in contract['inputs'].items()
        if k != 'request' and (not k.startswith('supplied_') or k == 'supplied_bindings')}
    return original, files, contract, selected, task, request, controls, definitions


def _claim_basis(context, root, ledger, plan, inputs, wire, job, *, _checklist_terminal=False):
    original, files, contract, selected, task, request, controls, definitions = _selection(
        context, root, ledger, plan, inputs, wire, job)
    claim = app._active(app._claim(ledger, inputs['claim']))
    rc._require(claim['task'] == task['id'] and (claim['state'] in ('claimed', 'incomplete', 'complete') or
        _checklist_terminal and task['required'] is False and claim['state'] == 'optional_failed'))
    assignment = core.read_artifact(root, claim['assignment'])
    rc._require(assignment['invocation'] == 0 and assignment['payload'] == {} and assignment['task'] == task and
        assignment == app._initial_assignment(root, None, ledger, plan, task, plan['snapshot'], {}, claim['id'], 0) and
        claim['assignment'] == 'artifacts/' + core.digest(assignment) + '.json' and
        ledger.db.execute('SELECT count(*) FROM claims WHERE task=?', (task['id'],)).fetchone()[0] == 1)
    fingerprint = core.digest([app._fingerprint(plan['snapshot'], task, ledger), 0])
    rc._require(claim['fingerprint'] == fingerprint and claim['id'] ==
        'claim_' + core.digest([plan['logical_run'], task['id'], fingerprint, 0]))
    basis = core.digest([plan['review_contract'], [app._fingerprint(plan['snapshot'], row)
        for row in sorted(plan['tasks'], key=lambda t: t['id']) if row['kind'] == 'review']])
    rounds = ledger.db.execute('SELECT task,basis FROM review_rounds WHERE claim_id=?', (claim['id'],)).fetchall()
    rc._require([tuple(row) for row in rounds] == [(task['id'], basis)])
    reserved = ledger.db.execute('SELECT amount,limit_value FROM reservations WHERE name=? AND operation=?',
        ('review_cycles', core.digest([basis, 0]))).fetchone()
    rc._require(reserved is not None and tuple(reserved) == (1, plan['limits']['review_cycles']))
    rows = ledger.db.execute("SELECT id,kind,input,state,result FROM operations WHERE kind='selected-current-claim-source-v1' LIMIT 41").fetchall()
    rc._require(len(rows) <= 40)
    matches = []
    for row in rows:
        record = core.read_artifact(root, row['result'])
        if record.get('result', {}).get('claim') == claim['id']: matches.append((row, record))
    rc._require(len(matches) == 1); row, record = matches[0]
    rc._keys(record, selected_claim._FIELDS)
    rc._require(re.fullmatch('selected_current_claim_[0-9a-f]{64}', row['id']) is not None and
        row['state'] == 'complete' and record['version'] == 1 and type(record['version']) is int and
        record['kind'] == 'cf-selected-current-claimed-delivery-v1' and record['execution_authority'] == 'none' and
        record['plan'] == plan and record['original_inputs'] == original and
        record['applied_evidence'] == 'required-before-acceptance' and
        row['result'] == 'artifacts/' + core.digest(record) + '.json')
    historical_inputs = {'plan': inputs['plan'], 'task': task['id'], 'turns': plan['turns'],
        'payload': {}, '_operation': row['id'][len('selected_current_claim_'):]}
    historical = record['source']['current_run']; current = rc.strict_json(context.before_json)
    action = historical['original_action']
    rc._require(action['workflow'] == record['source']['package_prefix'] + 'workflows/helper.yml' and
        action['job_id'] == 'action' and action['step_id'] == 'action' and historical['phase'] == 'execute')
    # This is a retained claim coordinate, not a native-phase claim capability.
    normalized_current = copy.deepcopy(historical)
    normalized_current['original_action']['workflow'] = 'workflows/helper.yml'
    rc._current(normalized_current, action, historical['runtime_owner'], 'execute')
    for name in ('root_run_id', 'native_plan_identity', 'package', 'provenance'):
        rc._require(historical[name] == current[name])
    old_owner, owner = historical['runtime_owner'], current['runtime_owner']
    rc._require(old_owner['run_id'] == owner['run_id'] and
        type(old_owner['generation']) is int and 1 <= old_owner['generation'] <= owner['generation'])
    association = rc.strict_json(context.association_json)
    rc._require(record['source']['kind'] == 'cf-authenticated-mounted-source-v2' and
        record['source']['execution_authority'] == 'none' and
        all(record['source'][key] == association[key] for key in ('source_manifest_id', 'package_prefix', 'owner_mapping')))
    identity = core.digest({'inputs': historical_inputs, 'original_inputs': original,
        'original_action': action, 'root_run_id': historical['root_run_id'],
        'native_plan_identity': historical['native_plan_identity']})
    rc._require(row['input'] == record['input_identity'] == identity)
    call = selected_claim._call(plan, historical_inputs, task, assignment)
    projection = selected_runtime.project(contract, selected, plan, task, assignment, call, historical_inputs)
    rc._require(record['projection'] == projection and record['result'] == selected_claim._result(call))
    inspection = record['inspection']; rc._keys(inspection, ('version', 'kind', 'execution_authority', 'task_payload',
        'current_run', 'coordinate', 'component_file_sha256', 'inputs_digest', 'controls'))
    rc._require(inspection['version'] == 1 and type(inspection['version']) is int and
        inspection['kind'] == selected_runtime._DOMAIN and inspection['execution_authority'] == 'none' and
        inspection['task_payload'] == 'not_validated' and inspection['current_run'] == historical and
        inspection['coordinate'] == record['source']['package_prefix'] + projection['component']['workflow'] +
            '/jobs/' + job + '/steps/1' and
        inspection['component_file_sha256'] == hashlib.sha256(files['workflows/native.yml'][1]).hexdigest() and
        inspection['inputs_digest'] == rc._digest(selected_runtime._DOMAIN.encode() + b'\0', rc.go_json(projection['delivery_call'])))
    selected_runtime._current_tuple(context, inspection['controls'])
    selected_runtime._current_controls(inspection['controls'], files[projection['definition_path']][1],
        native_controls._json(files['workflows/native.yml'][1])['schemas']['task-report'],
        projection['delivery_call'], projection, historical['provenance'])
    return {'record': record, 'reference': row['result'], 'row': dict(row), 'claim': claim, 'assignment': assignment,
        'contract': contract, 'task': task, 'request': request, 'controls': controls, 'definitions': definitions}


@dataclass(frozen=True, init=False)
class SelectedAppliedResult:
    result_json: bytes
    evidence_json: bytes
    record_json: bytes
    reentry: bool

    def __init__(self, record, reentry, *, _seal=None):
        rc._require(_seal is _SEAL)
        for name, value in (('result_json', record['result']), ('evidence_json', record['native']), ('record_json', record)):
            object.__setattr__(self, name, rc.go_json(value))
        object.__setattr__(self, 'reentry', reentry)


@dataclass(frozen=True, init=False)
class _Intent:
    context: object
    root: Path
    ledger: object
    connection: object
    binding_json: bytes
    claim_json: bytes
    basis_json: bytes
    native_json: bytes
    raw_report: bytes
    operation: str
    action_binding: object

    def __init__(self, context, root, ledger, plan, inputs, wire, job, basis, observed, raw_report, *, _seal=None, _action_binding=None):
        if job=='checklist':
            from . import selected_checklist_applied
            return selected_checklist_applied.initialize(self,context,root,ledger,plan,inputs,wire,job,basis,observed,raw_report,
                seal=_seal,action_binding=_action_binding)
        rc._require(_seal is _SEAL and type(context) is source.CurrentSelectedNativeAcceptContext and
            type(observed) is native._ObservedSelectedNative and observed.context is context)
        if _action_binding is not None:
            from . import selected_current_action
            selected_current_action.attach(_action_binding, context)
        object.__setattr__(self, 'action_binding', _action_binding)
        for name, value in (('context', context), ('root', Path(root)), ('ledger', ledger), ('connection', ledger.db),
            ('binding_json', rc.go_json([plan, inputs, wire, job])), ('claim_json', rc.go_json(basis['claim'])),
            ('basis_json', rc.go_json({k: basis[k] for k in _BASIS})), ('native_json', observed.evidence_json), ('raw_report', raw_report),
            ('operation', 'selected_current_applied_' + core.digest([inputs['claim'], 0]))):
            object.__setattr__(self, name, value)

    def _target(self):
        plan = rc.strict_json(self.binding_json)[0]
        _target(self.root, self.ledger, plan, self.connection)
        rc._require(self.context.port._caller_end_ns == self.context.caller_end_ns)
        source.mount._live(self.context.deadline)

    def _observe(self):
        if rc.strict_json(self.binding_json)[3]=='checklist':
            from . import selected_checklist_applied
            return selected_checklist_applied.observe_intent(self)
        self._target()
        plan, inputs, wire, job = rc.strict_json(self.binding_json)
        basis = _claim_basis(self.context, self.root, self.ledger, plan, inputs, wire, job)
        saved = rc.strict_json(self.basis_json)
        rc._require(all(basis[key] == saved[key] for key in _BASIS if key != 'claim'))
        observed = native.observe(self.context, basis['record'], basis['contract'], inputs, self.raw_report)
        rc._require(observed.evidence_json == self.native_json)
        self._target()
        final_basis = _claim_basis(self.context, self.root, self.ledger, plan, inputs, wire, job)
        rc._require(all(final_basis[key] == basis[key] for key in _BASIS))
        self._target()

    def before_update(self):
        if rc.strict_json(self.binding_json)[3]=='checklist':
            from . import selected_checklist_applied
            return selected_checklist_applied.before_update(self)
        rc._require(self.ledger.db.in_transaction)
        self._target()
        rc._require(rc.go_json(app._claim(self.ledger, rc.strict_json(self.claim_json)['id'])) == self.claim_json and
            not self.ledger.db.execute('SELECT 1 FROM operations WHERE id=?', (self.operation,)).fetchone())
        self._observe()
        self._target()
        rc._require(rc.go_json(app._claim(self.ledger, rc.strict_json(self.claim_json)['id'])) == self.claim_json)

    def commit(self, result, reference):
        if rc.strict_json(self.binding_json)[3]=='checklist':
            from . import selected_checklist_applied
            return selected_checklist_applied.commit(self,result,reference)
        rc._require(self.ledger.db.in_transaction)
        self._target()
        plan, inputs, wire, job = rc.strict_json(self.binding_json)
        old = rc.strict_json(self.claim_json); claim = app._claim(self.ledger, old['id'])
        rc._require(all(claim[key] == old[key] for key in ('id', 'task', 'assignment', 'fingerprint')) and
            claim['agent'] == inputs['agent'] and claim['report'] == reference and
            claim['state'] in ('complete', 'incomplete'))
        basis = rc.strict_json(self.basis_json)
        _report_result(self.root, self.ledger, claim, basis['assignment'], inputs, result)
        record = {'version': 1, 'kind': _RECORD, 'execution_authority': 'none',
            'claim_record': basis['reference'], 'claim_operation': basis['row'],
            'original_claim': old, 'claim_row': claim, 'inputs': inputs, 'wire': wire,
            'report_sha256': hashlib.sha256(self.raw_report).hexdigest(),
            'source': rc.strict_json(self.context.association_json), 'native': rc.strict_json(self.native_json),
            'result': result, 'report_reference': reference}
        artifact = core.artifact(self.root, record)
        identity = core.digest({k: record[k] for k in ('claim_record', 'inputs', 'wire', 'report_sha256')})
        rc._require(not self.ledger.db.execute('SELECT 1 FROM operations WHERE id=?', (self.operation,)).fetchone())
        self.ledger.db.execute('INSERT INTO operations(id,kind,input,state,result) VALUES(?,?,?,?,?)',
            (self.operation, _KIND, identity, 'complete', artifact))
        if self.action_binding is not None:
            from . import selected_current_action
            selected_current_action.commit_accept(self.action_binding, self.context, artifact, result)
        self._observe()
        self._target()
        rc._require(app._claim(self.ledger, old['id']) == claim)
        _report_result(self.root, self.ledger, claim, basis['assignment'], inputs, result)
        saved = self.ledger.db.execute('SELECT kind,input,state,result FROM operations WHERE id=?', (self.operation,)).fetchone()
        rc._require(saved is not None and tuple(saved) == (_KIND, identity, 'complete', artifact))
        self._target()
        if self.action_binding is not None:
            selected_current_action.final(self.action_binding)
            self._target()


def _validate(intent, root, ledger, plan, inputs, claim):
    if type(intent)is _Intent and rc.strict_json(intent.binding_json)[3]=='checklist':
        from . import selected_checklist_applied
        return selected_checklist_applied.validate(intent,root,ledger,plan,inputs,claim)
    rc._require(type(intent) is _Intent and type(intent.context) is source.CurrentSelectedNativeAcceptContext and
        intent.ledger is ledger and intent.root == Path(root) and not ledger.db.in_transaction and
        rc.strict_json(intent.binding_json)[:2] == [plan, inputs] and intent.claim_json == rc.go_json(claim))
    intent._target(); basis = rc.strict_json(intent.basis_json); task = app._task(plan, claim['task'])
    rc._require(task == basis['task'] and task['kind'] == 'review' and task['writes'] is False and
        task.get('supplied_skill') and 'agent' not in task and 'native_control' not in task)
    intent._observe()
    rc._require(claim['state'] == 'claimed' and claim['agent'] == '' and claim['report'] == '' and
        not ledger.db.execute('SELECT 1 FROM submissions WHERE claim_id=?', (claim['id'],)).fetchone() and
        not ledger.db.execute('SELECT 1 FROM report_rejections WHERE claim_id=?', (claim['id'],)).fetchone())
    return intent


def _normalize(context, root, ledger, plan, wire):
    inputs, job, raw = _wire(wire)
    basis = _claim_basis(context, root, ledger, plan, inputs, wire, job)
    inputs['skill_binding'] = basis['task']['supplied_skill']['binding']
    return inputs, job, raw, basis


def _historical(context, root, ledger, plan, wire):
    if wire.get('mode')=='checklist':
        from . import selected_checklist_applied
        return selected_checklist_applied.historical(context,root,ledger,plan,wire)
    connection = ledger.db; _target(root, ledger, plan, connection)
    inputs, job, raw, basis = _normalize(context, root, ledger, plan, wire)
    operation = 'selected_current_applied_' + core.digest([inputs['claim'], 0])
    saved = ledger.db.execute('SELECT kind,input,state,result FROM operations WHERE id=?', (operation,)).fetchone()
    rc._require(saved is not None and saved['kind'] == _KIND and saved['state'] == 'complete')
    record = core.read_artifact(root, saved['result'])
    rc._keys(record, ('version', 'kind', 'execution_authority', 'claim_record', 'claim_operation', 'original_claim',
        'claim_row', 'inputs', 'wire', 'report_sha256', 'source', 'native', 'result', 'report_reference'))
    rc._require(type(record['version']) is int and record['version'] == 1 and record['kind'] == _RECORD and
        record['execution_authority'] == 'none' and record['claim_record'] == basis['reference'] and
        record['claim_operation'] == basis['row'] and record['inputs'] == inputs and record['wire'] == wire and
        record['report_sha256'] == hashlib.sha256(raw).hexdigest() and
        record['claim_row'] == basis['claim'] and record['report_reference'] == basis['claim']['report'] and
        saved['result'] == 'artifacts/' + core.digest(record) + '.json' and
        saved['input'] == core.digest({k: record[k] for k in ('claim_record', 'inputs', 'wire', 'report_sha256')}))
    old_claim = record['original_claim']
    rc._require(old_claim == {**basis['claim'], 'state': 'claimed', 'agent': '', 'report': '', 'coverage': ''})
    _report_result(root, ledger, basis['claim'], basis['assignment'], inputs, record['result'])
    actual = native.observe(context, basis['record'], basis['contract'], inputs, raw)
    old_native, fresh_native = copy.deepcopy(record['native']), rc.strict_json(actual.evidence_json)
    old_source, fresh_source = copy.deepcopy(record['source']), rc.strict_json(context.association_json)
    for old, new in ((old_native['dependency']['current_run'], fresh_native['dependency']['current_run']),
                     (old_source['current_run'], fresh_source['current_run'])):
        old_owner, new_owner = old['runtime_owner'], new['runtime_owner']
        rc._require(old_owner['run_id'] == new_owner['run_id'] and type(old_owner['generation']) is int and
            1 <= old_owner['generation'] <= new_owner['generation'] and old['phase'] == 'execute')
        old['runtime_owner'] = new['runtime_owner']; old['phase'] = new['phase']
    rc._require(old_native == fresh_native and old_source == fresh_source)
    context.finish(); _target(root, ledger, plan, connection)
    # Ledger uses autocommit. External source/native observations are not a
    # retained SQL snapshot or a lease over the earlier report/history rows.
    final_basis = _claim_basis(context, root, ledger, plan, inputs, wire, job)
    final_saved = ledger.db.execute('SELECT kind,input,state,result FROM operations WHERE id=?', (operation,)).fetchone()
    rc._require(final_basis == basis and final_saved is not None and tuple(final_saved) == tuple(saved) and
        core.read_artifact(root, final_saved['result']) == record)
    _report_result(root, ledger, final_basis['claim'], final_basis['assignment'], inputs, record['result'])
    _target(root, ledger, plan, connection); source.mount._live(context.deadline)
    return SelectedAppliedResult(record, True, _seal=_SEAL)


def accept(envelope, root, ledger, plan, *, provider, _actions_root=Path('/actions')):
    return _accept(envelope, root, ledger, plan, provider=provider, _actions_root=_actions_root, _action_binding=None)


def _accept_action(binding, envelope, root, ledger, plan, *, provider, _actions_root):
    from . import selected_current_action
    selected_current_action._target(binding)
    return _accept(envelope, root, ledger, plan, provider=provider, _actions_root=_actions_root, _action_binding=binding)


def _accept(envelope, root, ledger, plan, *, provider, _actions_root, _action_binding):
    if type(envelope.get('input'))is dict and envelope['input'].get('mode')=='checklist':
        from . import selected_checklist_applied
        return selected_checklist_applied.accept(envelope,root,ledger,plan,provider=provider,
            _actions_root=_actions_root,_action_binding=_action_binding)
    try:
        rc._require(type(ledger) is core.Ledger and not ledger.read_only and not ledger.db.in_transaction and
            type(provider) is capture.GitHub)
        connection = ledger.db; _target(root, ledger, plan, connection)
        port = native_accept_source.NativeAcceptPort.from_original_envelope(envelope)
        plan = rc.strict_json(rc.go_json(plan)); wire = rc.strict_json(rc.go_json(envelope['input']))
        rc._require(wire['plan'] == 'artifacts/' + core.digest(plan) + '.json' and
            core.read_artifact(root, wire['plan']) == plan)
        context = source.read(port, _actions_root=_actions_root)
        _target(root, ledger, plan, connection)
        with capture._read_deadline(context.deadline), ledger._read_before_end():
            operation = 'selected_current_applied_' + core.digest([wire['claim'], 0])
            if ledger.db.execute('SELECT 1 FROM operations WHERE id=?', (operation,)).fetchone():
                with core.Ledger(root, plan['logical_run'], read_only=True) as reader:
                    return _historical(context, root, reader, plan, wire)
            inputs, job, raw, basis = _normalize(context, root, ledger, plan, wire)
            rc._require(basis['claim']['state'] == 'claimed' and basis['claim']['agent'] == '' and basis['claim']['report'] == '')
            _target(root, ledger, plan, connection)
            compiled = prepare.prepare(root, basis['request'], basis['controls'],
                port._context['execution_fingerprint'], provider, definitions=basis['definitions'])
            rc._require(compiled['plan'] == wire['plan'])
            _target(root, ledger, plan, connection)
            observed = native.observe(context, basis['record'], basis['contract'], inputs, raw)
            _target(root, ledger, plan, connection)
            intent = _Intent(context, root, ledger, plan, inputs, wire, job, basis, observed, raw, _seal=_SEAL,
                _action_binding=_action_binding)
            result = app.accept(root, provider, ledger, plan, inputs, _ordinary_applied=intent)
            intent._observe(); intent._target()
            with core.Ledger(root, plan['logical_run'], read_only=True) as reader:
                settled = _historical(context, root, reader, plan, wire)
            rc._require(rc.strict_json(settled.result_json) == result)
            return SelectedAppliedResult(rc.strict_json(settled.record_json), False, _seal=_SEAL)
    except (sqlite3.Error, OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('current selected native acceptance unavailable') from None


def checkpoint(envelope, root, plan, *, _actions_root=Path('/actions')):
    try:
        port = native_accept_source.NativeAcceptPort.from_original_replay_envelope(envelope)
        plan = rc.strict_json(rc.go_json(plan)); wire = rc.strict_json(rc.go_json(envelope['input']))
        rc._require(wire['plan'] == 'artifacts/' + core.digest(plan) + '.json' and
            core.read_artifact(root, wire['plan']) == plan)
        context = source.read_replay(port, _actions_root=_actions_root)
        with capture._read_deadline(context.deadline), core.Ledger(root, plan['logical_run'], read_only=True) as ledger:
            return _historical(context, root, ledger, plan, wire)
    except (sqlite3.Error, OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('current selected native acceptance checkpoint unavailable') from None
