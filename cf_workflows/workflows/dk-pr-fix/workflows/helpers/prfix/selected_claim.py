"""Private initial selected claim; no action route or report acceptance grant.

The existing application owns reservation and claim transactions. This module
supplies only their closed, source-bound initial-review intent. Checkpoints are
historical claim receipts, never evidence that a skill ran or a child completed.
"""
import copy
from dataclasses import dataclass
import hashlib
from pathlib import Path
import sqlite3

from . import (app, capture, core, initial_candidate, native_controls, prepare,
               runtime_controls as rc, selected_mounted_inputs, selected_runtime)

_SEAL = object()
_KIND = 'selected-claim-source-v1'
_FIELDS = ('version', 'kind', 'execution_authority', 'input_identity', 'plan',
           'original_inputs', 'source', 'projection', 'inspection', 'result', 'applied_evidence')


@dataclass(frozen=True, init=False)
class SelectedClaim:
    record_json: bytes
    reentry: bool

    def __init__(self, record, reentry, *, _seal=None):
        rc._require(_seal is _SEAL)
        object.__setattr__(self, 'record_json', rc.go_json(record))
        object.__setattr__(self, 'reentry', reentry)


@dataclass(frozen=True, init=False)
class _Intent:
    context: object
    root: Path
    ledger: object
    connection: object
    binding_json: bytes
    assignment_json: bytes
    snapshot_json: bytes
    selector: str
    invocation: int
    key: str
    operation: str
    input_identity: str
    reference: str
    action_binding: object

    def __init__(self, context, root, ledger, plan, task, inputs, assignment, operation,
                 identity, reference, *, _seal=None, _action_binding=None):
        rc._require(_seal is _SEAL and _context(context))
        if _action_binding is not None:
            from . import selected_current_action
            selected_current_action.attach(_action_binding, context)
        object.__setattr__(self, 'action_binding', _action_binding)
        for name, value in (('context', context), ('root', Path(root)), ('ledger', ledger), ('connection', ledger.db),
                ('binding_json', rc.go_json([plan, task, inputs])),
                ('assignment_json', rc.go_json(assignment)), ('snapshot_json', rc.go_json(plan['snapshot'])),
                ('selector', task['definition']), ('invocation', assignment['invocation']),
                ('key', assignment['claim']), ('operation', operation), ('input_identity', identity),
                ('reference', reference)):
            object.__setattr__(self, name, value)

    def snapshot(self):
        return rc.strict_json(self.snapshot_json)

    def _target(self):
        rc._require(self.ledger.db is self.connection)
        _ledger_target(self.root, self.ledger, rc.strict_json(self.binding_json)[0])
        rc._require(rc.time.monotonic() < self.context.deadline)

    def before_reserve(self, assignment, key, invocation):
        rc._require(key == self.key and invocation == self.invocation and
            rc.go_json(assignment) == self.assignment_json)
        _, task, _ = rc.strict_json(self.binding_json)
        self._target()
        rc._require(self.ledger.db.execute('SELECT count(*) FROM claims WHERE task=?',
            (task['id'],)).fetchone()[0] == invocation)
        self.context.finish()
        self._target()

    def before_insert(self, assignment, key, invocation):
        self.before_reserve(assignment, key, invocation)

    def after_insert(self, assignment, key, invocation):
        rc._require(self.ledger.db.in_transaction and key == self.key and invocation == self.invocation and
            rc.go_json(assignment) == self.assignment_json and self.ledger.db is self.connection)
        self._target()
        row = app._claim(self.ledger, key)
        rc._require(row['state'] == 'claimed' and
            row['assignment'] == 'artifacts/' + core.digest(assignment) + '.json' and
            core.read_artifact(self.root, row['assignment']) == assignment and
            not self.ledger.db.execute('SELECT 1 FROM operations WHERE id=?', (self.operation,)).fetchone())
        self.ledger.db.execute('INSERT INTO operations(id,kind,input,state,result) VALUES(?,?,?,?,?)',
            (self.operation, _names(self.context)[1], self.input_identity, 'complete', self.reference))
        if self.action_binding is not None:
            from . import selected_current_action
            selected_current_action.commit_claim(self.action_binding, self.context, self.reference)
        self.context.finish()
        self._target()
        if self.action_binding is not None:
            selected_current_action.final(self.action_binding)
            self._target()



def _ledger_target(root, ledger, plan):
    """The real connection and original Ledger workspace must both be ours."""
    rc._require(type(ledger) is core.Ledger and ledger.logical_run == plan['logical_run'] and
        Path(ledger.root).resolve(strict=True) == Path(root).resolve(strict=True))
    target = core.ledger_path(core.state_directory(root), plan['logical_run']).resolve(strict=True)
    actual = [(row['name'], row['file']) for row in ledger.db.execute('PRAGMA database_list')
              if row['name'] != 'temp']
    rc._require(actual == [('main', str(target))])


def _validate(intent, root, ledger, plan, task, inputs):
    rc._require(type(intent) is _Intent and intent.ledger is ledger and Path(root) == intent.root and
        not ledger.db.in_transaction and intent.binding_json == rc.go_json([plan, task, inputs]))
    _ledger_target(root, ledger, plan)
    intent.before_reserve(rc.strict_json(intent.assignment_json), intent.key, intent.invocation)
    return intent


def _bound(context, root, port, inputs, plan):
    """All compiler inputs come from the independently authenticated capsule."""
    rc._require(_context(context) and context.port is port)
    original = context.original_inputs()
    rc._require(Path(root).resolve(strict=True) == Path(original['scope']['workspace']).resolve(strict=True))
    files = {p: (m, b) for p, m, b in context.files}
    contract, selected = selected_runtime.selected_source.validate(files)
    rc._require(len(selected) == 1 and selected[0]['id'] == inputs['task'])
    request = copy.deepcopy(original['workflow_projection']['request_document'])
    rc._require(contract['inputs']['request'] == 'requests/' + core.digest(request) + '.json')
    controls = {k: copy.deepcopy(v) for k, v in contract['inputs'].items()
                if k != 'request' and (not k.startswith('supplied_') or k == 'supplied_bindings')}
    task = app._task(plan, inputs['task'])
    rc._require(task['kind'] == 'review' and task['writes'] is False and
        initial_candidate.validate_plan(plan) == 'legacy' and inputs['payload'] == {} and
        not request.get('continuations') and inputs['turns'] == plan['turns'] and
        plan['execution_fingerprint'] == port._context['execution_fingerprint'] and
        plan['instructions'] == request['instructions'] and plan['logical_run'] == request['logical_run'] and
        task.get('supplied_skill') == contract['specialization']['bindings'][task['id']] and
        not any('agent' in row or 'native_control' in row for row in plan['tasks']))
    definitions = {r: files['workflows/agents/' + r + '.yaml'][1]
                   for r in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')}
    rc._require(plan['definitions'] == {r: hashlib.sha256(b).hexdigest() for r, b in definitions.items()} and
        plan['helper_manifest'] == {p.removeprefix('helpers/'): hashlib.sha256(b).hexdigest()
            for p, m, b in context.mounted if p.startswith('helpers/')})
    before = rc.strict_json(context.association_json)['current_run']
    identity = core.digest({'inputs': inputs, 'original_inputs': original,
        'original_action': before['original_action'], 'root_run_id': before['root_run_id'],
        'native_plan_identity': before['native_plan_identity']})
    return original, files, contract, selected, request, controls, task, definitions, before, identity


def _inputs(root, port, plan, inputs):
    rc._keys(inputs, ('plan', 'task', 'turns', 'payload', '_operation'))
    rc._require(type(port) is rc.RuntimeComponentPort and port._phase == 'execute' and port._operation == 'claim' and
        type(port._caller_end_ns) is int and rc.time.monotonic_ns() < port._caller_end_ns and
        inputs['_operation'] == core.digest([plan['logical_run'], 'claim', port._context['operation_key']]) and
        inputs['plan'] == 'artifacts/' + core.digest(plan) + '.json' and core.read_artifact(root, inputs['plan']) == plan)


def _call(plan, inputs, task, assignment):
    return {'plan': inputs['plan'], 'claim': assignment['claim'], 'mode': 'initial',
        'definition': task['definition'], 'agent': '', 'prompt': initial_candidate.original_prompt(task),
        'task_input': copy.deepcopy(assignment), 'round': 0, 'publication': '', 'turns': plan['turns']}


def _result(call):
    return {'claim': call['claim'], 'invoke': True, 'complete': False, 'definition': call['definition'],
        'prompt': call['prompt'], 'task_input': call['task_input'], 'report': ''}


def _record(context, plan, original, evidence, identity):
    projection = rc.strict_json(evidence.projection_json)
    return {'version': 1, 'kind': _names(context)[2], 'execution_authority': 'none',
        'input_identity': identity, 'plan': plan, 'original_inputs': original,
        'source': rc.strict_json(context.association_json), 'projection': projection,
        'inspection': rc.strict_json(evidence.evidence_json), 'result': _result(projection['original_call']),
        'applied_evidence': 'required-before-acceptance'}


def _historical(context, root, ledger, plan, inputs, bound):
    _ledger_target(root, ledger, plan)
    original, files, contract, selected, request, controls, task, definitions, before, identity = bound
    operation = _names(context)[0] + inputs['_operation']
    saved = ledger.db.execute('SELECT kind,input,state,result FROM operations WHERE id=?', (operation,)).fetchone()
    rc._require(saved is not None and tuple(saved)[:3] == (_names(context)[1], identity, 'complete'))
    record = core.read_artifact(root, saved['result']); rc._keys(record, _FIELDS)
    assignment = record['result']['task_input']
    rc._require(assignment['invocation'] == 0 and assignment['payload'] == {} and assignment['task'] == task and
        assignment == app._initial_assignment(root, None, ledger, plan, task, plan['snapshot'], {}, assignment['claim'], 0))
    row = app._claim(ledger, assignment['claim'])
    rc._require(row['task'] == task['id'] and row['state'] in ('claimed', 'incomplete', 'complete') and
        row['assignment'] == 'artifacts/' + core.digest(assignment) + '.json' and
        core.read_artifact(root, row['assignment']) == assignment and
        ledger.db.execute('SELECT count(*) FROM claims WHERE task=?', (task['id'],)).fetchone()[0] == 1)
    fingerprint = core.digest([app._fingerprint(plan['snapshot'], task, ledger), 0])
    rc._require(row['fingerprint'] == fingerprint and row['id'] ==
        'claim_' + core.digest([plan['logical_run'], task['id'], fingerprint, 0]))
    basis = core.digest([plan['review_contract'], [app._fingerprint(plan['snapshot'], review)
        for review in sorted(plan['tasks'], key=lambda t: t['id']) if review['kind'] == 'review']])
    rounds = ledger.db.execute('SELECT task,basis FROM review_rounds WHERE claim_id=?', (row['id'],)).fetchall()
    rc._require([tuple(r) for r in rounds] == [(task['id'], basis)])
    reservation = ledger.db.execute('SELECT amount,limit_value FROM reservations WHERE name=? AND operation=?',
        ('review_cycles', core.digest([basis, 0]))).fetchone()
    rc._require(reservation is not None and tuple(reservation) == (1, plan['limits']['review_cycles']))
    evidence = _inspect(context.port, context, plan, task, assignment,
        _call(plan, inputs, task, assignment), inputs)
    fresh = _record(context, plan, original, evidence, identity)
    # Current owner generation can advance. The original receipt remains exact
    # history and is never rewritten with this new observation.
    old = copy.deepcopy(record); new = copy.deepcopy(fresh)
    from . import selected_current_action
    if type(context.port) is selected_current_action.ClaimReadPort:
        selected_current_action.retained_phase(old, new, context)
    for value in (old, new):
        rc._keys(value['source']['current_run']['runtime_owner'], ('run_id', 'generation'))
    old_owner = old['source']['current_run']['runtime_owner']; new_owner = new['source']['current_run']['runtime_owner']
    rc._require(old_owner['run_id'] == new_owner['run_id'] and type(old_owner['generation']) is int and
        1 <= old_owner['generation'] <= new_owner['generation'])
    for value in (old, new):
        value['source']['current_run'].pop('runtime_owner')
        value['inspection']['current_run'].pop('runtime_owner')
    rc._require(old == new)
    context.finish()
    return _data(context, record, True)


def checkpoint(port, root, raw_request, inputs, *, _actions_root=Path('/actions')):
    try:
        inputs = rc.strict_json(rc.go_json(inputs)); plan = core.read_artifact(root, inputs['plan'])
        _inputs(root, port, plan, inputs)
        context = selected_mounted_inputs.read(port, raw_request, _actions_root=_actions_root)
        return _checkpoint_context(context, port, root, plan, inputs)
    except (sqlite3.Error, OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('selected original claim checkpoint unavailable') from None


def _checkpoint_context(context, port, root, plan, inputs):
    """Read only the original completed claim checkpoint; uncertainty refuses."""
    try:
        with capture._read_deadline(context.deadline), core.Ledger(root, plan['logical_run'], read_only=True) as ledger:
            bound = _bound(context, root, port, inputs, plan)
            return _historical(context, root, ledger, plan, inputs, bound)
    except (sqlite3.Error, OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('selected original claim checkpoint unavailable') from None


def claim(port, root, raw_request, ledger, plan, inputs, *, provider, _actions_root=Path('/actions')):
    try:
        plan, inputs = _preclaim(root, port, ledger, plan, inputs, provider)
        context = selected_mounted_inputs.read(port, raw_request, _actions_root=_actions_root)
        return _claim_context(context, port, root, ledger, plan, inputs, provider=provider)
    except (sqlite3.Error, OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('selected original claim delivery unavailable') from None


def _preclaim(root, port, ledger, plan, inputs, provider):
    rc._require(type(provider) is capture.GitHub and type(ledger) is core.Ledger and
        not ledger.read_only and not ledger.db.in_transaction and ledger.logical_run == plan['logical_run'])
    plan, inputs = rc.strict_json(rc.go_json([plan, inputs])); _inputs(root, port, plan, inputs)
    _ledger_target(root, ledger, plan)
    return plan, inputs


def _claim_context(context, port, root, ledger, plan, inputs, *, provider, _action_binding=None):
    """One initial no-Ledger semantic capsule, no grants or reused invocation."""
    try:
        if selected_mounted_inputs._family(context) is selected_mounted_inputs._CURRENT:
            _ledger_target(root, ledger, plan)
        with capture._read_deadline(context.deadline), ledger._read_before_end():
            bound = _bound(context, root, port, inputs, plan)
            original, files, contract, selected, request, controls, task, definitions, before, identity = bound
            operation = _names(context)[0] + inputs['_operation']
            if ledger.db.execute('SELECT 1 FROM operations WHERE id=?', (operation,)).fetchone():
                # Reopened readonly path owns history; no compiler/artifact write,
                # new reservation or replacement claim is performed on reentry.
                with core.Ledger(root, plan['logical_run'], read_only=True) as reader:
                    return _historical(context, root, reader, plan, inputs, bound)
            rc._require(ledger.db.execute('SELECT count(*) FROM claims WHERE task=?', (task['id'],)).fetchone()[0] == 0)
            compiled = prepare.prepare(root, request, controls, port._context['execution_fingerprint'],
                provider, definitions=definitions)
            rc._require(compiled['plan'] == inputs['plan'])
            invocation, _, key = app._claim_route(ledger, plan, task, app._fingerprint(plan['snapshot'], task, ledger))
            rc._require(invocation == 0)
            assignment = app._initial_assignment(root, provider, ledger, plan, task, plan['snapshot'], {}, key, invocation)
            evidence = _inspect(port, context, plan, task, assignment,
                _call(plan, inputs, task, assignment), inputs)
            record = _record(context, plan, original, evidence, identity)
            reference = core.artifact(root, record)
            intent = _Intent(context, root, ledger, plan, task, inputs, assignment, operation, identity, reference, _seal=_SEAL,
                _action_binding=_action_binding)
            result = app.prepare_claim(root, provider, ledger, plan, inputs, _ordinary_claim=intent)
            rc._require(result == record['result']); context.finish()
            return _data(context, record, False)
    except (sqlite3.Error, OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('selected original claim delivery unavailable') from None


def _context(context):
    selected_mounted_inputs._family(context)
    return True


def _names(context):
    family = selected_mounted_inputs._family(context)
    if family is selected_mounted_inputs._LEGACY:
        return 'selected_claim_', _KIND, 'cf-selected-claimed-delivery-v1'
    return 'selected_current_claim_', 'selected-current-claim-source-v1', 'cf-selected-current-claimed-delivery-v1'


def _inspect(port, context, plan, task, assignment, call, inputs):
    if selected_mounted_inputs._family(context) is selected_mounted_inputs._LEGACY:
        return selected_runtime.inspect_mounted(port, context, plan, task, assignment, call, inputs)
    return selected_runtime.inspect_current_mounted(port, context, plan, task, assignment, call, inputs)


def _data(context, record, reentry):
    if selected_mounted_inputs._family(context) is selected_mounted_inputs._LEGACY:
        return SelectedClaim(record, reentry, _seal=_SEAL)
    from . import selected_current_claim as current
    return current.CurrentSelectedClaim(record, reentry, _seal=current._SEAL)
