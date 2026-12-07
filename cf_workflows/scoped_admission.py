"""Typed structural admission for the installed dk-config explanation leaf.

The engine's pure plan is evidence about one captured occurrence. It never
becomes a provider-wide capability grant. Full input/plan identities are kept
by the session transport outside the assignment to avoid recursive admission
hashes; the final exact assignment must pass a second pure inspection with the
same stable control binding before controller startup.
"""
import copy

from . import admission, semantic
from .admission import fields, require, text

SCOPE_FIELDS = ('original_package_digest', 'derived_package_digest', 'host_digest',
                'request_digest', 'workspace_digest')
REPORT_FIELDS = ('version', 'kind', 'selection_binding', 'execution_authority', 'local_runtime',
                 'live_conformance', 'bound', 'pending', 'admitted', 'selected_role',
                 'selected_runtime', 'policy_revision')
REPORT_OPTIONAL = ('identity', 'config_sha256', 'sources_digest', 'inputs_digest', *SCOPE_FIELDS,
                   'boundaries', 'diagnostics', 'occurrences')
OCCURRENCE_FIELDS = ('coordinate', 'status', 'role_identity')
OCCURRENCE_OPTIONAL = ('reason', 'definition_sha256', 'definition_digest', 'controls_digest',
                       'effective_controls', 'runtime_policy', 'output_digest')
CONTROL_FIELDS = ('model', 'effort', 'native_tools', 'broker_grants', 'turns', 'turn_ceiling',
                  'formatting_tool')
RUNTIME = 'claude-sdk@0.3.334'
POLICY_REVISION = 'native-plan-structural-v2'


def _sha(value, path):
    require(isinstance(value, str) and admission.SHA256.fullmatch(value), path, 'must be a SHA-256 identity')
    return value


def binding(report, *, scope=None, definition_sha256=None, model=None, providers=None, purpose='configuration'):
    value = _binding_shape(report, scope=scope, definition_sha256=definition_sha256,
        model=model, providers=providers, purpose=purpose)
    require(value['selected_runtime'] == RUNTIME, 'scoped_evidence.selected_runtime',
            'explanation requires the pinned local Claude runtime')
    require(value['occurrence']['runtime_policy'] == {'mode': 'read-only',
        'provider': admission.CLAUDE_PROVIDER, 'profile': semantic.VALIDATOR_POLICY_PROFILE, 'native_tools': []},
        'scoped_evidence.runtime_policy', 'explanation requires the pinned tool-free read-only policy')
    return value


def _retained_binding(report, *, scope, definition_sha256, providers):
    """Decode saved audit data only; never finish a live admitted preparation."""
    value = _binding_shape(report, scope=scope, definition_sha256=definition_sha256,
        providers=providers, purpose='validation')
    pair = (value['selected_runtime'], value['occurrence']['runtime_policy'].get('profile'))
    require(pair in (('claude-sdk@0.3.332', 'claude-sdk@0.3.332/native-task-read-only-v1'),
                    ('claude-sdk@0.3.334', 'claude-sdk@0.3.334/native-task-read-only-v1')),
        'retained_scoped_evidence', 'unsupported or mixed retained validator runtime and policy')
    require(value['occurrence']['runtime_policy'] == {'mode': 'read-only',
        'provider': admission.CLAUDE_PROVIDER, 'profile': pair[1], 'native_tools': []},
        'retained_scoped_evidence.runtime_policy', 'retained validator policy differs')
    return value


def _binding_shape(report, *, scope=None, definition_sha256=None, model=None, providers=None, purpose='configuration'):
    """Validate an engine-owned pure report and return its nonrecursive binding.

    Full plan, input, controls and role identities include assignment provenance;
    each report validates them, while the session transport retains the exact
    final plan identity outside this nonrecursive capability projection.

    scope comes from the transport's original request and exact derived package;
    it is never copied from the report under validation. providers contains the
    requested deployment roles. Only the actually selected role is admitted.
    """
    at = 'scoped_evidence'
    fields(report, at, REPORT_FIELDS, REPORT_OPTIONAL)
    require(type(report['version']) is int and report['version'] == 1 and
            report['kind'] == 'dispatcher-plan-pure-v1', at, 'unsupported pure-plan report')
    require(report['selection_binding'] == 'captured-config-only' and
            report['execution_authority'] == 'none' and report['local_runtime'] == 'not_checked' and
            report['live_conformance'] == 'not_checked', at, 'not pure structural evidence')
    require(report['policy_revision'] == POLICY_REVISION, at + '.policy_revision', 'unsupported structural policy')
    require(report['bound'] is True and report['admitted'] is True and report['pending'] is False,
            at, 'the selected leaf must be completely structurally admitted')
    require(not report.get('boundaries') and not report.get('diagnostics'), at,
            'pending boundaries or diagnostics cannot admit the explanation leaf')
    for name in ('identity', 'config_sha256', 'sources_digest', 'inputs_digest', *SCOPE_FIELDS):
        _sha(report.get(name), at + '.' + name)
    if scope is not None:
        fields(scope, 'scoped_context', SCOPE_FIELDS)
        for name in SCOPE_FIELDS:
            _sha(scope[name], 'scoped_context.' + name)
            require(report[name] == scope[name], at + '.' + name, 'evidence belongs to another request or package')
    role = text(report['selected_role'], at + '.selected_role', 128)
    if providers is not None:
        require(isinstance(providers, dict) and providers.get(role) == admission.CLAUDE_PROVIDER,
                at + '.selected_role', 'selected runtime role differs from the requested deployment')
    occurrences = report.get('occurrences')
    require(isinstance(occurrences, list) and len(occurrences) == 1, at + '.occurrences',
            'explanation requires exactly one admitted native occurrence')
    occurrence = fields(occurrences[0], at + '.occurrences[0]', OCCURRENCE_FIELDS, OCCURRENCE_OPTIONAL)
    require(occurrence['status'] == 'admitted' and not occurrence.get('reason'), at + '.occurrences[0]',
            'explanation occurrence is unsupported or pending')
    text(occurrence['coordinate'], at + '.coordinate', 1024)
    for name in ('role_identity', 'definition_sha256', 'definition_digest', 'controls_digest', 'output_digest'):
        _sha(occurrence.get(name), at + '.' + name)
    if definition_sha256 is not None:
        require(occurrence['definition_sha256'] == definition_sha256, at + '.definition_sha256',
                'occurrence does not use the admitted configuration definition')
    controls = fields(occurrence.get('effective_controls'), at + '.effective_controls', CONTROL_FIELDS)
    text(controls['model'], at + '.effective_controls.model', 512)
    require(controls['effort'] == '' and controls['native_tools'] == [] and controls['broker_grants'] == [] and
            controls['formatting_tool'] is True, at + '.effective_controls',
            'explanation must have only its structured-output formatting tool')
    require(purpose in ('configuration', 'validation'), at, 'unsupported native admission purpose')
    require(type(controls['turns']) is int and controls['turns'] > 0 and
            type(controls['turn_ceiling']) is int and controls['turn_ceiling'] >= controls['turns'] and
            (purpose != 'configuration' or controls['turns'] == 8),
            at + '.effective_controls.turns', 'invalid effective turn budget for the selected leaf')
    if model is not None:
        require(controls['model'] == model, at + '.effective_controls.model', 'chosen model differs from the request')
    policy = fields(occurrence.get('runtime_policy'), at + '.runtime_policy',
                    ('mode', 'provider', 'profile', 'native_tools'))
    return copy.deepcopy({
        'kind': report['kind'], 'version': report['version'], 'policy_revision': report['policy_revision'],
        **{name: report[name] for name in SCOPE_FIELDS},
        'config_sha256': report['config_sha256'], 'sources_digest': report['sources_digest'],
        'selected_role': role, 'selected_runtime': report['selected_runtime'],
        'occurrence': {name: occurrence[name] for name in ('coordinate', 'definition_sha256',
                       'definition_digest', 'output_digest', 'runtime_policy', 'effective_controls')},
    })


def admit(prepared, report, *, scope, definition_sha256, engine, model=None):
    """Finish the local preparation with selected-occurrence evidence, without dispatch."""
    fields(prepared, 'prepared', ('preflight', 'structural', 'semantic', 'prepared', 'prepared_digest'))
    require(prepared['preflight'] == 'prepared' and prepared['structural'] == 'pending' and
            prepared['semantic'] is None and admission.preparation_digest(prepared['prepared']) == prepared['prepared_digest'],
            'prepared', 'local preparation changed before scoped binding')
    record = prepared['prepared']
    require(not record['semantic_required'] and not record['profiles'] and
            not any(value['effective'] for value in record['effective_permissions'].values()),
            'prepared', 'the installed explanation route accepts only its bundled read-only plan')
    require(len(record['tasks']) == 1 and len(record['stages']) == 1 and
            record['stages'][0]['kind'] == 'tasks', 'prepared.plan',
            'the installed route requires one configuration task')
    [task] = record['tasks']
    require(task['adapter'] == 'configure' and not task['writes'], 'prepared.plan',
            'the installed route admits only configuration explanation')
    selected = binding(report, scope=scope, definition_sha256=definition_sha256, model=model,
                       providers=record['runtime']['providers'])
    capabilities = {'engine': text(engine, 'scoped_context.engine', 128), 'engine_required': [], 'required': [],
                    'bindings': {selected['selected_role']: {'provider': admission.CLAUDE_PROVIDER,
                                                           'scoped_evidence': selected}}}
    return admission._finish(record, capabilities)


def question_binding(report, *, scope, providers):
    value = _question_shape(report, scope=scope, providers=providers)
    require(value['selected_runtime'] == RUNTIME, 'question_evidence',
            'question role must match the admitted validator deployment')
    return value


def _retained_question_binding(report, *, scope, providers):
    value = _question_shape(report, scope=scope, providers=providers)
    require(value['selected_runtime'] in ('claude-sdk@0.3.332', 'claude-sdk@0.3.334'),
        'retained_question_evidence', 'unsupported retained question runtime')
    return value


def _question_shape(report, *, scope, providers):
    """Admit only the unchanged static question declaration, never a native task."""
    at = 'question_evidence'
    fields(report, at, REPORT_FIELDS, REPORT_OPTIONAL)
    require(type(report['version']) is int and report['version'] == 1 and
            report['kind'] == 'dispatcher-plan-pure-v1' and
            report['selection_binding'] == 'captured-config-only' and
            report['execution_authority'] == 'none' and report['local_runtime'] == 'not_checked' and
            report['live_conformance'] == 'not_checked' and report['policy_revision'] == POLICY_REVISION,
            at, 'unsupported question structural evidence')
    require(report['bound'] is True and report['pending'] is True and report['admitted'] is False and
            not report.get('occurrences') and not report.get('diagnostics'), at,
            'question must contain only its pending external-input boundary')
    fields(scope, 'scoped_context', SCOPE_FIELDS)
    for name in ('identity', 'config_sha256', 'sources_digest', 'inputs_digest', *SCOPE_FIELDS):
        _sha(report.get(name), at + '.' + name)
    for name in SCOPE_FIELDS:
        require(report[name] == scope[name], at + '.' + name, 'question belongs to another scope')
    require(providers.get(report['selected_role']) == admission.CLAUDE_PROVIDER, at,
            'question role must match the admitted validator deployment')
    boundaries = report.get('boundaries')
    require(isinstance(boundaries, list) and len(boundaries) == 1, at, 'one question boundary required')
    item = fields(boundaries[0], at + '.boundary', ('coordinate', 'kind', 'identity', 'status'))
    require(item['kind'] == 'external-input' and item['status'] == 'pending_execution_admission',
            at, 'unexpected question execution boundary')
    text(item['coordinate'], at + '.coordinate', 1024)
    _sha(item['identity'], at + '.boundary.identity')
    return copy.deepcopy({name: report[name] for name in (*SCOPE_FIELDS, 'config_sha256', 'sources_digest',
                          'selected_role', 'selected_runtime', 'policy_revision')} | {'boundary': item})
