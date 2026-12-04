"""Current-capture initial read evidence; never an eligibility/reuse predicate.

The application calls the existing typed private port. Retained artifacts bind
one original assignment and exact native call, independently of a later query.
"""
import copy
from pathlib import Path

from .core import ARTIFACT, artifact, digest, read_artifact
from . import runtime_controls as runtime

VERSION = 1
FIELD = 'runtime_component'
_ACTIONS = Path(__file__).parent.parent.parent


def metadata(value):
    return (type(value) is dict and set(value) == {'version', 'reference'}
            and type(value['version']) is int and value['version'] == VERSION
            and type(value['reference']) is str and ARTIFACT.fullmatch(value['reference']))


def call(plan_reference, claim, candidate):
    return {'plan': plan_reference, 'claim': claim, 'mode': 'initial',
            'definition': candidate['definition'], 'agent': '', 'prompt': candidate['prompt'],
            'task_input': candidate['task_input'], 'round': 0, 'publication': '', 'turns': candidate['turns']}


def inspect(port, plan_reference, claim, candidate, plan, task, snapshot, inputs):
    """Unavailable evidence preserves existing same-global behavior, not authority."""
    try:
        if (type(port) is not runtime.RuntimeComponentPort or 'turns' not in inputs
                or candidate['definition'] not in ('leaf', 'reviewer')):
            return None
        bindings = runtime.DefinitionBindings(task['definition_digest'], plan['definitions'][task['definition']],
                                              snapshot['definition_digests'][task['definition']])
        native = copy.deepcopy(call(plan_reference, claim, candidate))
        frozen_inputs = runtime.go_json(native)
        verified = port.inspect_initial(native, bindings)
        # Generic dictionaries or copied receipt bodies never become admitted evidence.
        if type(verified) is not runtime.VerifiedInitialRuntime or verified.inputs_json != frozen_inputs:
            return None
        _validate_evidence(verified.evidence_json, native, plan, task, snapshot, phase=port._phase)
        evidence = runtime.strict_json(verified.evidence_json)
        runtime._current(evidence['current_run'], port._context, port._owner, port._phase)
    except (ValueError, OSError, KeyError, TypeError, RecursionError, OverflowError):
        return None
    return verified


def matches_delivery(verified, plan_reference, claim, candidate):
    return verified.inputs_json == runtime.go_json(call(plan_reference, claim, candidate))


def _record(verified, candidate):
    return {'version': VERSION, 'kind': 'cf-initial-runtime-v1', 'candidate_digest': digest(candidate),
            'native_inputs_json': verified.inputs_json.decode('utf-8'),
            'runtime_evidence_json': verified.evidence_json.decode('utf-8')}


def retain(root, verified, candidate):
    return {'version': VERSION, 'reference': artifact(root, _record(verified, candidate))}


def validate(root, assignment, candidate, plan):
    """Validate original retained association only, without live RPC or eligibility.

    This is never compared with a new query's prospective routing. Old records
    without this metadata remain supported and are never migrated or backfilled.
    """
    if FIELD not in assignment:
        return
    marker = assignment[FIELD]
    if not metadata(marker):
        raise ValueError('malformed original runtime component metadata')
    record = read_artifact(root, marker['reference'])
    if (type(record) is not dict or set(record) != {'version', 'kind', 'candidate_digest',
                                                    'native_inputs_json', 'runtime_evidence_json'}
            or type(record['version']) is not int or record['version'] != VERSION
            or record['kind'] != 'cf-initial-runtime-v1' or record['candidate_digest'] != digest(candidate)
            or type(record['native_inputs_json']) is not str or type(record['runtime_evidence_json']) is not str):
        raise ValueError('original runtime component record differs from assignment')
    raw_inputs = record['native_inputs_json'].encode('utf-8')
    native = runtime.strict_json(raw_inputs)
    runtime._keys(native, ('plan', 'claim', 'mode', 'definition', 'agent', 'prompt',
                          'task_input', 'round', 'publication', 'turns'))
    expected = call(native['plan'], assignment['claim'], candidate)
    if raw_inputs != runtime.go_json(expected):
        raise ValueError('original runtime component native call differs from assignment')
    # The old routing reference belongs to its original content-addressed plan,
    # not the current lookup's plan. Never make old/new routing equality an
    # additional eligibility predicate; _current keeps its original guards.
    from . import app
    original_plan = app.load_plan(root, native['plan'])
    original_task = app._task(original_plan, assignment['task']['id'])
    if (original_plan['logical_run'] != plan['logical_run'] or original_plan['pr'] != plan['pr']
            or digest(original_task) != digest(assignment['task'])):
        raise ValueError('original runtime component plan/task differs from assignment')
    return _validate_evidence(record['runtime_evidence_json'].encode('utf-8'), expected, original_plan,
                              assignment['task'], assignment['snapshot'])


def _validate_evidence(raw, native, plan, task, snapshot, *, phase='execute'):
    """Use g2a's strict parser/owned mounted contract for all source/control fields."""
    evidence = runtime.strict_json(raw)
    runtime._keys(evidence, ('version', 'kind', 'execution_authority', 'task_payload', 'current_run',
                             'coordinate', 'component_file_sha256', 'inputs_digest', 'controls'))
    bindings = runtime.DefinitionBindings(task['definition_digest'], plan['definitions'][task['definition']],
                                          snapshot['definition_digests'][task['definition']])
    contract, definition = runtime._contract(_ACTIONS, native['definition'], bindings)
    if native['turns'] != plan['turns']:
        raise ValueError('original runtime component turns differ from plan')
    if (type(evidence['version']) is not int or evidence['version'] != 1
            or evidence['kind'] != 'helper-component-controls-v1' or evidence['execution_authority'] != 'none'
            or evidence['task_payload'] != 'not_validated' or evidence['coordinate'] != runtime._COORDINATE
            or evidence['component_file_sha256'] != contract['native_sha256']
            or evidence['inputs_digest'] != runtime._digest(runtime._QUERY_DOMAIN, runtime.go_json(native))):
        raise ValueError('original runtime component evidence differs from native call')
    current = evidence['current_run']
    runtime._keys(current, ('version', 'phase', 'original_action', 'runtime_owner', 'root_run_id',
                           'native_plan_identity', 'package', 'provenance'))
    original, owner = current['original_action'], current['runtime_owner']
    runtime._keys(original, ('workflow', 'run_id', 'job_id', 'step_id', 'iteration', 'attempt_id', 'attempt', 'generation'))
    runtime._keys(owner, ('run_id', 'generation'))
    for key in ('iteration', 'attempt', 'generation'):
        runtime._integer(original[key])
    runtime._integer(owner['generation'], 1)
    runtime._require(type(original['run_id']) is str and runtime._RUN.fullmatch(original['run_id'])
                     and type(owner['run_id']) is str and runtime._RUN.fullmatch(owner['run_id']))
    for key in ('job_id', 'step_id', 'attempt_id'):
        runtime._text(original[key])
    runtime._require(original['job_id'] == 'action' and original['step_id'] == 'action')
    runtime._current(current, {key: value for key, value in original.items() if key != 'workflow'}, owner, phase)
    runtime._controls(evidence['controls'], definition, contract, native, current['provenance'])

    return evidence
