"""The original authorized review-post preset, retaining one public attempt."""
import copy
from pathlib import Path

from . import admission, dk_pr_fix, dk_pr_publish, installed_review
from .installed_workflows import _PublicWorkflowTransport
from .validator_binding import BindingError

ENTRY = 'dk-pr-review-post'
WORKFLOW = dk_pr_publish.REVIEW_POST


def check_inputs(inputs):
    at = 'workflow_reservation'
    settings = admission.fields(inputs['settings'], at + '.settings', (), ('include_summary', 'request_changes'))
    admission.require(all(type(value) is bool for value in settings.values()), at,
                      'review publication settings must retain their declared Boolean values')
    installed_review.check_inputs('dk-pr-review', {**inputs, 'settings': {}})
    preset = dk_pr_publish.PRESETS['review-post']['options']
    required = ('read-feedback', 'review', admission.SIMPLIFIER)
    admission.require(inputs['tasks'] == preset['tasks'] and inputs['reviewers'] == preset['reviewers'] and
        inputs['finalizers'] == preset['finalizers'] and inputs['adapters'] == {
            name: admission.check_adapter(name, admission.BUNDLED_ADAPTERS[name], at) for name in required},
        at, 'review posting must retain its fixed original incoming-review preset')
    admission.require(all(not value or name in ('post_findings', 'approve_pr')
        for name, value in inputs['permissions'].items()), at, 'review posting carries foreign authority')


class ReviewPostTransport(_PublicWorkflowTransport):
    _entry = ENTRY
    _scope_error = 'original review-post scope required'

    def _check_prepared(self, record):
        admission.require(not record['semantic_required'] and not any(record['custom'].values()),
                          'custom', 'the original review-post preset accepts no custom inputs')
        snapshot = dk_pr_fix.prepared_snapshot(record)
        admission.require(dk_pr_publish.select(ENTRY, snapshot['request']['authorizations']) == 'review-post',
                          'request.authorizations', 'original review-post authorization required')
        failure = dk_pr_fix._constraints({'snapshot': snapshot}, 'review', dk_pr_publish.ENTRIES[ENTRY]['skill'])
        if failure:
            raise admission.AdmissionError(*failure)
        self._prepared_projection(record)

    def _prepared_projection(self, record):
        projection = dk_pr_fix.prepared_projection(record)
        options = dk_pr_publish.check_options(ENTRY,
            self.context['request']['inputs'].get('entry_inputs', {}).get('options'))
        chosen = {}
        if options['include_summary']['source'] == 'invocation':
            chosen['include_summary'] = options['include_summary']['value']
        if options['blocking_event']['source'] == 'invocation':
            chosen['request_changes'] = options['blocking_event']['value'] == 'REQUEST_CHANGES'
        projection['inputs']['settings'] = {**projection['inputs']['settings'], **chosen}
        check_inputs(projection['inputs'])
        return projection

    def _outputs(self, result):
        outputs = admission.fields(result.get('outputs'), 'workflow_result.outputs', self.contract.outputs)
        admission.require(all(type(value) is bool for value in outputs.values()) and
            not (outputs['complete'] and outputs['provisional']) and
            (not outputs['clean_review'] or outputs['complete'] and not outputs['provisional']) and
            (not outputs['ready'] or outputs['complete'] and not outputs['provisional']),
            'workflow_result.outputs', 'invalid original review-post completion outputs')
        return outputs


def dispatch(context, engine, *, retained_root=None):
    scope = context['scope']
    admission.require(type(context.get('version')) is int and context['version'] == 1 and
        context['skill'] == scope['skill'] == ENTRY, 'dispatcher.scope', 'original review-post scope required')
    admission.require(callable(getattr(engine, 'read_workflow_result', None)), 'workflow_result_api',
                      'installed review posting requires the pinned workflow-result API')
    install, repository = Path(scope['original_root']), Path(scope['workspace'])
    transport = ReviewPostTransport(context, engine, install=install,
        roots={'repository': repository, dk_pr_fix.INSTALL_ROOT: install}, retained_root=retained_root)
    try:
        original = transport.resume()
        if original is not None:
            return original
        inputs = context['request']['inputs']
        prepared = dk_pr_publish.preflight(ENTRY, request=copy.deepcopy(inputs['request']),
            configuration=copy.deepcopy(inputs['configuration']), deployment=copy.deepcopy(inputs['deployment']),
            invocation=copy.deepcopy(inputs.get('invocation')),
            options=copy.deepcopy(inputs.get('entry_inputs', {}).get('options')),
            repository=repository, transport=transport, install=install)
        if prepared['preflight'] != 'admitted':
            return {'status': prepared['preflight'], 'admission': prepared, 'target_execution': 'not_requested'}
        return transport.execute(prepared)
    except (BindingError, OSError, RuntimeError, AttributeError) as error:
        return {'status': 'blocked', 'error': {'path': 'installed_workflow', 'message': str(error)}}
