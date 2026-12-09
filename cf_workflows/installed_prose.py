"""Fixed public prose presets through their original captured workflow attempt."""
import copy
from pathlib import Path

from . import admission, dk_pr_fix, prose
from .installed_workflows import _PublicWorkflowTransport
from .workflow_dispatch import WorkflowEntry, dispatch as dispatch_workflow


def check_inputs(entry, inputs):
    """Keep restored prose requests on their original local-only finalizer."""
    at = 'workflow_reservation'
    admission.require(entry in prose.ENTRIES, at, 'unknown prose workflow')
    adapter = prose.ENTRIES[entry]['adapter']
    admission.require(inputs['tasks'] == inputs['reviewers'] == [] and inputs['finalizers'] == [adapter] and
        inputs['adapters'] == {adapter: admission.check_adapter(adapter, admission.BUNDLED_ADAPTERS[adapter], at)},
        at, 'prose workflow must retain exactly its bundled finalizer')
    permissions = inputs['permissions']
    admission.require(isinstance(permissions, dict) and set(permissions) == set(dk_pr_fix.PERMISSION_INPUTS) and
        all(type(value) is bool and not value for value in permissions.values()),
        at, 'prose workflow grants no remote permissions')
    admission.require(isinstance(inputs['accounts'], list) and inputs['resources'] == [] and
        inputs['settings'] == {} and type(inputs['turns']) is int and inputs['turns'] > 0 and
        isinstance(inputs['limits'], dict) and isinstance(inputs['ci'], dict) and
        isinstance(inputs['merge_method'], str), at, 'invalid fixed prose workflow controls')


class ProseTransport(_PublicWorkflowTransport):
    def __init__(self, context, *args, **kwargs):
        self._entry = context['skill']
        self._scope_error = 'prose scope required'
        super().__init__(context, *args, **kwargs)

    def _check_prepared(self, record):
        admission.require(not record['semantic_required'] and not any(record['custom'].values()),
                          'custom', 'the installed prose presets accept no custom inputs')
        failure = dk_pr_fix._constraints({'snapshot': dk_pr_fix.prepared_snapshot(record)},
                                        'fix', prose.ENTRIES[self._entry]['skill'])
        if failure:
            raise admission.AdmissionError(*failure)
        check_inputs(self._entry, dk_pr_fix.prepared_projection(record)['inputs'])

    def _outputs(self, result):
        outputs = admission.fields(result.get('outputs'), 'workflow_result.outputs', self.contract.outputs)
        admission.require(all(type(value) is bool for value in outputs.values()) and
            not (outputs['complete'] and outputs['provisional']) and
            (not outputs['ready'] or outputs['complete'] and not outputs['provisional']),
            'workflow_result.outputs', 'invalid prose completion and readiness outputs')
        return outputs


def _prepare(entry, inputs, *, repository, transport, install):
    prepared = prose.installed_preflight(
        entry,
        request=copy.deepcopy(inputs['request']),
        configuration=copy.deepcopy(inputs['configuration']),
        deployment=copy.deepcopy(inputs['deployment']),
        invocation=copy.deepcopy(inputs.get('invocation')),
        repository=repository,
        transport=transport,
        install=install)
    return prepared

_SPEC = WorkflowEntry(
    tuple(prose.ENTRIES),
    lambda *args, **kwargs: ProseTransport(*args, **kwargs),
    _prepare,
    'prose',
)


def dispatch(context, engine, *, retained_root=None):
    return dispatch_workflow(context, engine, _SPEC, retained_root=retained_root)
