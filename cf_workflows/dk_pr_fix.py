"""Installed-resource preflight for cf-workflows:dk-pr-fix.

This module prepares one run of the installed YAML workflow. It verifies the
immutable installed closure, admits the configuration structurally against the
installed role catalog, assesses custom inputs semantically (cf_workflows.semantic),
rejects capabilities this release does not provide and maps the admitted options
onto the workflow's declared inputs. It stages the private request in the suite's
state namespace, outside the target checkout.

It never runs the workflow, a target task or a local provider session, and never
writes to the target checkout or the installation. Custom inputs only ask the
engine, through the transport, for one validator task and durable input gates
(cf_workflows.validator_binding). With the suite's configuration ledger
(cf_workflows.acceptance) current acceptances are reused instead; with its
configuration store (cf_workflows.writes) unsettled configuration writes are
read back before the saved configuration is read, and a revision a
clarification answer made to it is written back once. Agent Workflow runs the
workflow. Its unreleased main resolves installed packages (Agent Workflow #130)
and binds declared persistent state (Agent Workflow #149). Preflight stages into
the same engine-selected namespace; supported runtime acceptance still needs a
released engine and separately authorized native-session evidence.
"""
from collections import Counter
import copy
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import tempfile

from . import admission, semantic, writes

WORKFLOW = 'cf-workflows:dk-pr-fix'
INSTALL = Path(__file__).resolve().parent / 'workflows' / 'dk-pr-fix'
CLOSURE = 'closure.json'
ENTRY = 'workflows/main.yml'
INSTALL_ROOT = 'cf-workflows'
STATE_MOUNT = '/cf-workflows-state'
STATE_RESOURCE = 'ledger'
PACKAGE_NAME = 'cf-workflows'
STATE_MARKER = '.owned-by-cf-workflows-dk-pr-fix'
STATE_FORMAT = 'cf-workflows-dk-pr-fix-v1'
ROLES = {role: f'workflows/agents/{role}.yaml' for role in admission.ADMITTED_ROLES}
# The workflow's permission inputs; each defaults to false.
PERMISSION_INPUTS = ('push_commits', 'rewrite_commits', 'edit_pr', 'reply_to_feedback',
                     'resolve_threads', 'create_draft_prs', 'request_review', 'post_findings',
                     'rerun_ci', 'approve_pr', 'approve_fork_ci', 'merge', 'create_issue', 'edit_issue')
# Contract actions the exact-intent publication path supports, mapped to the
# inputs they enable. A history rewrite publishes under push, but only the
# dk-commit-split entry enables rewrite_commits (cf_workflows.splitting.installed);
# here it stays false.
PUBLICATION_ACTIONS = {'push': 'push_commits', 'edit_pr': 'edit_pr', 'reply': 'reply_to_feedback',
                       'resolve_thread': 'resolve_threads', 'create_pr': 'create_draft_prs',
                       'request_review': 'request_review', 'post_findings': 'post_findings',
                       'rerun_ci': 'rerun_ci', 'approve_pr': 'approve_pr', 'approve_fork_ci': 'approve_fork_ci',
                       'merge': 'merge', 'create_issue': 'create_issue', 'edit_issue': 'edit_issue'}
# Actions that only one entry's preset may authorize, with that entry. The installed
# workflow declares their inputs; prepare enables them only under that entry.
OWNED_ACTIONS = {
    'create_issue': ('cf-workflows:dk-issue', 'issue creation belongs to cf-workflows:dk-issue (#32)'),
    'edit_issue': ('cf-workflows:dk-issue', 'issue edits belong to cf-workflows:dk-issue (#32)'),
}


# Bundled adapters whose procedure is an entry's helper side, never a plain workflow task.
# draft-commit-message runs through the installed drafting procedure only under its own
# entry, whose plan alone may start from a checkout with uncommitted changes.
ENTRY_ONLY = {'discover-approvers': None, 'draft-commit-message': 'cf-workflows:dk-commit-message',
              'inspect-flakes': None}
# Incoming review publishes only its verified findings, a separately authorized
# approval of a clean review and separately authorized fork workflow approvals
# (#35); merge keeps its own grant and readiness.
REVIEW_ACTIONS = {'post_findings', 'approve_pr', 'approve_fork_ci', 'merge'}


def _review_plan(snapshot):
    """(path, message) when an admitted plan is not an incoming-review plan, else None."""
    tasks = snapshot['plan']['tasks']
    for task in tasks:
        if task['writes']:
            return task['path'], 'incoming review tasks cannot write'
    for stage in snapshot['plan']['stages']:
        if stage['kind'] in ('publication', 'responses', 'ci'):
            return 'plan.stages', ('incoming review supports task and reviewer stages only; verified findings '
                                   'and fork workflow approvals publish after them')
    if not any(stage['kind'] == 'reviews' for stage in snapshot['plan']['stages']):
        return 'plan.stages', 'incoming review requires a selected reviewer stage'
    return None


class InstallationError(ValueError):
    """The installed closure differs from its manifest."""


def _files(root):
    """Every regular file below root; symlinks, special files and bytecode caches reject.

    Python would load a cached .pyc instead of its verified source, so a cache is
    never part of a verified installation.
    """
    import io

    result = {}
    # Pure path spelling only; every original filesystem observation remains.
    normalized_path = Path(root) if os.sep == "/" and type(root) in (str, type(Path())) else None
    normalized_root = os.fspath(normalized_path) if normalized_path is not None else None
    root_prefix = (normalized_root if normalized_root.endswith("/") else normalized_root + "/") if normalized_root is not None else None
    for directory, names, files in os.walk(root):
        directory_path = Path(directory)
        native_directory = os.fspath(directory_path)
        if normalized_root is not None and native_directory == normalized_root:
            prefix = ""
        elif (root_prefix is not None and directory_path.anchor == normalized_path.anchor
              and native_directory.startswith(root_prefix)):
            prefix = native_directory[len(root_prefix):] + "/"
        else:
            relative_directory = directory_path.relative_to(root).as_posix()
            prefix = "" if relative_directory == "." else relative_directory + "/"
        names.sort()
        entry_prefix = ("" if native_directory == "." else native_directory +
                        ("" if native_directory.endswith(os.sep) else os.sep))
        for name in names + sorted(files):
            path = entry_prefix + name
            relative = prefix + name
            if name == '__pycache__' or name.endswith(('.pyc', '.pyo')):
                raise InstallationError('installed closure contains Python bytecode: '
                                        + relative)
            mode = os.lstat(path).st_mode
            if stat.S_ISLNK(mode):
                raise InstallationError('installed closure contains a symlink: ' + relative)
            if stat.S_ISDIR(mode):
                continue
            if not stat.S_ISREG(mode):
                raise InstallationError('installed closure contains a special file: ' + relative)
            with io.open(path, "rb", -1, None, None, None) as stream:
                result[relative] = hashlib.sha256(stream.read()).hexdigest()
    return result


def closure_digests(root=INSTALL):
    """{path: sha256} of the installed files, excluding the manifest itself; bytecode rejects."""
    files = _files(Path(root))
    files.pop(CLOSURE, None)
    return dict(sorted(files.items()))


def verify_installation(root=INSTALL):
    """Check the installation against closure.json; returns its closure digest."""
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise InstallationError('installation root must be a directory')
    manifest = admission.load_json((root / CLOSURE).read_bytes())
    if (not isinstance(manifest, dict) or manifest.get('workflow') != WORKFLOW
            or manifest.get('entry') != ENTRY or not isinstance(manifest.get('files'), dict)):
        raise InstallationError('unsupported installation manifest')
    actual = closure_digests(root)
    if actual != manifest['files']:
        changed = sorted(set(actual) ^ set(manifest['files']) |
                         {path for path in actual if manifest['files'].get(path) not in (None, actual[path])})
        raise InstallationError('installed closure differs from its manifest: ' + ', '.join(changed[:8]))
    return admission.digest(manifest)


def role_catalog(root=INSTALL):
    """The admitted role catalog of an installation, for admission.admit()."""
    files = admission.load_json((Path(root) / CLOSURE).read_bytes())['files']
    return {role: {'root': INSTALL_ROOT, 'path': path, 'sha256': files[path]} for role, path in ROLES.items()}


def state_home():
    raw = os.environ.get('XDG_STATE_HOME', '')
    return Path(raw) if raw else Path.home() / '.local' / 'state'


def state_namespace(home, workspace, *, repository=None):
    """Engine-selected persistent package state for one canonical checkout path.

    Agent Workflow hashes the full canonical workspace path, not the remote
    repository identity. Package versions, skills and run IDs do not partition
    the resource, so every helper and replacement run shares its writer lease.
    This function only computes and validates the path; it creates nothing.
    """
    home = Path(home)
    if not home.is_absolute():
        raise ValueError('XDG_STATE_HOME must be absolute for persistent state')
    home = Path(os.path.normpath(home))
    workspace = Path(workspace).resolve(strict=True)
    if not workspace.is_dir():
        raise ValueError('persistent state requires a target checkout directory')
    namespace = (home / 'agent-workflow' / 'plugin-state' / 'repositories'
                 / hashlib.sha256(str(workspace).encode('utf-8')).hexdigest() / PACKAGE_NAME / STATE_RESOURCE)
    _state_directory_chain(namespace)
    if repository is not None:
        _refuse_previous_state(previous_state_namespace(home, repository))
    return namespace


def _state_directory_chain(path):
    """Reject existing symlink/non-directory ancestors before staging private data.

    The engine repeats its complete location checks at container creation.
    Staging checks the same real-directory requirement without making directories
    or resolving a symlink into a different host namespace.
    """
    path = Path(path)
    if not path.is_absolute():
        raise ValueError('state namespace must be absolute')
    str(path).encode('utf-8')
    for item in (*reversed(path.parents), path):
        if item.is_symlink() or os.path.lexists(item) and not item.is_dir():
            raise ValueError('state namespace and ancestors must be real directories, not symlinks')


def previous_state_namespace(home, repository):
    """Former repository-keyed layout; never silently leave its retained work behind."""
    if not isinstance(repository, str) or not admission.REPOSITORY.fullmatch(repository):
        raise ValueError('canonical repository identity required')
    home = Path(home)
    if not home.is_absolute():
        raise ValueError('XDG_STATE_HOME must be absolute for persistent state')
    home = Path(os.path.normpath(home))
    return home / 'cf-workflows' / 'repositories' / hashlib.sha256(repository.encode()).hexdigest()[:32]


def _refuse_previous_state(previous):
    previous = Path(previous)
    _state_directory_chain(previous)
    if previous.exists() and any(previous.iterdir()):
        raise ValueError('previous repository-keyed state exists at ' + str(previous)
                         + '; stop all writers and explicitly migrate it to the engine-selected namespace before running')


def _disjoint(first, second):
    first, second = Path(first).resolve(), Path(second).resolve()
    return not (first == second or first.is_relative_to(second) or second.is_relative_to(first))


def _reject(result, path, message):
    return {'preflight': 'rejected', 'structural': result.get('structural', 'rejected'),
            'semantic': result.get('semantic'), 'error': {'path': path, 'message': message},
            **{key: result[key] for key in ('admission', 'snapshot', 'snapshot_digest', 'recovered_writes')
               if key in result}}


def _adapter(record):
    return {key: record[key] for key in ('kind', 'writes', 'assignment', 'definition', 'checklist', 'resources',
                                         'history', 'head_sensitive', 'cacheable')}


def _constraints(result, mode, workflow):
    """(path, message) when an admitted proposal cannot run in the installed workflow, else None.

    It applies to the structural result before any semantic session and again
    to the final admitted proposal.
    """
    snapshot = result['snapshot']
    if 'assignment_contract' in snapshot['request'] and workflow != WORKFLOW:
        return 'request.assignment_contract', 'assignment contracts are declared only by cf-workflows:dk-pr-fix'
    if snapshot['request']['pr'] is None:
        return 'request.pr', 'dk-pr-fix maintains one pull request; a repository target has none'
    if any(task['kind'] == admission.CONFIGURATION_KIND for task in snapshot['plan']['tasks']):
        # Their proposals are applied only by the configuration entries (cf_workflows.entries).
        return 'options.tasks', ('configuration adapters run only in cf-workflows:dk-config '
                                 'and cf-workflows:dk-preferences')
    # Prose finalizers (plain-english, asd-ste100) run as ordinary task occurrences; the installed
    # helpers bound their sessions to changed prose and check their edits (helpers/prfix/prose.py).
    analyzed = [task['adapter'] for task in snapshot['plan']['tasks'] if task['kind'] == admission.ALTERNATIVES_KIND]
    # dk-pr-fix composes whole-problem analysis on its PR and dk-pr-review branch analysis; the
    # installed workflow runs it through its staged procedure (workflows/alternatives.yml).
    composed = {'fix': 'issue-alternatives', 'review': 'pr-alternatives'}[mode]
    if any(adapter != composed for adapter in analyzed) or len(analyzed) > 1:
        return 'options.tasks', (('cf-workflows:dk-pr-fix composes only issue-alternatives' if mode == 'fix' else
                                  'cf-workflows:dk-pr-review composes only pr-alternatives')
                                 + ', once; the alternatives entries run the other scope')
    entry_only = [task['adapter'] for task in snapshot['plan']['tasks']
                  if task['adapter'] in ENTRY_ONLY and ENTRY_ONLY[task['adapter']] != workflow]
    if entry_only:
        # Its result is meaningful only with the entry's evidence collection and checks
        # (cf_workflows.approvers, cf_workflows.drafting, cf_workflows.ci_flakes).
        return 'options.tasks', (entry_only[0] + ' runs only through its entry procedure; the '
                                 'installed workflow runs it as a generic task')
    # The workflow mounts only the repository and its own installation; a declared resource
    # (and a resource-backed prompt's link closure) would reach no occurrence.
    resourced = [task['adapter'] for task in snapshot['plan']['tasks'] if task['resources']]
    if resourced:
        return (f'options.adapters.{resourced[0]}.resources',
                'the installed workflow does not carry adapter resources yet; remove them or inline the guidance')
    for entry in snapshot['prompts'] + snapshot['preferences']:
        if entry['applicable'] and entry['resources']:
            return (entry['path'] + ('.resource' if entry['resource'] is not None else '.resources'),
                    'the installed workflow does not carry prompt or preference resources yet; '
                    'use inline text without resources')
    replacements =Counter(prompt['target'] for prompt in snapshot['prompts']
                           if prompt['applicable'] and prompt['slot'] == 'behavior_replacement')
    if None in replacements:
        return 'prompts', 'a behavior replacement prompt must target one adapter in the installed workflow'
    if any(count > 1 for count in replacements.values()):
        return 'prompts', 'at most one behavior replacement prompt applies to an adapter'
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', snapshot['request']['logical_run']):
        return 'request.logical_run', 'the workflow ledger accepts [A-Za-z0-9_-]{1,100} only'
    # Every remote write needs an enabled permission and an explicit request
    # authorization; the guarded publication helpers recheck both at dispatch.
    permissions = snapshot['permissions']
    if mode == 'review':
        rejected = _review_plan(snapshot)
        if rejected:
            return rejected
    for action in sorted(snapshot['request']['authorizations']):
        if action in OWNED_ACTIONS and OWNED_ACTIONS[action][0] != workflow:
            return 'request.authorizations.' + action, OWNED_ACTIONS[action][1]
        if mode != 'review' and action == 'approve_pr':
            return ('request.authorizations.' + action,
                    'approval belongs to incoming review (dk-pr-review, dk-pr-review-post); '
                    'a maintained PR is never approved by its maintainer run')
        if mode != 'review' and action == 'approve_fork_ci':
            return ('request.authorizations.' + action,
                    'fork workflow approval belongs to incoming review (dk-pr-review, dk-ci-approve); '
                    'dk-pr-fix never approves fork workflows')
        if mode == 'review' and action not in REVIEW_ACTIONS:
            return ('request.authorizations.' + action,
                    'incoming review never writes the PR branch, description or discussion')
        if not permissions[action]['effective']:
            return ('request.authorizations.' + action,
                    'the authorized action is not enabled by accepted configuration; '
                    'enable it in a scoped configuration or remove the authorization')
    return None


def _custom_inputs(snapshot):
    """The accepted custom prompts, preferences and free-text policy, as workflow inputs.

    Per-task instructions travel in the task selections and custom adapters in
    `adapters`; both are already declared inputs.
    """
    prompts = [{**{key: entry[key] for key in ('id', 'slot', 'target', 'text')},
                **({'scope': entry['scope']} if entry['scope'] is not None else {})}
               for entry in snapshot['prompts'] + snapshot['preferences'] if entry['applicable']]
    policy = {key: [item['text'] for item in snapshot['options'][key]['value'] if item['text'] not in admission.ACTIONS]
              for key in admission.ACCUMULATED}
    return prompts, {key: value for key, value in policy.items() if value}


def prepared_snapshot(record):
    """Local fields consumed by installed constraints and input projection only."""
    return {'request': record['original'], 'options': record['options'],
                'plan': {'tasks': record['tasks'], 'stages': record['stages']}, 'adapters': record['adapters'],
                'prompts': record['prompts'], 'preferences': record['preferences'],
                'permissions': record['effective_permissions'], 'limits': record['limits']}


def prepared_projection(record, *, maintain_other=None, repository_only=False):
    """Project the resolved local preparation without constructing an acceptance."""
    return workflow_projection(prepared_snapshot(record), maintain_other=maintain_other, repository_only=repository_only)


def workflow_projection(snapshot, *, maintain_other=None, repository_only=False):
    """Pure declared-input projection shared by structural inspection and dispatch.

    Computing the private request's content reference creates no state, claim or
    provider operation. Callers supply the resolved local snapshot, never an
    arbitrary workflow assignment.
    """
    permissions = snapshot['permissions']
    effective = sorted(action for action, value in permissions.items() if value['effective'])
    options = {key: value['value'] for key, value in snapshot['options'].items()}
    selected = {task['adapter'] for task in snapshot['plan']['tasks']}
    prompts, policy = _custom_inputs(snapshot)
    target = ({'repository': snapshot['request']['repository']} if repository_only and snapshot['request']['pr'] is None
              else {'pr': snapshot['request']['pr']['url']})
    staged = {**target,
              'instructions': snapshot['request']['original_instructions'],
              'logical_run': snapshot['request']['logical_run'],
              'authorizations': {action: snapshot['request']['authorizations'][action] for action in effective}}
    if 'continuations' in snapshot['request']:
        staged['continuations'] = snapshot['request']['continuations']
    if maintain_other is not None:
        staged['maintain_other'] = dict(maintain_other)
    inputs = {
        'tasks': options['tasks'], 'finalizers': options['finalizers'], 'reviewers': options['reviewers'],
        'adapters': {name: _adapter(snapshot['adapters'][name]) for name in sorted(selected)},
        'limits': snapshot['limits'],
        'permissions': {name: name in {PUBLICATION_ACTIONS[action] for action in effective}
                        for name in PERMISSION_INPUTS},
        'ci': {'timeout_seconds': options['ci'].get('timeout_seconds', 1800),
               **{key: options['ci'][key] for key in ('pending_extension_seconds', 'max_pending_extensions',
                                                      *admission.CI_WINDOWS) if key in options['ci']},
               **{key: copy.deepcopy(options['ci'][key]) for key in ('classifications', 'exceptions')
                  if key in options['ci']}},
        'merge_method': options['merge_method'], 'accounts': options['accounts'],
        'settings': options['settings'], 'resources': [], 'turns': options['turns'],
    }
    if 'assignment_contract' in snapshot['request']:
        inputs['assignment_contract'] = snapshot['request']['assignment_contract']
    # Declared by main.yml and review.yml; present only for accepted custom inputs, so every
    # other entry's input set and the default plan's are unchanged.
    inputs.update({key: value for key, value in (('prompts', prompts), ('policy', policy)) if value})
    request_bytes = admission.canonical(staged)
    reference = 'requests/' + hashlib.sha256(request_bytes).hexdigest() + '.json'
    inputs['request'] = reference
    return {'inputs': inputs, 'request_document': staged, 'request_reference': reference}


def verify_preflight_installation(install, transport):
    """Keep source verification exact for ordinary and captured host installations."""
    if callable(getattr(type(transport), 'prepare_admission', None)):
        admission.require(callable(getattr(type(transport), 'verify_installation', None)), 'installation',
                          'captured transport requires source installation verification')
        return transport.verify_installation()
    return verify_installation(install)


def preflight(*, request, configuration, invocation, deployment, repository, transport,
              roots=None, home=None, install=INSTALL, maintain_other=None, mode='fix', defaults=None,
              workflow=WORKFLOW, entry=ENTRY, custom=True, ledger=None, store=None):
    """Admit one run of the installed workflow and return its declared inputs.

    Writes nothing outside the ledger and the configuration store. A rejected or
    blocked result carries the admission error.
    maintain_other is the explicit request to maintain another author's PR
    ({request_id, instruction, source}); it is staged with the private request.
    mode, defaults, workflow and entry select an entry-point preset over the
    shared workflow, such as incoming review (cf_workflows.dk_pr_review).

    Custom inputs (prompts, preferences, per-task instructions, custom adapters
    and free-text policy) go through semantic assessment (cf_workflows.semantic)
    before anything is mapped: the transport then also runs at most one
    validator task and reads or opens durable input gates (see
    cf_workflows.validator_binding). An entry whose preset workflow does not
    carry them passes custom=False and rejects them before any gate read.

    ledger, an acceptance.Ledger, retains each accepted unit of custom input: a
    later preflight whose units are all current admits on their original native
    evidence with no gate read or validator task, and a changed input sends only
    the units bound to it to the validator. store, the suite's configuration store
    (writes.FileStore), replaces the configuration argument and needs the ledger:
    every unsettled write intent is read back first, then the saved configuration
    is read, and an admitted revision of it is written back exactly once
    (`configuration_write`) after the installed-workflow checks pass.
    """
    failure = {'preflight': 'rejected', 'structural': 'rejected', 'semantic': None}
    original=None
    hook=getattr(type(transport),'_selected_original_preflight',None)
    if hook is not None:
        original=hook(transport,request=request,configuration=configuration,invocation=invocation,deployment=deployment,
            roots=roots,install=install,repository=repository,defaults=defaults,mode=mode,workflow=workflow,entry=entry,
            ledger=ledger)
        if original is not None and original.get('kind')!='installed_selected_original_preflight':
            return original
    try:
        closure = original['closure_digest'] if original is not None else verify_preflight_installation(install, transport)
    except (InstallationError, OSError, ValueError, KeyError) as error:
        return _reject(failure, 'installation', str(error) or type(error).__name__)
    roots = dict(roots or {})
    if INSTALL_ROOT in roots or 'repository' in roots:
        return _reject(failure, 'roots', f'{INSTALL_ROOT} and repository roots are supplied by preflight')
    if not Path(repository).is_dir() or not _disjoint(repository, install):
        return _reject(failure, 'repository', 'target checkout must be a directory separate from the installation')
    home = Path(home) if home is not None else state_home()
    if maintain_other is not None:
        if (mode != 'fix' or not isinstance(maintain_other, dict)
                or set(maintain_other) != {'request_id', 'instruction', 'source'}
                or not all(isinstance(value, str) and value.strip() for value in maintain_other.values())):
            return _reject(failure, 'maintain_other', 'maintaining another author\'s PR needs an exact '
                           '{request_id, instruction, source} request and the fix workflow')
    recovered = None
    if store is not None:
        if ledger is None or configuration is not None:
            return _reject(failure, 'configuration', 'a stored configuration is read from the store, and its '
                           'writes are recovered through the configuration ledger')
        try:
            # Before anything reads the saved configuration: an earlier write's effect is settled first.
            recovered, configuration = writes.recover(store, ledger)
        except Exception as error:
            return writes.unavailable(error)
    effective_roots = {**roots, 'repository': repository, INSTALL_ROOT: install}
    result = semantic.admit(request=request, configuration=configuration, invocation=invocation,
                            deployment=deployment, roles=original['roles'] if original is not None else role_catalog(install),
                            roots=effective_roots, transport=transport,
                            ledger=ledger, defaults=defaults,
                            structural_admission=(transport.structural_admission
                                if callable(getattr(type(transport), 'structural_admission', None)) else None),
                            check=lambda admitted: _constraints(admitted, mode, workflow)
                            if custom or not any(value for key, value in admitted['snapshot']['custom'].items()
                                                 if key not in ('skills', 'native_controls')) else (
                                'custom', 'custom configuration inputs are not supported by the installed ' + workflow
                                + ' entry; run them through cf-workflows:dk-pr-fix or cf-workflows:dk-pr-review'))
    if recovered is not None:
        result['recovered_writes'] = recovered
    if result['preflight'] != 'admitted':
        # Rejected, blocked, or waiting on a durable clarification gate: nothing is mapped, staged or written.
        return result
    rejected = _constraints(result, mode, workflow)
    if rejected:
        return _reject(result, *rejected)
    snapshot = result['snapshot']
    permissions = snapshot['permissions']
    effective = sorted(action for action, value in permissions.items() if value['effective'])
    try:
        namespace = state_namespace(home, repository, repository=snapshot['request']['pr']['repository'])
    except (OSError, ValueError) as error:
        return _reject(result, 'state', str(error))
    for other, name in ((repository, 'repository'), (install, 'installation')):
        if not _disjoint(namespace, other):
            return _reject(result, 'state', 'state namespace must be disjoint from the ' + name)
    projection = workflow_projection(snapshot, maintain_other=maintain_other)
    inputs = projection['inputs']
    staged, reference = projection['request_document'], projection['request_reference']
    prepared = {**result, 'workflow': workflow, 'installation': {'root': str(Path(install).resolve()),
                                                             'entry': entry, 'closure_digest': closure},
            'inputs': inputs,
            'state': {'namespace': str(namespace), 'mount': STATE_MOUNT, 'request': reference,
                      'previous_namespace': str(previous_state_namespace(home, snapshot['request']['pr']['repository'])),
                      'request_document': staged}}
    from . import skill_installation, skills
    try:
        # Specialization requires source-installation bytes. A captured host
        # without supplied skills needs only the initial installation check.
        specialized = None
        if any(item['skills'] for item in skills.session_plan(result)['occurrences']):
            # The internal selected transport already retained a generated-host
            # capture. A refusal cannot fall through to legacy specialization.
            project = getattr(type(transport), '_selected_specialization', None)
            if callable(project):
                try:
                    selected = project(transport, result, inputs=inputs, entry=entry)
                except RuntimeError as error:
                    raise ValueError(str(error)) from None
                admission.require(isinstance(selected, dict) and
                    selected.get('kind') == 'installed_selected_skill_projection',
                    'custom.skills', 'selected projection is unavailable')
                prepared['selected_specialization'] = selected
                prepared['inputs'] = selected['inputs']
                prepared['installation'] = {'root': selected['root'], 'entry': entry,
                    'source_closure_digest': closure, 'specialization_digest': selected['manifest']['key'],
                    'certified': False}
            else:
                specialized = skill_installation.prepare(result, install, namespace, effective_roots, inputs, entry)
    except (ValueError, OSError, KeyError) as error:
        return _reject(result, 'custom.skills', str(error))
    if specialized is not None:
        prepared['specialization'] = specialized
        prepared['inputs'] = specialized['inputs']
        prepared['installation'] = {'root': specialized['root'], 'entry': entry,
                                    'source_closure_digest': closure,
                                    'specialization_digest': specialized['manifest']['key'],
                                    'certified': False}
    if store is not None:
        # The exact admitted revision of the saved configuration, once; a lost response settles by readback.
        write = writes.write_back(store, ledger, configuration, result)
        if write is not None:
            prepared['configuration_write'] = write
    return prepared


def _atomic_write(path, data):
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


def _stage_namespace(namespace):
    """Existing private marker initialization; no request publication."""
    _state_directory_chain(namespace)
    namespace.mkdir(mode=0o700, parents=True, exist_ok=True)
    _state_directory_chain(namespace)
    if namespace.is_symlink():
        raise ValueError('state namespace must not be a symlink')
    marker = namespace / STATE_MARKER
    expected = admission.canonical({'format': STATE_FORMAT})
    if not os.path.lexists(marker):
        # A leftover or concurrent first marker write's temporary file is not foreign state.
        if any(not (item.name.startswith('.staged-') and item.is_file() and not item.is_symlink())
               for item in namespace.iterdir()):
            raise ValueError('refusing a nonempty state directory without this suite\'s marker')
        _atomic_write(marker, expected)
    if marker.is_symlink() or not marker.is_file() or marker.read_bytes() != expected:
        raise ValueError('state namespace ownership marker differs')


def stage_request(prepared):
    """Write the admitted private request into its state namespace; idempotent.

    Creates the namespace with this suite's ownership marker when absent. An
    existing directory without the marker is adopted only while empty, so prior
    dk-workflows or portable-example state is never imported.
    """
    namespace = Path(prepared['state']['namespace'])
    reference = prepared['state']['request']
    data = admission.canonical(prepared['state']['request_document'])
    if PurePosixPath(reference) != PurePosixPath('requests') / (hashlib.sha256(data).hexdigest() + '.json'):
        raise ValueError('staged request reference differs from its content')
    if 'previous_namespace' in prepared['state']:
        _refuse_previous_state(prepared['state']['previous_namespace'])
    _stage_namespace(namespace)
    requests = namespace / 'requests'
    requests.mkdir(mode=0o700, exist_ok=True)
    if requests.is_symlink():
        raise ValueError('request directory must not be a symlink')
    path = namespace / reference
    if os.path.lexists(path):
        if path.is_symlink() or path.read_bytes() != data:
            raise ValueError('staged request conflict')
    else:
        _atomic_write(path, data)
    if 'specialization' in prepared:
        from .skill_installation import stage
        prepared['installation']['closure_digest'] = stage(prepared['specialization'])
    return reference


def write_closure(root=INSTALL):
    """Regenerate closure.json after an intentional change to the installed files."""
    manifest = {'schema_version': 1, 'kind': 'resource_closure', 'suite': admission.SUITE,
                'workflow': WORKFLOW, 'entry': ENTRY, 'files': closure_digests(root)}
    (Path(root) / CLOSURE).write_text(json.dumps(manifest, indent=2) + '\n')


if __name__ == '__main__':
    write_closure()
