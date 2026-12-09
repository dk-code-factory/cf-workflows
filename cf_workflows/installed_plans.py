"""Prospective inspection of unchanged public PR workflows, without admission.

Only the pure engine port is used. A bound plan with pending occurrences is
structural evidence; it cannot start the main workflow or a semantic validator.
"""
from . import persistence
import copy
import hashlib
import json

from . import admission, derived_package, dk_pr_feedback, dk_pr_fix, drafting, package, scoped_admission, component_controls
from .installed_semantics import SemanticTransport
from .validator_binding import BindingError

PUBLIC_WORKFLOWS = {'dk-issue': 'workflows/issue.yml', 'dk-commit-message': 'workflows/commit-message.yml',
    'dk-pr-fix': 'workflows/main.yml', 'dk-pr-review': 'workflows/review.yml',
    'dk-ci': 'workflows/ci.yml', 'dk-plain-english': 'workflows/plain-english.yml',
    'dk-asd-ste100': 'workflows/asd-ste100.yml',
    **{name: entry['entry'] for name, entry in dk_pr_feedback.ENTRIES.items()}}
CODEX_RUNTIME = 'codex-app-server@0.173.0'
SECRET_REFERENCE = 'CF_WORKFLOWS_GITHUB_TOKEN'


def inputs_digest(inputs):
    """The pinned engine's dispatcher-pure-v1 digest of a JSON input map."""
    raw = persistence.dumps(inputs, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    for char, escaped in (('&', '\\u0026'), ('<', '\\u003c'), ('>', '\\u003e'),
                          ('\u2028', '\\u2028'), ('\u2029', '\\u2029')):
        raw = raw.replace(char, escaped)
    return hashlib.sha256(b'dispatcher-pure-v1\0' + raw.encode('utf-8')).hexdigest()


def evidence(report, *, scope, config_sha256, inputs_sha256, providers, workflow):
    return _evidence(report, scope=scope, config_sha256=config_sha256, inputs_sha256=inputs_sha256,
        providers=providers, workflow=workflow, cross_entry=False)


def _evidence(report, *, scope, config_sha256, inputs_sha256, providers, workflow, cross_entry):
    value = _shape_evidence(report, scope=scope, config_sha256=config_sha256,
        inputs_sha256=inputs_sha256, providers=providers, workflow=workflow, cross_entry=cross_entry)
    admission.require(value['selected_runtime'] == CODEX_RUNTIME, 'prospective_plan.selected_runtime',
        'the prospective PR graph requires the actual selected pinned Codex runtime')
    return value


def _retained_evidence(report, *, scope, config_sha256, inputs_sha256, providers, workflow):
    """Read only the two original durable epochs; never admit a new execution.

    The original report and configured binding keep their exact runtime. Engine
    package/source/Build checks and lookup still decide whether it is observable.
    """
    value = _shape_evidence(report, scope=scope, config_sha256=config_sha256,
        inputs_sha256=inputs_sha256, providers=providers, workflow=workflow, cross_entry=False)
    admission.require(value['selected_runtime'] in
        ('codex-app-server@0.172.0', 'codex-app-server@0.173.0'), 'workflow_reservation.selected_runtime',
        'unsupported retained workflow runtime')
    return value


def _shape_evidence(report, *, scope, config_sha256, inputs_sha256, providers, workflow, cross_entry):
    """Validate the complete pure projection without promoting pending work."""
    at = 'prospective_plan'
    admission.fields(report, at, scoped_admission.REPORT_FIELDS, scoped_admission.REPORT_OPTIONAL)
    admission.require(type(report['version']) is int and report['version'] == 1 and
        report['kind'] == ('dispatcher-entry-structural-plan-v1' if cross_entry else 'dispatcher-plan-pure-v1') and
        report['policy_revision'] == scoped_admission.POLICY_REVISION and
        report['selection_binding'] == ('captured-cross-entry-inspection-only' if cross_entry else 'captured-config-only') and report['execution_authority'] == 'none' and
        report['local_runtime'] == report['live_conformance'] == 'not_checked', at,
        'unsupported prospective structural evidence')
    for name in ('bound', 'pending', 'admitted'):
        admission.require(type(report[name]) is bool, at + '.' + name, 'expected a boolean')
    for name in scoped_admission.SCOPE_FIELDS:
        scoped_admission._sha(report.get(name), at + '.' + name)
        admission.require(report[name] == scope[name], at + '.' + name, 'capture belongs to another scope')
    for name, expected in (('config_sha256', config_sha256), ('inputs_digest', inputs_sha256)):
        scoped_admission._sha(report.get(name), at + '.' + name)
        admission.require(report[name] == expected, at + '.' + name, 'capture differs from the prepared inputs')
    scoped_admission._sha(report.get('sources_digest'), at + '.sources_digest')
    selected = admission.text(report['selected_role'], at + '.selected_role', 128)
    admission.require(providers.get(selected) == admission.CODEX_PROVIDER, at + '.selected_runtime',
        'the prospective PR graph requires the actual selected pinned Codex runtime')
    diagnostics = report.get('diagnostics', [])
    admission.require(isinstance(diagnostics, list) and all(isinstance(item, str) and item for item in diagnostics),
                      at + '.diagnostics', 'invalid diagnostic list')
    boundaries, occurrences = report.get('boundaries', []), report.get('occurrences', [])
    admission.require(isinstance(boundaries, list) and isinstance(occurrences, list), at, 'invalid occurrence lists')
    boundary_coordinates = set()
    for boundary in boundaries:
        admission.fields(boundary, at + '.boundary', ('coordinate', 'kind', 'identity', 'status'))
        admission.text(boundary['coordinate'], at + '.coordinate', 4096)
        admission.require(boundary['coordinate'].startswith(workflow + '/') and boundary['coordinate'] not in boundary_coordinates and
            boundary['kind'] in ('shared-container', 'secret-reference-mapping', 'container-action',
                                 'container', 'command', 'registered-action', 'external-input', 'orchestration') and
            boundary['status'] == 'pending_execution_admission', at + '.boundary', 'unrecognized pending boundary')
        scoped_admission._sha(boundary['identity'], at + '.boundary.identity')
        boundary_coordinates.add(boundary['coordinate'])
    pending = bool(boundaries)
    unsupported = False
    coordinates = set()
    for item in occurrences:
        admission.fields(item, at + '.occurrence', scoped_admission.OCCURRENCE_FIELDS,
                         scoped_admission.OCCURRENCE_OPTIONAL)
        coordinate = admission.text(item['coordinate'], at + '.coordinate', 4096)
        admission.require(coordinate.startswith(workflow + '/') and coordinate not in coordinates,
                          at + '.coordinate', 'foreign or duplicate occurrence')
        coordinates.add(coordinate)
        scoped_admission._sha(item['role_identity'], at + '.role_identity')
        for key in ('definition_sha256', 'definition_digest', 'controls_digest', 'output_digest'):
            if key in item:
                scoped_admission._sha(item[key], at + '.' + key)
        if 'reason' in item:
            admission.text(item['reason'], at + '.reason', 4096)
        admission.require(item['status'] in ('pending', 'admitted', 'unadmitted'), at + '.status', 'invalid occurrence state')
        if item['status'] == 'pending':
            pending = True
            admission.require(bool(item.get('reason')) and not item.get('effective_controls') and
                              not item.get('runtime_policy'), at, 'pending work cannot claim effective controls')
        elif item['status'] == 'unadmitted':
            unsupported = True
            admission.require(bool(item.get('reason')), at, 'unsupported work requires a reason')
        else:
            admission.require(not item.get('reason'), at, 'admitted occurrence has a rejection reason')
            for key in ('definition_sha256', 'definition_digest', 'controls_digest', 'output_digest'):
                scoped_admission._sha(item.get(key), at + '.' + key)
            controls = admission.fields(item.get('effective_controls'), at + '.effective_controls',
                                        scoped_admission.CONTROL_FIELDS)
            admission.text(controls['model'], at + '.model', 512)
            admission.require(isinstance(controls['effort'], str) and isinstance(controls['native_tools'], list) and
                isinstance(controls['broker_grants'], list) and type(controls['turns']) is int and
                type(controls['turn_ceiling']) is int and 0 < controls['turns'] <= controls['turn_ceiling'] and
                type(controls['formatting_tool']) is bool, at, 'invalid effective native controls')
            admission.require(controls['effort'] in ('', 'minimal', 'low', 'medium', 'high', 'xhigh') and
                controls['native_tools'] == [] and controls['broker_grants'] == [] and
                'runtime_policy' not in item, at, 'unsupported effective stock-Codex controls')
    admission.require(report['pending'] == pending and
        report['admitted'] == (report['bound'] and not pending and not unsupported and bool(occurrences)) and
        (not report['bound'] or not diagnostics and not unsupported and bool(boundaries or occurrences)),
        at, 'inconsistent plan state')
    if cross_entry:
        admission.require(not report.get('identity'), at + '.identity', 'cross-entry evidence has no execution identity')
    elif report['bound']:
        scoped_admission._sha(report.get('identity'), at + '.identity')
    if not report['bound']:
        admission.require(not report.get('identity') and not report['admitted'], at,
                          'unsupported plan cannot carry a bound identity')
        admission.require(bool(diagnostics) or unsupported, at, 'unsupported plan needs diagnostic evidence')
    return copy.deepcopy(report)


class ProspectiveTransport(SemanticTransport):
    """The existing ingress's inspect phase, with no configured-engine operations."""
    def __init__(self, *args, component_controls=False, **kwargs):
        admission.require(type(component_controls) is bool, 'component_controls', 'must be boolean')
        self.component_controls = component_controls
        super().__init__(*args, **kwargs)

    def structural_admission(self, *, defaults=None, **arguments):
        name = self.context['skill']
        if (name not in PUBLIC_WORKFLOWS or name == 'dk-commit-message' and
                'repository' not in self.context['request']['inputs']['request']):
            return super().structural_admission(defaults=defaults, **arguments)
        try:
            admission.require(self.inspect_only, 'phase', 'prospective plans are inspection only')
            admission.require(not self.component_controls or name == 'dk-pr-feedback-read', 'component_controls',
                              'baseline component controls support dk-pr-feedback-read only')
            prepared = admission.prepare(**arguments, defaults=defaults, read_asset=self.read_asset)
            if prepared['preflight'] != 'prepared':
                return prepared
            record = prepared['prepared']
            admission.require(not record['custom']['skills'], 'custom.skills', 'supplied-skill inspection is not supported')
            if name not in ('dk-pr-fix', 'dk-pr-review'):
                admission.require(not any(value for key, value in record['custom'].items() if key != 'skills'),
                    'custom', 'this public preset does not carry custom inputs')
            snapshot = dk_pr_fix.prepared_snapshot(record)
            # The same local constraints run before semantic admission in the
            # executable preflight. A prospective report cannot bypass them.
            if name in ('dk-commit-message', 'dk-issue'):
                if name == 'dk-issue':
                    from . import repository_issue_inputs
                    repository_issue_inputs.constraints(snapshot)
                else:
                    drafting._repository_constraints(snapshot, name=name)
                rejected = None
            else:
                rejected = dk_pr_fix._constraints({'snapshot': snapshot},
                    'review' if name == 'dk-pr-review' else 'fix', 'cf-workflows:' + name)
            if rejected:
                raise admission.AdmissionError(*rejected)
            if name in dk_pr_feedback.ENTRIES:
                rejected = dk_pr_feedback._check_plan(name, snapshot)
                if rejected:
                    raise admission.AdmissionError(*rejected)
            if callable(getattr(type(self), 'check_enclosing_scope', None)):
                self.check_enclosing_scope(reserve=False)
            if name in ('dk-commit-message', 'dk-issue'):
                scope = self.context['scope']
                original = self.engine.package_identity(root=scope['original_root'])
                admission.require(original['digest'] == scope['original_digest'] and
                    original['host_digest'] == scope['host_digest'], 'prospective_plan',
                    'original installed package identity differs')
            supplied = self.context['request']['inputs'].get('entry_inputs', {})
            projection = (repository_issue_inputs.projection(snapshot, supplied)
                if name == 'dk-issue' and repository_issue_inputs.applicable(snapshot, supplied) else
                drafting._repository_projection(snapshot, supplied.get('options'), name=name)
                if name in ('dk-commit-message', 'dk-issue') else dk_pr_fix.prepared_projection(record))
            if name in dk_pr_feedback.ENTRIES:
                options = self.context['request']['inputs'].get('entry_inputs', {}).get('options')
                projection['inputs'] = dk_pr_feedback.workflow_projection(name, projection['inputs'],
                    dk_pr_feedback.check_options(name, options))
            workflow = PUBLIC_WORKFLOWS[name]
            descriptor = package.parse_descriptor((self.install / 'plugin.yaml').read_bytes())
            binding = next(item for item in descriptor['skills'] if item['name'] == name)
            admission.require(binding['workflow'] == workflow, 'installation', 'public workflow binding changed')
            root, identity = derived_package.stage(self.context, self.engine, self.retained_root,
                                                   target=workflow, public=True)
            scope = self.context['scope']
            expected_scope = {'original_package_digest': scope['original_digest'],
                'derived_package_digest': identity['digest'], 'host_digest': scope['host_digest'],
                'request_digest': scope['request_digest'],
                'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest()}
            config = admission.read_file(self.roots['repository'], 'agents.yml', 'engine_configuration')
            expected_config = hashlib.sha256(config).hexdigest()
            session = {'intent': {'scope': copy.deepcopy(scope), 'derived_root': root,
                'derived_digest': identity['digest'], 'inputs': projection['inputs'],
                'secret_refs': {'github_token': SECRET_REFERENCE}},
                'correlation_key': 'cf-prospective-public-plan', 'purpose': 'validation',
                'result_workflow': 'workflows/native.yml', 'result_job': 'initial', 'result_step': 'task'}
            kwargs = dict(scope=expected_scope, config_sha256=expected_config,
                inputs_sha256=inputs_digest(projection['inputs']), providers=record['runtime']['providers'], workflow=workflow)
            report = evidence(self.engine.inspect_plan_pure_v1(session=copy.deepcopy(session)), **kwargs)
            if not report['bound']:
                return {'preflight': 'blocked', 'structural': 'unsupported', 'semantic': None,
                        'error': {'path': 'prospective_plan', 'message': 'engine rejected the prospective public plan'},
                        'plan': report}
            # The engine independently recaptures every source/config/input using
            # its own identity comparison. A repeated query grants no execution.
            session['expected_pure_identity'] = report['identity']
            repeated = evidence(self.engine.inspect_plan_pure_v1(session=copy.deepcopy(session)), **kwargs)
            admission.require(repeated == report and
                admission.read_file(self.roots['repository'], 'agents.yml', 'engine_configuration') == config and
                self.engine.package_identity(root=root) == identity, 'prospective_plan',
                'capture changed during prospective inspection')
            controls = component_controls.inspect(self, root=root, identity=identity,
                inputs=projection['inputs'], selected_role=report['selected_role'], config=config) if self.component_controls else None
            return {'preflight': 'inspected', 'structural': 'bound_pending' if report['pending'] else 'bound',
                    'semantic': None, 'execution_authority': 'none', 'prepared_digest': prepared['prepared_digest'],
                    'custom_inputs': 'unassessed' if record['semantic_required'] else 'absent',
                    'workflow': workflow, 'plan': report, 'projection': projection,
                    **({'component_controls': controls} if controls is not None else {})}
        except admission.AdmissionError as error:
            return {'preflight': 'rejected', 'structural': 'rejected', 'semantic': None,
                    'error': {'path': error.path, 'message': error.message}}
        except (BindingError, KeyError, TypeError, ValueError, OSError, RuntimeError) as error:
            return {'preflight': 'blocked', 'structural': 'pending', 'semantic': None,
                    'error': {'path': 'prospective_plan', 'message': str(error)}}
