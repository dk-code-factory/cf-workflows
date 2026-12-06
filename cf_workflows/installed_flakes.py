"""Bounded original flakes scan or saved observations through one public attempt."""
import copy
from pathlib import Path

from . import admission, ci_flakes, dk_pr_fix, entries
from .installed_workflows import _PublicWorkflowTransport
from .validator_binding import BindingError

ENTRY = ci_flakes.NAME
WORKFLOW = ci_flakes.WORKFLOW


def check_inputs(inputs):
    admission.fields(inputs, 'workflow_reservation.inputs', ('request', 'options', 'targets', 'turns'))
    options = inputs['options']
    admission.require(isinstance(options, dict) and (not options or set(options) == set(entries.ENTRIES[ENTRY]['options'])),
                      'workflow_reservation.options', 'retain the original complete scan options or saved selection')
    entries.check_options(ENTRY, options)
    admission.require(isinstance(inputs['targets'], list), 'workflow_reservation.targets', 'targets must be an array')
    if inputs['targets']:
        ci_flakes.check_targets(inputs['targets'])
    admission.require(options or not inputs['targets'], 'workflow_reservation.targets',
                      'saved observations take no scan targets')
    admission.require(type(inputs['turns']) is int and inputs['turns'] > 0,
                      'workflow_reservation.turns', 'turns must be a positive integer')


def projection(record, entry_inputs):
    """Exactly the original flakes installed procedure's effect-free projection."""
    selected = ci_flakes.check_selection(entry_inputs.get('selection'))
    targets = ci_flakes.check_targets(entry_inputs.get('targets'))
    options = entry_inputs.get('options')
    admission.require(selected['kind'] != 'saved' or not options and targets is None,
                      'selection', 'saved observations take no scan options or targets')
    checked = entries.check_options(ENTRY, options)
    request = record['original']
    staged = {**({'pr': request['pr']['url']} if request['pr'] else {'repository': request['repository']}),
              'instructions': request['original_instructions'], 'logical_run': request['logical_run']}
    if selected['kind'] == 'saved':
        staged['flakes'] = selected
    reference = 'requests/' + admission.digest(staged) + '.json'
    inputs = {'request': reference,
        'options': {} if selected['kind'] == 'saved' else {key: value['value'] for key, value in checked.items()},
        'targets': [] if targets is None else targets, 'turns': record['options']['turns']['value']}
    check_inputs(inputs)
    return {'inputs': inputs, 'request_document': staged, 'request_reference': reference}


class FlakesTransport(_PublicWorkflowTransport):
    _entry = ENTRY
    _scope_error = 'flakes scope required'

    def _check_prepared(self, record):
        admission.require(not record['semantic_required'] and not any(record['custom'].values()),
                          'custom', 'the original installed flakes preset accepts no custom inputs')
        admission.require(not any(value['effective'] for value in record['effective_permissions'].values()),
                          'permissions', 'flakes grants no write or waiver authority')
        admission.require(record['options']['tasks']['value'] == entries.preset(ENTRY)['tasks'] and
            record['options']['finalizers']['value'] == record['options']['reviewers']['value'] == [],
            'workflow_reservation', 'flakes retains its original single report preset')
        self._prepared_projection(record)

    def _prepared_projection(self, record):
        return projection(record, self.context['request']['inputs'].get('entry_inputs', {}))

    def _outputs(self, result):
        outputs = admission.fields(result.get('outputs'), 'workflow_result.outputs', ('complete', 'result'))
        value = outputs['result']
        admission.require(type(outputs['complete']) is bool and isinstance(value, dict) and
            value.get('status') in ('complete', 'incomplete') and
            outputs['complete'] == (value['status'] == 'complete') and
            value.get('authority') == 'none' and value.get('waives') is False,
            'workflow_result.outputs', 'flakes must retain its original result and grant no waiver')
        if value.get('saved'):
            admission.require(value.get('verified') is False, 'workflow_result.outputs',
                              'saved observations are not fresh verification')
        return outputs


def dispatch(context, engine, *, retained_root=None):
    admission.require(type(context.get('version')) is int and context['version'] == 1 and
        context['skill'] == context['scope']['skill'] == ENTRY, 'dispatcher.scope', 'flakes scope required')
    admission.require(callable(getattr(engine, 'read_workflow_result', None)), 'workflow_result_api',
                      'installed flakes requires the pinned workflow-result API')
    scope = context['scope']
    install, repository = Path(scope['original_root']), Path(scope['workspace'])
    transport = FlakesTransport(context, engine, install=install,
        roots={'repository': repository, dk_pr_fix.INSTALL_ROOT: install}, retained_root=retained_root)
    try:
        original = transport.resume()
        if original is not None:
            return original
        inputs = context['request']['inputs']
        admission.require(inputs['configuration'] is None, 'configuration',
                          'flakes takes its own original options, not governing configuration')
        chosen = inputs.get('entry_inputs', {})
        prepared = ci_flakes.installed_preflight(request=copy.deepcopy(inputs['request']),
            deployment=copy.deepcopy(inputs['deployment']), invocation=copy.deepcopy(inputs.get('invocation')),
            options=copy.deepcopy(chosen.get('options')), targets=copy.deepcopy(chosen.get('targets')),
            selection=copy.deepcopy(chosen.get('selection')), repository=repository, transport=transport, install=install)
        if prepared['preflight'] != 'admitted':
            return {'status': prepared['preflight'], 'admission': prepared, 'target_execution': 'not_requested'}
        return transport.execute(prepared)
    except (BindingError, OSError, RuntimeError, AttributeError) as error:
        return {'status': 'blocked', 'error': {'path': 'installed_workflow', 'message': str(error)}}
