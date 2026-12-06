"""Original review presets through the captured public workflow lifecycle."""
import copy
from pathlib import Path

from . import admission, dk_pr_fix, dk_pr_review, reviewers
from .installed_workflows import _PublicWorkflowTransport
from .validator_binding import BindingError

WORKFLOWS = {'dk-pr-review': dk_pr_review.ENTRY,
             **{name: entry['entry'] for name, entry in reviewers.ENTRIES.items()}}
SHARED = ('request', 'tasks', 'finalizers', 'reviewers', 'adapters', 'limits', 'permissions',
          'ci', 'merge_method', 'accounts', 'settings', 'resources', 'turns')


def check_inputs(entry, inputs):
    """Recheck each original wrapper's closed shape before lookup or restore."""
    at = 'workflow_reservation'
    permissions = inputs['permissions']
    allowed = dk_pr_fix.REVIEW_ACTIONS if entry == 'dk-pr-review' else ()
    admission.require(isinstance(permissions, dict) and set(permissions) == set(dk_pr_fix.PERMISSION_INPUTS) and
        all(type(value) is bool and (name in allowed or not value) for name, value in permissions.items()),
        at, 'review preset carries foreign permission authority')
    admission.require(isinstance(inputs['accounts'], list) and inputs['resources'] == [] and
        type(inputs['turns']) is int and inputs['turns'] > 0 and isinstance(inputs['limits'], dict) and
        isinstance(inputs['ci'], dict) and isinstance(inputs['merge_method'], str) and inputs['settings'] == {},
        at, 'invalid fixed review controls')
    adapters = inputs['adapters']
    admission.require(isinstance(adapters, dict) and all(name in admission.BUNDLED_ADAPTERS and
        value == admission.check_adapter(name, admission.BUNDLED_ADAPTERS[name], at) and
        not value['writes'] and value['kind'] in ('inspection', 'review')
        for name, value in adapters.items()), at, 'review preset requires its original read-only bundled adapters')
    if entry == 'dk-pr-review':
        admission.require(inputs['tasks'] == dk_pr_review.DEFAULTS['tasks'] and inputs['finalizers'] == [],
                          at, 'incoming review retains read-feedback and its reviewer stage')
    elif entry == 'dk-code-simplify':
        admission.require(inputs['simplifier'] in admission.SIMPLIFIERS,
                          at, 'simplification requires an original bundled simplifier')
    if entry != 'dk-code-simplify':
        admission.require(isinstance(inputs['reviewers'], list), at, 'reviewers must be ordered selections')
        for item in inputs['reviewers']:
            for selected in item if isinstance(item, list) else [item]:
                selection = admission.selection(selected, at)
                admission.require(selection['task'] in adapters and
                    adapters[selection['task']]['kind'] == 'review', at, 'reviewer selection differs')


class ReviewTransport(_PublicWorkflowTransport):
    _scope_error = 'original review preset scope required'

    def __init__(self, context, *args, **kwargs):
        self._entry = context['skill']
        admission.require(self._entry in WORKFLOWS, 'dispatcher.scope', self._scope_error)
        super().__init__(context, *args, **kwargs)

    def _check_prepared(self, record):
        admission.require(not record['semantic_required'], 'custom',
                          'custom review inputs require their original semantic acceptance before execution')
        failure = dk_pr_fix._constraints({'snapshot': dk_pr_fix.prepared_snapshot(record)},
                                        'review', 'cf-workflows:' + self._entry)
        if failure:
            raise admission.AdmissionError(*failure)
        self._prepared_projection(record)

    def _prepared_projection(self, record):
        projection = dk_pr_fix.prepared_projection(record)
        if self._entry in reviewers.ENTRIES:
            inputs = projection['inputs']
            if self._entry == 'dk-code-simplify':
                [stage] = inputs['tasks']
                [inputs['simplifier']] = stage['reviewers']
            projection['inputs'] = {key: inputs[key] for key in reviewers.INPUTS[self._entry]}
        check_inputs(self._entry, projection['inputs'])
        return projection

    def _outputs(self, result):
        outputs = admission.fields(result.get('outputs'), 'workflow_result.outputs', self.contract.outputs)
        admission.require(all(type(value) is bool for value in outputs.values()) and
            not (outputs['complete'] and outputs['provisional']) and
            (not outputs['clean_review'] or outputs['complete'] and not outputs['provisional']) and
            (not outputs['ready'] or outputs['complete'] and not outputs['provisional']),
            'workflow_result.outputs', 'invalid original review completion outputs')
        if self._entry in reviewers.ENTRIES:
            admission.require(not outputs['ready'] and
                (self._entry != 'dk-code-simplify' or not outputs['clean_review']),
                'workflow_result.outputs', 'read-only reviewer entry cannot confer readiness or ordinary simplifier coverage')
        return outputs


def dispatch(context, engine, *, retained_root=None):
    entry, scope = context['skill'], context['scope']
    admission.require(type(context.get('version')) is int and context['version'] == 1 and
        entry == scope['skill'] and entry in WORKFLOWS, 'dispatcher.scope', 'original review preset scope required')
    admission.require(callable(getattr(engine, 'read_workflow_result', None)), 'workflow_result_api',
                      'installed review requires the pinned workflow-result API')
    install, repository = Path(scope['original_root']), Path(scope['workspace'])
    transport = ReviewTransport(context, engine, install=install,
        roots={'repository': repository, dk_pr_fix.INSTALL_ROOT: install}, retained_root=retained_root)
    try:
        original = transport.resume()
        if original is not None:
            return original
        inputs = context['request']['inputs']
        arguments = {'request': copy.deepcopy(inputs['request']),
            'configuration': copy.deepcopy(inputs['configuration']), 'deployment': copy.deepcopy(inputs['deployment']),
            'invocation': copy.deepcopy(inputs.get('invocation')), 'repository': repository,
            'transport': transport, 'install': install}
        prepared = (dk_pr_review.preflight(**arguments, custom=False) if entry == 'dk-pr-review' else
            reviewers.preflight(entry, **arguments,
                options=copy.deepcopy(inputs.get('entry_inputs', {}).get('options'))))
        if prepared['preflight'] != 'admitted':
            return {'status': prepared['preflight'], 'admission': prepared, 'target_execution': 'not_requested'}
        return transport.execute(prepared)
    except (BindingError, OSError, RuntimeError, AttributeError) as error:
        return {'status': 'blocked', 'error': {'path': 'installed_workflow', 'message': str(error)}}
