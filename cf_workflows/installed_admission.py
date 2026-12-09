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
        ('schema_version', 'kind', 'request', 'deployment', 'configuration'), ('invocation', 'entry_inputs', 'phase', 'component_controls'))
    admission.require(type(inputs['schema_version']) is int and inputs['schema_version'] == 1 and
                      inputs['kind'] == 'cf-workflows-admission', 'inputs', 'unsupported installed admission protocol')
    phase = inputs.get('phase', 'admit')
    admission.require(phase in ('inspect', 'admit', 'run'), 'inputs.phase', 'expected inspect, admit or run')
    if phase == 'inspect' and retained_root is None:
        with tempfile.TemporaryDirectory(prefix='cf-workflows-inspection-') as scratch:
            return dispatch(context, engine, retained_root=Path(scratch))
    name = context['skill']
    admission.require(name in PROCEDURES and context['scope']['skill'] == name,
                      'dispatcher.scope', 'unknown or mismatched public entry')
    if 'component_controls' in inputs:
        admission.require(type(inputs['component_controls']) is bool and phase == 'inspect' and
            name == 'dk-pr-feedback-read', 'inputs.component_controls',
            'baseline component controls are an inspect-only dk-pr-feedback-read option')
    admission.resolve_request(inputs['request'])
    admission.require('assignment_contract' not in inputs['request'] or name == 'dk-pr-fix',
                      'inputs.request.assignment_contract', 'assignment contracts are declared only by dk-pr-fix')
    admission.resolve_deployment(inputs['deployment'])
    if inputs['configuration'] is not None:
        admission.check_configuration(inputs['configuration'])
    approver_fields = ('head', 'override') if name == 'dk-pr-approvers' else ()
    split_fields = ('rewrite', 'owners', 'validation_commands') if name in ('dk-commit-split', 'dk-pr-split') else ()
    issue = name in ('dk-issue-alternatives', 'dk-alternatives-review', 'dk-pr-alternatives', 'dk-pr-review-alternatives')
    issue_fields = ('requirements', 'route') if issue else ()
    drafting_issue_fields = ('metadata', 'issue') if name == 'dk-issue' and 'repository' in inputs['request'] else ()
    flakes_fields = ('targets', 'selection') if name == 'dk-ci-flakes' else ()
    entry_inputs = admission.fields(inputs.get('entry_inputs', {}), 'entry_inputs', (), ('options', 'controls', *split_fields, *issue_fields, *drafting_issue_fields, *flakes_fields, *approver_fields))
    admission.require(phase == 'run' or not any(key in entry_inputs for key in flakes_fields),
        'entry_inputs', 'flakes selections belong to the execution procedure')
    admission.require(phase == 'run' or not any(key in entry_inputs for key in approver_fields),
        'entry_inputs', 'exact approver head and override belong to its execution procedure')
    admission.require(phase == 'run' or not any(key in entry_inputs for key in split_fields),
        'entry_inputs', 'local splitting parameters belong to the execution procedure')
    module_name, named = PROCEDURES[name]
    module = importlib.import_module('cf_workflows.' + module_name)
    install, repository = Path(context['scope']['original_root']), Path(context['scope']['workspace'])
    controls = entries.check_controls(name, entry_inputs.get('controls')) if module_name == 'entries' else {}
    admission.require(not entry_inputs.get('controls') or module_name == 'entries', 'entry_inputs.controls',
                      'native controls are declared only by configuration entries')
    if module_name in ('dk_pr_fix', 'dk_pr_review', 'prose'):
        admission.require(not entry_inputs.get('options'), 'entry_inputs.options', 'this entry declares no direct options')
    invocation = copy.deepcopy(inputs.get('invocation'))
    if phase == 'admit':
        from . import installed_current_selected_workflow
        if installed_current_selected_workflow.applicable(context):
            return installed_current_selected_workflow.dispatch(context, engine, retained_root=retained_root)
    if phase == 'run':
        if name == 'dk-pr-approvers':
            from . import installed_approvers
            return installed_approvers.dispatch(context, engine, retained_root=retained_root)
        if name == 'dk-pr-review-post':
            from . import installed_review_post
            return installed_review_post.dispatch(context, engine, retained_root=retained_root)
        if name in ('dk-pr-review', 'dk-code-simplify', 'dk-pr-reviewers-run'):
            from . import installed_review
            return installed_review.dispatch(context, engine, retained_root=retained_root)
        if name == 'dk-pr-description':
            from . import installed_description
            return installed_description.dispatch(context, engine, retained_root=retained_root)
        if name == 'dk-ci-flakes':
            from . import installed_flakes
            return installed_flakes.dispatch(context, engine, retained_root=retained_root)
        if name in ('dk-pr-publish', 'dk-ci-approve'):
            from . import installed_publication
            return installed_publication.dispatch(context, engine, retained_root=retained_root)
        if name == 'dk-pr-decisions':
            from . import installed_decisions
            return installed_decisions.dispatch(context, engine, retained_root=retained_root)
        if name in ('dk-plain-english', 'dk-asd-ste100'):
            from . import installed_prose
            return installed_prose.dispatch(context, engine, retained_root=retained_root)
        if name in ('dk-commit-split', 'dk-pr-split'):
            from . import installed_splitting
            return installed_splitting.dispatch(context, engine, retained_root=retained_root)
        admission.require(name in ('dk-pr-feedback-read', 'dk-pr-feedback-address', 'dk-pr-feedback-reply', 'dk-pr-fix', 'dk-ci', 'dk-commit-message', 'dk-issue', 'dk-issue-alternatives', 'dk-alternatives-review', 'dk-pr-alternatives', 'dk-pr-review-alternatives'), 'target.procedure',
                          'installed workflow execution supports only dk-pr-feedback-read, dk-pr-feedback-address, dk-pr-feedback-reply, dk-pr-fix, dk-ci and repository dk-commit-message')
        from . import installed_workflows
        return installed_workflows.dispatch(context, engine, retained_root=retained_root)
    admission.require(not set(entry_inputs) & {'requirements', 'route'}, 'entry_inputs',
        'issue execution inputs are supported only by the original run path')
    # No on-disk configuration path or model process is accepted from the caller.
    from .installed_plans import PUBLIC_WORKFLOWS, ProspectiveTransport
    repository_drafting = name in ('dk-commit-message', 'dk-issue') and 'repository' in inputs['request']
    transport_type = (ProspectiveTransport if phase == 'inspect' and name in PUBLIC_WORKFLOWS and
                      (name != 'dk-issue' or 'repository' in inputs['request']) else SemanticTransport)
    if repository_drafting and phase == 'admit':
        from .installed_workflows import RepositoryDraftingTransport
        from .installed_repository_issue import Transport as RepositoryIssueDraftingTransport
        transport_type = RepositoryIssueDraftingTransport if name == 'dk-issue' else RepositoryDraftingTransport
    transport = transport_type(context, engine, roots={'repository': repository, dk_pr_fix.INSTALL_ROOT: install},
                                  install=install, controls=controls, inspect_only=phase == 'inspect',
                                  retained_root=retained_root,
                                  **({'component_controls': inputs['component_controls']}
                                     if 'component_controls' in inputs else {}))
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
    for key in drafting_issue_fields:
        if key in entry_inputs:
            kwargs[key] = copy.deepcopy(entry_inputs[key])
    supports_ledger = module_name in ('entries', 'drafting', 'dk_pr_fix', 'dk_pr_review')
    ledger = None
    if supports_ledger and phase != 'inspect':
        ledger = transport.deferred_ledger()
        kwargs['ledger'] = ledger
    try:
        if module_name == 'prose':
            result = module.installed_preflight(name, **kwargs)
        elif module_name == 'splitting':
            result = module.installed(name, **kwargs)
        elif module_name == 'decisions':
            result = module.installed(**kwargs)
        else:
            result = (module.installed(name, **kwargs) if repository_drafting else
                      module.preflight(name, **kwargs) if named else module.preflight(**kwargs))
    finally:
        if ledger is not None:
            ledger.close()
    return {'status': result['preflight'], 'admission': result, 'target_execution': 'not_requested'}
