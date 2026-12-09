"""Upgrade, backup and restore of suite-owned state roots (contracts v2/v3, #37/#13).

Both the library `$XDG_STATE_HOME/cf-workflows` root and engine-selected
`agent-workflow/plugin-state/repositories/<workspace hash>/cf-workflows/ledger`
resources are retained. The catalog refuses foreign files and unjustified
store tables. Read transactions, data versions and file fingerprints establish
one stable application-state snapshot. Engine-and-application recovery requires
all related controllers and helper writers stopped: the engine maintenance
commands are separate snapshots, not a shared transaction with helper stores.

Restore verifies and stages every root before publication, never merges, and
retains original allowances, claims, uncertain effects, writer fences and
admitted resources. Upgrade journals one pre-upgrade backup of both roots.
The real engine adapter uses the maintenance CLI at source pin a234609; no
released engine or live provider recovery is qualified here.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
import time

from cf_workflows import admission, dk_pr_fix, installed_recovery, installed_issue_journal
from cf_workflows.validator_binding import BindingError

SUITE_DIR = 'cf-workflows'
LEGACY_FORMAT = 'cf-workflows-state-backup-v1'
PREVIOUS_FORMAT = 'cf-workflows-state-backup-v2'
FORMAT = 'cf-workflows-state-backup-v3'
UPGRADE_FORMAT = 'cf-workflows-upgrade-v1'
JOURNAL = 'upgrade.json'
UPGRADES = 'upgrades'
MARKER = dk_pr_fix.STATE_MARKER
LIBRARY_NAMESPACE = r'repositories/[0-9a-f]{32}/'
MOUNTED_NAMESPACE = r'mounted/[0-9a-f]{64}/'
NAMESPACE = r'(?:' + LIBRARY_NAMESPACE + '|' + MOUNTED_NAMESPACE + ')'
MOUNTED_PARENT = Path('agent-workflow/plugin-state/repositories')
RUN = NAMESPACE + r'runs/[0-9a-f]{64}'
IDENTITY = 'identity: suite, kind and binding of this record'

# Every SQLite store, the schema version this release writes, the versions it can
# migrate, and why each table is retained (contract: minimal retention).
STORES = {
    'configuration': {
        'path': r'configuration\.sqlite3', 'kind': 'configuration_state', 'version': 1,
        'tables': {'meta': IDENTITY,
                   'acceptances': 'analysis: semantic acceptance per unit with its native result reference',
                   'assessments': 'analysis: the units each accepted session judged together',
                   'questions': 'recovery: a clarification verdict retained before its gate opens',
                   'writes': 'recovery: configuration write intents, dispatch counts and receipts'}},
    'prose': {
        'path': r'prose/[0-9a-f]{32}\.sqlite3', 'kind': 'prose_state', 'version': 1,
        'tables': {'meta': IDENTITY,
                   'passes': 'recovery: each claimed pass, its intent and accepted result',
                   'units': 'analysis: accepted per-file outputs that unchanged reruns reuse'}},
    'run': {
        'path': RUN + r'\.sqlite', 'kind': None, 'version': 3, 'migrates': (1, 2),
        'tables': {'groups': 'identity: the logical run and its PR',
                   'reservations': 'evidence: consumed allowances and their original ceilings',
                   'deadlines': 'evidence: absolute deadlines and their original starts',
                   'extensions': 'evidence: explicit continuation grants with their authorization',
                   'claims': 'recovery: occurrence claims, assignments and accepted coverage',
                   'submissions': 'evidence: each submitted native report',
                   'report_rejections': 'evidence: rejected reports and why',
                   'accepted_reports': 'analysis: accepted reports reused while their fingerprint holds',
                   'operations': 'recovery: replay-safe helper operation results',
                   'publication_intents': 'recovery: exact publication intents, states and receipts',
                   'publication_aliases': 'recovery: equivalent intent identities',
                   'publication_events': 'evidence: append-only publication history',
                   'publication_effects': 'recovery: unique observed external effects',
                   'publication_lock': 'recovery: the one unsettled publication',
                   'local_commits': 'recovery: local commit intents',
                   'native_failures': 'evidence: classified native failures',
                   'review_rounds': 'recovery: the round basis each review claim charged',
                   'ci_observations': 'evidence: exact-head CI observations'}},
    'ci_registry': {
        'path': NAMESPACE + r'registry/ci-tests\.sqlite', 'kind': None, 'version': 0,
        'tables': {'observations': 'evidence: named test outcomes and diagnostic lines of exact CI attempts',
                   'reads': 'recovery: successful-attempt log reads completed for each saved failure-set digest'}},
    'feedback': {
        'path': RUN + r'\.feedback\.sqlite', 'kind': 'feedback_state', 'version': 1,
        'tables': {'meta': IDENTITY, 'sources': 'recovery: feedback source identities',
                   'assessments': 'analysis: implementation dispositions and response obligations',
                   'replies': 'evidence: answering replies and resolution'}},
    'decisions': {
        'path': RUN + r'\.decisions\.sqlite', 'kind': 'decisions_state', 'version': 1,
        'tables': {'meta': IDENTITY, 'results': 'analysis: sourced decision results',
                   'rejections': 'evidence: rejected session results'}},
    'reconciliation': {
        'path': RUN + r'\.reconciliation\.sqlite', 'kind': 'decisions_reconciliation', 'version': 1,
        'tables': {'meta': IDENTITY + ', and the discussion baseline the request was issued against',
                   'results': 'analysis: installed decision results and their source bindings',
                   'answers': 'evidence: accepted clarification answers'}},
    'alignment': {
        'path': RUN + r'(?:\.whole-problem)?\.alignment\.sqlite', 'kind': 'alignment_state', 'version': 1,
        'tables': {'meta': IDENTITY, 'attempts': 'analysis: settled stage results and their bindings',
                   'requests': 'evidence: explicit comparison requests',
                   'reservations': 'evidence: consumed analysis allowances',
                   'grants': 'evidence: explicit continuation grants',
                   'answers': 'evidence: answers to installed selection gates'}},
    'drafting': {
        'path': RUN + r'\.drafting\.sqlite', 'kind': 'drafting_state', 'version': 1,
        'tables': {'meta': IDENTITY, 'results': 'analysis: accepted drafts and their bindings',
                   'rejections': 'evidence: rejected session results'}},
    'splitting': {
        'path': RUN + r'\.splitting\.sqlite', 'kind': 'splitting_state', 'version': 1,
        'tables': {'meta': IDENTITY, 'results': 'analysis: accepted series and split proposals',
                   'rejections': 'evidence: rejected session results',
                   'operations': 'recovery: ledgered local Git operations and their reports'}},
    'split_operations': {
        'path': RUN + r'\.split-operations\.sqlite', 'kind': 'split_operations_state', 'version': 1,
        'tables': {'meta': IDENTITY,
                   'operations': 'recovery: built, applying and applied local operations of the installed '
                                 'splitting entries',
                   'validations': 'evidence: validation results of each new intermediate commit'}},
    'installed_semantic': {
        'path': installed_recovery.STORE, 'kind': None, 'version': 1,
        'tables': {'request_scope': 'identity: immutable enclosing dispatcher scope',
                   'session_slots': 'recovery: original subordinate intents, uncertain starts and run identities'}},
    'writer': {
        'path': NAMESPACE + r'workspace-writer\.sqlite', 'kind': None, 'version': 0,
        'tables': {'writer': 'recovery: the one writer fencing the shared Git index'}},
}

# Original issue-only scratch uses the existing alignment schema, with a closed
# owner/capture join rather than the PR record naming rule.
STORES['issue_assessment'] = {**STORES['alignment'],
    'path': MOUNTED_NAMESPACE + r'issue-assessments/[0-9a-f]{64}/issue\.alignment\.sqlite'}

# Other retained files. Content-addressed files must match their names.
FILES = {
    'marker': NAMESPACE + re.escape(MARKER),
    'artifact': NAMESPACE + r'artifacts/[0-9a-f]{64}\.json',
    'request': NAMESPACE + r'requests/[0-9a-f]{64}\.json',
    'preparation': NAMESPACE + r'preparations/[0-9a-f]{64}(?:\.request)?\.json',
    'specialization': NAMESPACE + r'specializations/[0-9a-f]{64}/.+',
    'specialization_receipt': NAMESPACE + r'specializations/[0-9a-f]{64}\.retained',
    'issue_original': MOUNTED_NAMESPACE + r'issue-original-attempts/[0-9a-f]{64}\.json',
    'ordinary_empty_fix': NAMESPACE + r'ordinary-empty-fix/[0-9a-f]{64}\.json',
    'journal': re.escape(JOURNAL),
}
FILES.update(installed_recovery.FILES)
ADDRESSED = ('artifact', 'request')
# Not retained state: SQLite sidecars (the snapshot includes committed WAL),
# staging files an interrupted atomic write left behind, and pre-upgrade backups.
SKIPPED = re.compile(MOUNTED_NAMESPACE + r'issue-original-attempts/\.pending-[0-9a-f]{32}|'
                     + r'.*-(?:wal|shm|journal)|(?:.*/)?\.staged-[^/]*|' + UPGRADES + r'/.*|'
                     + NAMESPACE + r'specializations/\.specializing-[^/]+/.*')

# Where each inventory row retains state. Rows without stores keep none of their own:
# their runs report, route or read only.
ROWS = {
    'dk-pr-iter': ('run', 'ci_registry', 'feedback', 'reconciliation', 'alignment', 'writer'),
    'dk-pr-fix': ('run', 'ci_registry', 'feedback', 'reconciliation', 'alignment', 'writer', 'configuration', 'installed_semantic'),
    'dk-pr-review': ('run', 'ci_registry', 'alignment'),
    'dk-repo-onboard': (),
    'dk-config': ('configuration', 'installed_semantic'),
    'dk-preferences': ('configuration',),
    'dk-issue-alternatives': ('alignment', 'run', 'issue_assessment'),
    'dk-pr-alternatives': ('alignment', 'run'),
    'dk-alternatives-review': ('alignment', 'run', 'issue_assessment'),
    'dk-pr-review-alternatives': ('alignment', 'run'),
    'dk-plain-english': ('prose', 'configuration', 'run', 'writer'),
    'dk-asd-ste100': ('prose', 'configuration', 'run', 'writer'),
    'dk-code-simplify': ('run',),
    'dk-pr-reviewers-run': ('run',),
    'dk-pr-approvers': (),
    'dk-pr-feedback-read': ('run', 'feedback'),
    'dk-pr-feedback-address': ('run', 'feedback', 'writer'),
    'dk-pr-feedback-reply': ('run', 'feedback'),
    'dk-pr-review-post': ('run',),
    'dk-pr-description': ('drafting', 'run'),
    'dk-pr-decisions': ('decisions', 'reconciliation', 'run', 'alignment'),
    'dk-commit-split': ('splitting', 'split_operations', 'drafting', 'run'),
    'dk-pr-split': ('splitting', 'split_operations', 'run'),
    'dk-pr-publish': ('run',),
    'dk-ci-approve': ('run',),
    'dk-ci': ('run', 'ci_registry',),
    'dk-ci-flakes': (),
    'dk-commit-message': ('drafting', 'run'),
    'dk-issue': ('drafting', 'run'),
}
UNSETTLED_CLAIMS = ('claimed', 'incomplete')
UNSETTLED_PUBLICATIONS = ('prepared', 'pending')


class RecoveryError(ValueError):
    """The state, backup or upgrade cannot be used as it is."""


class _InitializingNamespace(RecoveryError):
    """An admissible first-marker write is incomplete; retry the whole snapshot."""


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor, name = tempfile.mkstemp(prefix='.staged-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _discard_tree(path):
    """Remove only a tree this operation created, including read-only package directories."""
    path = Path(path)
    if not path.exists():
        return
    os.chmod(path, 0o700)
    for directory, names, _ in os.walk(path):
        # Make children traversable before os.walk descends into them. Files
        # need no chmod: unlink permission belongs to their containing directory.
        for name in names:
            child = Path(directory) / name
            if not child.is_symlink():
                os.chmod(child, 0o700)
    shutil.rmtree(path)


def _json(path):
    try:
        return admission.load_json(Path(path).read_bytes())
    except (OSError, ValueError, admission.AdmissionError) as error:
        raise RecoveryError(f'unreadable {Path(path).name}: {error}') from error


def _connect(path):
    """An existing store, opened read-write but never created.

    Only reads are issued. Write access lets SQLite roll back the hot journal a
    writer killed mid-commit leaves in a rollback-journal store, which a
    read-only connection cannot do, and which is exactly when recovery runs.
    """
    return sqlite3.connect(Path(path).resolve().as_uri() + '?mode=rw', uri=True, isolation_level=None, timeout=30)


# -- Catalog ---------------------------------------------------------------------------------

def classify(relative):
    """('store'|'file'|'skipped', name) for one path relative to the suite state home."""
    # Interrupted package trees can contain names otherwise classified as stores.
    if installed_recovery.STAGING.fullmatch(relative) or installed_recovery.LOCK.fullmatch(relative):
        return 'skipped', None
    if installed_recovery.SIDECAR.fullmatch(relative):
        raise RecoveryError('installed semantic sidecars need stopped-writer recovery: ' + relative)
    for name, spec in STORES.items():
        if re.fullmatch(spec['path'], relative):
            return 'store', name
    # An interrupted specialization can contain arbitrary source filenames,
    # including names which normally identify retained database sidecars.
    if re.fullmatch(NAMESPACE + r'specializations/\.specializing-[^/]+/.*', relative):
        return 'skipped', None
    for name, pattern in FILES.items():
        if re.fullmatch(pattern, relative):
            return 'file', name
    if SKIPPED.fullmatch(relative):
        return 'skipped', None
    raise RecoveryError('not retained cf-workflows state: ' + relative)


# Exact schema-zero statements from the installed prfix/registry.py SCHEMA.
# Recovery admits those existing bytes; it never creates or migrates a registry.
CI_REGISTRY_SCHEMA = {
    'observations': """CREATE TABLE observations(repository TEXT NOT NULL, head TEXT NOT NULL,
 workflow TEXT NOT NULL, job TEXT NOT NULL, test TEXT NOT NULL, outcome TEXT NOT NULL,
 run_id TEXT NOT NULL, job_id TEXT NOT NULL, attempt INTEGER NOT NULL, completed TEXT NOT NULL,
 lines TEXT NOT NULL, logs_sha256 TEXT NOT NULL, source TEXT NOT NULL, recorded REAL NOT NULL,
 PRIMARY KEY(repository, run_id, attempt, job_id, test, outcome))""",
    'reads': """CREATE TABLE reads(repository TEXT NOT NULL, run_id TEXT NOT NULL, job_id TEXT NOT NULL,
 attempt INTEGER NOT NULL, wanted TEXT NOT NULL, recorded REAL NOT NULL,
 PRIMARY KEY(repository, run_id, attempt, job_id, wanted))""",
}
CI_REGISTRY_KEYS = {
    'observations': ('repository', 'run_id', 'attempt', 'job_id', 'test', 'outcome'),
    'reads': ('repository', 'run_id', 'attempt', 'job_id', 'wanted'),
}


def _check_ci_registry(db):
    def normalized(sql):
        return re.sub(r'\s+', ' ', sql).strip().lower()

    objects = {(kind, name, table): sql for kind, name, table, sql in
               db.execute('SELECT type,name,tbl_name,sql FROM sqlite_master')}
    expected = {('table', name, name): sql for name, sql in CI_REGISTRY_SCHEMA.items()}
    expected.update({('index', 'sqlite_autoindex_' + name + '_1', name): None
                     for name in CI_REGISTRY_SCHEMA})
    if set(objects) != set(expected) or any(
            objects[key] is not None if sql is None else
            not isinstance(objects[key], str) or normalized(objects[key]) != normalized(sql)
            for key, sql in expected.items()):
        raise RecoveryError('CI registry schema differs from the retained schema-zero contract')
    for name, columns in CI_REGISTRY_KEYS.items():
        index = 'sqlite_autoindex_' + name + '_1'
        if (db.execute('PRAGMA index_list(' + name + ')').fetchall() != [(0, index, 1, 'pk', 0)] or
                tuple(row[2] for row in db.execute('PRAGMA index_info(' + index + ')')) != columns):
            raise RecoveryError('CI registry primary-key index differs')


def _issue_plan(namespace, reference):
    """Read only the F11 marker's canonical artifact beneath its audited namespace."""
    if not isinstance(reference, str) or not re.fullmatch(r'artifacts/[0-9a-f]{64}\.json', reference):
        raise RecoveryError('repository run needs an owned plan artifact')
    namespace = Path(namespace)
    if not namespace.is_absolute() or '..' in namespace.parts:
        raise RecoveryError('repository run namespace must be an absolute owned coordinate')
    held, names = [], []
    def identity(info):
        return info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid
    try:
        held.append(os.open('/', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW))
        for number, part in enumerate((*namespace.parts[1:], 'artifacts')):
            parent = held[-1]
            descriptor = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            held.append(descriptor)
            info = os.fstat(descriptor)
            if number >= len(namespace.parts) - 2 and (info.st_uid != os.getuid() or info.st_mode & 0o077):
                raise RecoveryError('repository plan directories must be private and owned')
            names.append((parent, part, descriptor, identity(info)))
        name = reference.split('/')[1]
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=held[-1])
        held.append(descriptor)
        before = os.fstat(descriptor)
        def regular(info):
            return (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1
                    and not info.st_mode & 0o077 and info.st_mode & 0o7000 == 0
                    and 0 < info.st_size <= 16 << 20)
        if not regular(before):
            raise RecoveryError('repository plan must be one private bounded regular file')
        chunks, size = [], 0
        while True:
            raw = os.read(descriptor, min(65536, (16 << 20) + 1 - size))
            if not raw:
                break
            chunks.append(raw); size += len(raw)
            if size > 16 << 20:
                raise RecoveryError('repository plan exceeds 16 MiB')
        after = os.fstat(descriptor)
        named = os.stat(name, dir_fd=held[-2], follow_symlinks=False)
        version = lambda s: (*identity(s), s.st_nlink, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
        if not regular(after) or version(before) != version(after) or version(after) != version(named):
            raise RecoveryError('repository plan changed while being read')
        for parent, part, child, original in names:
            if (identity(os.fstat(child)) != original or
                    identity(os.stat(part, dir_fd=parent, follow_symlinks=False)) != original):
                raise RecoveryError('repository plan directory association changed')
        raw = b''.join(chunks)
        value = json.loads(raw)
        if (raw != admission.canonical(value) or hashlib.sha256(raw).hexdigest() != Path(reference).stem):
            raise RecoveryError('repository plan is not its canonical content-addressed artifact')
        return value
    except (OSError, ValueError, TypeError, RecursionError) as error:
        raise RecoveryError('unreadable repository plan: ' + str(error)) from error
    finally:
        for descriptor in reversed(held):
            os.close(descriptor)


def _issue_identity(plan):
    """Decode accepted F11 identity only; current compiler/native validity stays separate."""
    admission.fields(plan, 'issue plan', ('format', 'mode', 'logical_run', 'pr', 'instructions',
        'options', 'settings', 'runtime', 'execution_fingerprint', 'turns', 'authorizations', 'limits',
        'tasks', 'stages', 'resources', 'definitions', 'review_contract', 'kind', 'repository',
        'issue_request', 'issue_subject', 'helper_manifest', 'snapshot', 'fingerprint'), ('assignment_contract',))
    subject, request = plan['issue_subject'], plan['issue_request']
    admission.fields(subject, 'issue subject', ('kind', 'repository', 'root', 'request', 'controls',
                                               'execution_fingerprint', 'capture'))
    admission.fields(request, 'issue request', ('repository', 'instructions'), ('logical_run', 'authorizations'))
    repository, run, execution = plan['repository'], plan['logical_run'], plan['execution_fingerprint']
    controls = subject['controls']
    if (plan['format'] != 'cf-workflows-dk-pr-fix-v1' or plan['kind'] != 'issue-alternatives'
            or plan['pr'] is not None or plan['mode'] != 'review' or plan['authorizations'] != {}
            or plan.get('assignment_contract', 'legacy') != 'legacy'
            or not isinstance(run, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', run)
            or not isinstance(repository, str) or not admission.REPOSITORY.fullmatch(repository)
            or not isinstance(execution, str) or not execution.strip() or '\0' in execution
            or plan['runtime'] != {'execution_fingerprint': execution}
            or plan['fingerprint'] != admission.digest({k: v for k, v in plan.items() if k != 'fingerprint'})
            or subject['kind'] != 'issue-alternatives-subject-v1' or subject['repository'] != repository
            or request['repository'] != repository or request != subject['request']
            or request['instructions'] != plan['instructions'] or not isinstance(plan['instructions'], str)
            or not plan['instructions'].strip() or request.get('authorizations', {}) != {}
            or subject['execution_fingerprint'] != execution
            or not isinstance(subject['root'], str) or not subject['root'].startswith('/')
            or not isinstance(controls, dict) or controls.get('entry') not in ('dk-issue-alternatives', 'dk-alternatives-review')
            or controls.get('mode') != 'review' or controls.get('assignment_contract', 'legacy') != 'legacy'
            or any(controls.get(k) for k in ('finalizers', 'reviewers', 'permissions', 'prompts', 'policy',
                                            'validation_commands', 'supplied_bindings'))
            or any(not isinstance(plan[k], dict) for k in ('options', 'settings', 'limits', 'resources'))
            or plan['settings'] != controls.get('settings', {})
            or run != request.get('logical_run', 'issue_' + admission.digest(subject)[:64])):
        raise RecoveryError('repository issue plan identity association differs')
    capture = subject['capture']
    admission.fields(capture, 'issue capture', ('target', 'target_tree', 'pins', 'guidance', 'resource_digests', 'dirty'))
    pins = capture['pins']
    admission.fields(pins, 'issue pins', ('target', 'head', 'pr', 'changed', 'readable', 'gaps'))
    hashes = plan['helper_manifest']
    definitions = plan['definitions']
    if (plan['snapshot'] != capture or capture['dirty'] is not False
            or any(not isinstance(capture[k], str) or not re.fullmatch('[0-9a-f]{40}', capture[k])
                   for k in ('target', 'target_tree'))
            or pins['target'] != capture['target'] or pins['head'] != capture['target']
            or pins['pr'] is not None or pins['changed'] != []
            or not isinstance(pins['readable'], dict) or len(pins['readable']) > 4096
            or not isinstance(pins['gaps'], list) or not isinstance(capture['guidance'], dict)
            or plan['resources'] != capture['resource_digests']
            or not isinstance(hashes, dict) or not hashes or len(hashes) > 4096
            or any(not isinstance(k, str) or not k or not isinstance(v, str) or not re.fullmatch('[0-9a-f]{64}', v)
                   for k, v in hashes.items())
            or not isinstance(definitions, dict) or set(definitions) != {'leaf', 'reviewer', 'verifier', 'fixer', 'audience'}
            or any(not isinstance(v, str) or not re.fullmatch('[0-9a-f]{64}', v) for v in definitions.values())
            or not isinstance(plan['tasks'], list) or len(plan['tasks']) != 1
            or not isinstance(plan['stages'], list) or len(plan['stages']) != 1):
        raise RecoveryError('repository issue plan retained capture differs')
    for path, record in capture['guidance'].items():
        admission.fields(record, 'issue guidance', ('sha256', 'text'))
        if (not isinstance(path, str) or Path(path).name != 'AGENTS.md'
                or not isinstance(record['text'], str)
                or hashlib.sha256(record['text'].encode()).hexdigest() != record['sha256']):
            raise RecoveryError('repository issue guidance association differs')
    if (not isinstance(capture['resource_digests'], dict) or
            any(not isinstance(k, str) or not isinstance(v, str) or not re.fullmatch('[0-9a-f]{64}', v)
                for k, v in capture['resource_digests'].items()) or
            any(not isinstance(k, str) or not k.startswith('git:') or not isinstance(v, str)
                or not re.fullmatch('[0-9a-f]{40}', v) for k, v in pins['readable'].items())):
        raise RecoveryError('repository issue input digests differ')
    task, stage = plan['tasks'][0], plan['stages'][0]
    if (not isinstance(task, dict) or task.get('kind') != 'alternatives' or task.get('writes') is not False
            or task.get('skill') != 'issue-alternatives'
            or not isinstance(task.get('alternatives'), dict)
            or any(task['alternatives'].get(k) != v for k, v in
                   [('entry', controls['entry']), ('delegate', 'dk-issue-alternatives'),
                    ('scope', 'whole-problem'), ('through', 'analysis'), ('caller', None)])
            or task.get('stage_definitions') is not None and (not isinstance(task['stage_definitions'], dict)
                or set(task['stage_definitions']) != {'leaf', 'verifier'}
                or any(not isinstance(value, str) or not re.fullmatch('[0-9a-f]{64}', value)
                       for value in task['stage_definitions'].values()))
            or task.get('implementation') != admission.digest(hashes) or task.get('runtime_fingerprint') != execution
            or task.get('definition') not in definitions or task.get('definition_digest') != definitions[task['definition']]
            or not isinstance(stage, dict) or (stage.get('kind'), stage.get('phase')) != ('alternatives', 'tasks')):
        raise RecoveryError('repository issue plan compiler association differs')
    return run


def _drafting_raw(changes):
    """Reconstruct the original local input digest from retained raw bytes, never a checkout."""
    import base64
    raw = changes['raw']
    admission.fields(raw, 'drafting raw', ('staged', 'unstaged', 'untracked'))
    def content(value):
        admission.fields(value, 'drafting raw bytes', ('encoding', 'bytes', 'sha256', 'data'))
        if (value['encoding'] != 'base64' or type(value['bytes']) is not int or value['bytes'] < 0
                or not isinstance(value['data'], str)):
            raise RecoveryError('repository drafting raw encoding differs')
        try:
            data = base64.b64decode(value['data'], validate=True)
        except (ValueError, TypeError) as error:
            raise RecoveryError('repository drafting raw bytes unreadable') from error
        if (base64.b64encode(data).decode('ascii') != value['data'] or len(data) != value['bytes']
                or hashlib.sha256(data).hexdigest() != value['sha256']):
            raise RecoveryError('repository drafting raw content association differs')
        return data
    staged, unstaged = content(raw['staged']), content(raw['unstaged'])
    if not isinstance(raw['untracked'], list):
        raise RecoveryError('repository drafting raw paths differ')
    names, total = [], hashlib.sha256()
    for row in raw['untracked']:
        admission.fields(row, 'drafting raw file', ('path_base64', 'kind', 'content'))
        if not isinstance(row['path_base64'], str) or row['kind'] not in ('regular', 'symlink'):
            raise RecoveryError('repository drafting raw source kind differs')
        try:
            name = base64.b64decode(row['path_base64'], validate=True)
        except (ValueError, TypeError) as error:
            raise RecoveryError('repository drafting raw path unreadable') from error
        if (not name or b'\0' in name or name.startswith(b'/')
                or any(part in (b'', b'.', b'..') for part in name.split(b'/'))
                or base64.b64encode(name).decode('ascii') != row['path_base64']):
            raise RecoveryError('repository drafting raw path association differs')
        names.append(name)
        data = content(row['content'])
        item = hashlib.sha256((b'link\0' if row['kind'] == 'symlink' else b'') + data).digest()
        total.update(name + b'\0' + item)
    displayed = sorted(name.decode(errors='replace') for name in names)
    displayed = [name for name in displayed if not name.startswith('workflows/.pr-fix-portable/')]
    if (names != sorted(set(names)) or changes['untracked'] != displayed
            or not set(displayed) <= set(changes['paths'])
            or changes['staged'] != staged.decode('utf-8', 'replace')[:256 << 10]
            or changes['unstaged'] != unstaged.decode('utf-8', 'replace')[:256 << 10]
            or changes['truncated'] is not (len(staged.decode('utf-8', 'replace')) > 256 << 10
                or len(unstaged.decode('utf-8', 'replace')) > 256 << 10)
            or changes['content'] != admission.digest({'staged': hashlib.sha256(staged).hexdigest(),
                'unstaged': hashlib.sha256(unstaged).hexdigest(), 'untracked': total.hexdigest()})):
        raise RecoveryError('repository drafting raw input digest differs')


# Finite original producer constants: prfix/drafting.py ENTRIES/CONTRACT.
# Recovery never imports or executes retained helpers to derive its expectation.
_DRAFTING_ROLE_PROMPT = ('Read the diff, repository guidance, commit template and recent human commits. When supplied '
                       'by cleanup, apply the verified [commit policy](../../../../docs/commit-policy.md) message '
                       'instructions. Explicit policy instructions replace built-in stylistic defaults and '
                       'historical style preferences; required repository conventions and current user constraints '
                       'still apply. Preserve authorship and source records. Return the reviewed message, policy and '
                       'sources. Commit only when requested.\n\nWithout explicit message instructions, match '
                       'repository style and apply the configured `subject_target_length`, `body_wrap_length` and '
                       '`max_line_length` fallbacks and use [the field conventions](../../../../runtime/'
                       'dk-commit-message/references/field-schema.md) when repository formatting rules leave a '
                       'choice open.\n\n')
_DRAFTING_CONTRACT = ('Return the draft in deliverables.draft and propose no operations: the helper derives the one exact '
    'publication intent from the accepted draft and publishes it only under separate authority. Do not write, '
    'commit or publish. A description or issue draft is {title, body, template, omitted: [{section, reason}], '
    'claims: [{text, sources}], questions, summary}; a disabled title or body is null. A commit message draft is '
    '{message, scope: {included, excluded: [{path, reason}]}, claims, questions, summary}. Every claim cites '
    'evidence source IDs from drafting.evidence.sources. A validation or testing section cites a validation '
    'source and a reproduction section a reproduction source. Name only issues and URLs the evidence names, pin '
    'code links to a full commit SHA, use no path:line reference, template comment or tool attribution, follow '
    'the governing template (name it in template) or the fallback sections, keep every quoted phrase of the '
    'request verbatim and keep the current Decisions section unchanged.')


def _drafting_context(context, settings):
    """Join the saved effective context to the original closed entry and settings."""
    if not isinstance(settings, dict) or set(settings) - {'drafting'}:
        raise RecoveryError('repository drafting settings differ')
    scoped = settings.get('drafting', {})
    entry = context.get('entry')
    issue = entry == 'dk-issue'
    if entry not in ('dk-commit-message', 'dk-issue') or not isinstance(scoped, dict) or set(scoped) - {entry}:
        raise RecoveryError('repository drafting settings entry differs')
    overrides = scoped.get(entry, {})
    expected = ({'template': None, 'labels': [], 'assignees': [], 'fallback_sections': ['Problem', 'Expected behavior']}
                if issue else {'subject_target_length': 72, 'body_wrap_length': 72, 'max_line_length': 80})
    if issue:
        if not isinstance(overrides, dict) or overrides.get('metadata', {}) != {}:
            raise RecoveryError('repository issue metadata is not admitted')
        overrides = {key: value for key, value in overrides.items() if key != 'metadata'}
        template = overrides.get('template')
        sections = overrides.get('fallback_sections', expected['fallback_sections'])
        if (template is not None and (not isinstance(template, str) or not template or '\\' in template
                or Path(template).is_absolute() or any(part in ('', '.', '..') for part in template.split('/')))
                or type(sections) is not list or len(sections) > 100
                or any(not isinstance(value, str) or not value.strip() or '\0' in value or len(value) > 256 for value in sections)
                or len(sections) != len(set(sections))
                or any(type(overrides.get(key, [])) is not list or overrides.get(key, []) != []
                       for key in ('labels', 'assignees'))):
            raise RecoveryError('repository issue local options differ')
    if (not isinstance(overrides, dict) or set(overrides) - set(expected)
            or not issue and any(type(value) is not int or not 1 <= value <= 1000 for value in overrides.values())):
        raise RecoveryError('repository drafting settings options differ')
    expected.update(overrides)
    observed = context.get('options')
    if (type(observed) is not dict or set(observed) != set(expected)
            or not issue and any(type(value) is not int for value in observed.values())
            or admission.canonical(observed) != admission.canonical(expected)
            or context.get('role_prompt') != ('Draft, create or update GitHub issues using repository templates and conventions.\n'
                                              if issue else _DRAFTING_ROLE_PROMPT)
            or context.get('contract') != _DRAFTING_CONTRACT):
        raise RecoveryError('repository drafting effective context association differs')


def _drafting_identity(plan):
    """Decode accepted F14 preparation identity only; no current workspace or execution grant."""
    admission.fields(plan, 'drafting plan', ('format', 'mode', 'logical_run', 'pr', 'instructions',
        'options', 'settings', 'runtime', 'execution_fingerprint', 'turns', 'authorizations', 'limits',
        'tasks', 'stages', 'resources', 'definitions', 'review_contract', 'target', 'helper_manifest',
        'snapshot', 'fingerprint'), ('assignment_contract',))
    target = plan['target']
    admission.fields(target, 'drafting target', ('version', 'kind', 'entry', 'repository', 'request', 'request_digest'))
    request = target['request']
    admission.fields(request, 'drafting request', ('repository', 'instructions'), ('logical_run',))
    run, execution = plan['logical_run'], plan['execution_fingerprint']
    issue = target['entry'] == 'dk-issue'
    if (plan['format'] != 'cf-workflows-dk-pr-fix-v1' or plan['pr'] is not None or plan['mode'] != 'fix'
            or plan['authorizations'] != {} or plan.get('assignment_contract', 'legacy') != 'legacy'
            or type(target['version']) is not int or target['version'] != 1
            or target['kind'] != 'repository_drafting' or target['entry'] not in ('dk-commit-message', 'dk-issue')
            or not isinstance(target['repository'], str)
            or not re.fullmatch(r'[a-z0-9.-]+/[a-z0-9_.-]+/[a-z0-9_.-]+', target['repository'])
            or request['repository'] != target['repository'] or target['request_digest'] != admission.digest(request)
            or not isinstance(plan['instructions'], str) or not plan['instructions'].strip()
            or '\0' in plan['instructions'] or plan['instructions'] != request['instructions']
            or not isinstance(run, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', run)
            or not isinstance(execution, str) or not execution.strip() or '\0' in execution
            or plan['runtime'] != {'execution_fingerprint': execution}
            or run != request.get('logical_run', 'drafting_' + admission.digest([target, execution])[:64])
            or plan['fingerprint'] != admission.digest({k: v for k, v in plan.items() if k != 'fingerprint'})
            or any(not isinstance(plan[k], dict) for k in ('options', 'settings', 'limits', 'resources'))
            or (not issue and plan['options'].get('permissions', {}))
            or issue and (not isinstance(plan['options'].get('permissions', {}), dict)
                or set(plan['options'].get('permissions', {})) - {'create_issue', 'edit_issue'}
                or any(value is not False for value in plan['options'].get('permissions', {}).values()))):
        raise RecoveryError('repository drafting plan identity association differs')
    hashes, definitions = plan['helper_manifest'], plan['definitions']
    if (not isinstance(hashes, dict) or not hashes or len(hashes) > 4096
            or any(not isinstance(k, str) or not k or not isinstance(v, str) or not re.fullmatch('[0-9a-f]{64}', v)
                   for k, v in hashes.items())
            or not isinstance(definitions, dict) or set(definitions) != {'leaf', 'reviewer', 'verifier', 'fixer', 'audience'}
            or any(not isinstance(v, str) or not re.fullmatch('[0-9a-f]{64}', v) for v in definitions.values())
            or any(not isinstance(k, str) or not isinstance(v, str) or not re.fullmatch('[0-9a-f]{64}', v)
                   for k, v in plan['resources'].items())
            or not isinstance(plan['tasks'], list) or len(plan['tasks']) != 1
            or not isinstance(plan['stages'], list) or len(plan['stages']) != (2 if issue else 1)):
        raise RecoveryError('repository drafting plan compiler association differs')
    task, stage = plan['tasks'][0], plan['stages'][0]
    if issue and plan['stages'][1] != {'id': 'stage_2', 'kind': 'publication', 'phase': 'tasks'}:
        raise RecoveryError('repository issue publication stage differs')
    if (not isinstance(task, dict) or task.get('skill') != ('draft-issue' if issue else 'draft-commit-message') or task.get('kind') != 'task'
            or task.get('writes') is not False or task.get('definition') != 'leaf'
            or task.get('definition_digest') != definitions['leaf'] or task.get('implementation') != admission.digest(hashes)
            or task.get('runtime_fingerprint') != execution or not isinstance(stage, dict)
            or stage.get('kind') != 'tasks' or stage.get('phase') != 'tasks' or stage.get('review') is not False
            or stage.get('groups') != [{'id': 'group_1', 'tasks': [{'id': task['id']}], 'concurrency': 1}]):
        raise RecoveryError('repository drafting task occurrence differs')
    snapshot = plan['snapshot']
    admission.fields(snapshot, 'drafting snapshot', ('version', 'kind', 'target', 'head', 'local_head', 'local_tree',
        'paths', 'instructions', 'settings', 'resource_digests', 'definitions', 'drafting',
        *(['repository_changes'] if issue else [])))
    context = snapshot['drafting']
    if (type(snapshot['version']) is not int or snapshot['version'] != 1
            or snapshot['kind'] != 'repository_drafting_snapshot' or snapshot['target'] != target
            or snapshot['instructions'] != plan['instructions'] or snapshot['settings'] != plan['settings']
            or snapshot['definitions'] != definitions or snapshot['resource_digests'] != plan['resources']
            or not isinstance(snapshot['head'], str) or not re.fullmatch(r'[0-9a-f]{40}(?:[0-9a-f]{24})?', snapshot['head'])
            or snapshot['head'] != snapshot['local_head'] or not isinstance(context, dict)
            or context.get('schema_version') != 1 or context.get('kind') != 'drafting_context'
            or context.get('entry') != target['entry'] or context.get('adapter') != task['skill']
            or context.get('writes') is not False or context.get('publication') is not False
            or context.get('tools') != 'read-only' or context.get('skills') != []):
        raise RecoveryError('repository drafting retained snapshot differs')
    _drafting_context(context, plan['settings'])
    changes = snapshot['repository_changes'] if issue else context['evidence']['changes']
    if issue and (context['evidence']['changes'] is not None or context['evidence']['current'] is not None
            or context['evidence']['number'] is not None):
        raise RecoveryError('repository issue contains unadmitted remote context')
    admission.fields(changes, 'drafting changes', ('head', 'staged', 'unstaged', 'untracked', 'paths', 'truncated', 'content', 'raw'))
    if (changes['head'] != snapshot['head'] or changes['paths'] != snapshot['paths']
            or changes['content'] != snapshot['local_tree'] or not isinstance(changes['paths'], list)
            or changes['paths'] != sorted(set(changes['paths']))):
        raise RecoveryError('repository drafting local inputs association differs')
    _drafting_raw(changes)
    sources = context['evidence']['sources']
    if (not isinstance(sources, list) or any(not isinstance(row, dict) or not isinstance(row.get('id'), str)
                                           for row in sources)
            or len({row['id'] for row in sources}) != len(sources)):
        raise RecoveryError('repository drafting retained source identities differ')
    by_id = {row['id']: row for row in sources}
    displayed = [('instruction:request', plan['instructions'])]
    if not issue:
        displayed += [('diff:staged', changes['staged']), ('diff:unstaged', changes['unstaged']),
                      ('untracked', '\n'.join(changes['untracked']))]
    for name, expected in displayed:
        if by_id.get(name, {}).get('text') != expected[:64 << 10]:
            raise RecoveryError('repository drafting raw and displayed source association differs')
    for source in context['evidence']['sources']:
        if (not isinstance(source, dict) or not isinstance(source.get('text'), str)
                or hashlib.sha256(source['text'].encode()).hexdigest() != source.get('sha256')):
            raise RecoveryError('repository drafting retained source differs')
    return run


def _run_identity(db, path, namespace):
    runs = [row[0] for row in db.execute('SELECT id FROM groups')]
    has_operations = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='operations'").fetchone()
    markers = db.execute("SELECT id,kind,input,state,result FROM operations WHERE kind IN "
                         "('issue_prepare_binding','drafting_prepare_binding')").fetchall() if has_operations else []
    if len(runs) == 1 and not markers:
        run = runs[0]  # Original PR ledgers retain their original identity rule.
    elif not runs and len(markers) == 1 and markers[0][1] in ('issue_prepare_binding', 'drafting_prepare_binding'):
        ident, kind, fingerprint, state, reference = markers[0]
        plan = _issue_plan(namespace, reference)
        run = (_issue_identity(plan) if kind == 'issue_prepare_binding' else _drafting_identity(plan))
        if (ident != admission.digest([kind, run]) or fingerprint != plan['fingerprint'] or state != 'complete'):
            raise RecoveryError('repository run ownership marker differs')
    else:
        raise RecoveryError('logical-run ledger requires one original group or one known repository ownership marker')
    if hashlib.sha256(run.encode()).hexdigest() != Path(path).stem:
        raise RecoveryError('logical-run ledger identity differs from its name: ' + str(path))
    return run


def check_store(path, name, relative=None, *, _installed_root=None, _run_root=None, _issue_assessment_root=None):
    """Integrity, identity, justified tables and schema version of one store; returns its version."""
    spec = STORES[name]
    try:
        db = _connect(path)
        try:
            if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise RecoveryError('store fails its integrity check: ' + str(relative or path))
            if db.execute('PRAGMA foreign_key_check').fetchall():
                raise RecoveryError('store fails its foreign key check: ' + str(relative or path))
            version = db.execute('PRAGMA user_version').fetchone()[0]
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
                      if not row[0].startswith('sqlite_')}
            unjustified = sorted(tables - set(spec['tables']))
            if unjustified:
                raise RecoveryError(f'unjustified retained table in {relative or path}: ' + ', '.join(unjustified))
            if spec['kind'] is not None:
                meta = dict(db.execute('SELECT key, value FROM meta').fetchall()) if 'meta' in tables else {}
                if (meta.get('suite'), meta.get('kind')) != (admission.SUITE, spec['kind']):
                    raise RecoveryError('not a cf-workflows ' + spec['kind'] + ' store: ' + str(relative or path))
            if name == 'ci_registry':
                _check_ci_registry(db)
            if name == 'installed_semantic':
                owned=Path(_installed_root) if _installed_root is not None else Path(path).parents[1]
                scope,selected,has_selected=installed_recovery.installed_selected_state.audit(owned,archive=True)
                installed_recovery.index(db,Path(relative or path).parents[1],scope,selected if has_selected else None)
            if name == 'issue_assessment':
                from . import issue_assessment_recovery
                namespace = Path(_issue_assessment_root) if _issue_assessment_root is not None else Path(path).parents[2]
                key = Path(relative or path).parent.name
                issue_assessment_recovery.check(db, key, namespace, _issue_plan, _issue_identity)
            if name == 'run':
                _run_identity(db, path, Path(_run_root) if _run_root is not None else Path(path).absolute().parents[1])
        finally:
            db.close()
    except (sqlite3.DatabaseError, ValueError, KeyError, TypeError, BindingError) as error:
        raise RecoveryError(f'unreadable store {relative or path}: {error}') from error
    if version > spec['version']:
        raise RecoveryError(f'{relative or path} has schema version {version}, newer than this release '
                            f'({spec["version"]}); install the newer release instead of downgrading')
    if version != spec['version'] and version not in spec.get('migrates', ()):
        raise RecoveryError(f'{relative or path} has unsupported schema version {version}')
    return version



def _ordinary_empty_fix(path):
    """One original F2a witness, retained as data; never capsule authority."""
    path=Path(path).absolute();namespace=path.parents[1]
    try:
        for directory in (namespace,path.parent):
            info=directory.lstat()
            if (not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid() or
                    stat.S_IMODE(info.st_mode)!=0o700):
                raise RecoveryError('original empty-fix directories must be private and owned')
        # Reuse the existing held-directory bounded reader; no link-following,
        # file-mode relaxation or second JSON/filesystem validator is added.
        raw=installed_recovery.installed_selected_state._content(namespace,
            'ordinary-empty-fix/'+path.name,0o600,1<<20)
        value=admission.load_json(raw)
        admission.fields(value,'ordinary.empty-fix',('version','kind','logical_run','claim','task','plan',
            'capsule_key','input_identity','assignment_sha256','original'))
        if (raw!=admission.canonical(value) or type(value['version']) is not int or value['version']!=1 or
                value['kind']!='cf-ordinary-empty-fix-original-v1' or value['task']!='finding_fix' or
                not isinstance(value['logical_run'],str) or not value['logical_run'].strip() or
                '\0' in value['logical_run'] or not isinstance(value['claim'],str) or
                not re.fullmatch(r'claim_[0-9a-f]{64}',value['claim']) or
                path.stem!=admission.digest([value['logical_run'],value['claim']])):
            raise RecoveryError('original empty-fix witness identity differs')
        for field in ('capsule_key','input_identity','assignment_sha256'):
            if not isinstance(value[field],str) or not admission.SHA256.fullmatch(value[field]):
                raise RecoveryError('original empty-fix digest differs: '+field)
        if not isinstance(value['plan'],str) or not re.fullmatch(r'artifacts/[0-9a-f]{64}\.json',value['plan']):
            raise RecoveryError('original empty-fix plan reference differs')
        original=value['original']
        admission.fields(original,'ordinary.empty-fix.original',('head','head_tree','index_sha256','index_size',
            'local_tree','diff','status_fingerprint'))
        patterns={'head':r'[0-9a-f]{40}','head_tree':r'[0-9a-f]{40}',
            'local_tree':r'(?:[0-9a-f]{40}|[0-9a-f]{64})',
            **{key:r'[0-9a-f]{64}' for key in ('index_sha256','diff','status_fingerprint')}}
        if (any(not isinstance(original[k],str) or not re.fullmatch(pattern,original[k])
                for k,pattern in patterns.items()) or type(original['index_size']) is not int or
                not 0<original['index_size']<=16<<20):
            raise RecoveryError('original empty-fix index/snapshot evidence differs')
        # Historical witness publication can precede these artifacts. Keep
        # missing bytes missing: they grant no authority on restore. If present,
        # their original content addresses and associations must agree exactly.
        plan=assignment=None
        if os.path.lexists(namespace/value['plan']):
            plan=_issue_plan(namespace,value['plan'])  # Existing canonical owned artifact reader.
            tasks=[t for t in plan.get('tasks',[]) if t.get('id')=='finding_fix']
            if (plan.get('format')!=dk_pr_fix.STATE_FORMAT or plan.get('mode')!='fix' or
                    plan.get('logical_run')!=value['logical_run'] or len(tasks)!=1 or
                    any(tasks[0].get(k)!=v for k,v in (('kind','fix'),('definition','fixer'))) or
                    tasks[0].get('writes') is not True or tasks[0].get('required') is not True or
                    any(k in tasks[0] for k in ('agent','native_control','supplied_skill'))):
                raise RecoveryError('original empty-fix plan/task differs')
        assignment_ref='artifacts/'+value['assignment_sha256']+'.json'
        if os.path.lexists(namespace/assignment_ref):
            assignment=_issue_plan(namespace,assignment_ref)
            if (assignment.get('format')!=dk_pr_fix.STATE_FORMAT or assignment.get('claim')!=value['claim'] or
                    assignment.get('findings')!=[] or assignment.get('verified_existing_fixes')!={} or
                    assignment.get('payload')!={} or type(assignment.get('invocation')) is not int or
                    assignment['invocation']<0 or plan is not None and assignment.get('task')!=tasks[0]):
                raise RecoveryError('original empty-fix assignment differs')
            assigned=assignment['task']
            if (assigned.get('id')!='finding_fix' or assigned.get('kind')!='fix' or
                    assigned.get('definition')!='fixer' or assigned.get('writes') is not True or
                    assigned.get('required') is not True or any(k in assigned for k in ('agent','native_control','supplied_skill'))):
                raise RecoveryError('original empty-fix assignment task differs')
            snapshot=assignment['snapshot']
            if (snapshot['local_head']!=original['head'] or any(snapshot[k]!=original[k]
                    for k in ('local_tree','diff','status_fingerprint'))):
                raise RecoveryError('original empty-fix assignment snapshot differs')
        database=namespace/'runs'/(hashlib.sha256(value['logical_run'].encode()).hexdigest()+'.sqlite')
        if os.path.lexists(database):
            if database.is_symlink():raise RecoveryError('original empty-fix run must not be a link')
            db=sqlite3.connect(database.as_uri()+'?mode=ro',uri=True)
            try:
                if _run_identity(db,database,namespace)!=value['logical_run']:
                    raise RecoveryError('original empty-fix run differs')
                claim=db.execute('SELECT task,assignment FROM claims WHERE id=?',(value['claim'],)).fetchone()
                if claim is not None and claim!=('finding_fix',assignment_ref):
                    raise RecoveryError('original empty-fix claim assignment differs')
                rows=db.execute("SELECT result FROM operations WHERE kind='ordinary-baseline-claim-v1' AND state='complete'").fetchall()
                matches=[]
                for (reference,) in rows:
                    record=_issue_plan(namespace,reference)
                    if record.get('result',{}).get('claim')==value['claim'] and record['result'].get('invoke') is True:
                        matches.append(record)
                if len(matches)>1:raise RecoveryError('original empty-fix claim receipt is ambiguous')
                if matches:
                    record=matches[0];capsule=record['ordinary_inputs'];call=record['projection']['original_call']
                    if (record.get('writer_original')!=value or record.get('kind')!='cf-ordinary-baseline-claimed-v1' or
                            record.get('execution_authority')!='none' or capsule['key']!=value['capsule_key'] or
                            capsule['input_identity']!=value['input_identity'] or call['plan']!=value['plan'] or
                            assignment is not None and (call['task_input']!=assignment or record['result']['task_input']!=assignment)):
                        raise RecoveryError('original empty-fix capsule/claim receipt differs')
            finally:db.close()
        return value
    except (OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,sqlite3.Error) as error:
        raise RecoveryError('invalid original empty-fix witness: '+str(error)) from error


def check_file(path, name, relative=None):
    if name == 'issue_original':
        value = installed_issue_journal._H.read(path.parent.parent, 'issue-original-attempts/' + path.name)
        installed_issue_journal._H.journal(value)
        if value['issue']['nonce'] != path.stem:
            raise RecoveryError('original ISSUE journal nonce differs')
    if name == 'ordinary_empty_fix':
        _ordinary_empty_fix(path)
    if name in ('installed_selected_ledger_plan','installed_selected_ledger_reservation'):
        from . import selected_ledger_recovery
        selected_ledger_recovery.check_file(path,name)
    if name in ADDRESSED and _sha256(path) != Path(path).stem:
        raise RecoveryError('content-addressed file differs from its name: ' + str(relative or path))
    if name == 'marker' and Path(path).read_bytes() != admission.canonical({'format': dk_pr_fix.STATE_FORMAT}):
        raise RecoveryError('state namespace ownership marker differs: ' + str(relative or path))
    if name == 'specialization_receipt' and Path(path).read_text() != Path(path).stem:
        raise RecoveryError('specialization receipt differs from its name: ' + str(relative or path))


def _check_specializations(suite, files, prefix):
    """Keep complete original derived installs; their own verifier binds every captured byte."""
    roots = {relative.split('/specializations/', 1)[0] + '/specializations/'
             + relative.split('/specializations/', 1)[1].split('/')[0]
             for relative, name in files.items() if name == 'specialization'}
    if not roots:
        return
    from cf_workflows import skill_installation
    for relative in sorted(roots):
        root = suite / relative[len(prefix):]
        manifest = _json(root / skill_installation.MANIFEST)
        if (not isinstance(manifest, dict) or manifest.get('kind') != 'supplied_skill_specialization'
                or manifest.get('key') != root.name):
            raise RecoveryError('specialization identity differs from its namespace: ' + relative)
        try:
            skill_installation.verify({'root': str(root), 'manifest': manifest})
        except (ValueError, OSError, KeyError, TypeError) as error:
            raise RecoveryError('original specialization is unavailable or changed: ' + relative) from error


def _audit_error(error):
    raise RecoveryError('cannot completely inventory retained state: ' + str(error)) from error


def derived_issue_index(path):
    value = installed_recovery.derived_package.read(path)
    return isinstance(value, dict) and value.get('kind') == 'installed_issue_workflow_index'


def audit(suite, *, prefix='', archive=False):
    """Every retained file under the suite state home, classified; unknown or linked entries reject."""
    suite = Path(suite)
    found = {'stores': {}, 'files': {}, 'skipped': [], 'directories': {}}
    if not suite.exists():
        return found
    if re.fullmatch(MOUNTED_NAMESPACE, prefix) and (suite / 'issue-original-attempts').exists():
        if stat.S_IMODE(os.lstat(suite).st_mode) != 0o700:
            raise RecoveryError('original ISSUE namespace must retain private mode')
        found['directories'][prefix.rstrip('/')] = 0o700
    if suite.is_symlink() or not suite.is_dir():
        raise RecoveryError('suite state home must be a directory, not a link')
    for directory, names, files in os.walk(suite, onerror=_audit_error):
        names.sort()
        for entry in names + sorted(files):
            path = Path(directory) / entry
            relative = prefix + path.relative_to(suite).as_posix()
            if not archive and not prefix and relative.startswith('mounted/'):
                raise RecoveryError('mounted state must come from the engine-selected namespace')
            try:
                mode = os.lstat(path).st_mode
            except FileNotFoundError:
                continue  # Removed since the listing, such as a writer's sidecar or staging file.
            if stat.S_ISLNK(mode):
                raise RecoveryError('retained state must not contain links: ' + relative)
            if relative.startswith('installed-sessions'):
                if stat.S_ISDIR(mode):
                    if not (installed_recovery.DIRECTORY.fullmatch(relative) or
                            installed_recovery.STAGING_DIRECTORY.fullmatch(relative)):
                        raise RecoveryError('unknown installed state directory: ' + relative)
                    if re.fullmatch(installed_recovery.ROOT+r'/selected-ledger-plans',relative):
                        from . import selected_ledger_recovery
                        selected_ledger_recovery._directory(path.parent)
                        selected_ledger_recovery._directory(path)
                        found['directories'][relative.rsplit('/',1)[0]] = 0o700
                        found['directories'][relative] = 0o700
                    if re.fullmatch('(?:'+installed_recovery.PACKAGE+'|'+installed_recovery.SELECTED+r')(?:/.*)?', relative):
                        bits = stat.S_IMODE(mode)
                        if bits > 0o777:
                            raise RecoveryError('unsafe installed package directory mode: ' + relative)
                        found['directories'][relative] = bits
                elif os.lstat(path).st_nlink != 1:
                    raise RecoveryError('installed state cannot contain hard links: ' + relative)
            if stat.S_ISDIR(mode):
                issue_directory = bool(re.fullmatch(MOUNTED_NAMESPACE.rstrip('/') + r'(?:/issue-original-attempts)?', relative) and
                    (path.name == 'issue-original-attempts' or (path / 'issue-original-attempts').exists()))
                if relative.startswith('installed-sessions/'):
                    parts = relative.split('/')
                    if len(parts) in (2, 3) and (len(parts) == 2 or parts[2] == 'workflows'):
                        selected = suite / '/'.join(parts[:2]) / 'workflows' / (parts[1] + '.json')
                        if selected.is_file() and not selected.is_symlink():
                            issue_directory = derived_issue_index(selected)
                if re.match(MOUNTED_NAMESPACE + r'issue-assessments(?:/|$)', relative):
                    if not re.fullmatch(MOUNTED_NAMESPACE + r'issue-assessments(?:/[0-9a-f]{64})?', relative):
                        raise RecoveryError('unknown issue assessment directory: ' + relative)
                    issue_directory = True
                if issue_directory:
                    if stat.S_IMODE(mode) != 0o700:
                        raise RecoveryError('original ISSUE directory must retain private mode')
                    found['directories'][relative] = 0o700
                continue
            if not stat.S_ISREG(mode):
                raise RecoveryError('retained state must contain only regular files: ' + relative)
            kind, name = classify(relative)
            if re.fullmatch(MOUNTED_NAMESPACE + r'issue-assessments/.+', relative) and (
                    os.lstat(path).st_nlink != 1 or stat.S_IMODE(mode) != 0o600):
                raise RecoveryError('issue assessment file must be private and unlinked: ' + relative)
            if name == 'ordinary_empty_fix':
                _ordinary_empty_fix(path)
            if installed_recovery.LOCK.fullmatch(relative) and path.stat().st_size:
                raise RecoveryError('installed lock must be empty: ' + relative)
            if kind == 'skipped':
                found['skipped'].append(relative)
            else:
                found[kind + 's'][relative] = name
    pending_empty=set()
    # A completed disposition has no key directory. Discover its namespace
    # through the canonical run store too, so deleting the empty parent cannot
    # turn required original physical ownership into an unobserved absence.
    assessment_namespaces={relative.rsplit('/',1)[0] for relative in found['directories']
        if re.fullmatch(MOUNTED_NAMESPACE+r'issue-assessments',relative)}
    assessment_namespaces.update(relative.rsplit('/runs/',1)[0] for relative,name in found['stores'].items()
        if name=='run' and re.fullmatch(MOUNTED_NAMESPACE+r'runs/[0-9a-f]{64}\.sqlite',relative))
    for relative in sorted(assessment_namespaces):
        from . import issue_assessment_recovery
        namespace=suite if prefix else suite/relative
        try:
            keys=issue_assessment_recovery.audit_absences(namespace,_issue_plan,_issue_identity,
                historical_copy=archive)
        except (ValueError,OSError,KeyError,TypeError,sqlite3.Error) as error:
            raise RecoveryError('invalid retained issue disposition absence: '+str(error)) from error
        pending_empty.update(relative+'/issue-assessments/'+key for key in keys)
    for relative in found['directories']:
        if re.fullmatch(MOUNTED_NAMESPACE + r'issue-assessments/[0-9a-f]{64}', relative) and (
                relative + '/issue.alignment.sqlite' not in found['stores'] and relative not in pending_empty):
            raise RecoveryError('issue assessment directory lacks its original record: ' + relative)
    _check_specializations(suite, found['files'], prefix)
    if not prefix:
        has_issue = any(name == 'issue_original' or name == 'installed_workflow' and derived_issue_index(suite / relative)
                        for relative, name in found['files'].items())
        issue_namespaces = (({path.name: path for path in (suite / 'mounted').glob('*')}
                            if archive else mounted_namespaces(suite.parent)) if has_issue else {})
        if has_issue:
            try:
                installed_issue_journal.audit_graph(suite / 'installed-sessions', issue_namespaces, archive=archive)
            except (ValueError, OSError, KeyError, TypeError) as error:
                raise RecoveryError('invalid original ISSUE journal graph: ' + str(error)) from error
    if not prefix:
        for root in sorted((suite / 'installed-sessions').glob('*')):
            try:
                installed_recovery.audit(root, archive=archive, issue_namespaces=issue_namespaces)
            except (ValueError, OSError, KeyError, TypeError, sqlite3.Error, BindingError) as error:
                raise RecoveryError('invalid installed state ' + root.name + ': ' + str(error)) from error
    return found


def mounted_namespaces(home):
    """Existing cf-workflows resources in the engine-selected XDG tree, never arbitrary paths."""
    home = Path(os.path.normpath(Path(home).absolute()))
    parent = home / MOUNTED_PARENT
    try:
        dk_pr_fix._state_directory_chain(parent)
    except ValueError as error:
        raise RecoveryError(str(error)) from error
    found = {}
    if not parent.exists():
        return found
    for workspace in sorted(parent.iterdir()):
        if not re.fullmatch(r'[0-9a-f]{64}', workspace.name):
            continue  # Other engine state is outside this suite's ownership.
        resource = workspace / dk_pr_fix.PACKAGE_NAME / dk_pr_fix.STATE_RESOURCE
        try:
            dk_pr_fix._state_directory_chain(resource)
        except ValueError as error:
            raise RecoveryError(str(error)) from error
        if not resource.exists():
            continue
        marker = resource / MARKER
        if not os.path.lexists(marker):
            entries = list(resource.iterdir())
            if not entries:
                continue  # An empty, still unowned resource has no retained state.
            if all(item.name.startswith('.staged-') and not item.is_symlink() and item.is_file()
                   for item in entries):
                # stage_request permits exactly this intermediate/leftover state
                # while its first ownership marker is written atomically. Never
                # adopt or back up those bytes before the marker is published.
                raise _InitializingNamespace('mounted ownership marker is being initialized: ' + workspace.name)
            if not os.path.lexists(marker):
                raise RecoveryError('mounted state has no suite ownership marker: ' + workspace.name)
        if not marker.is_file():
            raise RecoveryError('mounted state has no suite ownership marker: ' + workspace.name)
        found[workspace.name] = resource
    return found


def _collect(home):
    """The physical roots as one symbolic catalog; original intent paths remain opaque record content."""
    home = Path(os.path.normpath(Path(home).absolute()))
    suite = home / SUITE_DIR
    try:
        dk_pr_fix._state_directory_chain(suite)
    except ValueError as error:
        raise RecoveryError(str(error)) from error
    found = audit(suite)
    found['paths'] = {relative: suite / relative for kind in ('stores', 'files') for relative in found[kind]}
    namespaces = mounted_namespaces(home)
    for ident, namespace in namespaces.items():
        prefix = 'mounted/' + ident + '/'
        entries = audit(namespace, prefix=prefix)
        for kind in ('stores', 'files'):
            found[kind].update(entries[kind])
            found['paths'].update({relative: namespace / relative[len(prefix):] for relative in entries[kind]})
        found['skipped'].extend(entries['skipped'])
        found['directories'].update(entries['directories'])
    if any(name == 'issue_original' for name in found['files'].values()):
        try:
            installed_issue_journal.audit_graph(suite / 'installed-sessions', namespaces)
        except (ValueError, OSError, KeyError, TypeError) as error:
            raise RecoveryError('invalid original ISSUE journal graph: ' + str(error)) from error
    return found


# -- Snapshot ----------------------------------------------------------------------------------

def _acquired(index):
    """Called after each store's read snapshot is opened (a seam for concurrency fixtures)."""


def _changed(before, after):
    """Whether any store committed between the first and the last snapshot."""
    return before != after


def _file_version(path):
    """Detect replacements and rewrites even when a checkpoint returns to its old bytes."""
    value = Path(path).stat()
    return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns,
            stat.S_IMODE(value.st_mode))


def _snapshot(home, target, attempts, *, allow_upgrade=False):
    """Copy every store and retained file at one stable cross-root cut."""
    try:
        with installed_recovery.locks(home):
            return _snapshot_once(home, target, attempts, allow_upgrade=allow_upgrade)
    except (sqlite3.DatabaseError, ValueError, OSError) as error:
        raise RecoveryError('state could not be snapshotted: ' + str(error)) from error


def _private_run_copy(target, namespace, created):
    """Normalize only this attempt's new output namespace through held owned directories."""
    held, names = [], []
    def identity(info):
        return info.st_dev, info.st_ino, info.st_nlink, info.st_uid
    try:
        root = os.open(target, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        held.append(root)
        if (identity(os.fstat(root))[:2] != created or
                os.fstat(root).st_uid != os.getuid() or os.fstat(root).st_mode & 0o077):
            raise RecoveryError('new backup output directory association differs')
        for part in namespace.relative_to(target).parts:
            parent = held[-1]
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            held.append(child)
            info = os.fstat(child)
            if info.st_uid != os.getuid() or info.st_nlink < 2:
                raise RecoveryError('new backup namespace is not an owned directory')
            names.append((parent, part, child, identity(info)))
        def associated():
            if ((target.lstat().st_dev, target.lstat().st_ino) != created or target.is_symlink()):
                raise RecoveryError('new backup output directory changed')
            for parent, part, child, original in names:
                named = os.stat(part, dir_fd=parent, follow_symlinks=False)
                if not stat.S_ISDIR(named.st_mode) or identity(named) != original or identity(os.fstat(child)) != original:
                    raise RecoveryError('new backup namespace association changed')
        associated()
        os.fchmod(held[-1], 0o700)
        associated()
    finally:
        for descriptor in reversed(held):
            os.close(descriptor)


def _snapshot_once(home, target, attempts, *, allow_upgrade=False):
    for _ in range(attempts):
        probes, sources = [], []
        try:
            collected = _collect(home)
            stores, paths = collected['stores'], collected['paths']
            files = {relative: name for relative, name in collected['files'].items()
                     if not allow_upgrade or name != 'journal'}
            # File hashes bracket all read transactions and copies. A changed checkpoint,
            # new namespace or new artifact causes the whole cross-root snapshot to retry.
            file_versions = {relative: _file_version(paths[relative]) for relative in files}
            fingerprints = {relative: _sha256(paths[relative]) for relative in files}
            modes = {relative: stat.S_IMODE(paths[relative].stat().st_mode) for relative in files
                     if files[relative].startswith('specialization') or files[relative] in ('installed_package','installed_selected_package','installed_current_selected_package')}
            if any(mode > 0o777 for mode in modes.values()):
                raise RecoveryError('derived installation files must not have setuid, setgid or sticky permission bits')
            directories = collected['directories']
            identities = {relative: (paths[relative].stat().st_dev, paths[relative].stat().st_ino)
                          for relative in stores}
            relatives = sorted(stores)
            probes = [_connect(paths[relative]) for relative in relatives]
            before = [probe.execute('PRAGMA data_version').fetchone()[0] for probe in probes]
            for index, relative in enumerate(relatives):
                source = _connect(paths[relative])
                sources.append(source)
                source.execute('BEGIN')
                source.execute('SELECT count(*) FROM sqlite_master').fetchone()
                _acquired(index)
            # A rejected attempt never leaves files from an older inventory in the next one.
            if target.exists():
                shutil.rmtree(target)
            target.mkdir(mode=0o700)
            output_identity = (target.lstat().st_dev, target.lstat().st_ino)
            for relative in directories:
                (target / relative).mkdir(parents=True, exist_ok=True, mode=0o700)
            versions = {}
            for relative, source in zip(relatives, sources):
                path = target / relative
                path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                copy = sqlite3.connect(path)
                try:
                    source.backup(copy)
                    copy.execute('PRAGMA journal_mode=DELETE')
                finally:
                    copy.close()
                os.chmod(path, 0o600)
                if stores[relative] == 'run' and not source.execute('SELECT 1 FROM groups LIMIT 1').fetchone():
                    # mkdir(parents=True) does not apply its private mode to intermediate parents.
                    # This is this attempt's new output namespace, never the source namespace.
                    _private_run_copy(target, path.parents[1], output_identity)
                versions[relative] = check_store(path,stores[relative],relative,
                    _installed_root=paths[relative].parents[1] if stores[relative]=='installed_semantic' else None,
                    _run_root=paths[relative].parents[1] if stores[relative]=='run' else None,
                    _issue_assessment_root=paths[relative].parents[2] if stores[relative]=='issue_assessment' else None)
            order = ('marker', 'journal', 'issue_original', 'preparation', 'request', 'artifact', 'specialization', 'specialization_receipt',
                     'installed_outer','installed_target','installed_workflow','installed_receipt','installed_package',
                     'installed_selected_receipt','installed_selected_package','installed_selected_proposal',
                     'installed_selected_preparation','installed_selected_semantic','installed_selected_blob',
                     'installed_selected_ledger_plan','installed_selected_ledger_reservation',
                     'installed_current_selected_workflow','installed_current_selected_workflow_reservation',
                     'installed_current_selected_capsule','installed_current_selected_capsule_reservation',
                     'installed_current_selected_package','ordinary_empty_fix')
            for relative in sorted(files, key=lambda item: (order.index(files[item]), item)):
                path = target / relative
                path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                shutil.copyfile(paths[relative], path)
                os.chmod(path,modes[relative] if files[relative] in ('installed_selected_package','installed_current_selected_package') else 0o600)
                if files[relative]=='ordinary_empty_fix':
                    _private_run_copy(target,path.parents[1],output_identity)
                check_file(path,files[relative],relative)
            after = [probe.execute('PRAGMA data_version').fetchone()[0] for probe in probes]
            current = _collect(home)
            current_files = {relative: name for relative, name in current['files'].items()
                             if not allow_upgrade or name != 'journal'}
            if (_changed(before, after) or current['stores'] != stores or current_files != files
                    or current['directories'] != directories or
                    {item for item in current['skipped'] if installed_recovery.LOCK.fullmatch(item)} !=
                    {item for item in collected['skipped'] if installed_recovery.LOCK.fullmatch(item)}
                    or any((current['paths'][relative].stat().st_dev, current['paths'][relative].stat().st_ino)
                           != identity for relative, identity in identities.items())
                    or any(_sha256(current['paths'][relative]) != value
                           or _sha256(target / relative) != value for relative, value in fingerprints.items())
                    or any(_file_version(current['paths'][relative]) != value
                           for relative, value in file_versions.items())):
                continue
            return versions, files, modes, directories
        except _InitializingNamespace:
            continue
        finally:
            for connection in sources + probes:
                connection.close()
    raise RecoveryError('retained state kept changing during the backup; retry or pause writers')


# -- Engine ------------------------------------------------------------------------------------

ENGINE_STATE = '.agent-workflow'
# A recovery bundle of `agent-workflow bundle` (Agent Workflow source a234609, pkg/workflows/bundle.go):
# a gzip tar of manifest.json, state.db and these engine-owned trees.
BUNDLE_TREES = ('workspaces', 'providers', 'invocations', 'assets')
BUNDLE_ROOT = ('manifest.json', 'state.db')
# A committed retained asset tree: its bundle.json and the files it lists, under files/.
ASSET_TREE = re.compile(r'assets/([0-9a-f]{32})/([0-9a-f]{64})/')
# The admitted helpers sit at helpers/ in the retained tree, mounted at /actions/helpers.
HELPERS = 'helpers/'
SHA256 = re.compile(r'[0-9a-f]{64}')


def _members(archive):
    """Every member of an engine bundle; anything outside its engine-owned trees rejects.

    A workspaces/ link is kept only when its target is relative and stays in the
    workspaces tree. The engine also exports absolute links that point into its
    own tree; they name the old state path, so restore refuses them (fail closed).
    """
    import posixpath
    seen = set()
    for member in archive:
        name = member.name
        if name in seen:
            raise RecoveryError('duplicate engine bundle entry: ' + repr(name))
        seen.add(name)
        parts = name.split('/')
        unsafe = name.startswith('/') or '\\' in name or '\0' in name or any(part in ('', '.', '..') for part in parts)
        root = parts[0] in BUNDLE_ROOT and not (len(parts) == 1 and member.isfile())
        if unsafe or root or parts[0] not in BUNDLE_ROOT + BUNDLE_TREES:
            raise RecoveryError('not an engine recovery bundle entry: ' + repr(name))
        if not (member.isfile() or member.isdir() or (member.issym() and parts[0] == 'workspaces')):
            raise RecoveryError('engine bundle entry is not a file or directory: ' + name)
        if member.issym() and (member.linkname.startswith('/') or not posixpath.normpath(posixpath.join(
                posixpath.dirname(name), member.linkname)).startswith('workspaces/')):
            raise RecoveryError('engine bundle link leaves its workspaces tree: ' + name)
        yield member


def bundle_assets(bundle):
    """{'origin/id': {path: sha256}} of each retained asset tree in an engine bundle.

    Every tree must hold exactly the files its bundle.json lists, with their sizes
    and digests; a tree without a manifest, or a manifest without its files, rejects,
    and so does a versioned tree without the owner.json the engine requires. The
    engine also requires bundle.json to match its own serialization byte for byte;
    that is left to the engine, which refuses such a tree on resume (fail closed).
    """
    manifests, files, owners = {}, {}, set()
    try:
        with tarfile.open(bundle, 'r:gz') as archive:
            for member in _members(archive):
                match = ASSET_TREE.match(member.name)
                if member.name.startswith('assets/') and member.isfile() and not match:
                    raise RecoveryError('engine bundle asset outside a retained tree: ' + member.name)
                if not match or not member.isfile():
                    continue
                key, rest = '/'.join(match.groups()), member.name[match.end():]
                data = archive.extractfile(member).read()
                if rest == 'bundle.json':
                    manifests[key] = data
                elif rest.startswith('files/'):
                    files.setdefault(key, {})[rest[len('files/'):]] = (
                        len(data), hashlib.sha256(data).hexdigest(), stat.S_IMODE(member.mode))
                elif rest == 'owner.json':
                    owners.add(key)
                else:
                    raise RecoveryError('unexpected retained asset entry: ' + member.name)
    except (tarfile.TarError, OSError, EOFError) as error:
        raise RecoveryError('unreadable engine bundle: ' + str(error)) from error
    result = {}
    for key in sorted(set(manifests) | set(files)):
        if key not in manifests:
            raise RecoveryError('retained asset tree has no bundle.json: assets/' + key)
        try:
            manifest = json.loads(manifests[key])
        except ValueError as error:
            raise RecoveryError('unreadable retained asset manifest: assets/' + key) from error
        origin, ident = key.split('/')
        if not isinstance(manifest, dict) or (manifest.get('origin_run_id'), manifest.get('id')) != (origin, ident):
            raise RecoveryError('retained asset manifest names another tree: assets/' + key)
        # The historical helper bundle lists files; a versioned asset bundle lists entries with a kind.
        versioned = bool(manifest.get('version'))
        if versioned and key not in owners:  # verifyAssetBundleDirectory (retained_assets.go) requires owner.json.
            raise RecoveryError('retained asset tree has no owner.json: assets/' + key)
        entries = manifest.get('entries') if versioned else manifest.get('files')
        if not isinstance(entries, list):
            raise RecoveryError('retained asset manifest lists no files: assets/' + key)
        listed = {}
        for entry in entries:
            if not isinstance(entry, dict) or entry.get('kind', 'file') not in ('file', 'directory'):
                raise RecoveryError('unsupported retained asset entry: assets/' + key)
            if entry.get('kind', 'file') == 'directory':
                continue
            if (not isinstance(entry.get('path'), str) or not isinstance(entry.get('size'), int)
                    or not isinstance(entry.get('mode'), int) or not SHA256.fullmatch(str(entry.get('sha256')))):
                raise RecoveryError('invalid retained asset file entry: assets/' + key)
            # The engine checks each retained file's exact permissions (materializedAssetMode, VerifyHelperBundle).
            mode = (0o555 if entry['mode'] & 0o111 else 0o444) if versioned else entry['mode']
            listed[entry['path']] = (entry['size'], entry['sha256'], mode)
        if files.get(key, {}) != listed:
            raise RecoveryError('retained asset files differ from their manifest: assets/' + key)
        result[key] = {path: digest for path, (_, digest, _) in sorted(listed.items())}
    return result


def helper_digest(files):
    """The helper-manifest digest of a retained tree's helpers/, as an admitted plan records it; None without them."""
    helpers = {path[len(HELPERS):]: digest for path, digest in files.items() if path.startswith(HELPERS)
               and '__pycache__' not in path.split('/') and not path.endswith('.pyc')}
    return admission.digest(helpers) if helpers else None


def _exact_modes(member, path):
    """tarfile's 'data' safety checks, keeping the member's exact permission bits."""
    checked = tarfile.data_filter(member, path)
    if member.issym():
        return checked
    return checked.replace(mode=stat.S_IMODE(member.mode) & 0o777, deep=False)


def _bundle_parents(members):
    """Parents omitted by the archive still belong to the private engine state."""
    declared = {member.name: member for member in members}
    parents = {member.name.rsplit('/', depth)[0] for member in members
               for depth in range(1, member.name.count('/') + 1)}
    for name in parents:
        if name in declared and not declared[name].isdir():
            raise RecoveryError('engine bundle parent is not a directory: ' + name)
    return sorted(parents, key=lambda name: (name.count('/'), name))


def _bundle_parent(state, name, *, create):
    """Walk beneath the state directory without following existing parent links.

    A read-only pass over every parent precedes any creation. The creation pass
    uses directory descriptors so mkdir cannot follow an implicit archive link
    outside the engine state. Explicit directory modes are applied by extraction.
    """
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    descriptor = None
    try:
        descriptor = os.open(state, flags)
        for part in name.split('/'):
            try:
                child = os.open(part, flags, dir_fd=descriptor)
            except FileNotFoundError:
                if not create:
                    return
                os.mkdir(part, mode=0o700, dir_fd=descriptor)
                child = os.open(part, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
    except OSError as error:
        raise RecoveryError('engine bundle parent is not a safe directory: ' + name) from error
    finally:
        if descriptor is not None:
            os.close(descriptor)


def _remove(root, names):
    """Remove the bundle entries one restore created, children first, read-only directories included."""
    for name in names:
        path = root / name
        if path.is_dir() and not path.is_symlink():
            os.chmod(path, 0o700)
    for name in sorted(names, reverse=True):
        path = root / name
        try:
            if path.is_dir() and not path.is_symlink():
                path.rmdir()
            else:
                path.unlink()
        except FileNotFoundError:
            pass


class Engine:
    """The engine adapter bound to the `agent-workflow` CLI of one workspace.

    It reaches the maintenance commands of Agent Workflow source a234609 (`stop`,
    `backup`, `bundle`, `restore`, `resume`); no released engine has them yet.
    status() reports the controller stopped only when the workspace's execution
    owner lock is free, the same lock `backup`, `bundle` and `restore` take.
    """

    def __init__(self, cli, workspace, *, timeout=600, environment=None):
        self.cli, self.workspace = str(cli), Path(workspace).resolve()
        self.state = self.workspace / ENGINE_STATE
        self.timeout, self.environment = timeout, environment

    def command(self, verb, *args, workspace=True):
        argv = [self.cli, verb, *(('--workspace', str(self.workspace)) if workspace else ()), *map(str, args)]
        completed = subprocess.run(argv, capture_output=True, timeout=self.timeout, env=self.environment,
                                   cwd=self.workspace, stdin=subprocess.DEVNULL)
        if completed.returncode != 0:
            raise RecoveryError(f'agent-workflow {verb} failed: '
                                + (completed.stderr or completed.stdout).decode(errors='replace').strip()[-2000:])
        try:
            return json.loads(completed.stdout)
        except ValueError as error:
            raise RecoveryError(f'agent-workflow {verb} printed no JSON result') from error

    def owned(self):
        """Whether an execution owner (a controller or a foreground run) holds the workspace."""
        import fcntl
        try:
            handle = open(self.state / 'owner.lock', 'rb')
        except FileNotFoundError:
            return False
        with handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(handle, fcntl.LOCK_UN)
        return False

    def status(self):
        return {'controller': 'running' if self.owned() else 'stopped',
                'version': self.command('version', workspace=False).get('version')}

    def stop(self, wait=30):
        """Ask the controller to shut down and wait until it releases the workspace."""
        import time
        if not self.owned():
            return {'stopped': True}
        result = self.command('stop')
        deadline = time.monotonic() + wait
        while self.owned():
            if time.monotonic() > deadline:
                raise RecoveryError('the engine controller did not release the workspace')
            time.sleep(0.05)
        return result

    def backup(self, path):
        return self.command('backup', path)

    def bundle(self, path):
        return self.command('bundle', path)

    def retained(self, bundle):
        """The helper-manifest digests of the admitted helpers the bundle's retained asset trees hold."""
        return {digest for digest in map(helper_digest, bundle_assets(bundle).values()) if digest is not None}

    def restore(self, database, bundle):
        """Put the bundle's engine-owned trees back, then the database through `agent-workflow restore`.

        Nothing is merged: an existing entry at a bundle path refuses before any
        change. Entries keep their exact tar permission bits, since the engine
        verifies the modes of retained asset trees (0444/0555 files, 0555
        directories) on resume, on use and on the next bundle; only the setuid,
        setgid and sticky bits are dropped. If extraction or `agent-workflow
        restore` fails, every entry this call created is removed again. When
        the failure comes after `agent-workflow restore` replaced the database
        (a timeout or unreadable output), the database stays restored; a retry
        still recovers, since restore replaces it again. The engine quarantines every unfinished run as
        `restore_uncertainty`; resuming it needs resume(run, retry_uncertain=True).
        """
        if self.owned():
            raise RecoveryError('stop the engine controller before restoring its database and bundle')
        assets = bundle_assets(bundle)  # Verified before anything changes.
        with tarfile.open(bundle, 'r:gz') as archive:
            members = [member for member in _members(archive) if member.name not in BUNDLE_ROOT]
            existing = [member.name for member in members if os.path.lexists(self.state / member.name)
                        and not (member.isdir() and (self.state / member.name).is_dir()
                                 and not (self.state / member.name).is_symlink())]
            if existing:
                raise RecoveryError('engine state exists at bundle paths; restore never merges: '
                                    + ', '.join(sorted(existing)[:8]))
            parents = _bundle_parents(members)
            self.state.mkdir(mode=0o700, parents=True, exist_ok=True)
            for name in parents:
                _bundle_parent(self.state, name, create=False)
            # Every entry and implied parent directory that does not exist yet, so a failure can remove them.
            names = {'/'.join(member.name.split('/')[:depth]) for member in members
                     for depth in range(1, member.name.count('/') + 2)}
            created = [name for name in names if not os.path.lexists(self.state / name)]
            try:
                for name in parents:
                    _bundle_parent(self.state, name, create=True)
                archive.extractall(self.state, members=members, filter=_exact_modes)
                return {**self.command('restore', database), 'assets': sorted(assets)}
            except BaseException:
                _remove(self.state, created)
                raise

    def resume(self, run, *, retry_uncertain=False):
        """Resume an engine run through a (re)started controller; restored work needs retry_uncertain."""
        return self.command('resume', '--detach', *(('--retry-uncertain',) if retry_uncertain else ()), run)


# -- Backup ------------------------------------------------------------------------------------

def installation(install=dk_pr_fix.INSTALL):
    """The installed release: descriptor version, closure digest and helper-manifest digest."""
    if any((Path(install) / ('.'+host+'-plugin/plugin.json')).exists() for host in ('codex','claude')):
        from .generated_installation import identity
        return identity(install)
    closure = dk_pr_fix.verify_installation(install)
    version = re.search(r'(?m)^version: (\S+)$', (Path(install) / 'plugin.yaml').read_text())
    helpers = {path[len('workflows/helpers/'):]: value for path, value in dk_pr_fix.closure_digests(install).items()
               if path.startswith('workflows/helpers/')}
    return {'version': version[1] if version else None, 'closure': closure, 'helpers': admission.digest(helpers)}


def _configuration(path):
    """The saved configuration bytes, read under its writer lock; only this suite's document."""
    path = Path(path)
    if not path.exists():
        return None
    import fcntl
    with open(path.with_name(path.name + '.lock'), 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_SH)
        data = path.read_bytes()
    _check_configuration(data)
    return data


def _check_configuration(data):
    try:
        document = admission.load_json(data)
    except (ValueError, admission.AdmissionError) as error:
        raise RecoveryError('unreadable saved configuration: ' + str(error)) from error
    if not isinstance(document, dict) or (document.get('suite'), document.get('kind')) != (admission.SUITE,
                                                                                          'configuration'):
        raise RecoveryError('saved configuration is not a cf-workflows configuration; settings are never imported')
    if document.get('schema_version') != 1:
        raise RecoveryError('unsupported configuration schema version ' + repr(document.get('schema_version')))
    return document


def backup(home, destination, *, engine=None, configuration=None, install=dk_pr_fix.INSTALL, attempts=5,
           _allow_upgrade=False):
    """Write a consistent backup of the suite state home (and the engine bundle) to a new directory.

    engine is the adapter for the engine's own backup: status(), backup(path) and
    bundle(path). Without it the backup holds this suite's state only, and an
    unfinished claim later needs its engine run or an explicit continuation.
    """
    # Absolute: the engine CLI runs in its own workspace, so a relative path would name another place there.
    suite, destination = Path(home) / SUITE_DIR, Path(destination).absolute()
    if os.path.lexists(destination):
        raise RecoveryError('backup destination already exists')
    journal = suite / JOURNAL
    if not _allow_upgrade and journal.is_file() and _json(journal).get('status') != 'applied':
        raise RecoveryError('an upgrade is in progress; finish it before taking a backup')
    destination.mkdir(parents=True, mode=0o700)
    try:
        manifest = {'format': FORMAT, 'suite': admission.SUITE, 'installation': installation(install),
                    'engine': None, 'configuration': None, 'stores': {}, 'files': {}, 'directories': {}}
        if engine is not None:
            status = engine.status()
            if status.get('controller') != 'stopped':
                raise RecoveryError('stop the engine controller before backing up its database and bundle')
            (destination / 'engine').mkdir(mode=0o700)
            engine.backup(destination / 'engine' / 'database')
            engine.bundle(destination / 'engine' / 'bundle')
            manifest['engine'] = {'version': status.get('version'),
                                  **{name: _sha256(destination / 'engine' / name) for name in ('database', 'bundle')}}
        state = destination / 'state'
        versions, files, modes, directories = _snapshot(home, state, attempts, allow_upgrade=_allow_upgrade)
        manifest['directories'] = directories
        for relative, version in versions.items():
            manifest['stores'][relative] = {'store': classify(relative)[1], 'schema_version': version,
                                            'sha256': _sha256(state / relative)}
        for relative, name in files.items():
            manifest['files'][relative] = {'file': name, 'sha256': _sha256(state / relative)}
            if relative in modes:
                manifest['files'][relative]['mode'] = modes[relative]
        if configuration is not None:
            data = _configuration(configuration)
            if data is not None:
                _atomic(destination / 'configuration.json', data)
                manifest['configuration'] = {'sha256': hashlib.sha256(data).hexdigest()}
        if isinstance(engine, Engine) and engine.owned():
            raise RecoveryError('the engine restarted during backup; stop related writers and retry')
        # The manifest is written last: a backup without one is incomplete.
        _atomic(destination / 'manifest.json', admission.canonical(manifest))
        return manifest
    except BaseException:
        shutil.rmtree(destination, ignore_errors=True)
        raise


# -- Restore -----------------------------------------------------------------------------------

def verify(source):
    """Check a backup completely, read-only: manifest, every digest, every store and file."""
    source = Path(source)
    if not (source / 'manifest.json').is_file():
        raise RecoveryError('incomplete backup: no manifest')
    manifest = _json(source / 'manifest.json')
    if (not isinstance(manifest, dict) or manifest.get('format') not in (LEGACY_FORMAT, PREVIOUS_FORMAT, FORMAT)
            or manifest.get('suite') != admission.SUITE):
        raise RecoveryError('not a cf-workflows state backup; another suite\'s state is never imported')
    if manifest['format'] == FORMAT:
        try:
            admission.fields(manifest, 'backup', ('format', 'suite', 'installation', 'engine',
                                                 'configuration', 'stores', 'files', 'directories'))
            for kind, required in (('stores', ('store', 'schema_version', 'sha256')),
                                   ('files', ('file', 'sha256'))):
                admission.require(isinstance(manifest[kind], dict), 'backup.' + kind, 'must be an object')
                for relative, record in manifest[kind].items():
                    admission.fields(record, relative, required, ('mode',) if kind == 'files' else ())
                    installed_recovery.digest(record['sha256'])
                    if kind == 'stores':
                        admission.require(type(record['schema_version']) is int, relative, 'invalid schema version')
        except (ValueError, TypeError, KeyError) as error:
            raise RecoveryError('invalid backup manifest: ' + str(error)) from error
    state = source / 'state'
    listed = {**manifest['stores'], **manifest['files']}
    found = audit(state, archive=True)
    if manifest['format'] == LEGACY_FORMAT and (
            any(path.startswith('mounted/') for path in listed)
            or any(name.startswith('specialization') for name in found['files'].values())):
        raise RecoveryError('legacy backup format cannot contain mounted state or specializations')
    directories = manifest.get('directories', {})
    if manifest['format'] != FORMAT and (directories or any(
            path.startswith('installed-sessions/') for path in listed)):
        raise RecoveryError('older backup format cannot contain installed dispatcher state')
    if (not isinstance(directories, dict) or set(directories) != set(found['directories']) or
            any(type(mode) is not int or not 0 <= mode <= 0o777 for mode in directories.values())):
        raise RecoveryError('installed package directories differ from manifest or have unsafe modes')
    present = set(found['stores']) | set(found['files'])
    if present != set(listed) or found['skipped']:
        raise RecoveryError('backup files differ from its manifest: '
                            + ', '.join(sorted(present ^ set(listed) | set(found['skipped']))[:8]))
    for relative, record in listed.items():
        if _sha256(state / relative) != record['sha256']:
            raise RecoveryError('backup file differs from its recorded digest: ' + relative)
    for relative, record in manifest['stores'].items():
        if found['stores'][relative] != record['store']:
            raise RecoveryError('backup store kind differs: ' + relative)
        with tempfile.TemporaryDirectory() as scratch:  # Never let a check touch the backup itself.
            copy = Path(scratch) / Path(relative).name
            shutil.copyfile(state / relative, copy)
            if check_store(copy,record['store'],relative,
                _installed_root=(state/relative).parents[1] if record['store']=='installed_semantic' else None,
                _run_root=(state/relative).parents[1] if record['store']=='run' else None,
                _issue_assessment_root=(state/relative).parents[2] if record['store']=='issue_assessment' else None) != record['schema_version']:
                raise RecoveryError('backup store version differs from its manifest: ' + relative)
    for relative, record in manifest['files'].items():
        if found['files'][relative] != record['file']:
            raise RecoveryError('backup file kind differs: ' + relative)
        check_file(state / relative, record['file'], relative)
        if (record['file'].startswith('specialization') or record['file'] in ('installed_package','installed_selected_package','installed_current_selected_package')) and (
                type(record.get('mode')) is not int or record['mode'] < 0 or record['mode'] > 0o777):
            raise RecoveryError('derived installation file needs safe original permission bits: ' + relative)
    mounted = {relative.split('/')[1] for relative in listed if relative.startswith('mounted/')}
    for ident in mounted:
        if manifest['files'].get('mounted/' + ident + '/' + MARKER, {}).get('file') != 'marker':
            raise RecoveryError('mounted backup has no suite ownership marker: ' + ident)
    if manifest['configuration'] is not None:
        data = (source / 'configuration.json').read_bytes()
        if hashlib.sha256(data).hexdigest() != manifest['configuration']['sha256']:
            raise RecoveryError('backup configuration differs from its recorded digest')
        _check_configuration(data)
    if manifest['engine'] is not None:
        for name in ('database', 'bundle'):
            if _sha256(source / 'engine' / name) != manifest['engine'][name]:
                raise RecoveryError('engine ' + name + ' differs from its recorded digest')
    return manifest


def _namespaces(state):
    """The namespace identity and root of each library or archived mounted resource."""
    state = Path(state)
    for parent, pattern, prefix in (('repositories', r'[0-9a-f]{32}', ''),
                                    ('mounted', r'[0-9a-f]{64}', 'mounted/')):
        for namespace in sorted((state / parent).glob('*')):
            if re.fullmatch(pattern, namespace.name):
                yield prefix + namespace.name, namespace


def _plans(state):
    """Admitted plans in the retained artifacts: logical run, execution and helper-manifest digest."""
    plans = []
    for namespace, root in _namespaces(state):
        for path in sorted((root / 'artifacts').glob('*.json')):
            value = admission.load_json(path.read_bytes())
            if isinstance(value, dict) and {'logical_run', 'execution_fingerprint', 'helper_manifest'} <= set(value):
                plans.append({'namespace': namespace, 'logical_run': value['logical_run'],
                              'execution': value['execution_fingerprint'],
                              'helpers': admission.digest(value['helper_manifest'])})
    return plans


def unsettled(state):
    """Unfinished original work per logical run: open claims and unsettled publications."""
    result = {}
    for namespace, root in _namespaces(state):
        for path in sorted((root / 'runs').glob('*.sqlite')):
            if classify(path.relative_to(state).as_posix())[1] != 'run':
                continue
            with tempfile.TemporaryDirectory() as scratch:
                copy = Path(scratch) / path.name
                shutil.copyfile(path, copy)
                db = _connect(copy)
                try:
                    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                    run = _run_identity(db, path, root)
                    marks = ', '.join('?' * len(UNSETTLED_CLAIMS))
                    claims = [row[0] for row in db.execute(f'SELECT id FROM claims WHERE state IN ({marks}) ORDER BY id',
                                                           UNSETTLED_CLAIMS)] if 'claims' in tables else []
                    states = ('prepared', 'pending', 'uncertain')
                    marks = ', '.join('?' * len(states))
                    intents = [row[0] for row in db.execute(
                        f'SELECT id FROM publication_intents WHERE state IN ({marks}) ORDER BY id',
                        states)] if 'publication_intents' in tables else []
                    issue_operations = [row[0] for row in db.execute(
                        "SELECT id FROM operations WHERE state!='complete' ORDER BY id")] if (
                        'operations' in tables and db.execute("SELECT 1 FROM operations WHERE kind='issue_prepare_binding'").fetchone()) else []
                finally:
                    db.close()
            if claims or intents or issue_operations:
                result[(namespace, run)] = {'claims': claims, 'publications': intents, 'operations': issue_operations}
        for path in sorted((root / 'issue-assessments').glob('*/issue.alignment.sqlite')):
            from . import issue_assessment_recovery
            bound = issue_assessment_recovery.binding(root, path.parent.name, _issue_plan, _issue_identity)
            db = _connect(path)
            try:
                active = [row[0] for row in db.execute("SELECT operation FROM attempts WHERE state='claimed' ORDER BY seq")]
            finally:
                db.close()
            if active:
                entry = result.setdefault((namespace, bound['plan']['logical_run']),
                    {'claims': [], 'publications': [], 'operations': []})
                entry['operations'] = sorted(entry['operations'] + ['issue-assessment:' + operation for operation in active])
        for path in sorted([*(root / 'runs').glob('*.splitting.sqlite'),
                            *(root / 'runs').glob('*.split-operations.sqlite')]):
            with tempfile.TemporaryDirectory() as scratch:
                copy = Path(scratch) / path.name
                shutil.copyfile(path, copy)
                db = _connect(copy)
                try:
                    run = dict(db.execute('SELECT key, value FROM meta').fetchall())['logical_run']
                    applying = [row[0] for row in db.execute("SELECT id FROM operations WHERE state = 'applying'")]
                finally:
                    db.close()
            if applying:
                entry = result.setdefault((namespace, run), {'claims': [], 'publications': [], 'operations': []})
                entry['operations'] = sorted(entry['operations'] + applying)
        writer = root / 'workspace-writer.sqlite'
        if writer.exists():
            with tempfile.TemporaryDirectory() as scratch:
                copy = Path(scratch) / writer.name
                shutil.copyfile(writer, copy)
                db = _connect(copy)
                try:
                    owner = db.execute('SELECT logical_run, claim_id FROM writer WHERE singleton=1').fetchone()
                finally:
                    db.close()
            if owner:
                entry = result.setdefault((namespace, owner[0]), {'claims': [], 'publications': [], 'operations': []})
                entry['writer'] = owner[1]
    return result


def specializations(state):
    """Original derived roots and missing roots whose receipts must keep blocking regeneration."""
    result = {}
    for namespace, root in _namespaces(state):
        parent = root / 'specializations'
        keys = {path.name for path in parent.glob('*') if path.is_dir()}
        keys.update(path.stem for path in parent.glob('*.retained'))
        for key in sorted(keys):
            if SHA256.fullmatch(key):
                result[namespace + '/' + key] = 'retained' if (parent / key).is_dir() else 'missing'
    return result


def installed_packages(state):
    """Original package receipts, including the missing-tree holds restore preserves."""
    result = {}
    parent = Path(state) / 'installed-sessions'
    for receipt in sorted(parent.glob('*/packages/*.json')):
        key = receipt.parent.parent.name + '/' + receipt.stem
        result[key] = 'retained' if receipt.with_suffix('').is_dir() else 'missing'
    for root in sorted(parent.glob('*')):
        holds={}
        installed_recovery.installed_selected_state.audit(root,archive=True,holds=holds)
        for receipt in sorted((root/'selected-targets').glob('*.json')):
            key=root.name+'/selected/'+receipt.stem
            missing=any('selected-targets/'+receipt.stem in refs for refs in holds.values())
            result[key]='missing' if missing or not receipt.with_suffix('').is_dir() else 'retained'
        for key,refs in holds.items():
            value=installed_recovery.installed_selected_state.read(root,'selected-proposals/'+key+'.json')
            result[root.name+'/selected-preparation/'+value['preparation_validation']['key']]='missing'
        for receipt in sorted((root/'selected-current-inputs').glob('*.json')):
            result[root.name+'/current-selected/'+receipt.stem] = (
                'retained' if receipt.with_suffix('').is_dir() else 'missing')
    return result


def assets(state, install, retained):
    """Whether each retained plan's admitted helpers are available: installed, retained by the engine, or missing."""
    current = installation(install)['helpers'] if install is not None and Path(install).exists() else None
    report = {}
    for plan in _plans(state):
        where = ('installed' if plan['helpers'] == current
                 else 'retained' if plan['helpers'] in retained else 'missing')
        report.setdefault((plan['namespace'], plan['logical_run']), {})[plan['execution']] = where
    return report


def restore(source, home, *, engine=None, configuration=None, install=dk_pr_fix.INSTALL):
    """Restore a verified backup into an empty suite state home; never merges or imports.

    The suite state is staged first; then the engine's database and bundle go
    back through engine.restore(database, bundle). A logical run with unfinished original work can resume only with
    its original admitted helpers, installed or retained by the engine; otherwise
    it is reported blocked rather than run with replacement resources.
    """
    source = Path(source).absolute()  # The engine CLI resolves relative paths against its own workspace.
    manifest = verify(source)
    home = Path(os.path.normpath(Path(home).absolute()))
    suite = home / SUITE_DIR
    targets = {'': suite}
    mounted = {relative.split('/')[1] for relative in (*manifest['stores'], *manifest['files'])
               if relative.startswith('mounted/')}
    targets.update({'mounted/' + ident: home / MOUNTED_PARENT / ident / dk_pr_fix.PACKAGE_NAME
                    / dk_pr_fix.STATE_RESOURCE for ident in sorted(mounted)})
    for target in targets.values():
        try:
            dk_pr_fix._state_directory_chain(target)
        except ValueError as error:
            raise RecoveryError(str(error)) from error
        if target.exists() and any(target.iterdir()):
            raise RecoveryError('a state target is not empty; move it aside first, restore never merges: ' + str(target))
    saved = source / 'configuration.json'
    if manifest['configuration'] is not None:
        if configuration is None:
            raise RecoveryError('the backup holds a saved configuration; name its location')
        current = Path(configuration)
        if current.exists() and current.read_bytes() != saved.read_bytes():
            raise RecoveryError('a different saved configuration exists; restore never overwrites it')
    if manifest['engine'] is not None and engine is None:
        raise RecoveryError('the backup holds the engine recovery bundle; restore it together')
    database, bundle = source / 'engine' / 'database', source / 'engine' / 'bundle'
    retained = set(engine.retained(bundle)) if manifest['engine'] is not None else set()
    report = {'installed_packages': installed_packages(source / 'state'),
              'installation': manifest['installation'], 'current': installation(install) if install else None,
              'engine': None, 'runs': {}, 'blocked': [], 'specializations': specializations(source / 'state'),
              'upgrade': sorted(relative for relative, record in manifest['stores'].items()
                                if record['schema_version'] != STORES[record['store']]['version'])}
    open_work = unsettled(source / 'state')
    plans = assets(source / 'state', install, retained)
    for namespace, run in sorted(set(plans) | set(open_work)):
        executions = plans.get((namespace, run), {})
        entry = {'assets': executions,
                 **open_work.get((namespace, run), {'claims': [], 'publications': [], 'operations': []})}
        report['runs'][namespace + '/' + run] = entry
        if entry['claims'] and 'missing' in executions.values():
            report['blocked'].append(namespace + '/' + run)
    # Stage each root beside its own destination. Nothing is published until all
    # state copies are complete and their digests still match the verified backup.
    staged, published, created_configuration = {}, [], False
    empty_targets = {key for key, target in targets.items() if target.exists()}
    try:
        for key, target in targets.items():
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            staging = Path(tempfile.mkdtemp(prefix='.cf-workflows-restore-', dir=target.parent))
            staged[key] = staging
            origin = source / 'state' / key
            ignore = (lambda directory, names: ['mounted'] if Path(directory) == source / 'state' else []) if not key else None
            shutil.copytree(origin, staging / 'state', ignore=ignore)
            for directory, _, _ in os.walk(staging / 'state'):
                os.chmod(directory, 0o700)
        for relative, record in {**manifest['stores'], **manifest['files']}.items():
            parts = relative.split('/')
            key = '/'.join(parts[:2]) if parts[0] == 'mounted' else ''
            local = '/'.join(parts[2:]) if key else relative
            if _sha256(staged[key] / 'state' / local) != record['sha256']:
                raise RecoveryError('backup changed while staging restore: ' + relative)
            os.chmod(staged[key] / 'state' / local,
                     record['mode'] if (record.get('file', '').startswith('specialization') or
                                       record.get('file') in ('installed_package','installed_selected_package','installed_current_selected_package')) else 0o600)
        for relative, mode in sorted(manifest.get('directories', {}).items(), reverse=True):
            parts = relative.split('/')
            key = '/'.join(parts[:2]) if parts[0] == 'mounted' else ''
            local = '/'.join(parts[2:]) if key else relative
            os.chmod(staged[key] / 'state' / local, mode)
        if isinstance(engine, Engine) and engine.owned():
            raise RecoveryError('stop the engine controller before restoring state')
        # Explicit restore authority is issued only after every copied byte
        # matched the verified manifest, while all roots remain unpublished.
        from . import issue_assessment_recovery
        def restore_artifact(namespace, value):
            raw = admission.canonical(value)
            if len(raw) > 16 << 20:
                raise RecoveryError('issue restore authority exceeds its artifact bound')
            reference = 'artifacts/' + hashlib.sha256(raw).hexdigest() + '.json'
            path = namespace / reference
            if path.exists():
                if path.read_bytes() != raw:
                    raise RecoveryError('issue restore authority artifact changed')
            else:
                _atomic(path, raw)
            return reference
        for key in sorted(mounted):
            issue_assessment_recovery.restore_stage(staged['mounted/' + key] / 'state', manifest,
                _issue_plan, _issue_identity, restore_artifact)
        for key, target in targets.items():
            # A concurrent writer cannot be overwritten: rename refuses a nonempty directory.
            if os.path.lexists(target):
                target.rmdir()
            os.rename(staged[key] / 'state', target)
            published.append(key)
        if manifest['configuration'] is not None and not Path(configuration).exists():
            _atomic(Path(configuration), saved.read_bytes())
            created_configuration = True
        # Engine restore is last: no later application-state publication can fail
        # after an engine restore succeeds. Its adapter quarantines unfinished runs.
        if manifest['engine'] is not None:
            report['engine'] = engine.restore(database, bundle)
    except BaseException:
        if created_configuration:
            Path(configuration).unlink(missing_ok=True)
        for key in reversed(published):
            _discard_tree(targets[key])
        for key in empty_targets:
            targets[key].mkdir(mode=0o700, exist_ok=True)
        raise
    finally:
        for staging in staged.values():
            _discard_tree(staging)
    return report


# -- Upgrade -----------------------------------------------------------------------------------

def _migrated(relative):
    """Called after each migrated store (a seam for interruption fixtures)."""


MIGRATE = """
import os, sys, tempfile
sys.dont_write_bytecode = True
helpers, namespace, run = sys.argv[1:4]
sys.path.insert(0, helpers)
os.environ['CF_WORKFLOWS_STATE'] = namespace
from prfix.core import Ledger
with tempfile.TemporaryDirectory() as root:
    Ledger(root, run).close()
"""


def _migrate_run(path, install):
    """Open a logical-run ledger with the installed helpers, which migrate it in one transaction."""
    db = _connect(path)
    try:
        run = _run_identity(db, path, Path(path).absolute().parents[1])
    finally:
        db.close()
    namespace = Path(path).parents[1]
    completed = subprocess.run([sys.executable, '-I', '-B', '-c', MIGRATE,
                                str(Path(install) / 'workflows' / 'helpers'), str(namespace), run],
                               capture_output=True, timeout=120, env={'PATH': os.environ.get('PATH', '')})
    if completed.returncode:
        raise RecoveryError('ledger migration failed: ' + completed.stderr.decode(errors='replace')[-2000:])


def upgrade(home, *, install=dk_pr_fix.INSTALL, configuration=None):
    """Migrate every store to this release under a journal; resumable, with one retained backup.

    Every store and the saved configuration are checked before anything changes:
    a newer or unsupported version refuses the whole upgrade.
    """
    suite = Path(home) / SUITE_DIR
    target = installation(install)
    path = suite / JOURNAL
    journal = _json(path) if path.is_file() else None
    if journal is not None and journal.get('format') != UPGRADE_FORMAT:
        raise RecoveryError('unsupported upgrade journal')
    if journal is not None and journal['status'] == 'applied' and journal['to'] == target:
        collected = _collect(home)
        versions = {relative: check_store(collected['paths'][relative], name, relative)
                    for relative, name in collected['stores'].items()}
        if all(version == STORES[collected['stores'][relative]]['version']
               for relative, version in versions.items()):
            return journal
    if journal is None or journal['status'] == 'applied':
        collected = _collect(home)
        stores = collected['stores']
        versions = {relative: check_store(collected['paths'][relative], name, relative)
                    for relative, name in stores.items()}
        if configuration is not None and Path(configuration).exists():
            _check_configuration(Path(configuration).read_bytes())
        previous = journal['to'] if journal else None
        # Unique per upgrade: a repeated release transition never reuses an older backup.
        ident = admission.digest([previous, target, versions, time.time_ns(), os.urandom(8).hex()])[:16]
        journal = {'format': UPGRADE_FORMAT, 'from': previous, 'to': target, 'status': 'prepared',
                   'backup': UPGRADES + '/' + ident, 'stores': versions}
        _atomic(path, admission.canonical(journal))
    elif journal['to'] != target:
        raise RecoveryError('an interrupted upgrade to another release must finish with that release')
    retained = suite / journal['backup']
    if journal['status'] == 'prepared':
        if not (retained / 'manifest.json').is_file():
            shutil.rmtree(retained, ignore_errors=True)  # An interrupted backup is incomplete.
            backup(home, retained, install=install, _allow_upgrade=True)
        journal['status'] = 'migrating'
        _atomic(path, admission.canonical(journal))
    for relative, version in sorted(journal['stores'].items()):
        name = classify(relative)[1]
        source = _collect(home)['paths'].get(relative)
        if source is None:
            raise RecoveryError('an upgrade source is missing: ' + relative)
        if check_store(source, name, relative) != STORES[name]['version']:
            _migrate_run(source, install)
            if check_store(source, name, relative) != STORES[name]['version']:
                raise RecoveryError('store did not reach this release\'s schema: ' + relative)
        _migrated(relative)
    journal['status'] = 'applied'
    _atomic(path, admission.canonical(journal))
    return journal


# -- Cost --------------------------------------------------------------------------------------

def cost(proxies, usage=()):
    """Deterministic proxies and provider-reported dollar cost, never mixed.

    usage holds the engine's per-run usage summaries (`run_id`, nullable
    `cost_usd`, `known_cost_usd`, `complete`) for the original and every later
    session. A total is measured only when every run reported a complete cost;
    otherwise it is null and only the known subtotal is shown. Nothing is priced
    or estimated here.
    """
    runs = {}
    for record in usage:
        if record['run_id'] in runs and runs[record['run_id']] != record:
            raise RecoveryError('conflicting usage for run ' + record['run_id'])
        runs[record['run_id']] = record
    known = sum(record.get('known_cost_usd') or 0 for record in runs.values())
    complete = bool(runs) and all(record.get('cost_usd') is not None and record.get('complete') for record in runs.values())
    return {'proxies': dict(proxies), 'measured': {
        'runs': sorted(runs), 'cost_usd': sum(record['cost_usd'] for record in runs.values()) if complete else None,
        'known_cost_usd': known, 'complete': complete}}
