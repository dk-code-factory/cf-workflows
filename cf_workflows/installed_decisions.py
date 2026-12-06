"""The existing decisions preset through one retained public workflow attempt.

Uses the shared captured-workflow lifecycle. Scripted port evidence establishes
the adapter contract; native judgment and released-host qualification are separate.
"""
import copy
from pathlib import Path

from . import admission, decisions, dk_pr_fix
from .installed_workflows import _PublicWorkflowTransport
from .validator_binding import BindingError

ENTRY = 'dk-pr-decisions'
WORKFLOW = decisions.ENTRY


def check_inputs(inputs):
    """Validate the fixed preset again when reading an original or restored attempt."""
    at = 'workflow_reservation'
    admission.require(inputs['tasks'] == decisions.PRESET['tasks'] and
        inputs['finalizers'] == inputs['reviewers'] == [] and
        inputs['adapters'] == {decisions.ADAPTER: admission.check_adapter(decisions.ADAPTER,
            admission.BUNDLED_ADAPTERS[decisions.ADAPTER], at)},
        at, 'decisions workflow must retain its single bundled reconciliation and publication stage')
    permissions = inputs['permissions']
    admission.require(isinstance(permissions, dict) and set(permissions) == set(dk_pr_fix.PERMISSION_INPUTS) and
        all(type(value) is bool and (name == 'edit_pr' or not value) for name, value in permissions.items()),
        at, 'decisions workflow accepts only its existing edit_pr permission')
    admission.require(isinstance(inputs['accounts'], list) and inputs['resources'] == [] and
        type(inputs['turns']) is int and inputs['turns'] > 0 and
        isinstance(inputs['limits'], dict) and isinstance(inputs['ci'], dict) and
        isinstance(inputs['merge_method'], str), at, 'invalid decisions workflow controls')
    settings = admission.fields(inputs['settings'], at + '.settings', (), ('decisions',))
    if 'decisions' in settings:
        chosen = admission.fields(settings['decisions'], at + '.settings.decisions', (),
                                  ('section_heading', 'language_review_passes'))
        decisions.check_options(chosen)


class DecisionsTransport(_PublicWorkflowTransport):
    _entry = ENTRY
    _scope_error = 'decisions scope required'

    def _check_prepared(self, record):
        admission.require(not record['semantic_required'] and not any(record['custom'].values()),
                          'custom', 'the installed decisions preset accepts no custom inputs')
        snapshot = dk_pr_fix.prepared_snapshot(record)
        failure = dk_pr_fix._constraints({'snapshot': snapshot}, 'fix', decisions.SKILL)
        if failure:
            raise admission.AdmissionError(*failure)
        self._prepared_projection(record)

    def _prepared_projection(self, record):
        projection = dk_pr_fix.prepared_projection(record)
        options = decisions.check_options(self.context['request']['inputs'].get('entry_inputs', {}).get('options'))
        chosen = {key: value['value'] for key, value in options.items()
                  if value['source'] == 'invocation' and key != 'reconciliation_prompt'}
        if chosen:
            projection['inputs']['settings'] = {**projection['inputs']['settings'], 'decisions': chosen}
        check_inputs(projection['inputs'])
        return projection

    def _outputs(self, result):
        outputs = admission.fields(result.get('outputs'), 'workflow_result.outputs', self.contract.outputs)
        admission.require(all(type(value) is bool for value in outputs.values()) and
            not (outputs['complete'] and outputs['provisional']) and
            (not outputs['ready'] or outputs['complete'] and not outputs['provisional']),
            'workflow_result.outputs', 'invalid decisions completion and readiness outputs')
        return outputs


def dispatch(context, engine, *, retained_root=None):
    admission.require(type(context.get('version')) is int and context['version'] == 1 and
        context['skill'] == context['scope']['skill'] == ENTRY, 'dispatcher.scope', 'decisions scope required')
    admission.require(callable(getattr(engine, 'read_workflow_result', None)), 'workflow_result_api',
                      'installed decisions requires the pinned workflow-result API')
    scope = context['scope']
    install, repository = Path(scope['original_root']), Path(scope['workspace'])
    transport = DecisionsTransport(context, engine, install=install,
        roots={'repository': repository, dk_pr_fix.INSTALL_ROOT: install}, retained_root=retained_root)
    try:
        original = transport.resume()
        if original is not None:
            return original
        inputs = context['request']['inputs']
        prepared = decisions.installed(request=copy.deepcopy(inputs['request']),
            configuration=copy.deepcopy(inputs['configuration']), deployment=copy.deepcopy(inputs['deployment']),
            invocation=copy.deepcopy(inputs.get('invocation')),
            options=copy.deepcopy(inputs.get('entry_inputs', {}).get('options')),
            repository=repository, transport=transport, install=install)
        if prepared['preflight'] != 'admitted':
            return {'status': prepared['preflight'], 'admission': prepared, 'target_execution': 'not_requested'}
        return transport.execute(prepared)
    except (BindingError, OSError, RuntimeError, AttributeError) as error:
        return {'status': 'blocked', 'error': {'path': 'installed_workflow', 'message': str(error)}}
