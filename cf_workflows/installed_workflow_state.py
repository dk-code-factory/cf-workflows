"""Pure validation of the one installed public workflow reservation.

No state traversal, transport, engine operation or writer belongs here.
"""
import hashlib
from pathlib import Path
import re
from types import MappingProxyType
from typing import NamedTuple

from . import admission, dk_pr_feedback, installed_plans, package

ENTRY = 'dk-pr-feedback-read'
WORKFLOW = 'workflows/feedback-read.yml'


class _Contract(NamedTuple):
    entry: str
    workflow: str
    required_inputs: tuple
    optional_inputs: tuple
    outputs: tuple


PR_ALTERNATIVES = MappingProxyType({'dk-issue-alternatives':'workflows/issue-alternatives.yml',
    'dk-pr-alternatives':'workflows/pr-alternatives.yml',
    'dk-alternatives-review':'workflows/alternatives-review.yml',
    'dk-pr-review-alternatives':'workflows/pr-review-alternatives.yml'})


_CONTRACTS = MappingProxyType({
    'dk-pr-approvers': _Contract('dk-pr-approvers', 'workflows/approvers.yml',
        ('request', 'head', 'override', 'turns'), (), ('complete', 'selection')),
    'dk-pr-review-post': _Contract('dk-pr-review-post', 'workflows/review-post.yml',
        ('request', 'tasks', 'finalizers', 'reviewers', 'adapters', 'limits', 'permissions',
         'ci', 'merge_method', 'accounts', 'settings', 'resources', 'turns'),
        (), ('complete', 'clean_review', 'ready', 'provisional')),
    **{entry: _Contract(entry, workflow, inputs, (), ('complete', 'clean_review', 'ready', 'provisional'))
       for entry, workflow, inputs in (
           ('dk-pr-review', 'workflows/review.yml',
            ('request', 'tasks', 'finalizers', 'reviewers', 'adapters', 'limits', 'permissions',
             'ci', 'merge_method', 'accounts', 'settings', 'resources', 'turns')),
           ('dk-pr-reviewers-run', 'workflows/reviewers-run.yml',
            ('request', 'reviewers', 'adapters', 'limits', 'permissions', 'ci', 'merge_method',
             'accounts', 'settings', 'resources', 'turns')),
           ('dk-code-simplify', 'workflows/code-simplify.yml',
            ('request', 'simplifier', 'adapters', 'limits', 'permissions', 'ci', 'merge_method',
             'accounts', 'settings', 'resources', 'turns')))},
    **{entry:_Contract(entry, workflow,
        ('request','tasks','finalizers','reviewers','adapters','limits','permissions','ci',
         'merge_method','accounts','settings','resources','turns'), (),
        ('complete','ready','provisional')) for entry,workflow in PR_ALTERNATIVES.items()},
    ENTRY: _Contract(ENTRY, WORKFLOW, dk_pr_feedback.INPUTS, (), ('complete', 'provisional')),
    'dk-pr-feedback-address': _Contract('dk-pr-feedback-address', 'workflows/feedback-address.yml',
        dk_pr_feedback.INPUTS + ('validation_commands',), (), ('complete', 'provisional')),
    'dk-pr-feedback-reply': _Contract('dk-pr-feedback-reply', 'workflows/feedback-reply.yml',
        dk_pr_feedback.INPUTS, (), ('complete', 'provisional')),
    'dk-ci': _Contract('dk-ci', 'workflows/ci.yml',
        ('request', 'tasks', 'finalizers', 'reviewers', 'adapters', 'limits', 'permissions',
         'ci', 'merge_method', 'accounts', 'settings', 'resources', 'turns'),
        (), ('complete', 'ready', 'provisional')),
    'dk-commit-message': _Contract('dk-commit-message', 'workflows/commit-message.yml',
        ('request', 'tasks', 'finalizers', 'reviewers', 'adapters', 'limits', 'permissions',
         'ci', 'merge_method', 'accounts', 'settings', 'resources', 'turns'),
        (), ('complete', 'ready', 'provisional', 'repository_drafting')),
    'dk-issue': _Contract('dk-issue', 'workflows/issue.yml',
        ('request', 'tasks', 'finalizers', 'reviewers', 'adapters', 'limits', 'permissions',
         'ci', 'merge_method', 'accounts', 'settings', 'resources', 'turns'),
        (), ('complete', 'ready', 'provisional', 'repository_drafting')),
    'dk-pr-fix': _Contract('dk-pr-fix', 'workflows/main.yml',
        ('request', 'tasks', 'finalizers', 'reviewers', 'adapters', 'limits', 'permissions',
         'ci', 'merge_method', 'accounts', 'settings', 'resources', 'turns'),
        ('assignment_contract',), ('complete', 'ready', 'provisional', 'clean_review')),
    'dk-pr-description': _Contract('dk-pr-description', 'workflows/description.yml',
        ('request', 'tasks', 'finalizers', 'reviewers', 'adapters', 'limits', 'permissions',
         'ci', 'merge_method', 'accounts', 'settings', 'resources', 'turns'),
        (), ('complete', 'ready', 'provisional')),
    'dk-pr-publish': _Contract('dk-pr-publish', 'workflows/publish.yml',
        ('request', 'finalizers', 'limits', 'permissions', 'ci', 'merge_method', 'accounts',
         'settings', 'resources', 'turns'),
        ('tasks', 'reviewers', 'adapters', 'review_tasks', 'review_reviewers', 'review_adapters'),
        ('complete', 'ready', 'provisional', 'clean_review')),
    'dk-ci-flakes': _Contract('dk-ci-flakes', 'workflows/flakes.yml',
        ('request', 'options', 'targets', 'turns'), (), ('complete', 'result')),
    'dk-ci-approve': _Contract('dk-ci-approve', 'workflows/ci-approve.yml',
        ('request', 'tasks', 'finalizers', 'reviewers', 'adapters', 'limits', 'permissions',
         'ci', 'merge_method', 'accounts', 'settings', 'resources', 'turns'),
        (), ('complete', 'ready', 'provisional', 'clean_review')),
    'dk-pr-decisions': _Contract('dk-pr-decisions', 'workflows/decisions.yml',
        ('request', 'tasks', 'finalizers', 'reviewers', 'adapters', 'limits', 'permissions',
         'ci', 'merge_method', 'accounts', 'settings', 'resources', 'turns'),
        (), ('complete', 'ready', 'provisional')),
    **{entry: _Contract(entry, 'workflows/' + adapter + '.yml',
        ('request', 'tasks', 'finalizers', 'reviewers', 'adapters', 'limits', 'permissions',
         'ci', 'merge_method', 'accounts', 'settings', 'resources', 'turns'),
        (), ('complete', 'ready', 'provisional'))
       for entry, adapter in (('dk-plain-english', 'plain-english'), ('dk-asd-ste100', 'asd-ste100'))},
    **{entry: _Contract(entry, workflow,
        ('request', 'tasks', 'finalizers', 'reviewers', 'adapters', 'limits', 'permissions',
         'ci', 'merge_method', 'accounts', 'settings', 'resources', 'turns'),
        (), ('complete', 'ready', 'provisional'))
       for entry, workflow in (('dk-commit-split', 'workflows/commit-split.yml'), ('dk-pr-split', 'workflows/pr-split.yml'))},
})


def contract(entry):
    admission.require(isinstance(entry, str) and entry in _CONTRACTS,
                      'dispatcher.scope', 'unsupported installed workflow skill')
    return _CONTRACTS[entry]


MAX_RECORD_BYTES = 1 << 20  # The existing derived_package.read bound.
CONFIGURED_FIELDS = ('version', 'bound', 'pending', 'admitted', 'selection_binding',
                     'selected_role', 'selected_runtime', 'identity')


def bounded(record):
    admission.require(len(admission.canonical(record)) <= MAX_RECORD_BYTES,
                      'workflow_reservation', 'original workflow reservation exceeds byte bound')


def configured(plan, pure):
    """Retain only typed selection evidence used by this adapter, never extra report payloads."""
    admission.require(isinstance(plan, dict) and all(key in plan for key in CONFIGURED_FIELDS),
                      'workflow_admission', 'configured workflow selection is missing')
    selected = {key: plan[key] for key in CONFIGURED_FIELDS}
    admission.require(type(selected['version']) is int and selected['version'] == 1 and
        selected['bound'] is True and selected['selection_binding'] == 'actual-configured-runner' and
        type(selected['pending']) is bool and type(selected['admitted']) is bool and
        selected['admitted'] == (not selected['pending']) and
        selected['selected_role'] == pure['selected_role'] and
        selected['selected_runtime'] == pure['selected_runtime'] and
        isinstance(selected['identity'], str) and admission.SHA256.fullmatch(selected['identity']) and
        not plan.get('diagnostics'), 'workflow_admission',
        'configured controller did not bind the original public workflow')
    return selected


def _validate(record, root, scope, selected_contract, *, archive=False):
    """Bind all retained metadata to its original scope, capture and owned package.

    Archive validation compares the original suffix without traversing that path.
    Callers separately validate the selected state tree and its package receipt.
    """
    at = 'workflow_reservation'
    entry, workflow_path = selected_contract.entry, selected_contract.workflow
    bounded(record)
    admission.fields(record, at, ('schema_version', 'kind', 'binding', 'workflow', 'attempted'), ('configured',))
    admission.require(type(record['schema_version']) is int and record['schema_version'] == 1 and
                      record['kind'] == 'installed_workflow_request' and
                      type(record['attempted']) is bool, at, 'invalid original workflow reservation')
    binding = admission.fields(record['binding'], at + '.binding',
        ('scope', 'prepared_digest', 'workflow', 'pure', 'request_inputs_digest', 'identity'))
    admission.require(binding['scope'] == scope and scope['skill'] == entry, at, 'original scope differs')
    for key in ('prepared_digest', 'request_inputs_digest'):
        admission.require(isinstance(binding[key], str) and admission.SHA256.fullmatch(binding[key]),
                          at, 'invalid original request digest')
    workflow = admission.fields(record['workflow'], at + '.workflow',
        ('intent', 'expected_pure_identity'), ('expected_identity',))
    intent = admission.fields(workflow['intent'], at + '.intent',
        ('scope', 'derived_root', 'derived_digest', 'inputs', 'secret_refs'))
    key = admission.digest({'source': scope['original_digest'], 'host': scope['host_digest'],
                            'skill': entry, 'target': workflow_path})
    original = Path(intent['derived_root']) if isinstance(intent['derived_root'], str) else Path('.')
    suffix = Path('installed-sessions') / root.name / 'packages' / key
    admission.require(original.is_absolute() and str(original) == intent['derived_root'] and
        '..' not in original.parts and '\\' not in str(original) and
        (original.parts[-len(suffix.parts):] == suffix.parts if archive else original == root / 'packages' / key),
        at, 'workflow derived root differs from its owned package')
    identity = admission.fields(binding['identity'], at + '.identity',
        ('digest', 'host_digest', 'name', 'version', 'engine_version', 'skill', 'workflow'))
    admission.require(identity['name'] == admission.SUITE and identity['skill'] == entry and
        identity['workflow'] == workflow_path and identity['host_digest'] == scope['host_digest'] and
        package._exact_version(identity['version']) and package._exact_version(identity['engine_version']) and
        isinstance(identity['digest'], str) and admission.SHA256.fullmatch(identity['digest']) and
        intent['scope'] == scope and intent['derived_digest'] == identity['digest'] and
        intent['secret_refs'] == {'github_token': installed_plans.SECRET_REFERENCE}, at,
        'workflow capture identity differs')
    inputs = admission.fields(intent['inputs'], at + '.inputs',
                              selected_contract.required_inputs, selected_contract.optional_inputs)
    if entry == 'dk-pr-approvers':
        from . import installed_approvers
        installed_approvers.check_inputs(inputs)
    if entry == 'dk-pr-review-post':
        from . import installed_review_post
        installed_review_post.check_inputs(inputs)
    if entry in ('dk-pr-review', 'dk-code-simplify', 'dk-pr-reviewers-run'):
        from . import installed_review
        installed_review.check_inputs(entry, inputs)
    if entry == 'dk-pr-description':
        from . import installed_description
        installed_description.check_inputs(inputs)
    if entry == 'dk-ci-flakes':
        from . import installed_flakes
        installed_flakes.check_inputs(inputs)
    if entry in ('dk-pr-publish', 'dk-ci-approve'):
        from . import installed_publication
        installed_publication.check_inputs(entry, inputs)
    if entry == 'dk-pr-decisions':
        from . import installed_decisions
        installed_decisions.check_inputs(inputs)
    if entry in ('dk-plain-english', 'dk-asd-ste100'):
        from . import installed_prose
        installed_prose.check_inputs(entry, inputs)
    if entry in ('dk-commit-split', 'dk-pr-split'):
        from . import installed_splitting
        installed_splitting.check_inputs(entry, inputs)
    if entry in ('dk-pr-fix', 'dk-ci', 'dk-commit-message', 'dk-issue', *PR_ALTERNATIVES):
        for name in ('tasks', 'finalizers', 'reviewers', 'accounts', 'resources'):
            admission.require(isinstance(inputs[name], list), at, 'main input must be a list: ' + name)
        for name in ('adapters', 'limits', 'permissions', 'ci', 'settings'):
            admission.require(isinstance(inputs[name], dict), at, 'main input must be an object: ' + name)
        admission.require(isinstance(inputs['merge_method'], str) and
            type(inputs['turns']) is int and inputs['turns'] > 0 and inputs['resources'] == [] and
            ('assignment_contract' not in inputs or inputs['assignment_contract'] in
             ('legacy', 'cf-initial-assignment-v1')), at, 'invalid main input projection')
    # Whole-problem entries also retain repository-only ISSUE attempts. Those
    # use the separately checked nonce/request contract, not the PR preset.
    if entry in PR_ALTERNATIVES and workflow_path == PR_ALTERNATIVES[entry]:
        admission.require(type(inputs['settings'].get('alternatives')) is dict, at,
                          'original PR alternatives settings missing')
        route=inputs['settings']['alternatives'].get('route')
        adapter=('issue-alternatives' if entry=='dk-issue-alternatives' or
            entry=='dk-alternatives-review' and route=='whole-problem' else 'pr-alternatives')
        admission.require(inputs['tasks']==[adapter] and inputs['finalizers']==inputs['reviewers']==[] and
            set(inputs['adapters'])=={adapter} and
            inputs['adapters'][adapter].get('writes') is False and
            inputs['adapters'][adapter].get('kind')=='alternatives' and
            inputs['adapters'][adapter].get('definition')=='leaf' and
            all(type(v) is bool and not v for v in inputs['permissions'].values()) and
            set(inputs['settings'])=={'alternatives'} and
            (route in ('whole-problem','branch') if entry=='dk-alternatives-review' else route is None),
            at,'fixed PR alternatives projection differs or grants write permission')
    if entry == 'dk-ci':
        admission.require(inputs['tasks'] == [{'stage': 'ci'}] and
            inputs['finalizers'] == inputs['reviewers'] == [] and inputs['adapters'] == {} and
            type(inputs['limits'].get('ci_repairs_per_cycle')) is int and
            inputs['limits']['ci_repairs_per_cycle'] == 0 and
            all(type(v) is bool and not v for v in inputs['permissions'].values()),
            at, 'CI observation input projection differs from its fixed preset')
    if entry in ('dk-commit-message', 'dk-issue'):
        from . import drafting
        adapter = 'draft-issue' if entry == 'dk-issue' else 'draft-commit-message'
        tasks = [adapter, {'stage': 'publication'}] if entry == 'dk-issue' else [adapter]
        from . import repository_issue_inputs
        issue_projection = (entry == 'dk-issue' and
                            set(inputs['permissions']) == repository_issue_inputs.ACTIONS)
        admission.require(inputs['tasks'] == tasks and
            inputs['finalizers'] == inputs['reviewers'] == inputs['accounts'] == [] and
            inputs['adapters'] == {adapter: admission.check_adapter(adapter,
                admission.BUNDLED_ADAPTERS[adapter], at)} and
            all(type(v) is bool and (issue_projection or not v)
                for v in inputs['permissions'].values()) and
            inputs['turns'] == 8 and inputs['resources'] == [],
            at, 'repository drafting input projection differs from its fixed preset')
        settings = inputs['settings']
        admission.require(set(settings) <= {'drafting'} and type(settings.get('drafting', {})) is dict and
            set(settings.get('drafting', {})) <= {entry}, at, 'repository drafting settings scope differs')
        options = settings.get('drafting', {}).get(entry, {})
        if issue_projection:
            # Only the issue family's captured projection carries own actions
            # and metadata. The retained pure evidence below seals these exact
            # inputs; the outer request binding retains original caller grants.
            admission.require(type(options) is dict, at, 'repository issue settings must be an object')
            supplied = {key: options[key] for key in ('metadata', 'issue') if key in options}
            supplied['options'] = {key: value for key, value in options.items()
                                   if key not in ('metadata', 'issue')}
            repository_issue_inputs.entry_inputs(supplied)
        else:
            checked = drafting.check_options(entry, options)
        if entry == 'dk-issue' and not issue_projection:
            admission.require(not any(checked[key]['value'] for key in ('labels', 'assignees')), at,
                              'repository issue metadata is not admitted')
    admission.require(isinstance(inputs['request'], str) and
        re.fullmatch(r'requests/[0-9a-f]{64}\.json', inputs['request']), at,
        'workflow request must retain its original content reference')
    pure = binding['pure']
    admission.require(isinstance(pure, dict), at, 'original pure evidence is missing')
    installed_plans._retained_evidence(pure, scope={'original_package_digest': scope['original_digest'],
        'derived_package_digest': identity['digest'], 'host_digest': scope['host_digest'],
        'request_digest': scope['request_digest'],
        'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest()},
        config_sha256=pure.get('config_sha256'), inputs_sha256=installed_plans.inputs_digest(inputs),
        providers={pure.get('selected_role'): admission.CODEX_PROVIDER}, workflow=workflow_path)
    admission.require(pure['bound'] is True and workflow['expected_pure_identity'] == pure['identity'] and
        {k: v for k, v in workflow.items() if k != 'expected_identity'} == binding['workflow'], at,
        'original bound workflow intent changed')
    if record['attempted']:
        selected = admission.fields(record.get('configured'), at + '.configured', CONFIGURED_FIELDS)
        configured(selected, pure)
        admission.require(workflow.get('expected_identity') == selected['identity'], at,
                          'original configured identity differs')
    else:
        admission.require('configured' not in record and 'expected_identity' not in workflow, at,
                          'unattempted workflow has a configured identity')
    return key, original.parent.parent


def validate(record, root, scope, *, archive=False):
    return _validate(record, root, scope, contract(scope['skill']), archive=archive)


def _issue_contract(entry):
    admission.require(entry in ('dk-issue-alternatives', 'dk-alternatives-review'),
                      'workflow_reservation', 'fixed whole-problem ISSUE contract required')
    return _Contract(entry, 'workflows/issue-alternatives-repository.yml',
        _CONTRACTS['dk-pr-fix'].required_inputs + ('owner_nonce',), ('assignment_contract', 'entry'),
        ('complete', 'ready', 'provisional', 'analysis'))


def _issue_attempt(record, root, scope, *, archive=False):
    from . import installed_issue_journal
    installed_issue_journal._H.journal(record)
    admission.require(record['attempted'] is True, 'workflow_reservation', 'original ISSUE is not attempted')
    ordinary = {key: value for key, value in record.items() if key != 'issue'}
    ordinary['kind'] = 'installed_workflow_request'
    selected = _issue_contract(scope['skill'])
    key, owned = _validate(ordinary, root, scope, selected, archive=archive)
    issue = record['issue']; inputs = record['workflow']['intent']['inputs']
    expected_namespace = (owned.parents[2] / 'agent-workflow/plugin-state/repositories' /
        hashlib.sha256(scope['workspace'].encode('utf-8')).hexdigest() / 'cf-workflows/ledger')
    admission.require(issue['namespace'] == str(expected_namespace), 'workflow_reservation',
        'original ISSUE namespace differs from original retained request home')
    admission.require(inputs['owner_nonce'] == issue['nonce'] and
        inputs['request'] == issue['request_reference'] and
        record['binding']['scope'] == scope,
        'workflow_reservation', 'ISSUE original nonce/request association differs')
    admission.require(inputs.get('entry', 'dk-issue-alternatives') == scope['skill'],
        'workflow_reservation', 'original ISSUE entry identity differs')
    # Reuse the existing main input type checks; no new arbitrary input schema.
    for name in ('tasks', 'finalizers', 'reviewers', 'accounts', 'resources'):
        admission.require(isinstance(inputs[name], list), 'workflow_reservation', 'ISSUE list input differs')
    for name in ('adapters', 'limits', 'permissions', 'ci', 'settings'):
        admission.require(isinstance(inputs[name], dict), 'workflow_reservation', 'ISSUE object input differs')
    admission.require(type(inputs['turns']) is int and inputs['turns'] > 0 and inputs['resources'] == [] and
        isinstance(inputs['merge_method'], str) and not any(inputs['permissions'].values()) and
        inputs.get('assignment_contract', 'legacy') == 'legacy',
        'workflow_reservation', 'fixed ISSUE projection has effective writes or invalid bounds')
    return key, owned
