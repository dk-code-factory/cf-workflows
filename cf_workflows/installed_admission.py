"""Version-one installed admission ingress preserving each entry's own preset.

This protocol requests admission, not a replacement workflow assignment. It has
no arbitrary workflow/definition/result-coordinate input. Entries without an
installed procedure bridge remain explicitly blocked before validator effects.
"""
import copy
import importlib
import tempfile
from pathlib import Path

from . import admission, dk_pr_fix, entries
from .installed_semantics import SemanticTransport

# Every public entry is accounted for. Values select existing checked-in
# procedures; named functions retain their own option and invocation contracts.
PROCEDURES = {
    'dk-pr-fix': ('dk_pr_fix', False), 'dk-pr-review': ('dk_pr_review', False),
    'dk-ci': ('dk_ci', False), 'dk-pr-decisions': ('decisions', False),
    **{name: ('entries', True) for name in entries.ENTRIES},
    **{name: ('drafting', True) for name in ('dk-pr-description', 'dk-commit-message', 'dk-issue')},
    **{name: ('prose', True) for name in ('dk-plain-english', 'dk-asd-ste100')},
    **{name: ('splitting', True) for name in ('dk-commit-split', 'dk-pr-split')},
    **{name: ('reviewers', True) for name in ('dk-pr-reviewers-run', 'dk-code-simplify')},
    **{name: ('dk_pr_feedback', True) for name in ('dk-pr-feedback-read', 'dk-pr-feedback-address', 'dk-pr-feedback-reply')},
    **{name: ('dk_pr_publish', True) for name in ('dk-pr-publish', 'dk-pr-review-post', 'dk-ci-approve')},
    'dk-pr-iter': ('routing', False),
}


def dispatch(context, engine, *, retained_root=None):
    inputs = admission.fields(context['request']['inputs'], 'inputs',
        ('schema_version', 'kind', 'request', 'deployment', 'configuration'), ('invocation', 'entry_inputs', 'phase'))
    admission.require(type(inputs['schema_version']) is int and inputs['schema_version'] == 1 and
                      inputs['kind'] == 'cf-workflows-admission', 'inputs', 'unsupported installed admission protocol')
    phase = inputs.get('phase', 'admit')
    admission.require(phase in ('inspect', 'admit', 'run'), 'inputs.phase', 'admission protocol accepts inspect, admit or run')
    if phase == 'inspect' and retained_root is None:
        with tempfile.TemporaryDirectory(prefix='cf-workflows-inspection-') as scratch:
            return dispatch(context, engine, retained_root=Path(scratch))
    name = context['skill']
    admission.require(phase != 'run' or name == 'dk-pr-fix', 'inputs.phase',
                      'installed main execution is supported only for dk-pr-fix')
    admission.require(name in PROCEDURES and context['scope']['skill'] == name,
                      'dispatcher.scope', 'unknown or mismatched public entry')
    admission.resolve_request(inputs['request'])
    admission.resolve_deployment(inputs['deployment'])
    if inputs['configuration'] is not None:
        admission.check_configuration(inputs['configuration'])
    entry_inputs = admission.fields(inputs.get('entry_inputs', {}), 'entry_inputs', (), ('options', 'controls'))
    module_name, named = PROCEDURES[name]
    module = importlib.import_module('cf_workflows.' + module_name)
    install, repository = Path(context['scope']['original_root']), Path(context['scope']['workspace'])
    controls = entries.check_controls(name, entry_inputs.get('controls')) if module_name == 'entries' else {}
    admission.require(not entry_inputs.get('controls') or module_name == 'entries', 'entry_inputs.controls',
                      'native controls are declared only by configuration entries')
    if module_name in ('dk_pr_fix', 'dk_pr_review', 'prose'):
        admission.require(not entry_inputs.get('options'), 'entry_inputs.options', 'this entry declares no direct options')
    invocation = copy.deepcopy(inputs.get('invocation'))
    # No on-disk configuration path or model process is accepted from the caller.
    from .installed_plans import PUBLIC_WORKFLOWS, ProspectiveTransport
    if phase == 'run':
        from .installed_workflow import WorkflowTransport
        transport_type = WorkflowTransport
    else:
        transport_type = ProspectiveTransport if phase == 'inspect' and name in PUBLIC_WORKFLOWS else SemanticTransport
    transport = transport_type(context, engine, roots={'repository': repository, dk_pr_fix.INSTALL_ROOT: install},
                                  install=install, controls=controls, inspect_only=phase == 'inspect',
                                  retained_root=retained_root)
    if name == 'dk-pr-iter':
        # Validate the unrouted shared input contract locally. This prepares no
        # routed target and never substitutes caller data for GitHub identities.
        admission.fields(entry_inputs.get('options', {}), 'entry_inputs.options', (), ())
        admission.fields(entry_inputs.get('controls', {}), 'entry_inputs.controls', (), ())
        local = admission.prepare(request=inputs['request'], configuration=inputs['configuration'],
            invocation=invocation, deployment=inputs['deployment'], roles=dk_pr_fix.role_catalog(install),
            roots=transport.roots, read_asset=transport.read_asset)
        if local['preflight'] != 'prepared':
            return {'status': local['preflight'], 'admission': local, 'target_execution': 'not_requested'}
        return {'status': 'blocked', 'error': {'path': 'target.routing',
                'message': 'installed author routing requires its verified GitHub identity procedure'}}
    kwargs = dict(request=copy.deepcopy(inputs['request']), deployment=copy.deepcopy(inputs['deployment']),
                  repository=repository, transport=transport, install=install, invocation=invocation)
    if module_name != 'entries':
        kwargs['configuration'] = copy.deepcopy(inputs['configuration'])
    else:
        # These procedures deliberately treat saved settings as their subject,
        # not as a governing replacement of the entry's fixed preset.
        admission.require(inputs['configuration'] is None, 'configuration',
                          'use the configuration procedure envelope to inspect saved settings')
        kwargs['controls'] = controls
    if 'options' in entry_inputs and module_name not in ('dk_pr_fix', 'dk_pr_review', 'prose'):
        kwargs['options'] = copy.deepcopy(entry_inputs['options'])
    supports_ledger = module_name in ('entries', 'drafting', 'prose', 'splitting', 'decisions', 'dk_pr_fix', 'dk_pr_review')
    ledger = None
    if supports_ledger and phase != 'inspect':
        ledger = transport.deferred_ledger()
        kwargs['ledger'] = ledger
    try:
        result = module.preflight(name, **kwargs) if named else module.preflight(**kwargs)
    finally:
        if ledger is not None:
            ledger.close()
    if phase == 'run' and result['preflight'] == 'admitted':
        return {**transport.execute(result), 'admission': result['admission'], 'target_execution': 'requested'}
    return {'status': result['preflight'], 'admission': result, 'target_execution': 'not_requested'}
