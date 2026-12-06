"""Original publication and fork-CI presets through one retained public attempt.

The existing helpers own exact intents, incoming review, independent audience,
leases, permission checks and uncertain effects. This adapter adds no publisher.
"""
import copy
from pathlib import Path

from . import admission, dk_pr_fix, dk_pr_publish
from .installed_workflows import _PublicWorkflowTransport
from .validator_binding import BindingError

ENTRIES = {'dk-pr-publish': dk_pr_publish.PUBLISH, 'dk-ci-approve': dk_pr_publish.CI_APPROVE}
SELECTIONS = ('tasks', 'reviewers', 'adapters')
REVIEW_SELECTIONS = tuple(dk_pr_publish.MERGE_INPUTS[name] for name in SELECTIONS)


def _adapters(names):
    return {name: admission.check_adapter(name, admission.BUNDLED_ADAPTERS[name], 'workflow_reservation')
            for name in names}


def check_inputs(entry, inputs):
    """Revalidate the original selected preset when reopening or restoring it."""
    at = 'workflow_reservation'
    admission.require(entry in ENTRIES, at, 'unsupported publication entry')
    merge = entry == 'dk-pr-publish' and all(name in inputs for name in REVIEW_SELECTIONS)
    selected = 'merge' if merge else 'changes' if entry == 'dk-pr-publish' else 'fork-ci'
    preset = dk_pr_publish.PRESETS[selected]['options']
    names = REVIEW_SELECTIONS if merge else SELECTIONS
    absent = SELECTIONS if merge else REVIEW_SELECTIONS
    admission.require(all(name in inputs for name in names) and not any(name in inputs for name in absent),
                      at, 'publication workflow must retain exactly its selected input layout')
    tasks, reviewers, adapters = (inputs[name] for name in names)
    required = ('prepare-publication',) if selected == 'changes' else ('read-feedback', 'review', admission.SIMPLIFIER)
    admission.require(tasks == preset['tasks'] and reviewers == preset['reviewers'] and
        inputs['finalizers'] == preset['finalizers'] and adapters == _adapters(required),
        at, 'publication workflow must retain its fixed bundled preset')
    allowed = {record['permission'] for record in dk_pr_publish.CAPABILITIES.values()
               if record['entry'] == entry and record['preset'] == selected}
    if merge:
        allowed.add('approve_fork_ci')  # Only the original separately authorized merge bridge.
    permissions = inputs['permissions']
    admission.require(isinstance(permissions, dict) and set(permissions) == set(dk_pr_fix.PERMISSION_INPUTS) and
        all(type(value) is bool and (name in allowed or not value) for name, value in permissions.items()),
        at, 'publication workflow permission belongs to another entry or preset')
    admission.require(isinstance(inputs['accounts'], list) and inputs['resources'] == [] and
        type(inputs['turns']) is int and inputs['turns'] > 0 and isinstance(inputs['limits'], dict) and
        isinstance(inputs['ci'], dict) and inputs['merge_method'] in ('merge', 'squash') and
        inputs['settings'] == {}, at, 'unsupported publication workflow controls')
    return selected


class PublicationTransport(_PublicWorkflowTransport):
    _scope_error = 'publication scope required'

    def __init__(self, context, *args, **kwargs):
        self._entry = context['skill']
        admission.require(self._entry in ENTRIES, 'dispatcher.scope', self._scope_error)
        super().__init__(context, *args, **kwargs)

    def _check_prepared(self, record):
        admission.require(not record['semantic_required'] and not any(record['custom'].values()),
                          'custom', 'installed publication presets accept no custom inputs')
        snapshot = dk_pr_fix.prepared_snapshot(record)
        selected = dk_pr_publish.select(self._entry, snapshot['request']['authorizations'])
        failure = dk_pr_fix._constraints({'snapshot': snapshot}, dk_pr_publish.PRESETS[selected]['mode'],
                                        dk_pr_publish.ENTRIES[self._entry]['skill'])
        if failure:
            raise admission.AdmissionError(*failure)
        self._prepared_projection(record)

    def _prepared_projection(self, record):
        projection = dk_pr_fix.prepared_projection(record)
        selected = dk_pr_publish.select(self._entry, record['original']['authorizations'])
        if selected == 'merge':
            projection['inputs'] = {dk_pr_publish.MERGE_INPUTS.get(key, key): value
                                    for key, value in projection['inputs'].items()}
        admission.require(check_inputs(self._entry, projection['inputs']) == selected,
                          'workflow_reservation', 'original publication preset changed')
        return projection

    def _outputs(self, result):
        outputs = admission.fields(result.get('outputs'), 'workflow_result.outputs', self.contract.outputs)
        admission.require(all(type(outputs[name]) is bool for name in ('complete', 'ready', 'provisional')) and
            not (outputs['complete'] and outputs['provisional']) and
            (not outputs['ready'] or outputs['complete'] and not outputs['provisional']),
            'workflow_result.outputs', 'invalid original publication completion outputs')
        selected = dk_pr_publish.select(self._entry,
            self.context['request']['inputs']['request'].get('authorizations', {}))
        admission.require((outputs['clean_review'] is None if selected == 'changes' else
                           type(outputs['clean_review']) is bool), 'workflow_result.outputs',
                          'clean_review must retain the original selected workflow output')
        return outputs


def dispatch(context, engine, *, retained_root=None):
    entry = context['skill']
    admission.require(type(context.get('version')) is int and context['version'] == 1 and
        entry in ENTRIES and context['scope']['skill'] == entry, 'dispatcher.scope', 'publication scope required')
    admission.require(callable(getattr(engine, 'read_workflow_result', None)), 'workflow_result_api',
                      'installed publication requires the pinned workflow-result API')
    scope = context['scope']
    install, repository = Path(scope['original_root']), Path(scope['workspace'])
    transport = PublicationTransport(context, engine, install=install,
        roots={'repository': repository, dk_pr_fix.INSTALL_ROOT: install}, retained_root=retained_root)
    try:
        original = transport.resume()
        if original is not None:
            return original
        inputs = context['request']['inputs']
        prepared = dk_pr_publish.preflight(entry, request=copy.deepcopy(inputs['request']),
            configuration=copy.deepcopy(inputs['configuration']), deployment=copy.deepcopy(inputs['deployment']),
            invocation=copy.deepcopy(inputs.get('invocation')),
            options=copy.deepcopy(inputs.get('entry_inputs', {}).get('options')),
            repository=repository, transport=transport, install=install)
        if prepared['preflight'] != 'admitted':
            return {'status': prepared['preflight'], 'admission': prepared, 'target_execution': 'not_requested'}
        return transport.execute(prepared)
    except (BindingError, OSError, RuntimeError, AttributeError) as error:
        return {'status': 'blocked', 'error': {'path': 'installed_workflow', 'message': str(error)}}
