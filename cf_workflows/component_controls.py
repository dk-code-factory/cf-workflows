"""Baseline-only cold component evidence, separate from dispatch/admission."""
import copy
import hashlib
import json
from pathlib import Path

from . import admission, scoped_admission

COMPONENT = 'workflows/native.yml'
COORDINATE = COMPONENT + '/jobs/initial/steps/1'
FIELDS = ('version', 'kind', 'identity', 'status', 'execution_authority', 'task_payload', 'provenance',
          'definition_sha256', 'definition_digest', 'output_digest', 'selected_role',
          'selected_runtime', 'effective_controls', 'scoped')


class ControlsError(ValueError):
    """A bounded diagnostic code; never contains source or credential values."""


def _require(condition, code):
    if not condition:
        raise ControlsError(code)


def _fields(value, required, optional=()):
    _require(isinstance(value, dict) and set(required) <= set(value) and
             not set(value) - set(required) - set(optional), 'component_schema_invalid')
    return value


def _sha(value):
    _require(isinstance(value, str) and admission.SHA256.fullmatch(value), 'component_identity_invalid')


def _empty_optional(value, key):
    return key not in value or (type(value[key]) is str and value[key] == '')


def digest(value, domain):
    """Go encoding/json's nonsecret JSON digest, with its own proof domain."""
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    for char, escaped in (('&', '\\u0026'), ('<', '\\u003c'), ('>', '\\u003e'),
                          ('\u2028', '\\u2028'), ('\u2029', '\\u2029')):
        raw = raw.replace(char, escaped)
    return hashlib.sha256(domain.encode() + b'\0' + raw.encode()).hexdigest()


def validate(report, *, component, config_sha256, definition_sha256, selected_role):
    """Validate a receipt from the trusted engine port against independent inputs.

    Opaque closure/source/runtime identities are engine attestations. Neither
    their syntax nor this validation grants execution or application reuse.
    """
    _require(isinstance(report, dict), 'component_schema_invalid')
    _require(report.get('status') == 'controls_admitted', 'component_not_admitted')
    _fields(report, FIELDS, ('reason',))
    _require(type(report['version']) is int and report['version'] == 1 and
        report['kind'] == 'dispatcher-component-controls-v1' and report['execution_authority'] == 'none' and
        report['task_payload'] == 'not_validated' and _empty_optional(report, 'reason'), 'component_domain_invalid')
    scope, intent = component['intent']['scope'], component['intent']
    expected = {'original_package_digest': scope['original_digest'], 'derived_package_digest': intent['derived_digest'],
        'host_digest': scope['host_digest'], 'request_digest': scope['request_digest'],
        'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
        'component': COMPONENT, 'coordinate': COORDINATE,
        'original_component_file_sha256': component['original_component_file_sha256'],
        'derived_component_file_sha256': component['derived_component_file_sha256'],
        'config_sha256': config_sha256,
        'inputs_digest': digest(component['inputs'], 'dispatcher-component-controls-v1')}
    provenance = _fields(report['provenance'], (*expected, 'caller_digest', 'original_closure_digest',
                                               'derived_closure_digest', 'catalog_digest', 'sources_digest'))
    _require(all(provenance[key] == value for key, value in expected.items()), 'component_provenance_changed')
    for key, value in provenance.items():
        if key not in ('component', 'coordinate'):
            _sha(value)
    for key in ('identity', 'definition_sha256', 'definition_digest', 'output_digest'):
        _sha(report[key])
    _require(report['definition_sha256'] == definition_sha256 and report['selected_role'] == selected_role and
             report['selected_runtime'] == 'codex-app-server@0.172.0', 'component_selection_changed')
    controls = _fields(report['effective_controls'], scoped_admission.CONTROL_FIELDS)
    _require(isinstance(controls['model'], str) and bool(controls['model'].strip()) and len(controls['model']) <= 512 and
        controls['effort'] in ('', 'minimal', 'low', 'medium', 'high', 'xhigh') and
        controls['native_tools'] == [] and controls['broker_grants'] == [] and controls['formatting_tool'] is True and
        type(controls['turns']) is int and controls['turns'] == component['inputs']['turns'] and
        type(controls['turn_ceiling']) is int and 0 < controls['turns'] <= controls['turn_ceiling'],
        'component_controls_unsupported')
    scoped = _fields(report['scoped'], ('version', 'status', 'identity', 'runtime_identity', 'workspace_identity',
                                      'skill_status'), ('reason', 'skill_identity'))
    _require(type(scoped['version']) is int and scoped['version'] == 1 and scoped['status'] == 'admitted' and
             _empty_optional(scoped, 'reason'), 'component_scoped_not_admitted')
    _require(scoped['skill_status'] == 'none' and _empty_optional(scoped, 'skill_identity'), 'component_baseline_only')
    for key in ('identity', 'runtime_identity', 'workspace_identity'):
        _sha(scoped[key])
    domain = 'native-occurrence-reuse-v1'
    _require(scoped['workspace_identity'] == digest(scope['workspace'], domain) and
             scoped['identity'] == digest([scoped['runtime_identity'], scoped['workspace_identity'], 'none', ''], domain),
             'component_scoped_identity_changed')
    return copy.deepcopy(report)


def inspect(transport, *, root, identity, inputs, selected_role, config):
    """Query one fixed captured baseline leaf; every failure stays non-authoritative."""
    try:
        root = Path(root)
        component = {'intent': {'scope': copy.deepcopy(transport.context['scope']), 'derived_root': str(root),
            'derived_digest': identity['digest'], 'inputs': copy.deepcopy(inputs),
            'secret_refs': {'github_token': 'CF_WORKFLOWS_GITHUB_TOKEN'}},
            'component': COMPONENT, 'job': 'initial', 'step': 1, 'inputs_classification': 'nonsecret',
            'inputs': {'mode': 'initial', 'definition': 'leaf', 'turns': inputs['turns']},
            'original_component_file_sha256': hashlib.sha256(admission.read_file(transport.install, COMPONENT, 'component')).hexdigest(),
            'derived_component_file_sha256': hashlib.sha256(admission.read_file(root, COMPONENT, 'component')).hexdigest()}
        definition = admission.read_file(root, 'workflows/agents/leaf.yaml', 'component_definition')
        report = transport.engine.inspect_component_controls_v1(component=copy.deepcopy(component))
        checked = validate(report, component=component, config_sha256=hashlib.sha256(config).hexdigest(),
                           definition_sha256=hashlib.sha256(definition).hexdigest(), selected_role=selected_role)
        _require(admission.read_file(transport.roots['repository'], 'agents.yml', 'engine_configuration') == config and
                 transport.engine.package_identity(root=str(root)) == identity, 'component_capture_changed')
        return {'status': 'inspected', 'evidence': checked}
    except ControlsError as error:
        return {'status': 'unsupported', 'reason': str(error)}
    except (admission.AdmissionError, KeyError, TypeError, ValueError, OSError, RuntimeError):
        return {'status': 'unsupported', 'reason': 'component_inspection_failed'}
