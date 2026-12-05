"""Fixed repository-only alternatives compiler input; no Walk or dispatch authority."""
import copy
import hashlib
from pathlib import Path
import re

from . import alternatives
from .core import digest, read_artifact, text

KIND = 'issue-alternatives'
SUBJECT = 'issue-alternatives-subject-v1'


def capture(root, controls):
    """Observe a clean local commit and complete consumed guidance/resource bytes."""
    from .app import git
    from .capture import resource_digests
    root = Path(root).resolve(strict=True)
    target = git(root, 'rev-parse', '--verify', 'HEAD^{commit}').decode().strip()
    tree = git(root, 'rev-parse', '--verify', 'HEAD^{tree}').decode().strip()
    if git(root, 'status', '--porcelain=v1', '--untracked-files=all', '-z'):
        raise ValueError('local issue capture changed: clean checkout required')
    names = git(root, 'ls-files', '-z').decode('utf-8').split('\0')
    guidance = {}
    for name in sorted(n for n in names if n and Path(n).name == 'AGENTS.md'):
        # Reuse the original bounded, no-symlink resource reader before retaining text.
        expected = resource_digests(root, [name])[name]
        raw = git(root, 'show', target + ':' + name)
        if len(raw) > 1 << 20 or hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError('local issue guidance changed or exceeded 1 MiB')
        guidance[name] = {'sha256': expected, 'text': raw.decode('utf-8')}
    if len(guidance) > alternatives.MAX_READABLE:
        raise ValueError('too many local issue guidance files')
    pinned = alternatives.pins(root, scope='whole-problem', pr=None, target=target, head=None,
                               priority=list(guidance))
    resources = resource_digests(root, controls.get('resources', []))
    if (git(root, 'rev-parse', '--verify', 'HEAD^{commit}').decode().strip() != target or
            git(root, 'rev-parse', '--verify', 'HEAD^{tree}').decode().strip() != tree or
            git(root, 'status', '--porcelain=v1', '--untracked-files=all', '-z')):
        raise ValueError('local issue capture changed during preparation')
    return {'target': target, 'target_tree': tree, 'pins': pinned, 'guidance': guidance,
            'resource_digests': resources, 'dirty': False}


def subject(root, request, controls, execution_fingerprint):
    alternatives.validate_issue_request(request)
    execution = text(execution_fingerprint, 'admitted execution fingerprint')
    if 'logical_run' in request and not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', request['logical_run']):
        raise ValueError('invalid logical run')
    if not isinstance(controls, dict):
        raise ValueError('issue subject requires fixed YAML controls')
    entry = controls.get('entry')
    settings = controls.get('settings', {})
    if (entry not in ('dk-issue-alternatives', 'dk-alternatives-review') or controls.get('mode') != 'review'
            or controls.get('finalizers', []) or controls.get('reviewers', [])
            or controls.get('permissions', {}) or controls.get('prompts', []) or controls.get('policy', {})
            or controls.get('assignment_contract', 'legacy') != 'legacy'
            or controls.get('validation_commands', []) or controls.get('supplied_bindings', {})
            or not isinstance(settings, dict) or set(settings) - {'alternatives'}):
        raise ValueError('issue subject requires the fixed read-only whole-problem entry and legacy contract')
    selected = alternatives.settings(settings.get('alternatives'), entry=entry, mode='review',
                                      adapter='issue-alternatives', request=request)
    if selected['delegate'] != 'dk-issue-alternatives' or selected['through'] != 'analysis':
        raise ValueError('issue subject requires whole-problem through analysis')
    return {'kind': SUBJECT, 'repository': request['repository'], 'root': str(Path(root).resolve(strict=True)),
            'request': copy.deepcopy(request), 'controls': copy.deepcopy(controls),
            'execution_fingerprint': execution, 'capture': capture(root, controls)}


def validate_subject(root, request, controls, execution, value):
    if not isinstance(value, dict) or value != subject(root, request, controls, execution):
        raise ValueError('issue subject association differs')
    return value


def validate_plan(root, plan, execution):
    """Complete immutable compiler association checked before any protocol Ledger access."""
    from .prepare import _definition, _helper_manifest
    if (not isinstance(plan, dict) or plan.get('kind') != KIND or plan.get('pr', 'missing') is not None
            or plan.get('execution_fingerprint') != execution or plan.get('runtime') != {'execution_fingerprint': execution}
            or plan.get('fingerprint') != digest({k: v for k, v in plan.items() if k != 'fingerprint'})):
        raise ValueError('issue plan identity differs')
    value = plan.get('issue_subject')
    if not isinstance(value, dict):
        raise ValueError('issue subject missing')
    try:
        current = subject(root, plan['issue_request'], value['controls'], execution)
    except (KeyError, TypeError):
        raise ValueError('issue subject malformed') from None
    if value != current or plan.get('snapshot') != current['capture']:
        raise ValueError('local issue capture changed or issue subject differs')
    source = Path(__file__).resolve().parent.parent
    definitions = {role: hashlib.sha256(_definition(source.parent, 'agents/' + role + '.yaml')).hexdigest()
                   for role in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')}
    tasks, stages = plan.get('tasks'), plan.get('stages')
    if (plan.get('repository') != current['repository'] or plan.get('instructions') != current['request']['instructions']
            or plan.get('mode') != 'review' or plan.get('authorizations') != {}
            or plan.get('definitions') != definitions or plan.get('helper_manifest') != _helper_manifest(source)
            or plan.get('resources') != current['capture']['resource_digests']
            or plan.get('settings') != current['controls'].get('settings', {})
            or not isinstance(tasks, list) or len(tasks) != 1 or tasks[0].get('kind') != 'alternatives'
            or tasks[0].get('writes') is not False or tasks[0].get('definition_digest') != definitions[tasks[0]['definition']]
            or tasks[0].get('implementation') != digest(plan['helper_manifest'])
            or tasks[0].get('runtime_fingerprint') != execution
            or not isinstance(stages, list) or [(s.get('kind'), s.get('phase')) for s in stages] != [('alternatives', 'tasks')]):
        raise ValueError('issue plan compiler binding differs')
    selected = alternatives.settings(current['controls'].get('settings', {}).get('alternatives'),
        entry=current['controls']['entry'], mode='review', adapter=tasks[0]['skill'], request=current['request'])
    if tasks[0].get('alternatives') != selected:
        raise ValueError('issue plan alternatives controls differ')
    expected = current['request'].get('logical_run', 'issue_' + digest(current)[:64])
    if plan.get('logical_run') != expected:
        raise ValueError('issue plan logical run differs')
    return plan


def prepare_issue(root, request, controls, execution):
    from .prepare import prepare
    value = subject(root, request, controls, execution)
    return prepare(root, request, controls, execution, issue_subject=value)


# Exact current core application tables. No extra schema or issue state store.
_TABLES = ('groups', 'reservations', 'deadlines', 'extensions', 'claims', 'submissions',
    'report_rejections', 'accepted_reports', 'operations', 'publication_intents',
    'publication_aliases', 'publication_events', 'publication_effects', 'publication_lock',
    'local_commits', 'native_failures', 'review_rounds', 'ci_observations')


def _owner(ledger, plan, reference):
    ident = digest(['issue_prepare_binding', plan['logical_run']])
    row = ledger.db.execute('SELECT * FROM operations WHERE id=?', (ident,)).fetchone()
    if row is not None:
        if (dict(row) != {'id': ident, 'kind': 'issue_prepare_binding', 'input': plan['fingerprint'],
                         'state': 'complete', 'result': reference}
                or read_artifact(ledger.root, row['result']) != plan
                or ledger.db.execute('SELECT 1 FROM groups LIMIT 1').fetchone()):
            raise ValueError('logical run already initialized for another issue plan')
    return ident, row


def bind(ledger, plan, reference, *, existed):
    """Serialize first ownership in the existing operation journal after full plan validation."""
    with ledger.transaction():
        ident, row = _owner(ledger, plan, reference)
        if row is not None:
            return
        if existed or any(ledger.db.execute('SELECT 1 FROM ' + table + ' LIMIT 1').fetchone()
                          for table in _TABLES):
            raise ValueError('unbound existing logical run cannot become an issue plan')
        ledger.db.execute('INSERT INTO operations(id,kind,input,state,result) VALUES(?,?,?,?,?)',
                         (ident, 'issue_prepare_binding', plan['fingerprint'], 'complete', reference))


def verify_binding(root, plan, reference):
    from .core import Ledger
    with Ledger(root, plan['logical_run'], None, read_only=True) as ledger:
        if _owner(ledger, plan, reference)[1] is None:
            raise ValueError('issue plan ownership missing')
