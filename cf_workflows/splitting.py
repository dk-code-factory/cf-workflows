"""Installed workflow entry metadata, admission and input validation."""
from . import persistence
import copy

from . import configuration, dk_pr_feedback, dk_pr_fix
from .admission import AdmissionError, fields, require, text

MODES = ('automatic', 'manual', 'disabled')
# Exact baseline bytes (claude/ and codex/ skills/<entry>/config.json and prompts/default.md; digests in
# baselines/inventory.json).
ENTRIES = {
    'dk-commit-split': {
        'skill': 'cf-workflows:dk-commit-split', 'adapter': 'inspect-commits', 'actions': ('push',),
        'config': '{\n  "$schema": "./config.schema.json",\n  "policy": null,\n  "max_passes": 5\n}\n',
        'role_prompt': 'Review and organize all PR commits while preserving the reviewed final tree, authorship and '
                       'logical commit boundaries.\n',
    },
    'dk-pr-split': {
        'skill': 'cf-workflows:dk-pr-split', 'adapter': 'assess-scope', 'actions': ('create_pr', 'push'),
        'config': '{\n  "$schema": "./config.schema.json",\n  "added_lines_threshold": 1000,\n  '
                  '"evacuate_unrelated": "automatic",\n  "split_related": "automatic"\n}\n',
        'role_prompt': 'Move unrelated work or split large changes into separate PRs under saved size, scope and '
                       'publication policies.\n',
    },
}
for _entry in ENTRIES.values():
    _entry['options'] = {key: value for key, value in persistence.loads(_entry['config']).items() if key != '$schema'}
POLICY_PROMPT = 'commit-policy'
def _rejected(path, message):
    return {'preflight': 'rejected', 'structural': 'rejected', 'semantic': None,
            'error': {'path': path, 'message': message}}


def _grant(value, where):
    """An explicit user authorization record, as for remote actions: request ID, instruction and source."""
    fields(value, where, ('request_id', 'instruction', 'source'))
    return {key: text(value[key], f'{where}.{key}') for key in ('request_id', 'instruction', 'source')}


def preset(name):
    """The entry's selection for the shared plan: its baseline adapter, then the publication stage."""
    return {'tasks': [ENTRIES[name]['adapter'], {'stage': 'publication'}], 'finalizers': [], 'reviewers': []}


def check_options(name, options):
    """The entry's baseline options (its config.schema.json) with provenance; unknown options reject."""
    require(name in ENTRIES, 'entry', 'unknown splitting entry')
    options = {} if options is None else options
    require(isinstance(options, dict), 'options', 'must be an object')
    declared = ENTRIES[name]['options']
    result = {key: {'value': copy.deepcopy(value), 'source': 'default'} for key, value in declared.items()}
    for key, value in options.items():
        where = 'options.' + str(key)
        require(key in declared, where, 'unsupported option for ' + ENTRIES[name]['skill'])
        if key == 'policy':
            require(value is None or isinstance(value, dict), where, 'must be null or a policy object')
            if isinstance(value, dict):
                require('skill' not in value, where, 'policy providers run a supplied skill, which needs '
                        'session-scoped execution (#16, Agent Workflow #139); use a prompt policy')
                fields(value, where, ('prompt',))
                text(value['prompt'], where + '.prompt')
        elif key == 'max_passes':
            require(type(value) is int and 1 <= value <= 5, where, 'must be an integer from 1 to 5')
        elif key == 'added_lines_threshold':
            require(type(value) is int and 1 <= value <= 10 ** 7, where, 'must be a positive integer')
        else:
            require(value in MODES, where, 'must be one of ' + ', '.join(MODES))
        result[key] = {'value': copy.deepcopy(value), 'source': 'invocation'}
    return result


# The installed entry workflows: presets over workflows/main.yml (docs/splitting.md#installed-workflow).
ENTRY_WORKFLOWS = {'dk-commit-split': 'workflows/commit-split.yml', 'dk-pr-split': 'workflows/pr-split.yml'}
# The installed permission inputs each entry's intents need, by contract action.
INSTALLED_PERMISSIONS = {'dk-commit-split': {'push': 'rewrite_commits'},
                         'dk-pr-split': {'create_pr': 'create_draft_prs', 'push': 'push_commits'}}


def installed(name, *, request, configuration, deployment, repository, transport, invocation=None, options=None,
              rewrite=None, owners=(), validation_commands=(), roots=None, home=None, install=dk_pr_fix.INSTALL):
    """Admit one run of the installed entry workflow and return its declared inputs; writes nothing.

    The installed preset runs main.yml with the same tasks, finalizers and
    reviewers as preset(name). Its only permission inputs are the ones its
    intents need (rewrite_commits for dk-commit-split; create_draft_prs and
    push_commits for dk-pr-split), enabled for the requested and configured
    actions. Entry options set by the invocation, the explicit local `rewrite`
    grant, further `owners` and the `validation_commands` each new intermediate
    commit runs are passed as settings.splitting[name], which the installed
    helper validates again. A literal commit policy goes through the shared
    validator and travels only in its final admitted prompt projection.
    """
    entry = ENTRIES.get(name)
    if entry is None:
        return _rejected('entry', 'unknown splitting entry')
    try:
        entry_options = check_options(name, options)
        require(isinstance(request, dict) and 'pr' in request, 'request.pr', entry['skill'] + ' works on one pull request')
        authorizations = request.get('authorizations') or {}
        require(isinstance(authorizations, dict) and set(authorizations) <= set(entry['actions']),
                'request.authorizations', entry['skill'] + ' publishes only ' + ' and '.join(entry['actions']))
        invocation = {} if invocation is None else invocation
        require(isinstance(invocation, dict) and set(invocation) <= {'permissions'}, 'invocation',
                'the installed entry fixes its preset; only permissions may be added')
        permissions = invocation.get('permissions', {})
        require(isinstance(permissions, dict), 'invocation.permissions', 'must be an object')
        for action in sorted(permissions):
            require(action in entry['actions'], 'invocation.permissions.' + str(action),
                    'only the entry\'s own actions may be enabled')
        grant = None if rewrite is None else _grant(rewrite, 'rewrite')
        owners = list(owners)
        for number, item in enumerate(owners):
            require(isinstance(item, str) and '@' in item and item.strip() == item and len(item) <= 256,
                    f'owners[{number}]', 'must be an email address')
        commands = dk_pr_feedback.check_options(
            'dk-pr-feedback-address', {'additional_validation_commands': list(validation_commands)}
        )['additional_validation_commands']['value']
    except AdmissionError as error:
        if error.path.startswith('options.additional_validation_commands'):
            error = AdmissionError('validation_commands' + error.path[len('options.additional_validation_commands'):],
                                   error.message)
        return {**_rejected(error.path, error.message), 'entry': {'name': name, 'skill': entry['skill']}}
    invocation = copy.deepcopy(invocation)
    policy = entry_options.get('policy', {}).get('value')
    if policy is not None:
        invocation['prompts'] = [{'id': POLICY_PROMPT, 'slot': 'cleanup',
                                  'target': entry['adapter'], 'text': policy['prompt']}]
    result = dk_pr_fix.preflight(request=request, configuration=configuration,
                                 invocation=invocation or None, deployment=deployment,
                                 repository=repository, transport=transport, roots=roots, home=home, install=install,
                                 defaults=preset(name), workflow=entry['skill'], entry=ENTRY_WORKFLOWS[name])
    result['entry'] = {'name': name, 'skill': entry['skill'], 'options': entry_options}
    if result['preflight'] != 'admitted':
        return result
    chosen = {key: copy.deepcopy(value['value']) for key, value in entry_options.items()
              if key != 'policy' and value['source'] == 'invocation'}
    for key, value in (('rewrite', grant), ('owners', owners), ('validation_commands', commands)):
        if value:
            chosen[key] = copy.deepcopy(value)
    if chosen:
        result['inputs']['settings'] = {**result['inputs']['settings'], 'splitting': {name: chosen}}
    effective = {action for action in entry['actions'] if result['snapshot']['permissions'][action]['effective']}
    mapping = INSTALLED_PERMISSIONS[name]
    result['inputs']['permissions'] = {setting: action in effective for action, setting in mapping.items()}
    result['entry'].update(adapter=entry['adapter'], publication={action: action in effective
                                                                   for action in entry['actions']})
    return result


def effective(name, admitted, options=None):
    """The governing role behavior, prompt additions, policy text and options of this occurrence.

    The entry's own preflight binds its options; a composed caller may pass the
    entry options it was configured with, checked against the same schema. The
    commit policy is every applicable `cleanup` or `commit` prompt of the adapter.
    """
    entry = admitted.get('entry')
    entry = entry if isinstance(entry, dict) else {}
    own = entry.get('skill') == ENTRIES[name]['skill']
    require(not (own and options is not None), 'options', 'the entry preflight already bound its options')
    checked = entry['options'] if own else check_options(name, options)
    adapter = ENTRIES[name]['adapter']
    applicable = [item for item in admitted['snapshot']['prompts']
                  if item['applicable'] and item['target'] in (None, adapter)]
    replacement = [item for item in applicable if item['slot'] == 'behavior_replacement']
    require(len(replacement) <= 1, 'prompts', 'at most one behavior replacement applies to ' + adapter)
    policy = [item['text'] for item in applicable if item['slot'] in ('cleanup', 'commit')]
    values = {key: value['value'] for key, value in checked.items()}
    if not own and isinstance(values.get('policy'), dict):
        raise AdmissionError('options.policy', 'a composed plan admits its commit policy as a cleanup prompt')
    return {'role_prompt': replacement[0]['text'] if replacement else ENTRIES[name]['role_prompt'],
            'role_source': 'prompt:' + replacement[0]['id'] if replacement else 'default',
            'additions': [{key: item[key] for key in ('id', 'slot', 'text')} for item in applicable
                          if item['slot'] != 'behavior_replacement'],
            'policy': '\n\n'.join(policy) or None, 'options': values}
