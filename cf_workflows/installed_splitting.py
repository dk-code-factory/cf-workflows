"""The two original splitting presets through one retained public attempt.

Local rewrite authority, owned authors and validation commands are the existing
installed procedure's parameters. Custom policy admission remains a separate hold.
"""
import copy
from pathlib import Path

from . import admission, dk_pr_feedback, dk_pr_fix, splitting
from .installed_workflows import _PublicWorkflowTransport
from .validator_binding import BindingError


def check_settings(entry, chosen):
    """Apply the existing closed option/grant/command contracts to retained settings."""
    allowed = set(splitting.ENTRIES[entry]['options']) - {'policy'}
    admission.fields(chosen, 'workflow_reservation.splitting', (), (*allowed, 'rewrite', 'owners', 'validation_commands'))
    splitting.check_options(entry, {key: value for key, value in chosen.items() if key in allowed})
    if 'rewrite' in chosen:
        splitting._grant(chosen['rewrite'], 'rewrite')
    owners = chosen.get('owners', [])
    admission.require(isinstance(owners, list) and all(isinstance(value, str) and '@' in value and
        value.strip() == value and len(value) <= 256 for value in owners),
        'owners', 'must be an array of author email addresses')
    dk_pr_feedback.check_options('dk-pr-feedback-address', {
        'additional_validation_commands': chosen.get('validation_commands', [])})


def check_inputs(entry, inputs):
    at = 'workflow_reservation'
    adapter = splitting.ENTRIES[entry]['adapter']
    admission.require(inputs['tasks'] == splitting.preset(entry)['tasks'] and
        inputs['finalizers'] == inputs['reviewers'] == [] and
        inputs['adapters'] == {adapter: admission.check_adapter(adapter, admission.BUNDLED_ADAPTERS[adapter], at)},
        at, 'splitting workflow must retain its original assessment and publication stage')
    permissions = inputs['permissions']
    admission.require(isinstance(permissions, dict) and
        set(permissions) == set(splitting.INSTALLED_PERMISSIONS[entry].values()) and
        all(type(value) is bool for value in permissions.values()),
        at, 'splitting workflow accepts only its original publication permissions')
    admission.require(isinstance(inputs['accounts'], list) and inputs['resources'] == [] and
        type(inputs['turns']) is int and inputs['turns'] > 0 and isinstance(inputs['limits'], dict) and
        isinstance(inputs['ci'], dict) and isinstance(inputs['merge_method'], str),
        at, 'invalid splitting workflow controls')
    settings = admission.fields(inputs['settings'], at + '.settings', (), ('splitting',))
    if 'splitting' in settings:
        by_entry = admission.fields(settings['splitting'], at + '.settings.splitting', (), (entry,))
        if entry in by_entry:
            check_settings(entry, by_entry[entry])


class SplittingTransport(_PublicWorkflowTransport):
    def __init__(self, context, *args, **kwargs):
        self._entry = context['skill']
        self._scope_error = 'splitting scope required'
        super().__init__(context, *args, **kwargs)

    def _check_prepared(self, record):
        admission.require(not record['semantic_required'] and not any(record['custom'].values()),
            'custom', 'public splitting policy and supplied-skill admission remain pending')
        failure = dk_pr_fix._constraints({'snapshot': dk_pr_fix.prepared_snapshot(record)},
                                        'fix', splitting.ENTRIES[self._entry]['skill'])
        if failure:
            raise admission.AdmissionError(*failure)
        self._prepared_projection(record)

    def _prepared_projection(self, record):
        projection = dk_pr_fix.prepared_projection(record)
        entry_inputs = self.context['request']['inputs'].get('entry_inputs', {})
        options = splitting.check_options(self._entry, entry_inputs.get('options'))
        chosen = {key: copy.deepcopy(value['value']) for key, value in options.items()
                  if key != 'policy' and value['source'] == 'invocation'}
        for key in ('rewrite', 'owners', 'validation_commands'):
            if entry_inputs.get(key):
                chosen[key] = copy.deepcopy(entry_inputs[key])
        check_settings(self._entry, chosen)
        if chosen:
            projection['inputs']['settings'] = {**projection['inputs']['settings'], 'splitting': {self._entry: chosen}}
        effective = record['effective_permissions']
        projection['inputs']['permissions'] = {setting: effective[action]['effective']
            for action, setting in splitting.INSTALLED_PERMISSIONS[self._entry].items()}
        check_inputs(self._entry, projection['inputs'])
        return projection

    def _outputs(self, result):
        outputs = admission.fields(result.get('outputs'), 'workflow_result.outputs', self.contract.outputs)
        admission.require(all(type(value) is bool for value in outputs.values()) and
            not (outputs['complete'] and outputs['provisional']) and
            (not outputs['ready'] or outputs['complete'] and not outputs['provisional']),
            'workflow_result.outputs', 'invalid splitting completion and readiness outputs')
        return outputs


def dispatch(context, engine, *, retained_root=None):
    entry = context['skill']
    admission.require(type(context.get('version')) is int and context['version'] == 1 and
        entry in splitting.ENTRIES and context['scope']['skill'] == entry,
        'dispatcher.scope', 'splitting scope required')
    admission.require(callable(getattr(engine, 'read_workflow_result', None)), 'workflow_result_api',
                      'installed splitting requires the pinned workflow-result API')
    scope = context['scope']
    install, repository = Path(scope['original_root']), Path(scope['workspace'])
    transport = SplittingTransport(context, engine, install=install,
        roots={'repository': repository, dk_pr_fix.INSTALL_ROOT: install}, retained_root=retained_root)
    try:
        original = transport.resume()
        if original is not None:
            return original
        inputs = context['request']['inputs']
        entry_inputs = inputs.get('entry_inputs', {})
        prepared = splitting.installed(entry, request=copy.deepcopy(inputs['request']),
            configuration=copy.deepcopy(inputs['configuration']), deployment=copy.deepcopy(inputs['deployment']),
            invocation=copy.deepcopy(inputs.get('invocation')), options=copy.deepcopy(entry_inputs.get('options')),
            rewrite=copy.deepcopy(entry_inputs.get('rewrite')), owners=copy.deepcopy(entry_inputs.get('owners', [])),
            validation_commands=copy.deepcopy(entry_inputs.get('validation_commands', [])),
            repository=repository, transport=transport, install=install)
        if prepared['preflight'] != 'admitted':
            return {'status': prepared['preflight'], 'admission': prepared, 'target_execution': 'not_requested'}
        return transport.execute(prepared)
    except (BindingError, OSError, RuntimeError, AttributeError) as error:
        return {'status': 'blocked', 'error': {'path': 'installed_workflow', 'message': str(error)}}
