"""Fixed current selected main evidence and durable start association.

This is a consumer of the original canonical capsule and authenticated engine
reports. It neither compiles a replacement plan nor decodes a result as a grant.
"""
import copy
import hashlib
import os
from pathlib import Path

from . import admission, derived_package, dk_pr_fix, installed_plans, installed_workflow_state, package, scoped_admission
from .validator_binding import BindingError

KIND = 'installed-current-selected-workflow-v1'
DIRECTORY = 'selected-current-workflows'


def require(condition, message):
    if not condition:
        raise BindingError(message)


def witness(context):
    value = {'scope': copy.deepcopy(context['scope']),
             'raw_request': copy.deepcopy(context['request'])}
    require(value['scope']['skill'] == context['skill'] == 'dk-pr-fix',
            'current selected main requires its original public scope')
    return value


def preparing(context):
    return {'version': 1, 'kind': KIND, 'state': 'preparing', 'witness': witness(context)}


def waiting(context, slots):
    return {**preparing(context), 'state': 'waiting', 'semantic_slots': copy.deepcopy(slots)}


def capsule_basis(root, context, capsule_root, *, archive=False):
    from . import selected_current_capsule
    key = admission.digest(witness(context))
    expected = Path(root) / 'selected-current-inputs' / key
    require(type(capsule_root) is str and Path(capsule_root).is_absolute()
        and str(Path(capsule_root)) == capsule_root
        and (Path(capsule_root) == expected or archive
            and Path(capsule_root).parts[-4:] == expected.parts[-4:]),
            'current selected workflow names another capsule')
    dk_pr_fix._state_directory_chain(expected)
    require(all(os.path.lexists(path) for path in
        (expected, expected.with_suffix('.json'), expected.with_suffix('.reserved'))),
        'partial original current capsule; restore retained evidence')
    files, capsule = selected_current_capsule._consumer().validate_package(expected)
    require(derived_package.read(expected.with_suffix('.json')) == capsule and
        derived_package.read(expected.with_suffix('.reserved')) == witness(context),
        'original current capsule receipt or reservation differs')
    original = capsule['original']
    require(original['scope'] == context['scope'] and original['raw_request'] == context['request']
        and capsule['input_key'] == key and original['revision'] is None,
        'current selected workflow capsule belongs to another original request')
    role, provider = next(iter(original['prepared']['runtime']['providers'].items()))
    runtime = 'codex-app-server@0.173.0' if provider == admission.CODEX_PROVIDER else 'claude-sdk@0.3.334'
    require(provider in (admission.CODEX_PROVIDER, admission.CLAUDE_PROVIDER)
        and original['source_proposal']['structural']['component_report']['selected_runtime'] == runtime,
        'unsupported current selected workflow runtime')
    return files, capsule, role, provider, runtime


def pure(report, *, context, identity, capsule, config_sha256):
    """The original whole-plan shape with current capsule-derived role controls.

    Whole-plan pending boundaries stay pending. Exact selected controls are
    separately checked by the canonical component binding before publication;
    the engine independently captures this complete capsule for the main plan.
    """
    at = 'current_selected_workflow'
    admission.fields(report, at, scoped_admission.REPORT_FIELDS, scoped_admission.REPORT_OPTIONAL)
    require(type(report['version']) is int and report['version'] == 1
        and report['kind'] == 'dispatcher-plan-pure-v1'
        and report['policy_revision'] == scoped_admission.POLICY_REVISION
        and report['selection_binding'] == 'captured-config-only'
        and report['execution_authority'] == 'none'
        and report['local_runtime'] == report['live_conformance'] == 'not_checked',
        'unsupported current selected pure evidence')
    for name in ('bound', 'pending', 'admitted'):
        require(type(report[name]) is bool, 'invalid current selected plan state')
    scope = context['scope']
    expected = {'original_package_digest': scope['original_digest'], 'derived_package_digest': identity['digest'],
        'host_digest': scope['host_digest'], 'request_digest': scope['request_digest'],
        'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
        'config_sha256': config_sha256,
        'inputs_digest': installed_plans.inputs_digest(capsule['original']['projection']['inputs'])}
    for name, value in expected.items():
        scoped_admission._sha(report.get(name), at + '.' + name)
        require(report[name] == value, 'current selected plan scope/configuration/input differs')
    scoped_admission._sha(report.get('sources_digest'), at + '.sources_digest')
    original = capsule['original']
    role, provider = next(iter(original['prepared']['runtime']['providers'].items()))
    runtime = 'codex-app-server@0.173.0' if provider == admission.CODEX_PROVIDER else 'claude-sdk@0.3.334'
    require(report['selected_role'] == role and report['selected_runtime'] == runtime,
        'current selected plan chose another runtime role')
    require(report.get('diagnostics', []) == [], 'current selected plan has diagnostics')
    boundaries, occurrences = report.get('boundaries', []), report.get('occurrences', [])
    require(type(boundaries) is list and type(occurrences) is list, 'invalid whole-plan occurrence lists')
    seen = set()
    for boundary in boundaries:
        admission.fields(boundary, at, ('coordinate', 'kind', 'identity', 'status'))
        coordinate = admission.text(boundary['coordinate'], at, 4096)
        require(coordinate.startswith('workflows/main.yml/') and coordinate not in seen
            and boundary['kind'] in ('shared-container', 'secret-reference-mapping', 'container-action',
                'container', 'command', 'registered-action', 'external-input', 'orchestration')
            and boundary['status'] == 'pending_execution_admission', 'foreign current selected boundary')
        scoped_admission._sha(boundary['identity'], at); seen.add(coordinate)
    pending = bool(boundaries)
    seen = set()
    selected = original['source_proposal']['structural']['component_report']
    for item in occurrences:
        admission.fields(item, at, scoped_admission.OCCURRENCE_FIELDS, scoped_admission.OCCURRENCE_OPTIONAL)
        coordinate = admission.text(item['coordinate'], at, 4096)
        require(coordinate.startswith('workflows/main.yml/') and coordinate not in seen,
            'foreign or duplicate current selected occurrence')
        seen.add(coordinate); scoped_admission._sha(item['role_identity'], at)
        require(item['status'] in ('pending', 'admitted'), 'unadmitted current selected occurrence')
        if item['status'] == 'pending':
            pending = True
            require(bool(item.get('reason')) and not item.get('effective_controls')
                and not item.get('runtime_policy'), 'pending occurrence claims effective controls')
            continue
        require(not item.get('reason') and 'runtime_policy' not in item,
            'unsupported current selected occurrence policy')
        for name in ('definition_sha256', 'definition_digest', 'controls_digest', 'output_digest'):
            scoped_admission._sha(item.get(name), at + '.' + name)
        controls = admission.fields(item.get('effective_controls'), at,
            scoped_admission.CONTROL_FIELDS, ('effort_profile',))
        admission.text(controls['model'], at, 512)
        require(type(controls['turns']) is int and type(controls['turn_ceiling']) is int
            and 0 < controls['turns'] <= controls['turn_ceiling']
            and controls['broker_grants'] == [] and controls['formatting_tool'] is True,
            'invalid current selected native controls')
        if item['definition_sha256'] == selected['definition_sha256']:
            require(controls == selected['effective_controls'], 'selected whole-plan controls differ from its original component')
        else:
            require(controls['native_tools'] == [] and controls['effort'] in
                ('', 'minimal', 'low', 'medium', 'high', 'xhigh')
                and controls.get('effort_profile', '') == '',
                'baseline sibling or verifier controls changed')
    require(report['bound'] is True and report['pending'] == pending
        and report['admitted'] == (not pending and bool(occurrences))
        and bool(boundaries or occurrences), 'inconsistent current selected plan state')
    scoped_admission._sha(report.get('identity'), at + '.identity')
    return copy.deepcopy(report)


def _shape(record, context):
    require(type(record) is dict, 'invalid current selected workflow journal')
    state = record.get('state')
    extra = () if state in ('preparing', 'waiting') else ('capsule_root', 'capsule_key', 'identity', 'pure', 'workflow', 'admission')
    configured = ('configured',) if state == 'attempted' else ('semantic_slots',) if state == 'waiting' else ()
    admission.fields(record, KIND, ('version', 'kind', 'state', 'witness', *extra, *configured))
    require(type(record['version']) is int and record['version'] == 1 and record['kind'] == KIND
        and state in ('preparing', 'waiting', 'prepared', 'attempted') and record['witness'] == witness(context),
        'current selected workflow original request differs')
    if state == 'waiting':
        slots = record['semantic_slots']
        require(type(slots) is list and len(slots) == 1, 'original pending validator session required')
        slot = admission.fields(slots[0], KIND, ('application_request', 'session', 'attempted', 'run_id'))
        session = slot['session']
        require(slot['attempted'] is True and type(session) is dict and session.get('purpose') == 'validation'
            and session.get('intent', {}).get('scope') == context['scope']
            and (slot['run_id'] is None or type(slot['run_id']) is str),
            'original pending validator session differs')
        scoped_admission._sha(session.get('expected_identity'), KIND)
    require(len(admission.canonical(record)) <= 1 << 20, 'current selected workflow journal exceeds bound')
    return state


def validate(record, root, context, *, archive=False):
    state = _shape(record, context)
    if state in ('preparing', 'waiting'):
        return None
    files, capsule, role, provider, runtime = capsule_basis(root, context, record['capsule_root'], archive=archive)
    require(record['capsule_key'] == capsule['key'], 'current selected workflow capsule changed')
    admitted = record['admission']
    original = capsule['original']
    require(type(admitted) is dict and admitted.get('preflight') == 'admitted'
        and admitted.get('structural') == admitted.get('semantic') == 'accepted'
        and admitted.get('selected_specialization') == original['projection']
        and admitted.get('inputs') == original['projection']['inputs']
        and all(admitted.get(name) == value for name, value in original['semantic']['admitted'].items()),
        'saved public admission differs from the original canonical outcome')
    require(set(admitted) == set(original['semantic']['admitted']) |
        {'workflow', 'installation', 'inputs', 'state', 'selected_specialization'},
        'saved public admission contains an unknown execution field')
    expected_state = dk_pr_fix.workflow_projection(admitted['snapshot'])
    state_home = (Path(record['capsule_root']).parents[1] if archive else Path(root)).parents[2]
    repository = admitted['snapshot']['request']['pr']['repository']
    if archive:
        # Original locations are archived association strings, not IO targets.
        workspace = context['scope']['workspace']
        require(type(workspace) is str and Path(workspace).is_absolute()
            and '..' not in Path(workspace).parts and str(Path(workspace)) == workspace,
            'archived selected workspace path is not canonical')
        namespace = (state_home / 'agent-workflow' / 'plugin-state' / 'repositories'
            / hashlib.sha256(workspace.encode('utf-8')).hexdigest()
            / dk_pr_fix.PACKAGE_NAME / dk_pr_fix.STATE_RESOURCE)
    else:
        namespace = dk_pr_fix.state_namespace(state_home, context['scope']['workspace'], repository=repository)
    require(admitted.get('workflow') == dk_pr_fix.WORKFLOW
        and admitted.get('state') == {'namespace': str(namespace), 'mount': dk_pr_fix.STATE_MOUNT,
            'request': expected_state['request_reference'], 'request_document': expected_state['request_document'],
            'previous_namespace': str(dk_pr_fix.previous_state_namespace(state_home, repository))}
        and admitted.get('installation') == {'root': original['projection']['root'], 'entry': dk_pr_fix.ENTRY,
            'source_closure_digest': original['projection']['manifest']['source_closure_digest'],
            'specialization_digest': original['projection']['manifest']['key'], 'certified': False},
        'saved public admission changed the original staged request')
    identity = admission.fields(record['identity'], KIND,
        ('digest', 'host_digest', 'name', 'version', 'engine_version', 'skill', 'workflow'))
    require(identity['name'] == admission.SUITE and identity['skill'] == 'dk-pr-fix'
        and identity['workflow'] == 'workflows/main.yml' and identity['host_digest'] == context['scope']['host_digest']
        and package._exact_version(identity['version']) and package._exact_version(identity['engine_version']),
        'current selected workflow package identity differs')
    scoped_admission._sha(identity['digest'], KIND)
    workflow = admission.fields(record['workflow'], KIND, ('intent', 'expected_pure_identity'),
        ('expected_identity',) if state == 'attempted' else ())
    require(workflow['intent'] == {'scope': context['scope'], 'derived_root': record['capsule_root'],
        'derived_digest': identity['digest'], 'inputs': capsule['original']['projection']['inputs'],
        'secret_refs': {'github_token': installed_plans.SECRET_REFERENCE}},
        'current selected workflow intent differs from original capsule')
    report = pure(record['pure'], context=context, identity=identity, capsule=capsule,
        config_sha256=capsule['original']['source_proposal']['structural']['config_sha256'])
    require(workflow['expected_pure_identity'] == report['identity'], 'current selected pure identity differs')
    if state == 'attempted':
        checked = installed_workflow_state.configured(record['configured'], report)
        require(workflow['expected_identity'] == checked['identity'], 'current selected configured identity differs')
    return files, capsule
