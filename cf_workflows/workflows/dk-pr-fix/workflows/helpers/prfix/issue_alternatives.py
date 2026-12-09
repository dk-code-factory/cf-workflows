"""Repository-only compiler and closed retained Walk; public original-owner producer remains separate."""
import copy
import hashlib
import os
import stat
from contextlib import contextmanager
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
            or tasks[0].get('stage_definitions') != alternatives.stage_definitions()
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
    result = prepare(root, request, controls, execution, issue_subject=value)
    # The fixed original occurrence is exported directly: engine expressions
    # select object fields and deliberately do not interpret array indexes.
    return {**result, 'task': result['stages'][0]['alternatives']}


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


# The fixed public producer is deliberately not installed here. Its independently
# held typed start/lookup reservation must stage this closed ordinary artifact.
# Pure fixtures stage it explicitly; a helper's first current-run response never owns a run.
OPERATIONS = frozenset({'alternatives_next', 'alternatives_accept', 'alternatives_answer',
                        'alternatives_status', 'issue_alternatives_dispose'})
_FILES = frozenset({'issue.alignment.sqlite', 'issue.alignment.sqlite-wal',
                    'issue.alignment.sqlite-shm', 'issue.alignment.sqlite-journal'})


BIND_OWNER = 'issue_alternatives_bind_owner'


def _owner_envelope(envelope, operations):
    from . import runtime_controls as runtime
    runtime._keys(envelope, ('protocol', 'phase', 'context', 'runtime_owner', 'input', 'task_state'), ('checkpoint', 'caller_deadline'))
    if 'caller_deadline' in envelope:
        runtime.caller_deadline(envelope)
    runtime._require(envelope['protocol'] == 'action-v1' and envelope['phase'] in
                     ('bindings', 'execute', 'reconcile', 'validate_checkpoint'))
    runtime._keys(envelope['input'], ('operation', 'payload'))
    runtime._require(envelope['input']['operation'] in operations and type(envelope['input']['payload']) is dict)
    context, owner, descriptor = envelope['context'], envelope['runtime_owner'], envelope['task_state']
    runtime._keys(context, ('run_id', 'job_id', 'step_id', 'iteration', 'attempt_id', 'attempt', 'generation',
                           'operation_key', 'execution_fingerprint'), ('credential_refs',))
    runtime._require(type(context['run_id']) is str and runtime._RUN.fullmatch(context['run_id']))
    for key in ('attempt_id', 'operation_key'):
        runtime._text(context[key])
    runtime._require(context['job_id'] == 'action' and context['step_id'] == 'action')
    for key in ('iteration', 'attempt', 'generation'):
        runtime._integer(context[key])
    runtime._sha(context['execution_fingerprint'])
    if 'credential_refs' in context:
        runtime._text(context['credential_refs'])
    runtime._keys(owner, ('run_id', 'generation'))
    runtime._require(type(owner['run_id']) is str and runtime._RUN.fullmatch(owner['run_id']))
    runtime._integer(owner['generation'], 1)
    runtime._keys(descriptor, ('socket', 'token'), ('group',))
    runtime._require(descriptor['socket'] == '/engine-task-state/rpc.sock' and type(descriptor['token']) is str
                     and re.fullmatch(r'[a-f0-9]{64}', descriptor['token']))
    if 'group' in descriptor:
        runtime._text(descriptor['group'])
    return context, owner, descriptor


def original_owner(root, ledger, plan, envelope):
    from . import runtime_controls as runtime, issue_deadline
    import time
    try:
        context, owner, descriptor = _owner_envelope(envelope, OPERATIONS)
        expected, reference = retained_original_owner(root, ledger, plan)
        current = runtime._rpc(descriptor, {'operation': 'get_current_run'}, time.monotonic() + issue_deadline.remaining(2))
        runtime._current(current, context, owner, envelope['phase'])
        if any(expected[key] != current[key] for key in
               ('root_run_id', 'native_plan_identity', 'package', 'provenance')):
            raise ValueError('original owner association differs')
        return expected, reference
    except (KeyError, TypeError):
        raise ValueError('invalid original owner envelope') from None


def retained_original_owner(root, ledger, plan):
    """The immutable O2 artifact; an authenticated current-run join is still required."""
    from . import runtime_controls as runtime
    try:
        row = ledger.db.execute('SELECT * FROM operations WHERE id=?',
                                (digest(['issue_original_owner', plan['fingerprint']]),)).fetchone()
        if row is None or row['kind'] != 'issue_original_owner' or row['state'] != 'complete':
            raise ValueError('independently staged original owner missing or uncertain')
        expected = read_artifact(root, row['result'])
        runtime._keys(expected, ('version', 'kind', 'plan', 'repository', 'request', 'logical_run', 'occurrence',
                                'execution_fingerprint', 'root_run_id', 'native_plan_identity', 'package', 'provenance'))
        runtime._require(type(expected['version']) is int and expected['version'] == 1
                         and expected['kind'] == 'issue-alternatives-original-owner'
                         and expected['plan'] == plan['fingerprint'] and expected['repository'] == plan['repository']
                         and expected['request'] == digest(plan['issue_request'])
                         and expected['logical_run'] == plan['logical_run']
                         and expected['occurrence'] == alternatives.occurrence(plan)['id']
                         and expected['execution_fingerprint'] == plan['execution_fingerprint']
                         and row['input'] == digest(expected))
        return expected, row['result']
    except (KeyError, TypeError):
        raise ValueError('invalid original owner envelope') from None


def _owner_capture(root, plan, inputs, envelope):
    """Join the before-send original journal to the authenticated original root."""
    from . import issue_original as records, runtime_controls as runtime, issue_deadline
    from .core import state_directory
    import time
    try:
        records.fields(inputs, ('plan', 'owner_nonce'))
        records.sha(inputs['owner_nonce'])
        context, runtime_owner, descriptor = _owner_envelope(envelope, (BIND_OWNER,))
        current = runtime._rpc(descriptor, {'operation': 'get_current_run'}, time.monotonic() + issue_deadline.remaining(2))
        runtime._current(current, context, runtime_owner, envelope['phase'])
        namespace = state_directory(root)
        relative = 'issue-original-attempts/' + inputs['owner_nonce'] + '.json'
        original = records.read(namespace, relative)
        scope = records.journal(original)
        records.require(original['attempted'] is True, 'original start has not been attempted')
        part, binding = original['issue'], original['binding']
        records.require(part['nonce'] == inputs['owner_nonce'] and
            part['logical_run'] == plan['logical_run'] and
            part['request_document_sha256'] == digest(plan['issue_request']),
            'original issue plan/request/nonce differs')
        raw = records.content(namespace, part['request_reference'])
        records.require(hashlib.sha256(raw).hexdigest() == part['request_document_sha256'] and
            records.read(namespace, part['request_reference']) == plan['issue_request'],
            'original request bytes differ')
        workflow = records.fields(original['workflow'], ('intent', 'expected_pure_identity', 'expected_identity'))
        intent = records.fields(workflow['intent'], ('scope', 'derived_root', 'derived_digest', 'inputs', 'secret_refs'))
        records.require(intent['scope'] == scope and
            binding['workflow'] == {key: value for key, value in workflow.items() if key != 'expected_identity'} and
            intent['derived_digest'] == binding['identity']['digest'] and
            intent['secret_refs'] == {'github_token': 'CF_WORKFLOWS_GITHUB_TOKEN'},
            'original workflow capture differs')
        records.absolute(intent['derived_root'])
        package_key = digest({'source': scope['original_digest'], 'host': scope['host_digest'],
                             'skill': scope['skill'], 'target': records.TARGET})
        suffix = Path('installed-sessions') / records.key(scope) / 'packages' / package_key
        records.require(Path(intent['derived_root']).parts[-len(suffix.parts):] == suffix.parts,
                        'original captured package coordinate differs')
        input_fields = ('request', 'owner_nonce', 'tasks', 'finalizers', 'reviewers', 'adapters', 'limits',
                        'permissions', 'ci', 'merge_method', 'accounts', 'settings', 'resources', 'turns')
        captured = records.fields(intent['inputs'], input_fields + tuple(
            key for key in ('assignment_contract', 'entry') if key in intent['inputs']))
        records.require(captured['request'] == part['request_reference'] and
            captured['owner_nonce'] == part['nonce'] and type(captured['permissions']) is dict and
            all(type(value) is bool and not value for value in captured['permissions'].values()),
            'original issue input identity or permissions differ')
        controls = {key: copy.deepcopy(value) for key, value in captured.items()
                    if key not in ('request', 'owner_nonce', 'permissions', 'assignment_contract', 'entry')}
        # The fixed root narrows the projected all-false map to the compiler's
        # empty permission set; no permission or other input can be added here.
        entry = captured.get('entry', 'dk-issue-alternatives')
        records.require(entry == scope['skill'], 'original issue entry identity differs')
        controls.update(entry=entry, mode='review', permissions={},
                        assignment_contract=captured.get('assignment_contract', 'legacy'))
        records.require(plan['issue_subject']['controls'] == controls, 'original YAML controls differ')
        selected = records.fields(original['configured'], ('version', 'bound', 'pending', 'admitted',
            'selection_binding', 'selected_role', 'selected_runtime', 'identity'))
        pure = binding['pure']
        records.require(type(selected['version']) is int and selected['version'] == 1 and selected['bound'] is True and
            selected['selection_binding'] == 'actual-configured-runner' and type(selected['pending']) is bool and
            type(selected['admitted']) is bool and selected['admitted'] == (not selected['pending']) and
            selected['selected_role'] == pure['selected_role'] and selected['selected_runtime'] == pure['selected_runtime'] and
            selected['identity'] == workflow['expected_identity'] == current['native_plan_identity'] and
            workflow['expected_pure_identity'] == pure['identity'], 'original configured root identity differs')
        expected_scope = {'original_package_digest': scope['original_digest'],
            'derived_package_digest': binding['identity']['digest'], 'host_digest': scope['host_digest'],
            'request_digest': scope['request_digest'],
            'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest()}
        records.require(type(pure['version']) is int and pure['version'] == 1 and pure['kind'] == 'dispatcher-plan-pure-v1' and pure['bound'] is True and
            pure['selection_binding'] == 'captured-config-only' and pure['execution_authority'] == 'none' and
            not pure.get('diagnostics') and all(pure[key] == value for key, value in expected_scope.items()) and
            pure['inputs_digest'] == hashlib.sha256(b'dispatcher-pure-v1\0' + runtime.go_json(captured)).hexdigest(),
            'original structural capture differs')
        expected_provenance = {'version': 1, 'request_id': scope['request_id'], 'request_digest': scope['request_digest'],
            'workspace_digest': expected_scope['workspace_digest'], 'source_digest': scope['original_digest'],
            'host_digest': scope['host_digest'], 'skill': scope['skill'], 'purpose': 'workflow'}
        records.require(current['package'] == binding['identity'] and current['package']['workflow'] == records.TARGET and
            current['provenance'] == expected_provenance, 'authenticated original root capture differs')
        value = {'version': 1, 'kind': 'issue-alternatives-original-owner', 'plan': plan['fingerprint'],
            'repository': plan['repository'], 'request': digest(plan['issue_request']), 'logical_run': plan['logical_run'],
            'occurrence': alternatives.occurrence(plan)['id'], 'execution_fingerprint': plan['execution_fingerprint'],
            **{key: copy.deepcopy(current[key]) for key in ('root_run_id', 'native_plan_identity', 'package', 'provenance')}}
        return value, original
    except (KeyError, TypeError):
        raise ValueError('invalid original issue owner capture') from None


def bind_original_owner(root, plan, inputs, envelope):
    """Bind only the captured original root, never a first-helper self-assertion."""
    from .core import FORMAT, Ledger, artifact
    phase = envelope['phase']
    validate_plan(root, plan, envelope.get('context', {}).get('execution_fingerprint'))
    verify_binding(root, plan, inputs['plan'])
    candidate = _owner_capture(root, plan, inputs, envelope)
    ident = digest(['issue_original_owner', plan['fingerprint']])
    source_ident = digest(['issue_original_capture', plan['fingerprint']])
    response = {'protocol': 'action-v1', 'phase': phase}
    def result(reference, source_reference):
        return {'output': {'bound': True, 'owner': reference, 'original_capture': source_reference,
                           'complete': False, 'ready': False},
                'evidence': {'operation': ident, 'input': digest(candidate[0]), 'artifact': reference}}
    def retained(ledger):
        row = ledger.db.execute('SELECT * FROM operations WHERE id=?', (ident,)).fetchone()
        if row is not None and (dict(row) != {'id': ident, 'kind': 'issue_original_owner',
                'input': digest(candidate[0]), 'state': 'complete', 'result': row['result']} or
                read_artifact(root, row['result']) != candidate[0]):
            raise ValueError('original issue owner already bound differently or uncertain')
        source = ledger.db.execute('SELECT * FROM operations WHERE id=?', (source_ident,)).fetchone()
        if row is None:
            if source is not None:
                raise ValueError('original issue capture exists without its bound owner')
        elif source is None or (dict(source) != {'id': source_ident, 'kind': 'issue_original_capture',
                'input': digest(candidate), 'state': 'complete', 'result': source['result']} or
                read_artifact(root, source['result']) != candidate[1]):
            raise ValueError('original issue capture differs from its retained binding')
        return row, source
    with Ledger(root, plan['logical_run'], None, read_only=phase != 'execute') as ledger:
        if _owner(ledger, plan, inputs['plan'])[1] is None:
            raise ValueError('issue plan ownership missing')
        if phase != 'execute':
            row, source = retained(ledger)
            if _owner_capture(root, plan, inputs, envelope) != candidate:
                raise ValueError('original issue owner capture changed during read')
            if phase == 'bindings':
                return {**response, 'capabilities': ['bindings', 'execute', 'validate_checkpoint', 'reconcile'],
                    'read_only_phases': ['bindings', 'validate_checkpoint', 'reconcile'],
                    'bindings': {'format': FORMAT, 'plan': plan['fingerprint'], 'logical_run': plan['logical_run'],
                                 'execution_fingerprint': plan['execution_fingerprint']}}
            saved = result(row['result'], source['result']) if row else None
            if phase == 'validate_checkpoint':
                return {**response, 'valid': saved is not None and envelope.get('checkpoint', {}).get('result') == saved}
            return {**response, 'outcome': 'completed' if saved else 'no_effect',
                    **({'result': saved} if saved else {}), 'proof': {'operation': ident}}
        with ledger.transaction():
            if _owner(ledger, plan, inputs['plan'])[1] is None:
                raise ValueError('issue plan ownership missing')
            if _owner_capture(root, plan, inputs, envelope) != candidate:
                raise ValueError('original issue owner capture changed before bind')
            row, source = retained(ledger)
            reference = row['result'] if row else artifact(root, candidate[0])
            source_reference = source['result'] if source else artifact(root, candidate[1])
            if row is None:
                ledger.db.execute('INSERT INTO operations VALUES(?,?,?,?,?)',
                    (ident, 'issue_original_owner', digest(candidate[0]), 'complete', reference))
                ledger.db.execute('INSERT INTO operations VALUES(?,?,?,?,?)',
                    (source_ident, 'issue_original_capture', digest(candidate), 'complete', source_reference))
            if _owner_capture(root, plan, inputs, envelope) != candidate:
                raise ValueError('original issue owner capture changed before commit')
            return {**response, 'result': result(reference, source_reference)}


def _directory(value):
    return (value.st_dev, value.st_ino, value.st_uid, stat.S_IMODE(value.st_mode))


def _private(value):
    if not stat.S_ISDIR(value.st_mode) or value.st_uid != os.getuid() or stat.S_IMODE(value.st_mode) != 0o700:
        raise ValueError('issue assessment directory must be owned and private')


@contextmanager
def _anchored(root):
    """Hold the complete nofollow ancestry; no path is resolved through a symlink."""
    from .core import state_directory
    path = state_directory(root)
    descriptors, links = [], []
    try:
        fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        descriptors.append(fd)
        for name in path.parts[1:]:
            parent = fd
            fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            descriptors.append(fd)
            links.append((parent, name, fd, _directory(os.fstat(fd))))
        _private(os.fstat(fd))
        def check():
            for parent, name, held, expected in links:
                if (_directory(os.fstat(held)) != expected or
                        _directory(os.stat(name, dir_fd=parent, follow_symlinks=False)) != expected):
                    raise ValueError('issue assessment ancestor association changed')
            _private(os.fstat(fd))
        yield path, fd, check
        check()
    finally:
        for fd in reversed(descriptors):
            os.close(fd)


def disposition(ledger, owner):
    return ledger.db.execute('SELECT * FROM operations WHERE id=?',
        (digest(['issue_assessment_disposition', digest(owner)]),)).fetchone()


def finalization(ledger, owner):
    return ledger.db.execute('SELECT * FROM operations WHERE id=?',
        (digest(['issue_assessment_finalization', digest(owner)]),)).fetchone()


def _marker(ledger, owner):
    return digest(['issue_assessment_owner', digest(owner)])


@contextmanager
def _scratch(root, ledger, owner, owner_reference, *, create=False, absent_ok=False):
    """One exact directory, authorized by its immutable ordinary owner artifact."""
    from .core import artifact
    key = digest(owner)
    with _anchored(root) as (namespace, namespace_fd, check):
        handles = []
        try:
            marker = ledger.db.execute('SELECT * FROM operations WHERE id=?', (_marker(ledger, owner),)).fetchone()
            if create:
                try:
                    os.mkdir('issue-assessments', 0o700, dir_fd=namespace_fd)
                except FileExistsError:
                    pass
            try:
                parent = os.open('issue-assessments', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=namespace_fd)
            except FileNotFoundError:
                if absent_ok and marker is None:
                    yield None
                    return
                raise ValueError('issue assessment parent missing') from None
            handles.append(parent); _private(os.fstat(parent))
            parent_identity = _directory(os.fstat(parent))
            def parent_stable():
                check()
                if (_directory(os.fstat(parent)) != parent_identity or
                        _directory(os.stat('issue-assessments', dir_fd=namespace_fd, follow_symlinks=False)) != parent_identity):
                    raise ValueError('issue assessment parent association changed')
            if create and marker is None:
                try:
                    os.mkdir(key, 0o700, dir_fd=parent)
                    os.fsync(parent)
                except FileExistsError:
                    raise ValueError('unbound existing issue assessment cannot be adopted') from None
            try:
                directory = os.open(key, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            except FileNotFoundError:
                if absent_ok:
                    if marker is None or marker['kind'] != 'issue_assessment_owner' or marker['state'] != 'complete':
                        raise ValueError('issue assessment absence owner missing')
                    saved = read_artifact(root, marker['result'])
                    if saved.get('owner') != owner_reference or saved.get('key') != key or saved.get('parent') != list(parent_identity):
                        raise ValueError('issue assessment absence parent differs')
                    parent_stable()
                    yield None
                    parent_stable()
                    return
                raise ValueError('issue assessment directory missing') from None
            handles.append(directory); _private(os.fstat(directory))
            identity = _directory(os.fstat(directory))
            value = {'version': 1, 'kind': 'issue-assessment-owner-v1', 'owner': owner_reference,
                     'key': key, 'path': 'issue-assessments/' + key, 'parent': list(parent_identity), 'directory': list(identity)}
            if marker is None:
                if not create:
                    raise ValueError('issue assessment owner missing')
                reference = artifact(root, value)
                ledger.db.execute('INSERT INTO operations VALUES(?,?,?,?,?)',
                    (_marker(ledger, owner), 'issue_assessment_owner', key, 'complete', reference))
            else:
                if (marker['kind'] != 'issue_assessment_owner' or marker['state'] != 'complete'
                        or marker['input'] != key):
                    raise ValueError('issue assessment owner association differs')
                historical = read_artifact(root, marker['result'])
                from . import issue_restore
                rows = [dict(row) for row in ledger.db.execute(
                    "SELECT * FROM operations WHERE kind=? ORDER BY rowid", (issue_restore.KIND,))]
                # A restored directory can reuse its original physical identities.
                # Retained history still requires a complete current authority tip.
                if historical != value or rows:
                    if ({k: historical.get(k) for k in value if k not in ('parent', 'directory')} !=
                            {k: v for k, v in value.items() if k not in ('parent', 'directory')} or
                            set(historical) != set(value)):
                        raise ValueError('issue assessment original marker differs')
                    issue_restore.current(rows, owner=owner, marker=historical, marker_reference=marker['result'],
                        namespace=namespace, parent=parent_identity, directory=identity,
                        read=lambda reference: read_artifact(root, reference))
            def stable():
                check()
                if (_directory(os.fstat(parent)) != parent_identity or
                        _directory(os.stat('issue-assessments', dir_fd=namespace_fd, follow_symlinks=False)) != parent_identity
                        or _directory(os.fstat(directory)) != identity
                        or _directory(os.stat(key, dir_fd=parent, follow_symlinks=False)) != identity):
                    raise ValueError('issue assessment directory association changed')
            stable()
            yield (namespace / 'issue-assessments' / key, directory, parent, stable, value)
            # Disposition removes the occurrence; its held parent must remain associated.
            parent_stable()
        finally:
            for held in reversed(handles):
                os.close(held)


def _files(directory):
    """Full bounded file bytes and identities observed through the held occurrence."""
    names = sorted(os.listdir(directory))
    if set(names) - _FILES:
        raise ValueError('unexpected issue assessment file')
    result = {}
    for name in names:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory)
        try:
            before = os.fstat(fd)
            if (not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid() or before.st_nlink != 1
                    or stat.S_IMODE(before.st_mode) != 0o600):
                raise ValueError('unsafe issue assessment file')
            hasher, size = hashlib.sha256(), 0
            while size <= before.st_size:
                block = os.read(fd, min(65536, before.st_size + 1 - size))
                if not block:
                    break
                size += len(block); hasher.update(block)
            after = os.fstat(fd)
            named = os.stat(name, dir_fd=directory, follow_symlinks=False)
            signature = lambda s: (s.st_dev, s.st_ino, s.st_uid, s.st_mode, s.st_nlink, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
            if signature(before) != signature(after) or signature(after) != signature(named) or size != before.st_size:
                raise ValueError('issue assessment file changed during read')
            result[name] = {'dev': before.st_dev, 'ino': before.st_ino, 'uid': before.st_uid,
                            'mode': stat.S_IMODE(before.st_mode), 'size': size,
                            'sha256': hasher.hexdigest()}
        finally:
            os.close(fd)
    return result


def walk_inputs(root, ledger, plan):
    """Only the admitted handler can install a live, held scope under its stable gate."""
    scope = getattr(ledger, '_issue_scope', None)
    if scope is None:
        raise ValueError('closed issue Walk requires the original gated envelope')
    path, fd, _, stable, _, owner = scope
    stable(); _files(fd)
    record = alternatives.issue_ledger(path, plan['repository'])
    try:
        stable(); _files(fd)
    except BaseException:
        record.close()
        raise
    return record, plan['snapshot']['pins'], plan['snapshot']['guidance'], 'issue:' + plan['repository'] + ':' + digest(owner)


def _terminal(root, ledger, plan, inputs, owner, owner_reference):
    from . import alignment as records
    from .core import artifact
    task = alternatives._task(plan, inputs)
    walk, record, outcome = alternatives._walk(root, None, ledger, plan, task)
    try:
        usage = walk.usage()
    finally:
        record.close()
    if outcome['status'] not in alternatives.SETTLED['analysis']:
        raise ValueError('the issue alternatives procedure did not settle: ' + outcome['status'])
    path = ledger._issue_scope[0] / 'issue.alignment.sqlite'
    with records.Records.open(path, logical_run='issue', pr_url=None, scope='whole-problem',
                              _subject='repository:' + plan['repository']) as reader:
        attempts = [artifact(root, reader._record(row)) for row in reader.db.execute('SELECT * FROM attempts ORDER BY seq')]
        # Every remaining schema row is retained, including answers and consumed reservations.
        tables = {name: [artifact(root, dict(row)) for row in reader.db.execute('SELECT * FROM ' + name + ' ORDER BY rowid')]
                  for name in ('meta', 'requests', 'reservations', 'grants', 'answers')}
    operations = [row[0] for row in ledger.db.execute(
        "SELECT result FROM operations WHERE kind IN ('alternatives_next','alternatives_accept','alternatives_answer') "
        "AND state='complete' ORDER BY rowid")]
    exported = artifact(root, tables)
    source = artifact(root, {'plan': plan, 'owner': owner, 'snapshot': plan['snapshot']})
    value = {'version': 1, 'kind': 'issue-alternatives-terminal-v1', 'complete': True,
        'plan': plan['fingerprint'], 'owner': owner_reference, 'key': digest(owner), 'source': source,
        'attempts': attempts, 'operations': operations, 'record': exported, 'outcome': alternatives._summary(walk, outcome),
        'allowances': usage,
        'persisted': False, 'ready': False, 'clean_review': False, 'publication': False}
    reference = artifact(root, value)
    _closure(root, plan, owner, owner_reference, reference)
    return {'complete': True, 'terminal': reference, 'status': outcome['status'], 'outcome': value['outcome']}


def _closure(root, plan, owner, owner_reference, reference):
    value = read_artifact(root, reference)
    if (value.get('version') != 1 or value.get('kind') != 'issue-alternatives-terminal-v1'
            or value.get('complete') is not True or value.get('plan') != plan['fingerprint']
            or value.get('owner') != owner_reference or value.get('key') != digest(owner)
            or any(value.get(k) is not False for k in ('persisted', 'ready', 'clean_review', 'publication'))
            or read_artifact(root, value['source']) != {'plan': plan, 'owner': owner, 'snapshot': plan['snapshot']}):
        raise ValueError('issue terminal association differs')
    records = read_artifact(root, value['record'])
    for reference in value['operations']:
        operation = read_artifact(root, reference)
        request = read_artifact(root, operation['request'])
        if request.get('plan') != plan['fingerprint'] or request.get('owner') != owner_reference:
            raise ValueError('issue terminal native input association differs')
    for reference in value['attempts']:
        row = read_artifact(root, reference)
        if row['state'] == 'complete' and row['result'] is None:
            raise ValueError('issue terminal stage result missing')
    if not isinstance(records, dict) or set(records) != {'meta', 'requests', 'reservations', 'grants', 'answers'}:
        raise ValueError('issue terminal record closure missing')
    for references in records.values():
        if not isinstance(references, list):
            raise ValueError('issue terminal record references malformed')
        for reference in references:
            if not isinstance(read_artifact(root, reference), dict):
                raise ValueError('issue terminal row malformed')
    return value


def _status(root, ledger, plan, owner, owner_reference, reference):
    value = read_artifact(root, reference)
    row = ledger.db.execute('SELECT * FROM operations WHERE id=?', (value.get('operation'),)).fetchone()
    if (row is None or row['kind'] != 'alternatives_status' or row['state'] != 'complete'
            or row['result'] != reference or row['input'] != value.get('input')
            or not value['result']['output'].get('complete')):
        raise ValueError('disposal requires the exact committed issue status operation')
    _retained(root, row, row['id'], row['input'])
    request = read_artifact(root, value['request'])
    if request.get('plan') != plan['fingerprint'] or request.get('owner') != owner_reference:
        raise ValueError('committed issue status belongs to another owner')
    terminal = value['result']['output']['terminal']
    _closure(root, plan, owner, owner_reference, terminal)
    return terminal


def _save(root, ledger, ident, fingerprint, output, request):
    from .core import artifact
    result = {'output': output, 'evidence': {'operation': ident, 'input': fingerprint}}
    reference = artifact(root, {'operation': ident, 'input': fingerprint, 'request': request, 'result': result})
    ledger.db.execute("UPDATE operations SET state='complete',result=? WHERE id=?", (reference, ident))
    result['evidence']['artifact'] = reference
    return result


def _retained(root, row, ident, fingerprint):
    value = read_artifact(root, row['result'])
    request = read_artifact(root, value['request'])
    evidence = value.get('result', {}).get('evidence', {})
    if (value.get('operation') != ident or value.get('input') != fingerprint
            or evidence != {'operation': ident, 'input': fingerprint}
            or fingerprint != digest([request.get('plan'), request.get('owner'), request.get('inputs')])):
        raise ValueError('issue operation artifact association differs')
    result = value['result']
    result['evidence']['artifact'] = row['result']
    return result


def _dispose(root, ledger, plan, inputs, ident, fingerprint, owner, owner_reference, envelope):
    from .core import artifact
    # A: durable prepared intent and original operation precede the first unlink.
    with ledger.transaction():
        validate_plan(root, plan, envelope['context']['execution_fingerprint'])
        if original_owner(root, ledger, plan, envelope) != (owner, owner_reference):
            raise ValueError('original owner changed before disposition')
        fence = disposition(ledger, owner)
        saved = ledger.db.execute('SELECT * FROM operations WHERE id=?', (ident,)).fetchone()
        if saved and (saved['kind'] != 'issue_alternatives_dispose' or saved['input'] != fingerprint):
            raise ValueError('issue operation identity conflict')
        if saved and saved['state'] == 'complete':
            result = _retained(root, saved, ident, fingerprint)
            _disposed_proof(root, ledger, plan, owner, owner_reference, result['output'])
            _replay_current(root, ledger, plan, envelope, owner, owner_reference)
            return result
        if fence is None:
            if saved is not None:
                raise ValueError('interrupted disposition has no committed original intent')
            terminal = _status(root, ledger, plan, owner, owner_reference, inputs.get('status'))
            unresolved = ledger.db.execute("SELECT id FROM operations WHERE state!='complete' AND id!=?", (ident,)).fetchall()
            if unresolved:
                raise ValueError('unresolved issue helper effect prevents disposal')
            with _scratch(root, ledger, owner, owner_reference) as scope:
                _, directory, _, stable, marker = scope
                stable(); files = _files(directory); stable()
                if 'issue.alignment.sqlite' not in files:
                    raise ValueError('issue assessment database missing before disposal')
                intent = {'version': 1, 'kind': 'issue-assessment-disposition-v1', 'owner': owner_reference,
                          'key': digest(owner), 'marker': marker, 'operation': ident, 'input': fingerprint,
                          'status': inputs['status'], 'terminal': terminal, 'files': files}
            intent_ref = artifact(root, intent)
            if saved is None:
                ledger.db.execute('INSERT INTO operations VALUES(?,?,?,?,?)',
                    (ident, 'issue_alternatives_dispose', fingerprint, 'uncertain', ''))
            ledger.db.execute('INSERT INTO operations VALUES(?,?,?,?,?)',
                (digest(['issue_assessment_disposition', digest(owner)]), 'issue_assessment_disposition',
                 digest(owner), 'uncertain', intent_ref))
        else:
            intent_ref = fence['result']; intent = read_artifact(root, intent_ref)
            if (fence['kind'] != 'issue_assessment_disposition' or fence['state'] != 'uncertain'
                    or fence['input'] != digest(owner) or intent['operation'] != ident or intent['input'] != fingerprint
                    or intent['status'] != inputs.get('status') or intent['owner'] != owner_reference):
                raise ValueError('disposition belongs to another original intent')
            _status(root, ledger, plan, owner, owner_reference, intent['status'])
    # B: every contender rechecks this durable fence under the SAME canonical DB gate.
    with ledger.transaction():
        validate_plan(root, plan, envelope['context']['execution_fingerprint'])
        if original_owner(root, ledger, plan, envelope) != (owner, owner_reference):
            raise ValueError('original owner changed before disposition')
        fence = disposition(ledger, owner)
        if fence is None or fence['state'] != 'uncertain' or fence['result'] != intent_ref:
            raise ValueError('issue disposition fence changed')
        marker = ledger.db.execute('SELECT * FROM operations WHERE id=?', (_marker(ledger, owner),)).fetchone()
        if marker is None or marker['kind'] != 'issue_assessment_owner' or marker['state'] != 'complete' or read_artifact(root, marker['result']) != intent['marker']:
            raise ValueError('issue disposition owner artifact changed')
        with _scratch(root, ledger, owner, owner_reference, absent_ok=True) as scope:
            if scope is not None:
                _, directory, parent, stable, marker = scope
                if marker != intent['marker']:
                    raise ValueError('issue disposition directory replaced')
                stable(); remaining = _files(directory); stable()
                if any(name not in intent['files'] or expected != intent['files'][name]
                       for name, expected in remaining.items()):
                    raise ValueError('issue disposition file changed')
                for name in sorted(remaining):
                    stable()
                    if _files(directory) != remaining:
                        raise ValueError('issue disposition files changed before unlink')
                    os.unlink(name, dir_fd=directory)
                    os.fsync(directory)
                    del remaining[name]
                stable()
                if os.listdir(directory):
                    raise ValueError('issue disposition directory is not empty')
                os.rmdir(digest(owner), dir_fd=parent)
                os.fsync(parent)
        with _scratch(root, ledger, owner, owner_reference, absent_ok=True) as absent:
            if absent is not None:
                raise ValueError('issue disposition absence unproven')
        _status(root, ledger, plan, owner, owner_reference, intent['status'])
        tombstone = artifact(root, {'version': 1, 'kind': 'issue-assessment-disposed-v1',
                                    'intent': intent_ref, 'owner': owner_reference, 'key': digest(owner),
                                    'terminal': intent['terminal'], 'absent': True})
        ledger.db.execute("UPDATE operations SET state='complete',result=? WHERE id=?",
            (tombstone, fence['id']))
        if original_owner(root, ledger, plan, envelope) != (owner, owner_reference):
            raise ValueError('original owner changed after disposition')
        return _save(root, ledger, ident, fingerprint, {'disposed': True, 'tombstone': tombstone},
            artifact(root, {'plan': plan['fingerprint'], 'owner': owner_reference, 'inputs': inputs}))


def _disposed_proof(root, ledger, plan, owner, owner_reference, output):
    tombstone = read_artifact(root, output['tombstone'])
    fence = disposition(ledger, owner)
    if (set(output) != {'disposed', 'tombstone'} or output['disposed'] is not True
            or fence is None or fence['state'] != 'complete' or fence['result'] != output['tombstone']
            or tombstone.get('version') != 1 or tombstone.get('kind') != 'issue-assessment-disposed-v1'
            or tombstone.get('owner') != owner_reference or tombstone.get('key') != digest(owner)
            or tombstone.get('absent') is not True):
        raise ValueError('issue disposed proof association differs')
    intent = read_artifact(root, tombstone['intent'])
    if intent.get('owner') != owner_reference or intent.get('key') != digest(owner):
        raise ValueError('issue disposition intent association differs')
    marker = ledger.db.execute('SELECT * FROM operations WHERE id=?', (_marker(ledger, owner),)).fetchone()
    if marker is None or marker['kind'] != 'issue_assessment_owner' or marker['state'] != 'complete' or read_artifact(root, marker['result']) != intent.get('marker'):
        raise ValueError('issue disposition owner artifact changed')
    terminal = _status(root, ledger, plan, owner, owner_reference, intent['status'])
    if terminal != tombstone.get('terminal') or terminal != intent.get('terminal'):
        raise ValueError('issue disposition terminal association differs')
    with _scratch(root, ledger, owner, owner_reference, absent_ok=True) as remaining:
        if remaining is not None:
            raise ValueError('issue disposition absence no longer holds')


def _replay_current(root, ledger, plan, envelope, owner, owner_reference):
    validate_plan(root, plan, envelope['context']['execution_fingerprint'])
    if original_owner(root, ledger, plan, envelope) != (owner, owner_reference):
        raise ValueError('original owner changed across retained issue replay')


def handle(root, plan, inputs, envelope):
    """Closed repository-only action protocol; PR/default dispatch is untouched."""
    from .core import FORMAT, Ledger
    phase = envelope['phase']; operation = envelope['input']['operation']
    if 'caller_deadline' in inputs:
        raise ValueError('original caller deadline belongs only to the engine action envelope')
    if operation == 'issue_alternatives_dispose_finalized':
        from .issue_disposition import handle as dispose
        return dispose(root, plan, inputs, envelope)
    if operation == 'issue_alternatives_commit_finalization':
        from .issue_finalization_commit import handle as commit
        return commit(root,plan,inputs,envelope)
    if operation == 'issue_alternatives_finalize':
        from .issue_finalization import handle as finalize
        return finalize(root, plan, inputs, envelope)
    if operation == BIND_OWNER:
        return bind_original_owner(root, plan, inputs, envelope)
    if operation not in OPERATIONS:
        raise ValueError('closed issue route does not permit this operation')
    validate_plan(root, plan, envelope.get('context', {}).get('execution_fingerprint'))
    verify_binding(root, plan, inputs['plan'])
    # Authenticate and compare before a writable Ledger or the first scratch lookup.
    with Ledger(root, plan['logical_run'], None, read_only=True) as reader:
        owner, owner_reference = original_owner(root, reader, plan, envelope)
    alternatives._task(plan, inputs)
    if operation == 'issue_alternatives_dispose':
        from . import issue_original
        if owner['package']['workflow'] == issue_original.TARGET:
            # The fixed public root has no disposal job. Even a directly
            # submitted helper action cannot promote assessment/agent fields
            # into actual engine terminal-handle authority.
            raise ValueError('issue disposal held: original native terminal handles are not qualified')
    ident = digest([plan['logical_run'], operation, envelope['context']['operation_key'], owner_reference])
    fingerprint = digest([plan['fingerprint'], owner_reference, inputs])
    response = {'protocol': 'action-v1', 'phase': phase}
    if phase == 'bindings':
        return {**response, 'capabilities': ['bindings', 'execute', 'validate_checkpoint', 'reconcile'],
                'read_only_phases': ['bindings', 'validate_checkpoint', 'reconcile'],
                'bindings': {'format': FORMAT, 'plan': plan['fingerprint'], 'logical_run': plan['logical_run'],
                             'execution_fingerprint': plan['execution_fingerprint'], 'definitions': plan['definitions']}}
    with Ledger(root, plan['logical_run'], None, read_only=phase != 'execute') as ledger:
        if phase != 'execute':
            saved = ledger.db.execute('SELECT * FROM operations WHERE id=?', (ident,)).fetchone()
            if saved and (saved['kind'] != operation or saved['input'] != fingerprint):
                raise ValueError('issue operation identity conflict')
            if saved and saved['state'] == 'complete':
                result = _retained(root, saved, ident, fingerprint)
                if operation == 'issue_alternatives_dispose':
                    _disposed_proof(root, ledger, plan, owner, owner_reference, result['output'])
                if operation == 'alternatives_status':
                    _closure(root, plan, owner, owner_reference, result['output']['terminal'])
                _replay_current(root, ledger, plan, envelope, owner, owner_reference)
                if phase == 'reconcile':
                    return {**response, 'outcome': 'completed', 'result': result,
                            'proof': {'artifact': saved['result'], 'input': fingerprint}}
                return {**response, 'valid': envelope.get('checkpoint', {}).get('result') == result}
            return {**response, **({'valid': False} if phase == 'validate_checkpoint' else
                    {'outcome': 'no_effect' if saved is None else 'unknown', 'proof': {'operation': ident}})}
        if operation == 'issue_alternatives_dispose':
            result = _dispose(root, ledger, plan, inputs, ident, fingerprint, owner, owner_reference, envelope)
        else:
            # Preserve an interrupted effect as UNCERTAIN even if Walk raises.
            with ledger.transaction():
                saved = ledger.db.execute('SELECT * FROM operations WHERE id=?', (ident,)).fetchone()
                if saved and (saved['kind'] != operation or saved['input'] != fingerprint):
                    raise ValueError('issue operation identity conflict')
                if saved and saved['state'] == 'complete':
                    _replay_current(root, ledger, plan, envelope, owner, owner_reference)
                    result = _retained(root, saved, ident, fingerprint)
                    if operation == 'alternatives_status':
                        _closure(root, plan, owner, owner_reference, result['output']['terminal'])
                    _replay_current(root, ledger, plan, envelope, owner, owner_reference)
                    return {**response, 'result': result}
                if disposition(ledger, owner) is not None or finalization(ledger, owner) is not None:
                    raise ValueError('issue assessment disposition or finalization prevents new effects')
                if saved:
                    raise ValueError('interrupted issue helper effect remains unresolved')
                from .core import artifact
                request_reference = artifact(root, {'plan': plan['fingerprint'], 'owner': owner_reference, 'inputs': inputs})
                ledger.db.execute('INSERT INTO operations VALUES(?,?,?,?,?)',
                                  (ident, operation, fingerprint, 'uncertain', request_reference))
            with ledger.transaction():
                validate_plan(root, plan, envelope['context']['execution_fingerprint'])
                if original_owner(root, ledger, plan, envelope) != (owner, owner_reference):
                    raise ValueError('original owner changed before scoped read')
                if disposition(ledger, owner) is not None or finalization(ledger, owner) is not None:
                    raise ValueError('issue assessment disposition or finalization prevents new effects')
                with _scratch(root, ledger, owner, owner_reference, create=True) as scope:
                    ledger._issue_scope = (*scope, owner)
                    try:
                        if operation == 'alternatives_status':
                            output = _terminal(root, ledger, plan, inputs, owner, owner_reference)
                        else:
                            function = {'alternatives_next': alternatives.next_step,
                                        'alternatives_accept': alternatives.accept,
                                        'alternatives_answer': alternatives.answer}[operation]
                            output = function(root, None, ledger, plan, inputs)
                        scope[3](); _files(scope[1]); scope[3]()
                        if original_owner(root, ledger, plan, envelope) != (owner, owner_reference):
                            raise ValueError('original owner changed after scoped read')
                        result = _save(root, ledger, ident, fingerprint, output, request_reference)
                    finally:
                        del ledger._issue_scope
        return {**response, 'result': result}
