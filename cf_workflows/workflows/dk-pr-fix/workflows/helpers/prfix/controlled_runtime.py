"""Private controlled-initial read evidence; public execution remains HOLD.

The full source reader argument is a local component seam. No application input,
environment variable or compact helper contract supplies full-source authority.
"""
from dataclasses import dataclass
from pathlib import Path

from . import native_control_contract, native_controls, prepare, runtime_controls as rc

_VALIDATED = object()
_CLAUDE_HIGH = 'claude-sdk@0.3.332/cli-2.1.332/sonnet46-native-high-v1'


@dataclass(frozen=True, init=False)
class ControlledInitialEvidence:
    """Immutable inspection records, with no dispatch or reuse eligibility."""
    projection_json: bytes
    source_json: bytes
    evidence_json: bytes

    def __init__(self, projection_json, source_json, evidence_json, *, _seal=None):
        rc._require(_seal is _VALIDATED)
        object.__setattr__(self, 'projection_json', projection_json)
        object.__setattr__(self, 'source_json', source_json)
        object.__setattr__(self, 'evidence_json', evidence_json)


def _controls(controls, raw_definition, contract, inputs, requested_model, provenance):
    """Check actual admitted controls against source, without changing baseline."""
    # The existing baseline parser deliberately retains its closed wire shape.
    # Only this controlled path recognizes the pinned engine effort profile.
    copied = rc.strict_json(rc.go_json(controls))
    effective = copied.get('effective_controls')
    rc._require(type(effective) is dict)
    has_profile = 'effort_profile' in effective
    profile = effective.pop('effort_profile', None)
    if has_profile:
        rc._require(profile == _CLAUDE_HIGH and effective.get('effort') == 'high' and
                    effective.get('model') == 'claude-sonnet-4-6' and
                    controls.get('selected_runtime') == 'claude-sdk@0.3.332')
    if controls.get('selected_runtime') == 'claude-sdk@0.3.332' and effective.get('effort') == 'high':
        rc._require(has_profile)
    rc._controls(copied, raw_definition, {'output_contract': {
        'format': 'json', 'schema': contract['output_contract']}}, inputs, provenance)
    definition = prepare.agent_definition(raw_definition)
    expected_model = requested_model or definition.get('model')
    if expected_model:
        rc._require(effective['model'] == expected_model)
    expected_effort = definition.get('reasoning-effort')
    if expected_effort:
        rc._require(effective['effort'] == expected_effort)


def _component(port, projection, contract, definition, before, deadline, *, prefix=''):
    inputs = projection['delivery_call']
    rc._require(not rc._credential_material(inputs) and rc.time.monotonic() < deadline)
    coordinate = {**projection['prospective_component']}
    coordinate['workflow'] = prefix + coordinate['workflow']
    evidence = rc._rpc(port._descriptor, {'operation': 'inspect_component_controls_v1', 'component': {
        **coordinate, 'inputs_classification': 'nonsecret', 'inputs': inputs}}, deadline)
    rc._keys(evidence, ('version', 'kind', 'execution_authority', 'task_payload', 'current_run',
        'coordinate', 'component_file_sha256', 'inputs_digest', 'controls'))
    expected_coordinate = coordinate['workflow'] + '/jobs/' + coordinate['job'] + '/steps/' + str(coordinate['step'])
    rc._require(type(evidence['version']) is int and evidence['version'] == 1 and
        evidence['kind'] == 'helper-component-controls-v1' and evidence['execution_authority'] == 'none' and
        evidence['task_payload'] == 'not_validated' and evidence['coordinate'] == expected_coordinate and
        rc.go_json(evidence['current_run']) == rc.go_json(before) and
        evidence['component_file_sha256'] == contract['native_sha256'] and
        evidence['inputs_digest'] == rc._digest(rc._QUERY_DOMAIN, rc.go_json(inputs)))
    _controls(evidence['controls'], definition, contract, inputs, projection['requested_model'], before['provenance'])
    return evidence


def inspect(port, plan, task, original_assignment, original_call, *, original_inputs,
            _source_root, _actions_root=Path('/actions'), _timeout=2.0):
    """Fence one complete original call and its source with private engine reads.

    This component seam does not establish the missing production full-source
    provenance. No public helper route calls it; its evidence grants no authority.
    """
    try:
        rc._require(type(port) is rc.RuntimeComponentPort)
        deadline = port._inspection_deadline(_timeout, require_caller=True)
        # Snapshot caller-owned containers before source reads and transport.
        owned = rc.strict_json(rc.go_json({'plan': plan, 'task': task,
            'assignment': original_assignment, 'call': original_call, 'inputs': original_inputs}))
        projection = native_controls.project_call(owned['plan'], owned['task'], owned['assignment'],
            owned['call'], original_inputs=owned['inputs'], root=_source_root)
        source = native_control_contract.parse_capture(_source_root, _actions_root, owned['task'], projection)
        inputs = projection['delivery_call']
        rc._require(not rc._credential_material(inputs))
        definition = rc._read_file(_actions_root, projection['definition_path'].removeprefix('workflows/'))
        contract = rc.strict_json(rc._read_file(_actions_root, 'helpers/prfix/native_control_contract.json'))
        rc._require(rc.time.monotonic() < deadline)
        before = rc._rpc(port._descriptor, {'operation': 'get_current_run'}, deadline)
        rc._current(before, port._context, port._owner, port._phase)
        evidence = _component(port, projection, contract, definition, before, deadline)
        after = rc._rpc(port._descriptor, {'operation': 'get_current_run'}, deadline)
        rc._current(after, port._context, port._owner, port._phase)
        rc._require(rc.go_json(after) == rc.go_json(before) and rc.time.monotonic() < deadline)
        # Recheck both byte inventories after transport; a source swap cannot
        # turn a valid engine observation into evidence for another package.
        rc._require(native_control_contract.parse_capture(_source_root, _actions_root, owned['task'], projection) == source
                    and rc.time.monotonic() < deadline)
        return ControlledInitialEvidence(rc.go_json(projection), rc.go_json(source), rc.go_json(evidence), _seal=_VALIDATED)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('controlled runtime component evidence unavailable') from None


def inspect_retained(port, plan, task, original_assignment, original_call, *, original_inputs,
                     _actions_root=Path('/actions'), _timeout=2.0):
    """Consume only the authenticated current capture; no source-root argument.

    This read-only component stays outside the public claim route until genuine
    helper execution, applied controls, continuation and recovery are qualified.
    """
    from . import retained_source
    try:
        rc._require(type(port) is rc.RuntimeComponentPort)
        deadline = port._inspection_deadline(_timeout, require_caller=True)
        owned = rc.strict_json(rc.go_json({'plan': plan, 'task': task,
            'assignment': original_assignment, 'call': original_call, 'inputs': original_inputs}))
        before = rc._rpc(port._descriptor, {'operation': 'get_current_run'}, deadline)
        retained_source.current(before, port)
        files, mounted, association = retained_source.read(port, before, deadline, _actions_root=_actions_root)
        manifest = native_controls._validate_v2(files)
        projection = native_controls._project_call_manifest(owned['plan'], owned['task'], owned['assignment'],
            owned['call'], owned['inputs'], manifest)
        source = native_control_contract._parse_capture_files(files, mounted, owned['task'], projection)
        source['authenticated_source'] = association
        definition = files[projection['definition_path']][1]
        contract = rc.strict_json(files[native_control_contract.PATH][1])
        evidence = _component(port, projection, contract, definition, before, deadline,
                              prefix=association['package_prefix'])
        after = rc._rpc(port._descriptor, {'operation': 'get_current_run'}, deadline)
        retained_source.current(after, port)
        rc._require(rc.go_json(after) == rc.go_json(before) and rc.time.monotonic() < deadline and
                    native_controls._files(_actions_root) == mounted and rc.time.monotonic() < deadline)
        return ControlledInitialEvidence(rc.go_json(projection), rc.go_json(source), rc.go_json(evidence), _seal=_VALIDATED)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('retained controlled runtime component evidence unavailable') from None
