"""Original read-only approver selection through one retained public workflow."""
import copy
import hashlib
from pathlib import Path

from . import admission, approvers, dk_pr_fix
from .installed_workflows import _PublicWorkflowTransport
from .validator_binding import BindingError

ENTRY = 'dk-pr-approvers'
WORKFLOW = approvers.WORKFLOW


def check_inputs(inputs):
    admission.require(isinstance(inputs['head'], str) and approvers.SHA.fullmatch(inputs['head']) and
        type(inputs['turns']) is int and inputs['turns'] > 0, 'workflow_reservation',
        'approvers require the original exact published head and positive turn limit')
    if inputs['override'] != {}:
        approvers.check_override(inputs['override'])


class ApproversTransport(_PublicWorkflowTransport):
    _entry = ENTRY
    _scope_error = 'original approver selection scope required'

    def _check_prepared(self, record):
        admission.require(not record['semantic_required'] and not any(record['custom'].values()) and
            not record['original']['authorizations'] and
            not any(value['effective'] for value in record['effective_permissions'].values()) and
            len(record['tasks']) == 1 and record['tasks'][0]['adapter'] == 'discover-approvers' and
            record['tasks'][0]['kind'] == 'inspection' and not record['tasks'][0]['writes'] and
            [stage['kind'] for stage in record['stages']] == ['tasks'],
            'workflow_reservation', 'approvers retain their single original read-only selection procedure')
        self._prepared_projection(record)

    def _prepared_projection(self, record):
        projection = dk_pr_fix.prepared_projection(record)
        staged = projection['request_document']
        staged.pop('authorizations')
        reference = 'requests/' + hashlib.sha256(admission.canonical(staged)).hexdigest() + '.json'
        selected = self.context['request']['inputs']['entry_inputs']
        override = approvers.check_override(selected.get('override'))
        projection.update(request_reference=reference, inputs={'request': reference,
            'head': selected['head'], 'override': {} if override is None else override,
            'turns': record['options']['turns']['value']})
        check_inputs(projection['inputs'])
        return projection

    def lookup(self, workflow):
        # Resume supplies its validated original capture without preparing the
        # current installation. Result identity is checked against that capture.
        self.workflow = copy.deepcopy(workflow)
        return super().lookup(workflow)

    def _outputs(self, result):
        outputs = admission.fields(result.get('outputs'), 'workflow_result.outputs', self.contract.outputs)
        selected = admission.fields(outputs['selection'], 'workflow_result.selection',
            ('status', 'complete', 'pr', 'head', 'authority', 'requested', 'source',
             'reviewers', 'team_reviewers', 'reasons', 'evidence', 'blockers'), ('evidence_refs',))
        inputs = self.workflow['intent']['inputs']
        original = self.context['request']['inputs']['request']
        admission.require(type(outputs['complete']) is bool and type(selected['complete']) is bool and
            outputs['complete'] == selected['complete'] and
            selected['status'] == ('complete' if selected['complete'] else 'incomplete') and
            selected['pr'] == admission.pr_identity(original['pr'], 'request.pr')['url'] and
            selected['head'] == inputs['head'] and selected['authority'] == 'none' and
            selected['requested'] is False and selected['source'] in ('override', 'automatic') and
            isinstance(selected['reasons'], list) and isinstance(selected['evidence'], dict) and
            isinstance(selected['blockers'], list) and
            all(isinstance(value, str) for value in selected['blockers']) and
            isinstance(selected.get('evidence_refs', []), list) and
            all(isinstance(value, str) for value in selected.get('evidence_refs', [])),
            'workflow_result.selection', 'original approver selection identity or no-authority result differs')
        recipients = approvers.check_override({key: selected[key] for key in ('reviewers', 'team_reviewers')})
        admission.require((selected['source'] == 'automatic' and inputs['override'] == {}) or
            (selected['source'] == 'override' and selected['complete'] and recipients == inputs['override'] and
             selected['reasons'] == selected['blockers'] == [] and selected['evidence'] == {}),
            'workflow_result.selection', 'explicit recipient override or original discovery branch changed')
        return outputs


def dispatch(context, engine, *, retained_root=None):
    scope = context['scope']
    admission.require(type(context.get('version')) is int and context['version'] == 1 and
        context['skill'] == scope['skill'] == ENTRY, 'dispatcher.scope', 'original approver selection scope required')
    admission.require(callable(getattr(engine, 'read_workflow_result', None)), 'workflow_result_api',
                      'installed approvers require the pinned workflow-result API')
    inputs = context['request']['inputs']
    selected = admission.fields(inputs.get('entry_inputs', {}), 'entry_inputs', ('head',), ('override',))
    admission.require(isinstance(selected['head'], str) and approvers.SHA.fullmatch(selected['head']),
                      'entry_inputs.head', 'approvers require the exact requested published head')
    approvers.check_override(selected.get('override'))
    install, repository = Path(scope['original_root']), Path(scope['workspace'])
    transport = ApproversTransport(context, engine, install=install,
        roots={'repository': repository, dk_pr_fix.INSTALL_ROOT: install}, retained_root=retained_root)
    try:
        original = transport.resume()
        if original is not None:
            return original
        admission.require(inputs['configuration'] is None, 'configuration',
                          'the original approver procedure accepts no configuration document')
        prepared = approvers.installed_preflight(request=copy.deepcopy(inputs['request']), head=selected['head'],
            override=copy.deepcopy(selected.get('override')), deployment=copy.deepcopy(inputs['deployment']),
            invocation=copy.deepcopy(inputs.get('invocation')), repository=repository,
            transport=transport, install=install)
        if prepared['preflight'] != 'admitted':
            return {'status': prepared['preflight'], 'admission': prepared, 'target_execution': 'not_requested'}
        return transport.execute(prepared)
    except (BindingError, OSError, RuntimeError, AttributeError) as error:
        return {'status': 'blocked', 'error': {'path': 'installed_workflow', 'message': str(error)}}
