"""Closed repository drafting preparation and retained commit-message lifecycle."""
import copy
import hashlib
from pathlib import Path
import re

from . import drafting
from .core import FORMAT, canonical, digest, read_artifact, text

KIND = 'repository_drafting'
ENTRY = 'dk-commit-message'
ISSUE_ENTRY = 'dk-issue'
# The current bundled draft-issue adapter in the original issue.yml preset.
ISSUE_ADAPTER = '8568b509c775e03611809cde0affc499d01d92a145547d5c0de8edfdf97c5d3c'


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


def target(request, *, entry=ENTRY):
    validate_request(request)
    if entry not in (ENTRY, ISSUE_ENTRY):
        raise ValueError('unsupported repository drafting entry')
    return {'version': 1, 'kind': KIND, 'entry': entry, 'repository': request['repository'],
            'request': copy.deepcopy(request), 'request_digest': digest(request)}


def validate_target(value):
    if (not isinstance(value, dict) or set(value) != {'version', 'kind', 'entry', 'repository',
            'request', 'request_digest'} or type(value['version']) is not int or value['version'] != 1
            or value != target(value['request'], entry=value['entry'])):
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
    issue = selected['entry'] == ISSUE_ENTRY
    before = drafting.local_changes(root, retain_untracked=issue)
    adapter = drafting.ENTRIES[selected['entry']]['adapter']
    ctx = drafting.context(root, None, plan, {'skill': adapter}, {'paths': before['paths']})
    resources = resource_digests(root, plan.get('_resources', []))
    definitions = _definitions()
    if (before != drafting.local_changes(root, retain_untracked=issue)
            or not issue and before['content'] != ctx['evidence']['changes']['content']):
        raise ValueError('local drafting inputs changed during capture')
    changes = before if issue else ctx['evidence']['changes']
    if not isinstance(changes['head'], str) or not re.fullmatch(r'[0-9a-f]{40}(?:[0-9a-f]{24})?', changes['head']):
        raise ValueError('repository drafting requires an existing local commit')
    return {'version': 1, 'kind': 'repository_drafting_snapshot', 'target': selected,
            'head': changes['head'], 'local_head': changes['head'], 'local_tree': changes['content'],
            'paths': changes['paths'], 'instructions': plan['instructions'], 'settings': plan.get('settings', {}),
            'resource_digests': resources, 'definitions': definitions, 'drafting': ctx,
            **({'repository_changes': changes} if issue else {})}


def subject(root, request, controls, execution_fingerprint, *, entry=ENTRY):
    selected = target(request, entry=entry)
    execution = text(execution_fingerprint, 'admitted execution fingerprint')
    permissions = controls.get('permissions', {}) if isinstance(controls, dict) else None
    read_only = permissions == {} or (entry == ISSUE_ENTRY and isinstance(permissions, dict)
        and set(permissions) <= {'create_issue', 'edit_issue'} and all(value is False for value in permissions.values()))
    if (not isinstance(controls, dict) or controls.get('entry') != entry or controls.get('mode') != 'fix'
            or controls.get('finalizers', []) or controls.get('reviewers', []) or not read_only
            or controls.get('prompts', []) or controls.get('policy', {}) or controls.get('supplied_bindings', {})
            or controls.get('validation_commands', []) or controls.get('assignment_contract', 'legacy') != 'legacy'
            or not isinstance(controls.get('settings', {}), dict)
            or set(controls.get('settings', {})) - {'drafting'}):
        raise ValueError('drafting subject requires the fixed read-only drafting preset and legacy contract')
    settings = controls.get('settings', {}).get('drafting', {})
    if not isinstance(settings, dict) or set(settings) - {entry}:
        raise ValueError('repository drafting settings belong to the selected entry only')
    options, requested = drafting.settings({'settings': controls.get('settings', {})}, entry)
    if entry == ISSUE_ENTRY and (options['labels'] or options['assignees'] or requested['metadata']
                               or requested['issue'] is not None):
        raise ValueError('repository issue metadata and updates await provider-bound capture')
    if entry == ISSUE_ENTRY and (controls.get('tasks') != ['draft-issue', {'stage': 'publication'}]
            or controls.get('accounts', []) or not isinstance(controls.get('adapters'), dict)
            or set(controls['adapters']) != {'draft-issue'} or digest({key: value for key, value in
                controls['adapters']['draft-issue'].items() if key not in ('resources', 'history', 'head_sensitive', 'cacheable')}) != ISSUE_ADAPTER
            or any(canonical(controls['adapters']['draft-issue'].get(key, default)) != canonical(default) for key, default in
                   (('resources', []), ('history', False), ('head_sensitive', False), ('cacheable', True)))):
        raise ValueError('repository issue drafting requires its original fixed adapter and preset')
    partial = {'pr': None, 'target': selected, 'instructions': request['instructions'],
               'settings': copy.deepcopy(controls.get('settings', {})), '_resources': controls.get('resources', [])}
    return {'target': selected, 'root': str(Path(root).resolve(strict=True)), 'controls': copy.deepcopy(controls),
            'execution_fingerprint': execution, 'capture': capture(root, partial)}


def validate_subject(root, request, controls, execution, value):
    selected = value.get('target') if isinstance(value, dict) else None
    entry = selected.get('entry') if isinstance(selected, dict) else None
    if not isinstance(value, dict) or value != subject(root, request, controls, execution, entry=entry):
        raise ValueError('repository drafting subject association differs')
    return value


def _validate_immutable(root, plan, execution):
    from .prepare import _helper_manifest
    if (not isinstance(plan, dict) or plan.get('format') != FORMAT or plan.get('pr', 'missing') is not None
            or plan.get('fingerprint') != digest({k: v for k, v in plan.items() if k != 'fingerprint'})
            or plan.get('execution_fingerprint') != execution or plan.get('runtime') != {'execution_fingerprint': execution}):
        raise ValueError('repository drafting plan identity differs')
    selected = validate_target(plan.get('target'))
    issue = selected['entry'] == ISSUE_ENTRY
    tasks, stages = plan.get('tasks'), plan.get('stages')
    definitions = _definitions()
    source = Path(__file__).resolve().parent.parent
    expected_run = selected['request'].get('logical_run', 'drafting_' + digest([selected, execution])[:64])
    if (plan.get('logical_run') != expected_run or plan.get('instructions') != selected['request']['instructions']
            or plan.get('mode') != 'fix' or plan.get('authorizations') != {}
            or plan.get('assignment_contract', 'legacy') != 'legacy'
            or plan.get('definitions') != definitions or plan.get('helper_manifest') != _helper_manifest(source)
            or not isinstance(tasks, list) or len(tasks) != 1 or not isinstance(tasks[0], dict)
            or tasks[0].get('skill') != drafting.ENTRIES[selected['entry']]['adapter'] or tasks[0].get('kind') != 'task'
            or tasks[0].get('definition') != 'leaf' or tasks[0].get('definition_digest') != definitions['leaf']
            or tasks[0].get('writes') is not False or tasks[0].get('implementation') != digest(plan['helper_manifest'])
            or tasks[0].get('runtime_fingerprint') != execution
            or not isinstance(stages, list) or len(stages) != (2 if issue else 1) or stages[0].get('kind') != 'tasks'
            or stages[0].get('phase') != 'tasks' or stages[0].get('review') is not False
            or stages[0].get('groups') != [{'id': 'group_1', 'tasks': [{'id': tasks[0]['id']}], 'concurrency': 1}]
            or any(plan.get('options', {}).get('permissions', {}).values())
            or not issue and plan.get('options', {}).get('permissions', {})):
        raise ValueError('repository drafting compiler binding differs')
    if issue and (stages[1] != {'kind': 'publication', 'phase': 'tasks', 'id': 'stage_2'}
            or set(plan['options'].get('permissions', {})) - {'create_issue', 'edit_issue'}
            or any(value is not False for value in plan['options'].get('permissions', {}).values())):
        raise ValueError('repository issue drafting preset differs')
    return plan


def validate_plan(root, plan, execution):
    _validate_immutable(root, plan, execution)
    current = capture(root, {**plan, '_resources': list(plan.get('resources', {}))})
    if plan.get('snapshot') != current or plan.get('resources') != current['resource_digests']:
        raise ValueError('local drafting inputs changed or capture differs')
    return plan


def prepare_drafting(root, request, controls, execution, *, entry=ENTRY):
    from .prepare import prepare
    value = subject(root, request, controls, execution, entry=entry)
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


OPERATIONS = frozenset({'claim', 'native_accept', 'check_prepare', 'task_status', 'coverage',
                        'alignment_gate', 'completion'})


def guard(plan, operation, inputs, *, native_delivery=False):
    """Finite internal route: JSON never chooses validators or internal acceptance."""
    issue = validate_target(plan.get('target'))['entry'] == ISSUE_ENTRY
    common = {'plan', 'publication', '_operation'}
    allowed = {
        'claim': {'task', 'turns', 'cycle', 'payload'},
        'native_accept': {'claim', 'mode', 'round', 'results'},
        'check_prepare': {'claim', 'agent', 'round'},
        'task_status': {'claim'}, 'coverage': set(), 'alignment_gate': set(), 'completion': set(),
    }
    if native_delivery and operation in {'accept', 'turn_result'}:
        # Only action.dispatch's original native_accept branch supplies this bit.
        if inputs.get('publication'):
            raise ValueError('repository drafting cannot publish')
        return
    if issue and operation == 'publication_list':
        allowed[operation] = {'kind'}
        if inputs.get('kind', 'ordinary') != 'ordinary':
            raise ValueError('repository issue drafting permits only its empty ordinary publication barrier')
    if (operation not in allowed or not isinstance(inputs, dict)
            or set(inputs) - common - allowed[operation] or inputs.get('publication')):
        raise ValueError('operation or controls outside closed repository drafting lifecycle')
    if operation == 'claim':
        if (inputs.get('task') != plan['tasks'][0]['id']
                or 'turns' in inputs and (type(inputs['turns']) is not int or inputs['turns'] != plan['turns'])
                or not isinstance(inputs.get('payload', {}), dict)
                or 'cycle' in inputs and (type(inputs['cycle']) is not int or inputs['cycle'] < 0)):
            raise ValueError('repository drafting claim differs from fixed task')


def bound_plan(ledger):
    ident = digest(['drafting_prepare_binding', ledger.logical_run])
    row = ledger.db.execute('SELECT * FROM operations WHERE id=?', (ident,)).fetchone()
    if row is None:
        raise ValueError('repository drafting owner is unavailable')
    plan = read_artifact(ledger.root, row['result'])
    _validate_immutable(ledger.root, plan, plan.get('execution_fingerprint'))
    _, retained = _owner(ledger, plan, row['result'])
    if retained is None:
        raise ValueError('repository drafting owner is unavailable')
    return plan


def assignment(ledger, plan, task, claim, value):
    """Join original delivery to the original route, rather than another valid graph."""
    from . import app
    snapshot = value.get('snapshot', {})
    invocation = value.get('invocation')
    if (value.get('format') != FORMAT or value.get('claim') != claim['id'] or value.get('task') != task
            or value.get('instructions') != plan['instructions'] or value.get('settings') != plan['settings']
            or snapshot.get('kind') != 'repository_drafting_snapshot' or snapshot.get('target') != plan['target']
            or snapshot.get('instructions') != plan['instructions'] or snapshot.get('settings') != plan['settings']
            or snapshot.get('definitions') != plan['definitions'] or snapshot.get('resource_digests') != plan['resources']
            or value.get('drafting') != snapshot.get('drafting') or value.get('authorization') != {}
            or value.get('findings') != [] or value.get('verified_existing_fixes') != {}
            or type(invocation) is not int or invocation < 0 or not isinstance(value.get('payload'), dict)
            or claim['task'] != task['id'] or task != plan['tasks'][0]):
        raise ValueError('repository drafting original assignment association differs')
    fingerprint = app._fingerprint(snapshot, task)
    if value['payload']:
        fingerprint = digest([fingerprint, value['payload']])
    fingerprint = digest([fingerprint, invocation])
    key = 'claim_' + digest([plan['logical_run'], task['id'], fingerprint, invocation])
    if claim['fingerprint'] != fingerprint or claim['id'] != key:
        raise ValueError('repository drafting original claim route differs')
    expected = app._initial_assignment(ledger.root, None, ledger, plan, task, snapshot,
                                       value['payload'], key, invocation)
    expected['drafting'] = snapshot['drafting']
    if value != expected:
        raise ValueError('repository drafting complete original assignment differs')
    return value


def current(ledger, snapshot, task, *, claim_id=None):
    """One canonical accepted chain, with original native evidence and current inputs."""
    from . import app
    plan = bound_plan(ledger)
    wanted = app._fingerprint(snapshot, task)
    if claim_id is None:
        rows = ledger.db.execute("SELECT * FROM claims WHERE task=? AND state='complete' AND coverage=? ORDER BY rowid DESC",
                                 (task['id'], wanted)).fetchall()
        if not rows:
            return None
        claim = dict(rows[0])
    else:
        claim = app._claim(ledger, claim_id)
        if claim['task'] != task['id'] or claim['state'] != 'complete' or claim['coverage'] != wanted:
            return None
    delivered = assignment(ledger, plan, task, claim, read_artifact(ledger.root, claim['assignment']))
    wrapper = read_artifact(ledger.root, claim['report'])
    accepted = ledger.db.execute('SELECT * FROM accepted_reports WHERE reference=?', (claim['report'],)).fetchone()
    if not isinstance(wrapper, dict) or set(wrapper) != {'claim', 'agent', 'round', 'report'}:
        raise ValueError('repository drafting native report wrapper differs')
    submission = ledger.db.execute('SELECT * FROM submissions WHERE claim_id=? AND round=?',
                                    (claim['id'], wrapper['round'])).fetchone()
    latest = ledger.db.execute('SELECT max(round) FROM submissions WHERE claim_id=?', (claim['id'],)).fetchone()[0]
    if (type(wrapper['round']) is not int or not 0 <= wrapper['round'] <= 3 or wrapper['round'] != latest
            or wrapper['claim'] != claim['id'] or wrapper['agent'] != claim['agent'] or not accepted or not submission
            or not re.fullmatch(r'agent_[a-f0-9]{32}', claim['agent'])
            or accepted['task'] != task['id'] or accepted['kind'] != task['kind']
            or accepted['fingerprint'] != claim['coverage'] or accepted['agent'] != claim['agent']
            or submission['agent'] != claim['agent'] or submission['report'] != accepted['report']
            or app.bounded_json(accepted['report']) != wrapper['report']):
        raise ValueError('repository drafting accepted native association differs')
    app.verify_evidence(ledger.root, wrapper['report'])
    app.verify_findings(wrapper['report'], {row['id'] for row in wrapper['report']['evidence']})
    if not app.verify_report(ledger.root, task, wrapper['report']):
        raise ValueError('repository drafting accepted report is incomplete')
    drafting.check(ledger.root, plan, wrapper['report'], delivered)
    return claim


def covered(root, ledger, plan):
    from . import app
    snapshot = app._snapshot(root, None, plan)
    missing, reports = [], []
    for task in plan['tasks']:
        if task['required']:
            retained = current(ledger, snapshot, task)
            if retained is None:
                missing.append(task['id'])
            else:
                reports.append(retained['report'])
    complete = not missing
    return {'target': plan['target'], 'complete': complete, 'missing': missing, 'reports': reports,
            'input_digest': digest(snapshot), 'waiting': False, 'settled': complete}


def public_proof(value):
    """Closed original completion coordinates, never an acceptance or a task input."""
    from .core import ARTIFACT
    fields = {'version', 'kind', 'plan', 'completion_operation', 'plan_fingerprint',
              'logical_run', 'target_digest', 'input_digest', 'reports'}
    if (not isinstance(value, dict) or set(value) != fields or type(value['version']) is not int
            or value['version'] != 1 or value['kind'] != 'repository-drafting-public-proof-v1'
            or not isinstance(value['plan'], str) or not ARTIFACT.fullmatch(value['plan'])
            or any(not isinstance(value[k], str) or not re.fullmatch(r'[0-9a-f]{64}', value[k])
                   for k in ('completion_operation', 'plan_fingerprint', 'target_digest', 'input_digest'))
            or not isinstance(value['logical_run'], str)
            or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', value['logical_run'])
            or not isinstance(value['reports'], list) or len(value['reports']) != 1
            or any(not isinstance(ref, str) or not ARTIFACT.fullmatch(ref) for ref in value['reports'])):
        raise ValueError('closed original repository drafting proof differs')
    return value


def completion(root, ledger, plan, *, plan_reference=None, operation=None):
    result = covered(root, ledger, plan)
    value = {**result, 'kind': 'repository_drafting_completion', 'ready': False, 'clean_review': False,
            'verified': False, 'provisional': {'provisional': False, 'kind': 'not_applicable_repository'},
            'unresolved': [], 'withheld': []}
    if plan_reference is not None or operation is not None:
        if (read_artifact(root, plan_reference) != plan or _owner(ledger, plan, plan_reference)[1] is None
                or not isinstance(operation, str) or not re.fullmatch(r'[0-9a-f]{64}', operation)):
            raise ValueError('original completion plan or operation differs')
        value['repository_drafting'] = public_proof({
            'version': 1, 'kind': 'repository-drafting-public-proof-v1', 'plan': plan_reference,
            'completion_operation': operation, 'plan_fingerprint': plan['fingerprint'],
            'logical_run': plan['logical_run'], 'target_digest': digest(plan['target']),
            'input_digest': result['input_digest'], 'reports': result['reports']}) if result['complete'] else None
    return value


def alignment(plan, snapshot):
    return {'target': plan['target'], 'input_digest': digest(snapshot), 'outcome': 'not_applicable_repository',
            'retained': False, 'gated': False, 'release': None, 'clean_review': False, 'ready': False}


def publications(root, plan):
    """The original issue stage is retained, with no authorized publication."""
    validate_plan(root, plan, plan['execution_fingerprint'])
    if plan['target']['entry'] != ISSUE_ENTRY or plan['authorizations'] or any(plan['options']['permissions'].values()):
        raise ValueError('repository issue publication authority is unavailable')
    return {'items': []}


def checkpoint(operation, root, ledger, plan, inputs, output):
    """Every local checkpoint is a current proof; reconcile stays historical."""
    from . import app
    if operation == 'publication_list':
        return output == publications(root, plan)
    if operation in {'coverage', 'completion'}:
        expected = (covered(root, ledger, plan) if operation == 'coverage' else
                    completion(root, ledger, plan, plan_reference=inputs['plan'], operation=inputs['_operation']))
        return canonical(output) == canonical(expected) if operation == 'completion' else output == expected
    snapshot = app._snapshot(root, None, plan)
    if operation == 'alignment_gate':
        return output == alignment(plan, snapshot)
    ident = output.get('claim') if operation == 'claim' else inputs['claim']
    claim = app._claim(ledger, ident)
    task = app._task(plan, claim['task'])
    delivered = assignment(ledger, plan, task, claim, read_artifact(root, claim['assignment']))
    if claim['state'] == 'complete':
        retained = current(ledger, snapshot, task, claim_id=ident)
        if retained is None:
            return False
        if operation == 'check_prepare' or operation == 'native_accept' and not output.get('complete'):
            return False  # A completed session never authorizes an old continuation.
        if operation in {'native_accept', 'task_status'} or operation == 'claim' and not output.get('invoke'):
            if output.get('report') != claim['report'] or output.get('claim') != claim['id']:
                return False
        if operation == 'native_accept':
            from action import native_acceptance
            selected, delivered_inputs = native_acceptance(inputs)
            wrapper = read_artifact(root, claim['report'])
            return (selected['agent'] == wrapper['agent'] and app.decode_native_report(selected.get('report')) == wrapper['report']
                    and delivered_inputs.get('round', 0) == wrapper['round'] and output.get('agent') == wrapper['agent'])
        return True
    if claim['state'] not in {'claimed', 'incomplete'} or not app.continuation_current(root, None, ledger, plan, claim, delivered):
        return False
    if operation == 'claim':
        return output.get('invoke') is True and output.get('task_input') == delivered
    if operation == 'check_prepare':
        if claim['state'] != 'incomplete' or claim['agent'] != inputs['agent']:
            return False
        from action import dispatch
        return output == dispatch('check_prepare', root, None, ledger, plan, inputs)
    if operation == 'native_accept':
        from action import native_acceptance
        selected, delivered_inputs = native_acceptance(inputs)
        if claim['agent'] != selected['agent'] or output.get('agent') != claim['agent']:
            return False
        if output.get('retry'):
            failure = ledger.db.execute('SELECT * FROM native_failures WHERE claim_id=? AND round=?',
                (claim['id'], int(inputs.get('mode', 'initial') == 'retry'))).fetchone()
            reservation = ledger.db.execute('SELECT * FROM reservations WHERE name=? AND operation=?',
                ('native-retry:' + claim['id'], 'original-session-retry')).fetchone()
            return bool(failure and reservation and reservation['amount'] == 1
                and failure['agent'] == selected['agent'] and failure['classification'] == selected.get('failure_class')
                and failure['unsafe'] == selected.get('unsafe_failure_class', '')
                and failure['diagnostic'] == selected.get('error', '')
                and output.get('task_input', {}).get('assignment_reference') == claim['assignment'])
        wrapper = read_artifact(root, claim['report'])
        round_number = delivered_inputs.get('round', 0)
        submission = ledger.db.execute('SELECT * FROM submissions WHERE claim_id=? AND round=?',
            (claim['id'], round_number)).fetchone()
        rejection = ledger.db.execute('SELECT * FROM report_rejections WHERE claim_id=? AND round=?',
            (claim['id'], round_number)).fetchone()
        raw_report = selected.get('report')
        report = app.decode_native_report(raw_report)
        retained_report = wrapper.get('report')
        return bool(output.get('report') == claim['report'] and wrapper.get('claim') == claim['id']
            and wrapper.get('agent') == claim['agent'] and wrapper.get('round') == round_number
            and retained_report == report
            and (submission and submission['agent'] == claim['agent'] and app.bounded_json(submission['report']) == report
                 or rejection and rejection['agent'] == claim['agent'] and app.bounded_json(rejection['report']) == raw_report)
            and output.get('complete') is False)
    return False
