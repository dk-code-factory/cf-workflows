"""Private ordinary prepared-initial inspection; public dispatch remains HOLD.

A captured input capsule, the original compiler/assignment readers and the
configured component inspector share one original read end. No claim is reserved
and no inspection result becomes applied execution or recovery authority.
"""
import sqlite3
import copy
import hashlib
from dataclasses import dataclass
from pathlib import Path

from . import (app, capture, core, initial_candidate, native_control_contract, native_controls,
               ordinary_inputs, prepare, controlled_runtime as runtime, runtime_controls as rc)

_VALIDATED = object()


@dataclass(frozen=True, init=False)
class OrdinaryPreparedInitial:
    candidate_json: bytes
    initial_evidence: runtime.ControlledInitialEvidence

    def __init__(self, candidate, evidence, *, _seal=None):
        rc._require(_seal is _VALIDATED and type(evidence) is runtime.ControlledInitialEvidence)
        object.__setattr__(self, 'candidate_json', rc.go_json(candidate))
        object.__setattr__(self, 'initial_evidence', evidence)


def prepare_initial(port, root, request, controls, *, task, provider,
                    _actions_root=Path('/actions'), _timeout=2.0):
    """Inspect one original controlled reviewer, without accepting a caller call.

    The occurrence must already belong to the authenticated capsule. The first
    finite component uses the original empty initial payload; a path, plan,
    assignment, definition or provider report cannot replace captured authority.
    """
    try:
        rc._require(type(port) is rc.RuntimeComponentPort and port._phase == 'execute' and
                    port._operation == 'prepare' and type(task) is str and type(provider) is capture.GitHub)
        owned = rc.strict_json(rc.go_json({'request': request, 'controls': controls, 'task': task}))
        context = ordinary_inputs.preparation(port, owned['request'], owned['controls'],
                                             _actions_root=_actions_root, _timeout=_timeout)
        # Existing GitHub transport routes each command through capture.run;
        # arbitrary Python callbacks cannot claim this finite bounded read.
        with capture._read_deadline(context.deadline):
            occurrence = context.occurrence(owned['task'])
            bound_request, bound_controls = context.compiler_inputs()
            execution = port._context.get('execution_fingerprint'); rc._sha(execution)
            # The original compiler projects every requested occurrence through this
            # sealed source context. It keeps siblings and the verifier unchanged.
            result = prepare.prepare(root, bound_request, bound_controls, execution, provider,
                                     controlled_source=context.source)
            rc._require(rc.time.monotonic() < context.deadline)
            plan = app.load_plan(root, result['plan'])
            files = {path: (mode, raw) for path, mode, raw in context.source.files}
            mounted = {path: (mode, raw) for path, mode, raw in context.mounted}
            definitions = {role: files['workflows/agents/' + role + '.yaml'][1]
                           for role in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')}
            rc._require(plan['definitions'] == {role: hashlib.sha256(raw).hexdigest()
                                               for role, raw in definitions.items()} and
                        plan['helper_manifest'] == {path.removeprefix('helpers/'): hashlib.sha256(raw).hexdigest()
                                                   for path, (_, raw) in mounted.items() if path.startswith('helpers/')})
            original = app._task(plan, owned['task'])
            rc._require(original['id'] == occurrence['occurrence'] and original['kind'] == 'review' and
                        original['writes'] is False and 'supplied_skill' not in original and
                        original['agent'] == occurrence['native_control']['requested'])
            manifest = native_controls._validate_v2(files)
            rc._require(original['native_control'] == context.source.project(original, original['agent'],
                        base_assignment=bound_controls['adapters'][occurrence['adapter']]['assignment']))
            before = rc.strict_json(context.before_json)
            association = rc.strict_json(context.source.association_json)
            with core.Ledger(root, plan['logical_run'], plan['pr']['url']) as ledger, ledger._read_before_end():
                counts = tuple(ledger.db.execute('SELECT count(*) FROM ' + table).fetchone()[0]
                               for table in ('claims', 'accepted_reports'))
                # Existing readers only: no reserve/accept/provider execution call.
                fingerprint = app._fingerprint(plan['snapshot'], original, ledger)
                invocation, _, claim = app._claim_route(ledger, plan, original, fingerprint)
                assignment = app._initial_assignment(root, provider, ledger, plan, original,
                                                      plan['snapshot'], {}, claim, invocation)
                inputs = {'plan': result['plan'], 'task': owned['task'], 'turns': plan['turns'], 'payload': {}}
                call = {'plan': result['plan'], 'claim': claim, 'mode': 'initial',
                        'definition': original['definition'], 'agent': '',
                        'prompt': initial_candidate.original_prompt(original),
                        'task_input': copy.deepcopy(assignment), 'round': 0, 'publication': '', 'turns': plan['turns']}
                projection = native_controls._project_call_manifest(plan, original, assignment, call, inputs, manifest)
                # The authenticated wrapper was already checked in full. Remove its
                # one fixed capsule alias only for the unchanged base-v2 mount parser.
                base_mounted = {path: row for path, row in mounted.items()
                                if path != ordinary_inputs.PATH.removeprefix('workflows/')}
                source = native_control_contract._parse_capture_files(files, base_mounted, original, projection)
                source['authenticated_source'] = association
                source['ordinary_inputs'] = context.receipt()
                contract = rc.strict_json(files[native_control_contract.PATH][1])
                evidence = runtime._component(port, projection, contract, files[projection['definition_path']][1],
                                              before, context.deadline, prefix=association['package_prefix'])
                rc._require(counts == tuple(ledger.db.execute('SELECT count(*) FROM ' + table).fetchone()[0]
                                           for table in ('claims', 'accepted_reports')) and counts == (0, 0))
            # Same original end and actual current owner/mount after all compiler,
            # assignment and inspector work, before the prepared result is returned.
            context.finish()
            initial = runtime.ControlledInitialEvidence(rc.go_json(projection), rc.go_json(source),
                                                        rc.go_json(evidence), _seal=runtime._VALIDATED)
            return OrdinaryPreparedInitial({'kind': 'cf-ordinary-prepared-initial-v1', 'execution_authority': 'none',
                'result': result, 'plan': plan, 'task': original, 'assignment': assignment, 'call': call,
                'inputs': inputs, 'ordinary_inputs': context.receipt()}, initial, _seal=_VALIDATED)
    except (sqlite3.Error,OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('ordinary mounted preparation unavailable') from None
