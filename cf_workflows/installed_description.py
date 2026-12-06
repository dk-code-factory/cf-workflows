"""The original PR-description preset through one retained public attempt.

The native draft and shared edit intent remain owned by the existing drafting
procedure. This adapter adds no target, option, publication kind or retry policy.
"""
import copy
from pathlib import Path

from . import admission, dk_pr_fix, drafting
from .installed_workflows import _PublicWorkflowTransport
from .validator_binding import BindingError

ENTRY = 'dk-pr-description'
WORKFLOW = drafting.ENTRY_WORKFLOWS[ENTRY]


def check_inputs(inputs):
    """Keep an original or restored attempt on its exact drafting preset."""
    at = 'workflow_reservation'
    adapter = drafting.ENTRIES[ENTRY]['adapter']
    preset = drafting.preset(ENTRY)
    admission.require(inputs['tasks'] == preset['tasks'] and
        inputs['finalizers'] == inputs['reviewers'] == [] and
        inputs['adapters'] == {adapter: admission.check_adapter(adapter,
            admission.BUNDLED_ADAPTERS[adapter], at)},
        at, 'description must retain its bundled describe-pr task and publication stage')
    permissions = inputs['permissions']
    admission.require(isinstance(permissions, dict) and set(permissions) == set(dk_pr_fix.PERMISSION_INPUTS) and
        all(type(value) is bool and (name == 'edit_pr' or not value) for name, value in permissions.items()),
        at, 'description accepts only its existing edit_pr permission')
    admission.require(isinstance(inputs['accounts'], list) and inputs['resources'] == [] and
        type(inputs['turns']) is int and inputs['turns'] > 0 and
        isinstance(inputs['limits'], dict) and isinstance(inputs['ci'], dict) and
        isinstance(inputs['merge_method'], str), at, 'invalid fixed description controls')
    settings = admission.fields(inputs['settings'], at + '.settings', (), ('drafting',))
    selected = admission.fields(settings.get('drafting', {}), at + '.settings.drafting', (), (ENTRY,))
    drafting.check_options(ENTRY, selected.get(ENTRY, {}))


class DescriptionTransport(_PublicWorkflowTransport):
    _entry = ENTRY
    _scope_error = 'PR-description scope required'

    def _check_prepared(self, record):
        admission.require(not record['semantic_required'] and not any(record['custom'].values()),
                          'custom', 'the installed description preset accepts no custom inputs')
        failure = dk_pr_fix._constraints({'snapshot': dk_pr_fix.prepared_snapshot(record)},
                                        'fix', drafting.ENTRIES[ENTRY]['skill'])
        if failure:
            raise admission.AdmissionError(*failure)
        self._prepared_projection(record)

    def _prepared_projection(self, record):
        projection = dk_pr_fix.prepared_projection(record)
        checked = drafting.check_options(ENTRY,
            self.context['request']['inputs'].get('entry_inputs', {}).get('options'))
        chosen = {key: copy.deepcopy(value['value']) for key, value in checked.items()
                  if value['source'] == 'invocation'}
        if chosen:
            projection['inputs']['settings'] = {**projection['inputs']['settings'],
                                                'drafting': {ENTRY: chosen}}
        check_inputs(projection['inputs'])
        return projection

    def _outputs(self, result):
        outputs = admission.fields(result.get('outputs'), 'workflow_result.outputs', self.contract.outputs)
        admission.require(all(type(value) is bool for value in outputs.values()) and
            not (outputs['complete'] and outputs['provisional']) and
            (not outputs['ready'] or outputs['complete'] and not outputs['provisional']),
            'workflow_result.outputs', 'invalid description completion and readiness outputs')
        return outputs


def dispatch(context, engine, *, retained_root=None):
    admission.require(type(context.get('version')) is int and context['version'] == 1 and
        context['skill'] == context['scope']['skill'] == ENTRY,
        'dispatcher.scope', 'PR-description scope required')
    admission.require(callable(getattr(engine, 'read_workflow_result', None)), 'workflow_result_api',
                      'installed description requires the pinned workflow-result API')
    scope = context['scope']
    install, repository = Path(scope['original_root']), Path(scope['workspace'])
    transport = DescriptionTransport(context, engine, install=install,
        roots={'repository': repository, dk_pr_fix.INSTALL_ROOT: install}, retained_root=retained_root)
    try:
        original = transport.resume()
        if original is not None:
            return original
        inputs = context['request']['inputs']
        prepared = drafting.installed(ENTRY, request=copy.deepcopy(inputs['request']),
            configuration=copy.deepcopy(inputs['configuration']), deployment=copy.deepcopy(inputs['deployment']),
            invocation=copy.deepcopy(inputs.get('invocation')),
            options=copy.deepcopy(inputs.get('entry_inputs', {}).get('options')),
            repository=repository, transport=transport, install=install)
        if prepared['preflight'] != 'admitted':
            return {'status': prepared['preflight'], 'admission': prepared, 'target_execution': 'not_requested'}
        return transport.execute(prepared)
    except (BindingError, OSError, RuntimeError, AttributeError) as error:
        return {'status': 'blocked', 'error': {'path': 'installed_workflow', 'message': str(error)}}
