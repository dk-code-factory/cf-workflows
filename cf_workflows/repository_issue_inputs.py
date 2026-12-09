"""Exact public dk-issue metadata/write projection, without dispatch authority.

The resolved admission snapshot remains the authority for configuration and
permissions. This module neither admits caller-supplied snapshots nor grants a
provider, native claim, publication or replacement workflow.
"""
import copy
import re

from . import admission, dk_pr_fix, drafting

ACTIONS = frozenset({'create_issue', 'edit_issue'})


def request(value):
    admission.fields(value, 'request', ('repository', 'instructions'), ('logical_run', 'authorizations'))
    resolved = admission.resolve_request(value)
    admission.require(set(resolved['authorizations']) <= ACTIONS, 'request.authorizations',
                      'repository dk-issue supports only create_issue and edit_issue')
    return resolved


def staged_request(value):
    resolved = request(value)
    return {'repository': resolved['repository'], 'instructions': resolved['original_instructions'],
            'logical_run': resolved['logical_run'], 'authorizations': resolved['authorizations']}


def entry_inputs(value):
    admission.fields(value, 'entry_inputs', (), ('options', 'metadata', 'issue', 'controls'))
    admission.require(value.get('controls', {}) == {}, 'entry_inputs.controls',
                      'repository issue declares no caller-selected native controls')
    options = drafting.check_options('dk-issue', value.get('options'))
    metadata = value.get('metadata')
    if metadata is not None:
        admission.fields(metadata, 'entry_inputs.metadata', (), ('labels', 'assignees'))
        for key, names in metadata.items():
            drafting._names(names, 'entry_inputs.metadata.' + key)
    number = value.get('issue')
    admission.require(number is None or type(number) is int and number > 0,
                      'entry_inputs.issue', 'must be a positive issue number')
    return options, copy.deepcopy(metadata), number


def constraints(snapshot):
    """The complete original one-leaf preset plus exact own grants/permissions."""
    given = snapshot['request']
    expected = request({'repository': given.get('repository'),
                        'instructions': given['original_instructions'],
                        'logical_run': given['logical_run'], 'authorizations': given['authorizations']})
    admission.require(given == expected, 'request', 'repository issue request association differs')
    permissions = snapshot['permissions']
    admission.require(not any(value['effective'] for action, value in permissions.items() if action not in ACTIONS),
                      'permissions', 'repository dk-issue enables only its own actions')
    for action in given['authorizations']:
        admission.require(permissions[action]['effective'] is True, 'request.authorizations.' + action,
                          'the original grant requires an enabled accepted permission')
    settings = snapshot['options']['settings']['value']
    admission.require(isinstance(settings, dict) and set(settings) <= {'drafting'},
                      'settings', 'repository issue settings belong to dk-issue only')
    scoped = settings.get('drafting', {})
    admission.require(isinstance(scoped, dict) and set(scoped) <= {'dk-issue'},
                      'settings.drafting', 'repository issue settings belong to dk-issue only')
    drafting.check_options('dk-issue', scoped.get('dk-issue'))
    # Reuse every fixed leaf/stage/custom-input/resource check. This is a local
    # structural projection, never a replacement admitted snapshot or grant.
    projected = copy.deepcopy(snapshot)
    projected['request']['authorizations'] = {}
    for permission in projected['permissions'].values():
        permission['effective'] = False
    values = projected['options']['settings']['value'].setdefault('drafting', {}).setdefault('dk-issue', {})
    values['labels'], values['assignees'] = [], []
    drafting._repository_constraints(projected, name='dk-issue')
    return snapshot


def applicable(snapshot, supplied):
    constraints(snapshot)
    options, metadata, number = entry_inputs(supplied)
    configured = snapshot['options']['settings']['value'].get('drafting', {}).get('dk-issue', {})
    return bool(snapshot['request']['authorizations'] or metadata is not None or number is not None
                or any(value['effective'] for value in snapshot['permissions'].values())
                or any(configured.get(key) for key in ('labels', 'assignees'))
                or any((options[key]['value'] if options[key]['source'] == 'invocation' else configured.get(key, []))
                       for key in ('labels', 'assignees')))


def projection(snapshot, supplied):
    """Source-owned workflow inputs with the original grant and metadata domains."""
    constraints(snapshot)
    options, metadata, number = entry_inputs(supplied)
    projected = copy.deepcopy(dk_pr_fix.workflow_projection(snapshot, repository_only=True))
    inputs = projected['inputs']
    inputs['permissions'] = {action: snapshot['permissions'][action]['effective'] for action in sorted(ACTIONS)}
    settings = copy.deepcopy(inputs['settings'])
    chosen = settings.setdefault('drafting', {}).setdefault('dk-issue', {})
    chosen.update({key: copy.deepcopy(value['value']) for key, value in options.items()
                   if value['source'] == 'invocation'})
    if metadata is not None:
        chosen['metadata'] = metadata
    if number is not None:
        chosen['issue'] = number
    inputs['settings'] = settings
    admission.require(projected['request_document']['authorizations'] == snapshot['request']['authorizations'],
                      'request.authorizations', 'projection must retain every original grant exactly')
    return projected


def proof(value):
    admission.fields(value, 'repository_issue', ('version', 'kind', 'plan', 'completion_operation',
        'plan_fingerprint', 'logical_run', 'target_digest', 'input_digest', 'reports', 'publications'))
    admission.require(type(value['version']) is int and value['version'] == 1
        and value['kind'] == 'repository-issue-public-proof-v1'
        and isinstance(value['plan'], str) and re.fullmatch(r'artifacts/[0-9a-f]{64}\.json', value['plan'])
        and all(isinstance(value[key], str) and admission.SHA256.fullmatch(value[key]) for key in
                ('completion_operation', 'plan_fingerprint', 'target_digest', 'input_digest'))
        and isinstance(value['logical_run'], str) and re.fullmatch(r'[A-Za-z0-9_-]{1,100}', value['logical_run'])
        and isinstance(value['reports'], list) and len(value['reports']) == 1
        and all(isinstance(row, str) and re.fullmatch(r'artifacts/[0-9a-f]{64}\.json', row) for row in value['reports'])
        and isinstance(value['publications'], list) and len(value['publications']) <= 4,
        'repository_issue', 'closed original repository issue proof differs')
    for row in value['publications']:
        admission.fields(row, 'repository_issue.publication', ('id', 'state', 'fingerprint', 'receipt_digest', 'image_digest'))
        admission.require(isinstance(row['id'], str) and re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', row['id'])
            and row['state'] in ('applied', 'blocked', 'not_applied')
            and isinstance(row['fingerprint'], str) and admission.SHA256.fullmatch(row['fingerprint'])
            and all((row[key] is None and row['state'] != 'applied') or isinstance(row[key], str)
                    and admission.SHA256.fullmatch(row[key]) for key in ('receipt_digest', 'image_digest')),
            'repository_issue.publication', 'unsettled or malformed original issue effect')
    admission.require(not value['publications'] or value['publications'][-1]['state'] == 'applied',
                      'repository_issue.publications', 'the final original publication must be complete')
    return value
