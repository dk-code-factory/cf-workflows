"""Read-only admission of already-produced installed dispatcher recovery state.

No transport, engine call, acceptance writer or package generation belongs here.
Engine package identity is rechecked by the existing transport when reopened.
"""
import contextlib
import fcntl
import os
from pathlib import Path
import re
import sqlite3
import stat

from . import admission, derived_package, dk_pr_fix, installed_workflow_state, package, installed_selected_state, installed_issue_journal
from .installed_semantics import SemanticTransport

ROOT = r'installed-sessions/[0-9a-f]{64}'
PACKAGE = ROOT + r'/packages/[0-9a-f]{64}'
SELECTED = ROOT + r'/selected-targets/[0-9a-f]{64}'
CURRENT = ROOT + r"/selected-current-inputs/[0-9a-f]{64}"
STORE = ROOT + r'/semantic/sessions\.sqlite3'
FILES = {'installed_current_selected_workflow': ROOT+r'/selected-current-workflows/[0-9a-f]{64}\.json',
         'installed_current_selected_workflow_reservation': ROOT+r'/selected-current-workflows/[0-9a-f]{64}\.reserved',
         'installed_current_selected_capsule': CURRENT+r'\.json',
         'installed_current_selected_capsule_reservation': CURRENT+r'\.reserved',
         'installed_current_selected_package': CURRENT+r'/.+',
         'installed_outer': ROOT + r'/outer-request\.json',
         'installed_target': ROOT + r'/sessions/[0-9a-f]{64}\.json',
         'installed_workflow': ROOT + r'/workflows/[0-9a-f]{64}\.json',
         'installed_receipt': PACKAGE + r'\.json',
         'installed_package': PACKAGE + r'/.+',
         'installed_selected_receipt': SELECTED+r'\.json',
         'installed_selected_package': SELECTED+r'/.+',
         'installed_selected_proposal':ROOT+r'/selected-proposals/[0-9a-f]{64}\.json',
         'installed_selected_preparation':ROOT+r'/selected-preparations/[0-9a-f]{64}\.json',
         'installed_selected_semantic':ROOT+r'/selected-semantic/[0-9a-f]{64}\.json',
         'installed_selected_blob':ROOT+r'/selected-preparation-blobs/[0-9a-f]{64}',
         'installed_selected_ledger_plan':ROOT+r'/selected-ledger-plans/[0-9a-f]{64}\.json',
         'installed_selected_ledger_reservation':ROOT+r'/selected-ledger-plans/[0-9a-f]{64}\.reserved'}
LOCK = re.compile(ROOT + r'/(?:outer-request\.lock|semantic/index\.lock|'
                  r'(?:sessions|packages|workflows|selected-targets|selected-proposals|selected-preparations|selected-semantic|selected-ledger-plans|selected-current-inputs|selected-current-workflows)/[0-9a-f]{64}\.lock|'
                  r'selected-preparation-blobs/pool\.lock)')
STAGING = re.compile(ROOT + r'/(?:\.pending-[^/]+|(?:sessions|packages|workflows|selected-targets|selected-proposals|selected-preparations|selected-semantic|selected-preparation-blobs|selected-ledger-plans|selected-current-inputs|selected-current-workflows)/\.pending-[^/]+|'
                     r'(?:packages|selected-targets|selected-current-inputs)/\.package-[^/]+(?:/.*)?)')
STAGING_DIRECTORY = re.compile(ROOT + r'/(?:packages|selected-targets|selected-current-inputs)/\.package-[^/]+(?:/.*)?')
SIDECAR = re.compile(STORE + r'-(?:journal|wal|shm)')
DIRECTORY = re.compile(r'installed-sessions|' + ROOT + r'|' + ROOT + r'/(?:sessions|semantic|packages|workflows|selected-targets|selected-proposals|selected-preparations|selected-semantic|selected-preparation-blobs|selected-ledger-plans|selected-current-inputs|selected-current-workflows)|'
                       + PACKAGE + r'(?:/.*)?|' + SELECTED + r'(?:/.*)?|' + CURRENT + r'(?:/.*)?')


def fields(value, required, optional=()):
    return admission.fields(value, 'installed_recovery', required, optional)


def digest(value):
    admission.require(isinstance(value, str) and admission.SHA256.fullmatch(value),
                      'installed_recovery', 'invalid identity digest')


def scope(value):
    fields(value, ('version', 'skill', 'request_id', 'workspace', 'original_root',
                   'original_digest', 'host_digest', 'request_digest'))
    admission.require(type(value['version']) is int and value['version'] == 1,
                      'installed_recovery', 'unsupported scope version')
    admission.require(value['skill'] in ('dk-config', 'dk-preferences', 'dk-repo-onboard', 'dk-pr-feedback-read', 'dk-pr-feedback-address', 'dk-pr-feedback-reply', 'dk-pr-fix', 'dk-ci', 'dk-pr-decisions', *installed_workflow_state.PR_ALTERNATIVES, 'dk-pr-description', 'dk-pr-approvers', 'dk-pr-review-post', 'dk-pr-review', 'dk-code-simplify', 'dk-pr-reviewers-run', 'dk-ci-flakes', 'dk-pr-publish', 'dk-ci-approve', 'dk-plain-english', 'dk-asd-ste100', 'dk-commit-split', 'dk-pr-split', 'dk-commit-message', 'dk-issue', *installed_issue_journal.ENTRIES),
                      'installed_recovery', 'unsupported installed request skill')
    for name in ('skill', 'request_id'):
        admission.text(value[name], name)
    for name in ('original_digest', 'host_digest', 'request_digest'):
        digest(value[name])
    # Original locations need not exist during recovery, and are never resolved,
    # followed or rewritten. Only the selected state root is traversed.
    for name in ('workspace', 'original_root'):
        path = value[name]
        admission.require(isinstance(path, str) and path.startswith('/') and '\\' not in path and
                          '\0' not in path and str(Path(path)) == path and
                          all(part not in ('.', '..') for part in path.split('/')[1:]),
                          'installed_recovery', 'scope location must be canonical and absolute')
    return value


def request_key(value):
    return admission.digest({name: value[name] for name in ('workspace', 'request_id', 'skill')})


def session(value, attempted, root, original_scope=None, selected=None):
    fields(value, ('intent', 'correlation_key', 'purpose', 'result_workflow', 'result_job',
                   'result_step', 'expected_pure_identity'), ('expected_identity', 'native_role'))
    fields(value['intent'], ('scope', 'derived_root', 'derived_digest', 'inputs'))
    stored = scope(value['intent']['scope'])
    admission.require(stored['skill'] in ('dk-config', 'dk-preferences', 'dk-repo-onboard') or
                      stored['skill']=='dk-pr-fix' and selected is not None,
                      'installed_recovery', 'unsupported installed session skill')
    if stored['skill']=='dk-pr-fix':
        admission.require(value['purpose'] in ('validation','clarification') and value.get('native_role')=='configuration-validator' and
            selected['session']=={key:item for key,item in value.items() if key!='expected_identity'},
            'installed_recovery','selected session lacks exact original input association')
    if original_scope is not None:
        admission.require(stored == original_scope, 'installed_recovery', 'session scope differs')
    admission.text(value['correlation_key'], 'correlation')
    digest(value['expected_pure_identity'])
    if attempted:
        digest(value.get('expected_identity'))
    elif 'expected_identity' in value:
        raise ValueError('unattempted session has a configured identity')
    if 'native_role' in value:
        admission.require(isinstance(value['native_role'], str) and admission.NAME.fullmatch(value['native_role']),
                          'installed_recovery', 'invalid configured role selector')
    coordinates = {'configuration': (derived_package.TARGET, 'explain', 'session'),
                   'validation': ('workflows/assess-validate.yml', 'validate', 'validator'),
                   'clarification': ('workflows/assess-clarify.yml', 'clarify', 'question')}
    coordinate = coordinates.get(value['purpose'])
    if stored['skill'] == 'dk-repo-onboard':
        coordinate = ('workflows/configure-onboard.yml', 'onboard', 'session') if value['purpose'] == 'configuration' else None
    if (value['purpose'] == 'configuration' and value['result_workflow'] == derived_package.TARGET and
            stored['skill'] != 'dk-config'):
        raise ValueError('preferences has no installed explanation coordinate')
    if (stored['skill'] != 'dk-repo-onboard' and value['purpose'] == 'configuration' and
            value['result_workflow'] == 'workflows/configure-change.yml'):
        coordinate = ('workflows/configure-change.yml', 'change', 'session')
    if coordinate is None or tuple(value[name] for name in ('result_workflow', 'result_job', 'result_step')) != coordinate:
        raise ValueError('unsupported installed session coordinate')
    key = admission.digest({'source': stored['original_digest'], 'host': stored['host_digest'],
                            'skill': stored['skill'], 'target': coordinate[0]})
    admission.text(value['intent']['derived_root'], 'derived_root')
    original = Path(value['intent']['derived_root'])
    # A backup may live elsewhere, but the immutable intent must still name its
    # original owned request/package suffix. Never import an arbitrary tree.
    suffix = Path('installed-sessions') / root.name / 'packages' / key
    if (not original.is_absolute() or original.parts[-len(suffix.parts):] != suffix.parts or
            str(original) != value['intent']['derived_root'] or '..' in original.parts or
            '\\' in str(original)):
        raise ValueError('session derived root differs from its owned package')
    digest(value['intent']['derived_digest'])
    if not isinstance(value['intent']['inputs'], dict):
        raise ValueError('session inputs must be an object')
    return stored, key, original.parent.parent


def index(database, root, original_scope=None, selected=None):
    SemanticTransport._validate_index_schema(database)
    if database.execute('SELECT count(*) FROM request_scope').fetchone()[0] != 1:
        raise ValueError('semantic database needs one immutable scope')
    row = database.execute('SELECT content FROM request_scope WHERE singleton=1').fetchone()
    stored = scope(admission.load_json(row[0])) if row else None
    admission.require(stored is not None and (stored['skill'] in ('dk-config', 'dk-preferences') or stored['skill']=='dk-pr-fix' and selected is not None),
                      'installed_recovery', 'unsupported installed semantic skill')
    if (stored is None or request_key(stored) != root.name or
            (original_scope is not None and stored != original_scope)):
        raise ValueError('semantic scope differs')
    references = []
    for number, (sequence, correlation, content) in enumerate(database.execute(
            'SELECT sequence, correlation, content FROM session_slots ORDER BY sequence')):
        slot = admission.load_json(content)
        fields(slot, ('application_request', 'session', 'attempted', 'run_id'))
        admission.text(slot['application_request'], 'application_request')
        if type(slot['attempted']) is not bool or (slot['run_id'] is not None and
                (not isinstance(slot['run_id'], str) or not slot['run_id'] or not slot['attempted'])):
            raise ValueError('invalid subordinate reservation')
        if slot['run_id'] is not None:
            admission.text(slot['run_id'], 'run_id')
        receipt=(selected or {}).get(correlation)
        if stored['skill']=='dk-pr-fix':
            admission.require(receipt is not None and receipt['application_request']==slot['application_request'],
                              'installed_recovery','selected slot lacks input receipt')
        _, key, owned = session(slot['session'], slot['attempted'], root, stored,receipt)
        if sequence != number or correlation != slot['session']['correlation_key']:
            raise ValueError('semantic slot coordinates differ')
        if (slot['session']['purpose'] == 'configuration' and
                slot['session']['result_workflow'] != 'workflows/configure-change.yml'):
            raise ValueError('target reservation belongs in sessions')
        references.append((key, slot['session']['intent']['derived_digest'], owned))
    return stored, references


def audit(root, *, archive=False, issue_namespaces=None):
    """Validate one owned request, including missing-tree receipts; never repair it."""
    original_scope, references, workflow_identities = None, [], {}
    outer = root / 'outer-request.json'
    if outer.exists():
        record = derived_package.read(outer)
        fields(record, ('schema_version', 'kind', 'scope'))
        if type(record['schema_version']) is not int or record['schema_version'] != 1 or record['kind'] != 'installed_outer_request':
            raise ValueError('unsupported outer request guard')
        original_scope = scope(record['scope'])
    for path in sorted((root / 'sessions').glob('*.json')):
        record = derived_package.read(path)
        fields(record, ('schema_version', 'kind', 'session', 'attempted'))
        if (type(record['schema_version']) is not int or record['schema_version'] != 1 or
                record['kind'] != 'installed_session_request' or type(record['attempted']) is not bool):
            raise ValueError('unsupported target reservation')
        stored, key, owned = session(record['session'], record['attempted'], root, original_scope)
        original_scope = stored
        if record['session']['purpose'] != 'configuration' or path.stem != root.name:
            raise ValueError('target reservation identity differs')
        references.append((key, record['session']['intent']['derived_digest'], owned))
    for path in sorted((root / 'workflows').glob('*.json')):
        record = derived_package.read(path)
        # A workflow reservation always follows its outer request guard. Neither
        # an arbitrary captured scope nor its original location selects a tree.
        if original_scope is None or path.stem != root.name:
            raise ValueError('workflow reservation has no matching outer request')
        if record.get('kind') == 'installed_issue_workflow_index':
            selected = installed_issue_journal.audit_index(record, root, original_scope,
                issue_namespaces or {}, archive=archive)
            if selected is None:
                continue
            key, owned, identity = selected
        else:
            key, owned = installed_workflow_state.validate(record, root, original_scope, archive=archive)
            identity = record['binding']['identity']
        references.append((key, identity['digest'], owned))
        workflow_identities[key] = identity
    original_scope,selected_receipts,has_selected=installed_selected_state.audit(root,original_scope,archive=archive)
    path = root / 'semantic/sessions.sqlite3'
    if path.exists():
        # Foreign WAL state is not this rollback-journal v1 contract.
        with path.open('rb') as stream:
            header = stream.read(20)
        if header[:16] != b'SQLite format 3\0' or header[18:20] != b'\x01\x01':
            raise ValueError('semantic index needs supported rollback-journal recovery')
        with contextlib.closing(sqlite3.connect(path.absolute().as_uri() + '?mode=ro', uri=True)) as database:
            original_scope, more = index(database, root, original_scope, selected_receipts if has_selected else None)
            references.extend(more)
    if original_scope is not None and request_key(original_scope) != root.name:
        raise ValueError('request namespace differs from original scope')
    receipts = {}
    for path in sorted((root / 'packages').glob('*.json')):
        record = derived_package.read(path)
        fields(record, ('schema_version', 'key', 'identity'))
        identity = record['identity']
        fields(identity, ('digest', 'host_digest', 'name', 'version', 'engine_version', 'skill', 'workflow'))
        if type(record['schema_version']) is not int or record['schema_version'] != 1 or record['key'] != path.stem:
            raise ValueError('unsupported derived package receipt')
        for name in ('digest', 'host_digest'):
            digest(identity[name])
        for name in ('name', 'version', 'engine_version', 'skill'):
            admission.text(identity[name], name)
        if (identity['name'] != admission.SUITE or identity['skill'] not in
                ('dk-config', 'dk-preferences', 'dk-repo-onboard', 'dk-pr-feedback-read', 'dk-pr-feedback-address', 'dk-pr-feedback-reply', 'dk-pr-fix', 'dk-ci', 'dk-pr-decisions', *installed_workflow_state.PR_ALTERNATIVES, 'dk-pr-description', 'dk-pr-approvers', 'dk-pr-review-post', 'dk-pr-review', 'dk-code-simplify', 'dk-pr-reviewers-run', 'dk-ci-flakes', 'dk-pr-publish', 'dk-ci-approve', 'dk-plain-english', 'dk-asd-ste100', 'dk-commit-split', 'dk-pr-split', 'dk-commit-message', 'dk-issue', *installed_issue_journal.ENTRIES) or
                not package._exact_version(identity['version']) or
                not package._exact_version(identity['engine_version'])):
            raise ValueError('foreign installed package identity')
        if identity['workflow'] == derived_package.TARGET and identity['skill'] != 'dk-config':
            raise ValueError('preferences has no installed explanation package')
        public = {'dk-repo-onboard': 'workflows/onboard.yml', 'dk-config': 'workflows/config.yml', 'dk-preferences': 'workflows/preferences.yml',
                  **{entry: installed_workflow_state._issue_contract(entry).workflow for entry in installed_issue_journal.ENTRIES},
                  **{entry: installed_workflow_state.contract(entry).workflow
                     for entry in ('dk-pr-feedback-read', 'dk-pr-feedback-address', 'dk-pr-feedback-reply', 'dk-pr-fix', 'dk-ci', 'dk-pr-decisions', *installed_workflow_state.PR_ALTERNATIVES, 'dk-pr-description', 'dk-pr-approvers', 'dk-pr-review-post', 'dk-pr-review', 'dk-code-simplify', 'dk-pr-reviewers-run', 'dk-ci-flakes', 'dk-pr-publish', 'dk-ci-approve', 'dk-plain-english', 'dk-asd-ste100', 'dk-commit-split', 'dk-pr-split', 'dk-commit-message', 'dk-issue')}}
        allowed = (('workflows/configure-onboard.yml',) if identity['skill'] == 'dk-repo-onboard' else
                   (public[identity['skill']], installed_workflow_state._issue_contract(identity['skill']).workflow) if identity['skill'] in installed_issue_journal.ENTRIES else
                   (public[identity['skill']],) if identity['skill'] in ('dk-pr-feedback-read', 'dk-pr-feedback-address', 'dk-pr-feedback-reply', 'dk-pr-fix', 'dk-ci', 'dk-pr-decisions', *installed_workflow_state.PR_ALTERNATIVES, 'dk-pr-description', 'dk-pr-approvers', 'dk-pr-review-post', 'dk-pr-review', 'dk-code-simplify', 'dk-pr-reviewers-run', 'dk-ci-flakes', 'dk-pr-publish', 'dk-ci-approve', 'dk-plain-english', 'dk-asd-ste100', 'dk-commit-split', 'dk-pr-split', 'dk-commit-message', 'dk-issue', *installed_issue_journal.ENTRIES) else
                   (public[identity['skill']], derived_package.TARGET, 'workflows/configure-change.yml',
                    'workflows/main.yml', 'workflows/assess-validate.yml', 'workflows/assess-clarify.yml'))
        if identity['skill']=='dk-pr-fix' and has_selected:
            allowed=(*allowed,'workflows/assess-validate.yml','workflows/assess-clarify.yml')
        if identity['workflow'] not in allowed:
            raise ValueError('unsupported derived package workflow')
        if original_scope is not None:
            expected = admission.digest({'source': original_scope['original_digest'], 'host': original_scope['host_digest'],
                                         'skill': original_scope['skill'], 'target': identity['workflow']})
            if (expected != path.stem or identity['skill'] != original_scope['skill'] or
                    identity['host_digest'] != original_scope['host_digest']):
                raise ValueError('package receipt scope differs')
        receipts[path.stem] = identity
    owned_roots = {owned for _, _, owned in references}
    if len(owned_roots) > 1 or (not archive and owned_roots and owned_roots != {root}):
        raise ValueError('original derived roots differ from their owned request location')
    for key, expected, _ in references:
        if key not in receipts or receipts[key]['digest'] != expected:
            raise ValueError('session has no matching original package receipt')
        if key in workflow_identities and receipts[key] != workflow_identities[key]:
            raise ValueError('workflow capture differs from original package receipt')
    for path in sorted((root / 'packages').glob('*')):
        if not path.is_dir() or path.name.startswith('.'):
            continue
        if path.name not in receipts:
            raise ValueError('unowned original package tree')
        files, directories = derived_package._files(path)  # Existing bounded regular-file capture.
        for name in (*files, *directories):
            if package.local_path(name, 'original_package') != name:
                raise ValueError('noncanonical original package path')
        manifest = admission.load_json((path / dk_pr_fix.CLOSURE).read_bytes())
        fields(manifest, ('schema_version', 'kind', 'suite', 'workflow', 'entry', 'files'))
        if (type(manifest['schema_version']) is not int or manifest['schema_version'] != 1 or
                manifest['kind'] != 'resource_closure' or manifest['suite'] != admission.SUITE):
            raise ValueError('foreign original package closure')
        dk_pr_fix.verify_installation(path)
        descriptor = admission.load_json((path / 'plugin.yaml').read_bytes())
        selected = [item for item in descriptor['skills'] if item['name'] == receipts[path.name]['skill']]
        identity = receipts[path.name]
        if (len(selected) != 1 or selected[0]['workflow'] != identity['workflow'] or
                any(descriptor.get(field) != identity[key] for field, key in
                    (('name', 'name'), ('version', 'version'), ('engine-version', 'engine_version')))):
            raise ValueError('original package workflow differs from receipt')

    from . import selected_current_workflow_recovery
    selected_current_workflow_recovery.audit(root, original_scope, archive=archive)

    from . import selected_ledger_recovery
    selected_ledger_recovery.audit(root, original_scope, selected_receipts, archive=archive)


@contextlib.contextmanager
def locks(home):
    """Hold existing dispatcher locks without creating or retaining lock files."""
    handles = []
    try:
        parent = Path(os.path.normpath(Path(home).absolute())) / 'cf-workflows'
        requests = parent / 'installed-sessions'
        dk_pr_fix._state_directory_chain(requests)
        candidates = []
        for root in sorted(requests.glob('*')):
            dk_pr_fix._state_directory_chain(root)
            if not re.fullmatch(r'[0-9a-f]{64}', root.name):
                continue  # The state audit will reject an unknown request path.
            candidates.extend((root / 'outer-request.lock', root / 'semantic/index.lock'))
            for name in ('semantic', 'sessions', 'packages', 'workflows','selected-targets','selected-proposals',
                         'selected-preparations','selected-semantic','selected-preparation-blobs','selected-ledger-plans',
                         'selected-current-inputs','selected-current-workflows'):
                container = root / name
                dk_pr_fix._state_directory_chain(container)
                if name != 'semantic':
                    candidates.extend(container.glob('*.lock'))
        for path in sorted(candidates):
            relative = path.relative_to(parent).as_posix()
            # Package resources and interrupted package contents are ordinary
            # inventory entries, never dispatcher locks. Only exact top-level
            # coordinates can participate in request serialization.
            if not LOCK.fullmatch(relative) or not os.path.lexists(path):
                continue
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            handles.append(descriptor)
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size:
                raise ValueError('installed lock must be an empty regular file without hard links')
            if path.parent.name == 'selected-ledger-plans' and (info.st_uid != os.getuid() or
                    stat.S_IMODE(info.st_mode) != 0o600):
                raise ValueError('original planning lock must remain private and owned')
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError('stop installed dispatcher writers before backup') from None
        yield
    finally:
        for descriptor in reversed(handles):
            os.close(descriptor)
