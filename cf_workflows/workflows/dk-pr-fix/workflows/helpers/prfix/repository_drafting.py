"""Closed repository commit-message compiler input; no task or publication execution."""
import copy
import hashlib
from pathlib import Path
import re

from . import drafting
from .core import FORMAT, digest, read_artifact, text

KIND = 'repository_drafting'
ENTRY = 'dk-commit-message'


def validate_request(request):
    if (not isinstance(request, dict) or not {'repository', 'instructions'} <= set(request)
            or set(request) - {'repository', 'instructions', 'logical_run'}
            or not isinstance(request['repository'], str)
            or not re.fullmatch(r'[a-z0-9.-]+/[a-z0-9_.-]+/[a-z0-9_.-]+', request['repository'])):
        raise ValueError('drafting request requires canonical repository and exact instructions only')
    text(request['instructions'], 'exact original instruction')
    if 'logical_run' in request and (not isinstance(request['logical_run'], str)
            or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', request['logical_run'])):
        raise ValueError('invalid logical run')
    return request


def target(request):
    validate_request(request)
    return {'version': 1, 'kind': KIND, 'entry': ENTRY, 'repository': request['repository'],
            'request': copy.deepcopy(request), 'request_digest': digest(request)}


def validate_target(value):
    if (not isinstance(value, dict) or set(value) != {'version', 'kind', 'entry', 'repository',
            'request', 'request_digest'} or type(value['version']) is not int or value['version'] != 1
            or value != target(value['request'])):
        raise ValueError('closed repository drafting target differs')
    return value


def _definitions():
    from .prepare import _definition
    source = Path(__file__).resolve().parent.parent.parent
    return {role: hashlib.sha256(_definition(source, 'agents/' + role + '.yaml')).hexdigest()
            for role in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')}


def capture(root, plan):
    """The original drafting context/readers, bracketed by complete local-change observations."""
    from .capture import resource_digests
    selected = validate_target(plan.get('target'))
    before = drafting.local_changes(root)
    ctx = drafting.context(root, None, plan, {'skill': 'draft-commit-message'}, {'paths': before['paths']})
    resources = resource_digests(root, plan.get('_resources', []))
    definitions = _definitions()
    if before != drafting.local_changes(root) or before['content'] != ctx['evidence']['changes']['content']:
        raise ValueError('local drafting inputs changed during capture')
    changes = ctx['evidence']['changes']
    if not isinstance(changes['head'], str) or not re.fullmatch(r'[0-9a-f]{40}(?:[0-9a-f]{24})?', changes['head']):
        raise ValueError('repository drafting requires an existing local commit')
    return {'version': 1, 'kind': 'repository_drafting_snapshot', 'target': selected,
            'head': changes['head'], 'local_head': changes['head'], 'local_tree': changes['content'],
            'paths': changes['paths'], 'instructions': plan['instructions'], 'settings': plan.get('settings', {}),
            'resource_digests': resources, 'definitions': definitions, 'drafting': ctx}


def subject(root, request, controls, execution_fingerprint):
    selected = target(request)
    execution = text(execution_fingerprint, 'admitted execution fingerprint')
    if (not isinstance(controls, dict) or controls.get('entry') != ENTRY or controls.get('mode') != 'fix'
            or controls.get('finalizers', []) or controls.get('reviewers', []) or controls.get('permissions', {})
            or controls.get('prompts', []) or controls.get('policy', {}) or controls.get('supplied_bindings', {})
            or controls.get('validation_commands', []) or controls.get('assignment_contract', 'legacy') != 'legacy'
            or not isinstance(controls.get('settings', {}), dict)
            or set(controls.get('settings', {})) - {'drafting'}):
        raise ValueError('drafting subject requires the fixed read-only commit-message preset and legacy contract')
    settings = controls.get('settings', {}).get('drafting', {})
    if not isinstance(settings, dict) or set(settings) - {ENTRY}:
        raise ValueError('repository drafting settings belong to commit-message only')
    drafting.settings({'settings': controls.get('settings', {})}, ENTRY)
    partial = {'pr': None, 'target': selected, 'instructions': request['instructions'],
               'settings': copy.deepcopy(controls.get('settings', {})), '_resources': controls.get('resources', [])}
    return {'target': selected, 'root': str(Path(root).resolve(strict=True)), 'controls': copy.deepcopy(controls),
            'execution_fingerprint': execution, 'capture': capture(root, partial)}


def validate_subject(root, request, controls, execution, value):
    if not isinstance(value, dict) or value != subject(root, request, controls, execution):
        raise ValueError('repository drafting subject association differs')
    return value


def validate_plan(root, plan, execution):
    from .prepare import _helper_manifest
    if (not isinstance(plan, dict) or plan.get('format') != FORMAT or plan.get('pr', 'missing') is not None
            or plan.get('fingerprint') != digest({k: v for k, v in plan.items() if k != 'fingerprint'})
            or plan.get('execution_fingerprint') != execution or plan.get('runtime') != {'execution_fingerprint': execution}):
        raise ValueError('repository drafting plan identity differs')
    selected = validate_target(plan.get('target'))
    tasks, stages = plan.get('tasks'), plan.get('stages')
    definitions = _definitions()
    source = Path(__file__).resolve().parent.parent
    expected_run = selected['request'].get('logical_run', 'drafting_' + digest([selected, execution])[:64])
    if (plan.get('logical_run') != expected_run or plan.get('instructions') != selected['request']['instructions']
            or plan.get('mode') != 'fix' or plan.get('authorizations') != {}
            or plan.get('assignment_contract', 'legacy') != 'legacy'
            or plan.get('definitions') != definitions or plan.get('helper_manifest') != _helper_manifest(source)
            or not isinstance(tasks, list) or len(tasks) != 1 or not isinstance(tasks[0], dict)
            or tasks[0].get('skill') != 'draft-commit-message' or tasks[0].get('kind') != 'task'
            or tasks[0].get('definition') != 'leaf' or tasks[0].get('definition_digest') != definitions['leaf']
            or tasks[0].get('writes') is not False or tasks[0].get('implementation') != digest(plan['helper_manifest'])
            or tasks[0].get('runtime_fingerprint') != execution
            or not isinstance(stages, list) or len(stages) != 1 or stages[0].get('kind') != 'tasks'
            or stages[0].get('phase') != 'tasks' or stages[0].get('review') is not False
            or stages[0].get('groups') != [{'id': 'group_1', 'tasks': [{'id': tasks[0]['id']}], 'concurrency': 1}]
            or plan.get('options', {}).get('permissions', {})):
        raise ValueError('repository drafting compiler binding differs')
    current = capture(root, {**plan, '_resources': list(plan.get('resources', {}))})
    if plan.get('snapshot') != current or plan.get('resources') != current['resource_digests']:
        raise ValueError('local drafting inputs changed or capture differs')
    return plan


def prepare_drafting(root, request, controls, execution):
    from .prepare import prepare
    value = subject(root, request, controls, execution)
    return prepare(root, request, controls, execution, drafting_subject=value)


_TABLES = ('groups', 'reservations', 'deadlines', 'extensions', 'claims', 'submissions',
    'report_rejections', 'accepted_reports', 'operations', 'publication_intents',
    'publication_aliases', 'publication_events', 'publication_effects', 'publication_lock',
    'local_commits', 'native_failures', 'review_rounds', 'ci_observations')


def _owner(ledger, plan, reference):
    ident = digest(['drafting_prepare_binding', plan['logical_run']])
    row = ledger.db.execute('SELECT * FROM operations WHERE id=?', (ident,)).fetchone()
    if row is not None and (dict(row) != {'id': ident, 'kind': 'drafting_prepare_binding',
            'input': plan['fingerprint'], 'state': 'complete', 'result': reference}
            or read_artifact(ledger.root, row['result']) != plan
            or ledger.db.execute('SELECT 1 FROM groups LIMIT 1').fetchone()):
        raise ValueError('logical run already initialized for another drafting plan')
    return ident, row


def bind(ledger, plan, reference, *, existed):
    with ledger.transaction():
        ident, row = _owner(ledger, plan, reference)
        if row is not None:
            return
        if existed or any(ledger.db.execute('SELECT 1 FROM ' + table + ' LIMIT 1').fetchone() for table in _TABLES):
            raise ValueError('unbound existing logical run cannot become a drafting plan')
        ledger.db.execute('INSERT INTO operations(id,kind,input,state,result) VALUES(?,?,?,?,?)',
                         (ident, 'drafting_prepare_binding', plan['fingerprint'], 'complete', reference))


def verify_binding(root, plan, reference):
    from .core import Ledger
    with Ledger(root, plan['logical_run'], None, read_only=True) as ledger:
        if _owner(ledger, plan, reference)[1] is None:
            raise ValueError('repository drafting ownership missing')
