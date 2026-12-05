"""Fixture-only read-only action hook; never an admitted evidence constructor.

Its own engine envelope supplies the authenticated endpoint/current owner. The
original claim supplies only a complete native call. The only altered input is
turns=9 against the fixed configured role ceiling of 8. Production helpers and
RuntimeComponentPort are unchanged; unsupported output is never sealed/admitted.
"""
import copy
import json
import re
from pathlib import Path
import sys
import time

def diagnostic(error, phase):
    # Fixed code coordinates only. Never format exception text, locals, inputs,
    # descriptors or token values, even when those caused the failure.
    frames = []
    trace = error.__traceback__
    while trace is not None:
        code = trace.tb_frame.f_code
        frames.append({'file': Path(code.co_filename).name[:80],
                       'function': code.co_name[:80], 'line': trace.tb_lineno})
        trace = trace.tb_next
    value = {'kind': 'fixture-probe-protocol-error-v1', 'phase': phase,
             'exception_class': type(error).__name__[:80], 'frames': frames[-8:]}
    raw = json.dumps(value, separators=(',', ':'), ensure_ascii=True).encode('ascii')
    if len(raw) > 4096:
        value['frames'] = []
        raw = json.dumps(value, separators=(',', ':'), ensure_ascii=True).encode('ascii')
    sys.stderr.buffer.write(raw + b'\n')


sys.path.insert(0, '/actions/helpers')
try:
    from prfix import app, initial_candidate, initial_runtime, runtime_controls as rc
    from prfix.core import Ledger, read_artifact
except Exception as error:
    if __name__ == '__main__':
        diagnostic(error, 'unknown')
        sys.exit(72)
    raise

WORKFLOW = 'workflows/f04g2c-probe.yml'


def current(value, envelope, original):
    rc._keys(value, ('version', 'phase', 'original_action', 'runtime_owner', 'root_run_id',
                     'native_plan_identity', 'package', 'provenance'))
    rc._require(type(value['version']) is int and value['version'] == 1
                and value['phase'] == envelope['phase'] == 'execute')
    action = value['original_action']
    fields = ('run_id', 'job_id', 'step_id', 'iteration', 'attempt_id', 'attempt', 'generation')
    rc._keys(action, ('workflow', *fields))
    rc._require(action['workflow'] == WORKFLOW)
    rc._require(all(type(action[key]) is type(envelope['context'][key])
                    and action[key] == envelope['context'][key] for key in fields))
    rc._require(action['job_id'] == action['step_id'] == 'action')
    rc._keys(value['runtime_owner'], ('run_id', 'generation'))
    rc._require(value['runtime_owner'] == envelope['runtime_owner'])
    # The probe owns a different original_action. The retained root and original
    # configured capture/provenance must still match the actual original claim.
    for key in ('root_run_id', 'native_plan_identity', 'package', 'provenance'):
        rc._require(value[key] == original[key])


def refused(evidence, native, before, contract):
    rc._keys(evidence, ('version', 'kind', 'execution_authority', 'task_payload', 'current_run',
                        'coordinate', 'component_file_sha256', 'inputs_digest', 'controls'))
    rc._require(type(evidence['version']) is int and evidence['version'] == 1
        and evidence['kind'] == 'helper-component-controls-v1'
        and evidence['execution_authority'] == 'none' and evidence['task_payload'] == 'not_validated'
        and evidence['current_run'] == before and evidence['coordinate'] == rc._COORDINATE
        and evidence['component_file_sha256'] == contract['native_sha256']
        and evidence['inputs_digest'] == rc._digest(rc._QUERY_DOMAIN, rc.go_json(native)))
    controls = evidence['controls']
    rc._keys(controls, ('status', 'reason', 'selected_role', 'selected_runtime'))
    rc._require(controls == {'status': 'unsupported', 'reason': 'unsupported_turn_controls',
        'selected_role': 'native', 'selected_runtime': 'codex-app-server@0.172.0'})


def handle(envelope, root=None):
    rc._keys(envelope, ('protocol', 'phase', 'context', 'runtime_owner', 'input', 'task_state'), ('checkpoint',))
    rc._require(envelope['protocol'] == 'action-v1')
    phase = envelope['phase']
    rc._require(phase in ('bindings', 'execute', 'validate_checkpoint', 'reconcile'))
    inputs = envelope['input']
    rc._keys(inputs, ('plan', 'claim'))
    root = Path(root or Path.cwd())
    plan = app.load_plan(root, inputs['plan'])
    # Existing immutable assignment is the only source of the claimed call.
    with Ledger(root, plan['logical_run'], plan['pr']['url'], read_only=True) as ledger:
        claim = app._claim(ledger, inputs['claim'])
        assignment_reference = claim['assignment']
        assignment = read_artifact(root, assignment_reference)
    rc._require(assignment['claim'] == inputs['claim'])
    candidate = initial_candidate.render({key: value for key, value in assignment.items()
                                          if key != 'initial_candidate'}, turns=plan['turns'])
    rc._require(candidate is not None and initial_runtime.FIELD in assignment)
    initial_runtime.validate(root, assignment, candidate, plan)
    record = read_artifact(root, assignment[initial_runtime.FIELD]['reference'])
    native = rc.strict_json(record['native_inputs_json'].encode('utf-8'))
    rc._require(native['plan'] == inputs['plan'] and native['claim'] == inputs['claim'] and native['turns'] == 8)
    original = rc.strict_json(record['runtime_evidence_json'].encode('utf-8'))['current_run']
    response = {'protocol': 'action-v1', 'phase': phase}
    if phase == 'bindings':
        return {**response, 'capabilities': ['bindings', 'execute', 'validate_checkpoint', 'reconcile'],
            'read_only_phases': ['bindings', 'validate_checkpoint', 'reconcile'],
            'bindings': {'assignment': assignment_reference, 'runtime_record': assignment[initial_runtime.FIELD]['reference']}}
    if phase == 'validate_checkpoint':
        return {**response, 'valid': False}
    if phase == 'reconcile':
        return {**response, 'outcome': 'no_effect', 'proof': {'read_only_fixture': True}}
    descriptor = envelope['task_state']
    rc._keys(descriptor, ('socket', 'token'), ('group',))
    rc._require(descriptor['socket'] == '/engine-task-state/rpc.sock'
                and type(descriptor['token']) is str and re.fullmatch('[0-9a-f]{64}', descriptor['token']))
    if 'group' in descriptor:
        rc._text(descriptor['group'])
    # The single read-only seam uses the shipped bounded transport, not a new
    # endpoint or authority. Neither descriptor nor token appears in output.
    deadline = time.monotonic() + 2
    before = rc._rpc(descriptor, {'operation': 'get_current_run'}, deadline)
    current(before, envelope, original)
    native = copy.deepcopy(native)
    native['turns'] = 9
    contract, _ = rc._contract(Path('/actions'), native['definition'], rc.DefinitionBindings(
        assignment['task']['definition_digest'], plan['definitions'][native['definition']],
        assignment['snapshot']['definition_digests'][native['definition']]))
    evidence = rc._rpc(descriptor, {'operation': 'inspect_component_controls_v1', 'component': {
        'workflow': 'workflows/native.yml', 'job': 'initial', 'step': 1,
        'inputs_classification': 'nonsecret', 'inputs': native}}, deadline)
    refused(evidence, native, before, contract)
    after = rc._rpc(descriptor, {'operation': 'get_current_run'}, deadline)
    current(after, envelope, original)
    rc._require(before == after and time.monotonic() < deadline)
    return {**response, 'result': {'output': {'claim': inputs['claim'], 'assignment': assignment_reference,
        'native_inputs_json': rc.go_json(native).decode('utf-8'), 'before': before, 'evidence': evidence, 'after': after}}}


def main():
    phase = 'unknown'
    try:
        request = rc.strict_json(sys.stdin.buffer.read(rc.MAX_BYTES + 1))
        if type(request) is dict and request.get('phase') in ('bindings', 'execute', 'validate_checkpoint', 'reconcile'):
            phase = request['phase']
        sys.stdout.buffer.write(rc.go_json(handle(request)) + b'\n')
    except Exception as error:
        diagnostic(error, phase)
        return 72
    return 0


if __name__ == '__main__':
    sys.exit(main())
