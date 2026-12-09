"""Installed workflow entry metadata, admission and input validation."""
from . import persistence
import copy
from pathlib import Path
import re

from . import admission, configuration, dk_pr_fix, semantic
from .admission import AdmissionError, fields, require, text
from . import helper_sources

# Exact baseline bytes (claude/ and codex/ skills/<entry>/config.json and prompts/default.md; digests in
# baselines/inventory.json).
ENTRIES = {
    'dk-pr-description': {
        'skill': 'cf-workflows:dk-pr-description', 'adapter': 'describe-pr', 'targets': ('pr',),
        'actions': ('edit_pr',),
        'config': '{\n  "$schema": "./config.schema.json",\n  "template": null,\n  "update_title": true,\n  '
                  '"update_body": true,\n  "fallback_sections": [\n    "Issue",\n    "Fix"\n  ]\n}\n',
        'role_prompt': 'Read the complete diff, PR template, linked issue, maintainer conventions and current '
                       'Decisions. Use the configured repository-relative `template` when present; null uses '
                       'repository discovery. Apply `fallback_sections` only when repository formatting leaves a '
                       'choice. Honor `update_title` and `update_body`, preserving each disabled field. Describe the '
                       'resulting behavior and validation. Preserve Decisions and unrelated body sections. Make the '
                       'description match the agreed scope before review.\n',
    },
    'dk-commit-message': {
        'skill': 'cf-workflows:dk-commit-message', 'adapter': 'draft-commit-message', 'targets': ('pr', 'repository'),
        'actions': (),
        'config': '{\n  "$schema": "./config.schema.json",\n  "subject_target_length": 72,\n  '
                  '"body_wrap_length": 72,\n  "max_line_length": 80\n}\n',
        'role_prompt': 'Read the diff, repository guidance, commit template and recent human commits. When supplied '
                       'by cleanup, apply the verified [commit policy](../../../../docs/commit-policy.md) message '
                       'instructions. Explicit policy instructions replace built-in stylistic defaults and '
                       'historical style preferences; required repository conventions and current user constraints '
                       'still apply. Preserve authorship and source records. Return the reviewed message, policy and '
                       'sources. Commit only when requested.\n\nWithout explicit message instructions, match '
                       'repository style and apply the configured `subject_target_length`, `body_wrap_length` and '
                       '`max_line_length` fallbacks and use [the field conventions](../../../../runtime/'
                       'dk-commit-message/references/field-schema.md) when repository formatting rules leave a '
                       'choice open.\n\n',
    },
    'dk-issue': {
        'skill': 'cf-workflows:dk-issue', 'adapter': 'draft-issue', 'targets': ('pr', 'repository'),
        'actions': ('create_issue', 'edit_issue'),
        'config': '{\n  "$schema": "./config.schema.json",\n  "template": null,\n  "labels": [],\n  '
                  '"assignees": [],\n  "fallback_sections": [\n    "Problem",\n    "Expected behavior"\n  ]\n}\n',
        'role_prompt': 'Draft, create or update GitHub issues using repository templates and conventions.\n',
    },
}
for _entry in ENTRIES.values():
    _entry['options'] = {key: value for key, value in persistence.loads(_entry['config']).items() if key != '$schema'}
WRITES = {'dk-pr-description': 'publishes only its reviewed title and body (edit_pr)',
          'dk-commit-message': 'drafts a message only; it never stages, commits or publishes',
          'dk-issue': 'writes only the drafted issue (create_issue or edit_issue)'}
# Fact kinds a caller may supply; only validation and reproduction facts back those sections.
# GitHub also closes an owner/repo#N or issue-URL reference; a draft closes only linked issues, written as #N or GH-N.
def _rejected(path, message):
    return {'preflight': 'rejected', 'structural': 'rejected', 'semantic': None,
            'error': {'path': path, 'message': message}}


def preset(name):
    """The entry's selection for the shared plan: its adapter, then publication only for a writing entry."""
    entry = ENTRIES[name]
    return {'tasks': [entry['adapter']] + ([{'stage': 'publication'}] if entry['actions'] else []),
            'finalizers': [], 'reviewers': []}


def _names(value, where):
    require(isinstance(value, list) and len(value) <= 100 and len(set(map(str, value))) == len(value),
            where, 'must be a bounded list of distinct names')
    for number, item in enumerate(value):
        text(item, f'{where}[{number}]', 256)
    return value


def check_options(name, options):
    """The entry's baseline options (its config.schema.json) with provenance; unknown options reject."""
    require(name in ENTRIES, 'entry', 'unknown drafting entry')
    options = {} if options is None else options
    require(isinstance(options, dict), 'options', 'must be an object')
    declared = ENTRIES[name]['options']
    result = {key: {'value': copy.deepcopy(value), 'source': 'default'} for key, value in declared.items()}
    for key, value in options.items():
        where = 'options.' + str(key)
        require(key in declared, where, 'unsupported option for ' + ENTRIES[name]['skill'])
        if key == 'template':
            require(value is None or isinstance(value, str), where, 'must be a repository-relative path or null')
            if value is not None:
                admission.relative(value, where)
        elif key in ('update_title', 'update_body'):
            require(type(value) is bool, where, 'must be boolean')
        elif key in ('labels', 'assignees', 'fallback_sections'):
            _names(value, where)
        else:
            require(type(value) is int and 1 <= value <= 1000, where, 'must be a positive integer')
        result[key] = {'value': copy.deepcopy(value), 'source': 'invocation'}
    return result


def preflight(name, *, request, configuration, deployment, repository, transport, invocation=None, options=None,
              roots=None, install=dk_pr_fix.INSTALL, ledger=None):
    """Admit one direct run of a drafting entry through the shared pipeline; writes nothing.

    The preset fixes tasks, finalizers, reviewers and permissions; invocation may
    add only prompts. dk-pr-description accepts only edit_pr, dk-issue only
    create_issue and edit_issue, and dk-commit-message no authorization at all.
    An authorization still needs the configured permission. A default run
    contacts the engine only for capabilities.
    """
    entry = ENTRIES.get(name)
    if entry is None:
        return _rejected('entry', 'unknown drafting entry')
    try:
        entry_options = check_options(name, options)
        require(isinstance(request, dict), 'request', 'must be an object')
        require('repository' not in request or 'repository' in entry['targets'], 'request.pr',
                entry['skill'] + ' describes one pull request')
        authorizations = request.get('authorizations') or {}
        require(isinstance(authorizations, dict) and set(authorizations) <= set(entry['actions']),
                'request.authorizations', entry['skill'] + ' ' + WRITES[name])
        invocation = {} if invocation is None else invocation
        require(isinstance(invocation, dict) and set(invocation) <= {'prompts'}, 'invocation',
                'the entry preset fixes tasks, finalizers, reviewers and permissions; only prompts may be added')
    except AdmissionError as error:
        return {**_rejected(error.path, error.message), 'entry': {'name': name, 'skill': entry['skill']}}
    try:
        dk_pr_fix.verify_preflight_installation(install, transport)
    except (dk_pr_fix.InstallationError, OSError, ValueError, KeyError) as error:
        return _rejected('installation', str(error) or type(error).__name__)
    roots = dict(roots or {})
    if dk_pr_fix.INSTALL_ROOT in roots or 'repository' in roots:
        return _rejected('roots', 'installation and repository roots are supplied by preflight')
    if not Path(repository).is_dir() or not dk_pr_fix._disjoint(repository, install):
        return _rejected('repository', 'target checkout must be a directory separate from the installation')
    merged = {'options': preset(name), 'prompts': copy.deepcopy(invocation.get('prompts', []))}
    result = semantic.admit(request=copy.deepcopy(request), configuration=copy.deepcopy(configuration),
                            invocation=merged, deployment=deployment, roles=dk_pr_fix.role_catalog(install),
                            roots={**roots, 'repository': repository, dk_pr_fix.INSTALL_ROOT: install},
                            transport=transport, ledger=ledger)
    result['entry'] = {'name': name, 'skill': entry['skill'], 'options': entry_options}
    if result['preflight'] != 'admitted':
        return result
    snapshot = result['snapshot']
    for action in sorted(authorizations):
        if not snapshot['permissions'][action]['effective']:
            return {**result, 'preflight': 'rejected', 'error': {
                'path': 'request.authorizations.' + action,
                'message': 'the authorized action is not enabled by accepted configuration; enable it in a scoped '
                           'configuration or remove the authorization'}}
    [task] = snapshot['plan']['tasks']
    expected = ['tasks', 'publication'] if entry['actions'] else ['tasks']
    assert task['adapter'] == entry['adapter'] and [s['kind'] for s in snapshot['plan']['stages']] == expected
    assert not any(value['effective'] for action, value in snapshot['permissions'].items()
                   if action not in entry['actions'])
    result['entry'].update(adapter=entry['adapter'], task=task,
                           publication={action: snapshot['permissions'][action]['effective']
                                        for action in entry['actions']})
    return result


# The installed entry workflows: presets over workflows/main.yml (docs/drafting.md#installed-workflow).
ENTRY_WORKFLOWS = {'dk-pr-description': 'workflows/description.yml',
                   'dk-commit-message': 'workflows/commit-message.yml', 'dk-issue': 'workflows/issue.yml'}


def installed(name, *, request, configuration, deployment, repository, transport, invocation=None, options=None,
              metadata=None, issue=None, roots=None, home=None, install=dk_pr_fix.INSTALL, ledger=None):
    """Admit one run of the installed entry workflow and return its declared inputs; writes nothing.

    The installed preset runs main.yml with the same tasks, finalizers and
    reviewers as preset(name) and only the entry's own permission inputs, which an
    invocation may enable for the requested actions. Entry
    options set by the invocation, and for dk-issue the requested labels and
    assignees (metadata) and an issue number to update, are passed as
    settings.drafting[name], which the installed helper validates again. The
    installed PR workflows run no invocation prompts. Repository commit-message
    requests use a separate fixed capture and original-completion reader branch.
    """
    if name in ('dk-commit-message', 'dk-issue') and isinstance(request, dict) and 'repository' in request:
        if name == 'dk-issue':
            from .installed_repository_issue import Transport, installed as issue_installed
            from .installed_plans import ProspectiveTransport
            if isinstance(transport, (Transport, ProspectiveTransport)):
                return issue_installed(request=request, configuration=configuration, deployment=deployment,
                    repository=repository, transport=transport, invocation=invocation, options=options,
                    metadata=metadata, issue=issue, roots=roots, home=home, install=install, ledger=ledger)
        return _installed_repository(name=name, request=request, configuration=configuration, deployment=deployment,
            repository=repository, transport=transport, invocation=invocation, options=options,
            metadata=metadata, issue=issue, roots=roots, home=home, install=install, ledger=ledger)
    entry = ENTRIES.get(name)
    if entry is None:
        return _rejected('entry', 'unknown drafting entry')
    try:
        entry_options = check_options(name, options)
        require(isinstance(request, dict), 'request', 'must be an object')
        require('repository' not in request, 'request.repository',
                'the installed entry drafts for one pull request; a repository target runs only through the '
                'library procedure')
        authorizations = request.get('authorizations') or {}
        require(isinstance(authorizations, dict) and set(authorizations) <= set(entry['actions']),
                'request.authorizations', entry['skill'] + ' ' + WRITES[name])
        invocation = {} if invocation is None else invocation
        require(isinstance(invocation, dict) and set(invocation) <= {'permissions'}, 'invocation',
                'the installed entry fixes its preset and runs no prompts yet; only permissions may be added')
        permissions = invocation.get('permissions', {})
        require(isinstance(permissions, dict), 'invocation.permissions', 'must be an object')
        for action in sorted(permissions):
            require(action in entry['actions'], 'invocation.permissions.' + str(action),
                    'only the entry\'s own actions may be enabled')
        require(name == 'dk-issue' or (metadata is None and issue is None), 'metadata',
                'only dk-issue takes requested labels, assignees or an issue number')
        if metadata is not None:
            require(isinstance(metadata, dict) and set(metadata) <= {'labels', 'assignees'}, 'metadata',
                    'only labels and assignees may be requested')
            for key, value in metadata.items():
                _names(value, 'metadata.' + key)
        require(issue is None or (type(issue) is int and issue > 0), 'issue', 'must be an issue number')
    except AdmissionError as error:
        return {**_rejected(error.path, error.message), 'entry': {'name': name, 'skill': entry['skill']}}
    result = dk_pr_fix.preflight(request=request, configuration=configuration,
                                 invocation=copy.deepcopy(invocation) or None, deployment=deployment,
                                 repository=repository, transport=transport, roots=roots,
                                 home=home, install=install, defaults=preset(name), workflow=entry['skill'],
                                 entry=ENTRY_WORKFLOWS[name])
    result['entry'] = {'name': name, 'skill': entry['skill'], 'options': entry_options}
    if result['preflight'] != 'admitted':
        return result
    chosen = {key: copy.deepcopy(value['value']) for key, value in entry_options.items()
              if value['source'] == 'invocation'}
    if metadata is not None:
        chosen['metadata'] = copy.deepcopy(metadata)
    if issue is not None:
        chosen['issue'] = issue
    if chosen:
        result['inputs']['settings'] = {**result['inputs']['settings'], 'drafting': {name: chosen}}
    result['inputs']['permissions'] = {action: result['inputs']['permissions'][action] for action in entry['actions']}
    result['entry'].update(adapter=entry['adapter'], publication={
        action: result['inputs']['permissions'][action] for action in entry['actions']})
    return result


def _repository_constraints(snapshot, *, name='dk-commit-message'):
    """The closed installed repository preset; ordinary PR constraints stay separate."""
    request = snapshot['request']
    require(request['pr'] is None and request == _repository_request(name, {
        'repository': request.get('repository'), 'instructions': request['original_instructions'],
        'logical_run': request['logical_run']}), 'request', 'repository drafting accepts only its exact read-only request')
    tasks, stages = snapshot['plan']['tasks'], snapshot['plan']['stages']
    adapter = ENTRIES[name]['adapter']
    expected_stages = [{'id': 'stage_1', 'kind': 'tasks', 'phase': 'tasks', 'groups': [[tasks[0]['id']]]}] if tasks else []
    if name == 'dk-issue':
        expected_stages.append({'id': 'stage_2', 'kind': 'publication', 'phase': 'tasks'})
    require(len(tasks) == 1 and tasks[0]['adapter'] == adapter and
        tasks[0]['kind'] == 'task' and not tasks[0]['writes'] and tasks[0]['definition'] == 'leaf' and
        stages == expected_stages,
        'plan', 'repository drafting requires the complete fixed entry preset')
    require(not any(v['effective'] for v in snapshot['permissions'].values()),
            'permissions', 'repository drafting accepts no effective write permission')
    require(not any(snapshot.get('custom', {}).values()) and not any(t['resources'] for t in tasks),
            'custom', 'repository drafting custom inputs remain pending their separate admission')
    settings = snapshot['options']['settings']['value']
    require(isinstance(settings, dict) and set(settings) <= {'drafting'},
            'settings', 'repository drafting settings belong to the selected entry only')
    scoped = settings.get('drafting', {})
    require(isinstance(scoped, dict) and set(scoped) <= {name},
            'settings.drafting', 'repository drafting settings belong to the selected entry only')
    check_options(name, scoped.get(name))
    if name == 'dk-issue':
        chosen = scoped.get(name, {})
        require(not chosen.get('labels') and not chosen.get('assignees'), 'metadata',
                'repository issue metadata awaits provider-bound capture')


def _repository_projection(snapshot, options=None, *, name='dk-commit-message'):
    _repository_constraints(snapshot, name=name)
    projection = dk_pr_fix.workflow_projection(snapshot, repository_only=True)
    require(projection['request_document'].get('authorizations') == {}, 'permissions',
            'repository drafting cannot project authorizations')
    del projection['request_document']['authorizations']
    projection['request_reference'] = 'requests/' + admission.digest(projection['request_document']) + '.json'
    inputs = projection['inputs']
    inputs['request'] = projection['request_reference']
    inputs['permissions'] = {}
    chosen = {key: copy.deepcopy(v['value']) for key, v in check_options(name, options).items()
              if v['source'] == 'invocation'}
    if chosen:
        settings = copy.deepcopy(inputs['settings'])
        scoped = settings.setdefault('drafting', {})
        scoped[name] = {**scoped.get(name, {}), **chosen}
        inputs['settings'] = settings
    if name == 'dk-issue':
        require(not any(inputs['settings'].get('drafting', {}).get(name, {}).get(key)
                        for key in ('labels', 'assignees')), 'metadata',
                'repository issue metadata awaits provider-bound capture')
    return projection


def _installed_repository(*, request, configuration, deployment, repository, transport, invocation, options,
                          metadata, issue, roots, home, install, ledger, name='dk-commit-message'):
    """Genuine admission/capture only; no target start, draft ledger or result authority."""
    try:
        _repository_request(name, request)
        check_options(name, options)
        require(metadata is None and issue is None, 'metadata', 'repository drafting takes no remote issue metadata')
        invocation = {} if invocation is None else invocation
        require(isinstance(invocation, dict) and set(invocation) <= {'permissions'} and
                invocation.get('permissions', {}) == {}, 'invocation',
                'repository drafting fixes its read-only preset; custom inputs remain pending')
        require(getattr(transport, 'context', {}).get('skill') == name and
                callable(getattr(type(transport), 'structural_admission', None)), 'target.procedure',
                'repository drafting requires its fixed captured admission transport')
        enclosing = transport.context['request']['inputs']
        require(request == enclosing['request'] and configuration == enclosing['configuration'] and
                deployment == enclosing['deployment'] and
                invocation == (enclosing.get('invocation') or {}) and
                options == enclosing.get('entry_inputs', {}).get('options'), 'enclosing_request',
                'repository drafting arguments differ from the original captured request')
        scope = transport.context['scope']
        workspace, original_root = Path(scope['workspace']), Path(scope['original_root'])
        require(Path(repository).resolve(strict=True) == workspace ==
                Path(transport.roots['repository']).resolve(strict=True) and
                Path(install).resolve(strict=True) == original_root ==
                Path(transport.install).resolve(strict=True) ==
                Path(transport.roots[dk_pr_fix.INSTALL_ROOT]).resolve(strict=True), 'enclosing_roots',
                'repository drafting roots differ from the original captured workspace or installation')
        result = preflight(name, request=request, configuration=configuration,
            deployment=deployment, repository=repository, transport=transport, options=options,
            roots=roots, install=install, ledger=ledger)
        if result['preflight'] != 'admitted':
            return result
        closure = getattr(transport, '_repository_source_closure', None)
        require(isinstance(closure, str) and admission.SHA256.fullmatch(closure),
                'installation', 'repository drafting lacks its checked source closure')
        projection = _repository_projection(result['snapshot'], options, name=name)
        namespace = dk_pr_fix.state_namespace(home if home is not None else dk_pr_fix.state_home(), repository,
                                             repository=result['snapshot']['request']['repository'])
        require(all(dk_pr_fix._disjoint(namespace, other) for other in (repository, install)),
                'state', 'state namespace must be disjoint from repository and installation')
        return {**result, 'workflow': ENTRIES[name]['skill'],
            'installation': {'root': str(Path(install).resolve()), 'entry': ENTRY_WORKFLOWS[name],
                             'closure_digest': closure}, 'inputs': projection['inputs'],
            'state': {'namespace': str(namespace), 'mount': dk_pr_fix.STATE_MOUNT,
                'request': projection['request_reference'], 'request_document': projection['request_document'],
                'previous_namespace': str(dk_pr_fix.previous_state_namespace(
                    home if home is not None else dk_pr_fix.state_home(), result['snapshot']['request']['repository']))}}
    except (AdmissionError, OSError, ValueError) as error:
        return _rejected(error.path if isinstance(error, AdmissionError) else 'repository_drafting',
                         error.message if isinstance(error, AdmissionError) else str(error))


def _repository_request(name, request):
    require(name in ('dk-commit-message', 'dk-issue'), 'entry', 'unsupported repository drafting entry')
    fields(request, 'request', ('repository', 'instructions'), ('logical_run',))
    return admission.resolve_request(copy.deepcopy(request))
