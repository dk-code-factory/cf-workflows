"""Retain a bounded descriptor selection over unchanged installed workflow bytes."""
import contextlib
import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile

from . import admission, dk_pr_fix, package, skill_installation, skills

TARGET = 'workflows/configure-explain.yml'
MAX_FILES = 8192
MAX_BYTES = 64 << 20


def safe_directory(path):
    path = Path(path)
    if not path.is_absolute():
        raise ValueError('retained state requires an absolute path')
    for parent in [*reversed(path.parents), path]:
        if parent.is_symlink():
            raise ValueError('retained state cannot traverse a symlink')
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not path.is_dir():
        raise ValueError('retained state must be a directory')
    return path


@contextlib.contextmanager
def lock(path):
    safe_directory(path.parent)
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


def write(path, value):
    descriptor, temporary = tempfile.mkstemp(prefix='.pending-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(admission.canonical(value))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(temporary).unlink(missing_ok=True)


def read(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1 << 20:
        raise ValueError('invalid retained record')
    return admission.load_json(path.read_bytes())


def _files(root):
    import io

    def unreadable(error):
        raise ValueError('cannot completely capture installed package: ' + str(error)) from error

    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise ValueError('installed package root must be an unlinked directory')
    files, directories, size = {}, {}, 0
    # Pure path spelling only; every original filesystem observation remains.
    normalized_path = Path(root) if os.sep == "/" and type(root) in (str, type(Path())) else None
    normalized_root = os.fspath(normalized_path) if normalized_path is not None else None
    root_prefix = (normalized_root if normalized_root.endswith("/") else normalized_root + "/") if normalized_root is not None else None
    for directory, names, leaves in os.walk(root, followlinks=False, onerror=unreadable):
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
        entry_prefix = ("" if native_directory == "." else native_directory +
                        ("" if native_directory.endswith(os.sep) else os.sep))
        for name in sorted(names + leaves):
            path = entry_prefix + name
            info = os.lstat(path)
            relative = prefix + name
            if stat.S_ISDIR(info.st_mode):
                directories[relative] = stat.S_IMODE(info.st_mode)
            elif stat.S_ISREG(info.st_mode):
                size += info.st_size
                if len(files) >= MAX_FILES or size > MAX_BYTES:
                    raise ValueError('installed package exceeds staging bounds')
                with io.open(path, "rb", -1, None, None, None) as stream:
                    content = stream.read()
                if len(content) != info.st_size:
                    raise ValueError('installed package changed during capture')
                files[relative] = (stat.S_IMODE(info.st_mode), content)
            else:
                raise ValueError('installed package contains a linked or special entry')
    return files, directories


def stage(context, engine, retained_root, *, target=TARGET, public=False):
    """Select a shipped leaf, or retain the existing public workflow for inspection."""
    allowed = {TARGET, 'workflows/configure-onboard.yml', 'workflows/configure-change.yml', 'workflows/assess-validate.yml', 'workflows/assess-clarify.yml'}
    scope = context['scope']
    source = Path(scope['original_root'])
    if public:
        descriptor = package.parse_descriptor((source / 'plugin.yaml').read_bytes())
        selected = [item for item in descriptor['skills'] if item['name'] == context['skill']]
        original_issue_routes = {'dk-issue-alternatives': 'workflows/issue-alternatives.yml',
                                 'dk-alternatives-review': 'workflows/alternatives-review.yml'}
        fixed_issue = (context['skill'] in original_issue_routes and
            target == 'workflows/issue-alternatives-repository.yml' and len(selected) == 1 and
            selected[0]['workflow'] == original_issue_routes[context['skill']])
        if len(selected) != 1 or not (selected[0]['workflow'] == target or fixed_issue):
            raise ValueError('prospective inspection must preserve the public workflow binding')
    elif target not in allowed:
        raise ValueError('unsupported derived workflow selection')
    retained = Path(retained_root)
    if retained == source or source in retained.parents or retained in source.parents:
        raise ValueError('retained packages must be separate from the installation')
    key = admission.digest({'source': scope['original_digest'], 'host': scope['host_digest'],
                            'skill': context['skill'], 'target': target})
    parent = safe_directory(retained / 'packages')
    destination, receipt = parent / key, parent / (key + '.json')
    with lock(parent / (key + '.lock')):
        if os.path.lexists(receipt):
            record = read(receipt)
            if record.get('key') != key or not destination.is_dir() or destination.is_symlink():
                raise ValueError('original derived package is missing; restore its retained bytes')
            identity = engine.package_identity(root=str(destination))
            if identity != record.get('identity'):
                raise ValueError('original derived package differs from its retained identity')
            return str(destination), identity
        if os.path.lexists(destination):
            raise ValueError('unowned derived package directory')
        before = engine.package_identity(root=str(source))
        if before['digest'] != scope['original_digest'] or before['host_digest'] != scope['host_digest']:
            raise ValueError('original installed package identity differs')
        files, directories = _files(source)
        descriptor = package.parse_descriptor(files['plugin.yaml'][1])
        selected = [item for item in descriptor['skills'] if item['name'] == context['skill']]
        if len(selected) != 1 or not selected[0].get('host-dispatcher') or target not in files:
            raise ValueError('installed dispatcher or declared static leaf is missing')
        selected[0]['workflow'] = target
        # The workspace owns agents.yml during engine capture. The bundled file
        # is an unused deployment template, never an execution definition.
        descriptor['resources'] = [name for name in descriptor.get('resources', [])
                                   if package.local_path(name, 'derived.resources') != 'agents.yml']
        files.pop('agents.yml', None)
        if target == 'workflows/issue-alternatives-repository.yml':
            # Only this fixed captured graph opts in; the installed shared helper
            # and every other derived/public route retain their original bytes.
            relative = 'workflows/helper.yml'
            mode, original_helper = files[relative]
            declaration = b'      protocol: action-v1\n'
            if original_helper.count(declaration) != 1 or b'caller-deadline:' in original_helper:
                raise ValueError('original issue helper declaration differs')
            files[relative] = mode, original_helper.replace(declaration,
                declaration + b'      caller-deadline: original-context-v1\n')
            archive = 'retained-source/issue-original-helper.yml'
            if archive in files:
                raise ValueError('original issue helper archive already exists')
            files[archive] = 0o600, original_helper
            descriptor['resources'].append(archive)
        mode, _ = files['plugin.yaml']
        files['plugin.yaml'] = mode, json.dumps(descriptor, sort_keys=True, indent=2).encode() + b'\n'
        with _tree(files, directories, parent) as temporary:
            after = engine.package_identity(root=str(source))
            if after != before:
                raise ValueError('original installed package changed during staging')
            identity = engine.package_identity(root=str(temporary))
            if (identity['host_digest'] != scope['host_digest'] or identity['workflow'] != target
                    or any(identity[name] != before[name] for name in ('name', 'version', 'engine_version', 'skill'))):
                raise ValueError('derived package changed protected identity')
            # The durable receipt deliberately precedes publication of the tree.
            # Interruption leaves a hold instead of silently recreating originals.
            write(receipt, {'schema_version': 1, 'key': key, 'identity': identity})
            os.rename(temporary, destination)
            return str(destination), identity


@contextlib.contextmanager
def _tree(files, directories, parent):
    """Publishers share only bounded filesystem staging; provenance stays route-owned."""
    if len(files) > MAX_FILES or sum(len(data) for _, data in files.values()) > MAX_BYTES:
        raise ValueError('installed package exceeds staging bounds')
    temporary = Path(tempfile.mkdtemp(prefix='.package-', dir=parent))
    try:
        for name in directories:
            (temporary / name).mkdir(parents=True, exist_ok=True)
        for name, (mode, content) in files.items():
            if package.local_path(name, 'derived file') != name:
                raise ValueError('noncanonical derived file')
            path = temporary / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            path.chmod(mode)
        if 'closure.json' in files:
            mode = files['closure.json'][0]
            (temporary / 'closure.json').chmod(0o600)
            dk_pr_fix.write_closure(temporary)
            (temporary / 'closure.json').chmod(mode)
        for name, mode in sorted(directories.items(), reverse=True):
            (temporary / name).chmod(mode)
        yield temporary
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)


SELECTED_MANIFEST = 'selected-target.json'
SELECTED_FIELDS = {'schema_version', 'kind', 'execution_authority', 'scope', 'source_closure_digest',
                   'source_package_identity', 'prepared_digest', 'entry', 'bindings', 'source_files',
                   'assets', 'inputs_digest', 'key'}


def _records(files):
    return {name: {'mode': mode, 'sha256': hashlib.sha256(data).hexdigest()}
            for name, (mode, data) in files.items()}


def _selected_preparation(transport, prepared):
    return _selected_plan(_selected_preparation_context(transport, prepared))


def _selected_preparation_context(transport, prepared):
    from .installed_sessions import EngineTransport, _overlap
    if not isinstance(transport, EngineTransport):
        raise ValueError('selected target requires the installed engine transport')
    if (set(prepared) != {'preflight', 'structural', 'semantic', 'prepared', 'prepared_digest'} or
            prepared['preflight'] != 'prepared' or prepared['structural'] != 'pending' or
            prepared['semantic'] is not None or
            admission.preparation_digest(prepared['prepared']) != prepared['prepared_digest']):
        raise ValueError('selected target requires an intact local preparation')
    record = prepared['prepared']
    context = transport.context
    if (context['skill'] != 'dk-pr-fix' or context['scope']['original_root'] != str(transport.install) or
            any(_overlap(root, protected) for root in (transport.retained_root, transport.enclosing_root)
                for protected in (transport.install, Path(context['scope']['workspace'])))):
        raise ValueError('selected target requires the original dk-pr-fix binding and owned state')
    return record


def _selected_plan(record):
    # Historical entry remains strict: only the sealed Q1 producer may use the
    # data-only profile projection for an authenticated answered supplement.
    if record['custom']['prompts']:
        raise ValueError('selected target supports one read-only reviewer without extra custom inputs or writes')
    return _selected_profile(record)


def _selected_profile_shape(record):
    plan = skills.prepared_session_plan(record)
    selected = [item for item in plan['occurrences'] if item['skills']]
    reviewers = {task for stage in record['stages'] if stage['kind'] == 'reviews'
                 for group in stage['groups'] for task in group}
    if (len(selected) != 1 or selected[0]['task'] not in reviewers or selected[0]['findings'] != 'independent_verification' or selected[0]['writes'] or
            any(record['custom'][name] for name in ('policy_text', 'instructions', 'adapters')) or
            any(value['effective'] for value in record['effective_permissions'].values())):
        raise ValueError('selected target supports one read-only reviewer without extra custom inputs or writes')
    binding = selected[0]
    skill = record['skills'][binding['skills'][0]['id']]
    if not skill.get('model'):
        raise ValueError('selected target requires a pinned model')
    # Local preparation establishes the declared profile; only the engine can
    # qualify workspace agents.yml and the actual selected runtime later.
    providers = record['runtime']['providers']
    if len(providers) != 1 or set(record['profiles']) != set(providers):
        raise ValueError('selected target requires one original deployment role')
    [role] = providers
    if providers[role] == admission.CODEX_PROVIDER:
        profile = admission.CODEX_SKILL_PROFILE
        if skill['children'] or skill['arguments']:
            raise ValueError('selected Codex target requires no children or arguments')
    elif providers[role] == admission.CLAUDE_PROVIDER:
        profile = admission.CLAUDE_CHILD_PROFILE if skill['children'] else admission.CLAUDE_SKILL_PROFILE
    else:
        raise ValueError('selected target requires an original local skill provider')
    return record, binding, skill, role, profile


def _selected_profile(record):
    record, binding, skill, role, profile = _selected_profile_shape(record)
    if record['profiles'][role] != {profile}:
        raise ValueError('selected target profile differs from its original deployment')
    return record, binding, skill


def _current_selected_plan(record):
    if record['custom']['prompts']:
        raise ValueError('current initial target does not admit answered or custom prompts')
    record, binding, skill, role, _ = _selected_profile_shape(record)
    if record['runtime']['providers'][role] == admission.CODEX_PROVIDER:
        profile = 'codex-app-server@0.173.0/local-skill-no-delegation-v1'
    else:
        profile = 'claude-sdk@0.3.334/' + ('sonnet46-one-read-child-v1' if skill['children'] else 'local-skill-v1')
    if record['profiles'][role] != {profile}:
        raise ValueError('current selected target profile differs from original deployment')
    return record, binding, skill


def _selected_component(transport, root, identity, inputs, binding, selected):
    component = 'workflows/native.yml'
    original = hashlib.sha256(admission.read_file(transport.install,component,'original component')).hexdigest()
    derived = hashlib.sha256(admission.read_file(root,component,'derived component')).hexdigest()
    return _selected_component_record(transport.context['scope'],root,identity,inputs,binding,selected,original,derived)


def _selected_component_record(scope, root, identity, inputs, binding, selected, original_sha256, derived_sha256):
    component = 'workflows/native.yml'
    return {'intent': {'scope': copy.deepcopy(scope), 'derived_root': str(root),
                      'derived_digest': identity['digest'], 'inputs': copy.deepcopy(inputs),
                      'secret_refs': {'github_token': 'CF_WORKFLOWS_GITHUB_TOKEN'}},
            'component': component, 'job': 'initial_' + admission.digest(binding['occurrence'])[:20],
            'step': 1, 'inputs_classification': 'nonsecret',
            'inputs': {'mode': 'initial', 'definition': binding['definition'], 'turns': inputs['turns'],
                       'task_input': {'task': {'id': binding['occurrence']}},
                       selected['input_name']: copy.deepcopy(inputs[selected['input_name']])},
            'original_component_file_sha256': original_sha256,
            'derived_component_file_sha256': derived_sha256}


class SelectedCaptureMissing(ValueError):
    """Original owned capture is absent; restore it, never regenerate."""


def _selected_check(receipt, destination, manifest, inputs):
    record = read(receipt)
    if (set(record) != {'manifest', 'inputs', 'identity'} or record['manifest'] != manifest or
            record['inputs'] != inputs or set(manifest) != SELECTED_FIELDS or
            type(manifest['schema_version']) is not int or manifest['schema_version'] != 1 or
            manifest['kind'] != 'installed_selected_skill_target' or manifest['execution_authority'] != 'none' or
            admission.digest({key: value for key, value in manifest.items() if key != 'key'}) != manifest['key']):
        raise ValueError('selected target receipt differs from its exact preparation')
    for identity in (record['identity'],manifest['source_package_identity']):
        admission.fields(identity,'selected.identity',('digest','host_digest','name','version','engine_version','skill','workflow'))
        for name in ('digest','host_digest'):
            if not isinstance(identity[name],str) or not admission.SHA256.fullmatch(identity[name]):
                raise ValueError('invalid selected package identity')
        if (identity['name']!=admission.SUITE or identity['skill']!='dk-pr-fix' or identity['workflow']!='workflows/main.yml' or
            not package._exact_version(identity['version']) or not package._exact_version(identity['engine_version'])):
            raise ValueError('foreign selected package identity')
    if (manifest['source_package_identity']['digest']!=manifest['scope']['original_digest'] or
        manifest['source_package_identity']['host_digest']!=manifest['scope']['host_digest'] or
        record['identity']['host_digest']!=manifest['scope']['host_digest']):
        raise ValueError('selected package scope identity differs')
    for name in ('source_files','assets'):
        if not isinstance(manifest[name],dict):
            raise ValueError('selected file catalog differs')
        for rel,value in manifest[name].items():
            if (admission.relative(rel,'selected.file')!=rel or not isinstance(value,dict) or
                set(value)!={'mode','sha256'} or type(value['mode']) is not int or not 0<=value['mode']<=0o777 or
                not isinstance(value['sha256'],str) or not admission.SHA256.fullmatch(value['sha256'])):
                raise ValueError('selected file record differs')
    if not isinstance(manifest['bindings'],dict) or len(manifest['bindings'])!=1:
        raise ValueError('selected binding catalog differs')
    [selected]=manifest['bindings'].values()
    expected_fields={'binding','sha256','name','definition_digest','files','model','role','input_name'}
    if set(selected)!=expected_fields or selected['role'] not in manifest['assets']:
        raise ValueError('selected binding fields differ')
    for name in ('binding','sha256','definition_digest'):
        if not isinstance(selected[name],str) or not admission.SHA256.fullmatch(selected[name]):
            raise ValueError('selected binding digest differs')
    directory=inputs.get(selected['input_name'])
    if not isinstance(directory,dict) or set(directory)!={'directory'}:
        raise ValueError('selected typed input differs')
    original=Path(directory['directory'])
    suffix=Path('selected-targets')/manifest['key']/'skill-inputs'/selected['input_name']
    if not original.is_absolute() or original.parts[-len(suffix.parts):]!=suffix.parts or '..' in original.parts:
        raise ValueError('selected typed directory differs')
    projected={key:value for key,value in inputs.items() if key!=selected['input_name']}
    if admission.digest(projected)!=manifest['inputs_digest']:
        raise ValueError('selected original projection digest differs')
    if not os.path.lexists(destination):
        raise SelectedCaptureMissing('original selected target is missing; restore its retained bytes')
    if destination.is_symlink() or not destination.is_dir():
        raise ValueError('original selected target is linked or not a directory')
    actual = _records(_files(destination)[0])
    for name in actual:
        if (destination/name).lstat().st_nlink!=1:
            raise ValueError('selected target cannot contain hard links')
    closure=actual.pop('closure.json',None)
    expected = {**manifest['source_files'], **manifest['assets']}
    expected.pop('agents.yml', None)
    expected.pop('closure.json', None)
    expected[SELECTED_MANIFEST] = {'mode': 0o644, 'sha256': hashlib.sha256(admission.canonical(manifest)).hexdigest()}
    if any(expected.get(name)!=value for name,value in actual.items()):
        raise ValueError('original selected target files or modes differ')
    if closure is not None:
        value=read(destination/'closure.json')
        admission.fields(value,'selected.closure',('schema_version','kind','suite','workflow','entry','files'))
        if (type(value['schema_version']) is not int or value['schema_version']!=1 or
            value['kind']!='resource_closure' or value['suite']!=admission.SUITE or
            value['workflow']!=dk_pr_fix.WORKFLOW or value['entry']!=dk_pr_fix.ENTRY or
            value['files']!={name:row['sha256'] for name,row in expected.items()}):
            raise ValueError('original selected closure differs from its manifest')
    if set(actual)!=set(expected) or closure is None:
        raise SelectedCaptureMissing('original selected target files are missing; restore retained bytes')
    dk_pr_fix.verify_installation(destination)
    return record['identity']


def _selected_read(receipt, destination, manifest, inputs, transport):
    original = _selected_check(receipt, destination, manifest, inputs)
    identity = transport.engine.package_identity(root=str(destination))
    if identity != original:
        raise ValueError('original selected target differs from its engine identity')
    return identity


def _selected_material(transport, prepared, record, binding, skill):
    source = transport.install
    engine, scope = transport.engine, transport.context['scope']
    source_digest = transport.verify_installation()
    before = engine.package_identity(root=str(source))
    if before['digest'] != scope['original_digest'] or before['host_digest'] != scope['host_digest']:
        raise ValueError('original installed package identity differs')
    files, directories = _files(source)
    source_files = _records(files)
    descriptor = package.parse_descriptor(files['plugin.yaml'][1])
    public = [item for item in descriptor['skills'] if item['name'] == 'dk-pr-fix']
    if len(public) != 1 or public[0].get('workflow') != 'workflows/main.yml' or not public[0].get('host-dispatcher'):
        raise ValueError('selected target must preserve the public main dispatcher binding')
    original = admission.load_json(engine.read_asset('host/cf_workflows/source-installation.json'))
    projection = dk_pr_fix.prepared_projection(record)
    assets, inputs, metadata, skill_inputs, captured = skill_installation._materialization(
        [binding], record['skills'], record['adapters'], source, original['files'], projection['inputs'],
        'workflows/main.yml')
    descriptor['resources'] = [name for name in descriptor.get('resources', [])
                               if package.local_path(name, 'derived.resources') != 'agents.yml']
    descriptor['resources'] += [name for name in assets if name not in files]
    descriptor['resources'] += ['skill-inputs/', SELECTED_MANIFEST]
    assets['plugin.yaml'] = json.dumps(descriptor, sort_keys=True, indent=2).encode() + b'\n'
    asset_records = _records({name: (files[name][0] if name in files else 0o644, data)
                              for name, data in assets.items()})
    asset_records.update({name: {'mode': 0o644, 'sha256': expected}
                          for name, (_, _, expected) in captured.items()})
    [input_name] = skill_inputs
    role = next(name for name in assets if name.startswith('workflows/agents/'))
    selected = {**metadata[binding['occurrence']], 'files': skill['files'], 'model': skill['model'],
                'role': role, 'input_name': input_name}
    manifest = {'schema_version': 1, 'kind': 'installed_selected_skill_target', 'execution_authority': 'none',
                'scope': copy.deepcopy(scope), 'source_closure_digest': source_digest,
                'source_package_identity': before, 'prepared_digest': prepared['prepared_digest'],
                'entry': 'workflows/main.yml', 'bindings': {binding['occurrence']: selected},
                'source_files': source_files, 'assets': asset_records, 'inputs_digest': admission.digest(inputs)}
    key = admission.digest(manifest)
    manifest['key'] = key
    if len(admission.canonical(manifest)) > 1 << 20:
        raise ValueError('selected target manifest exceeds retained record bound')
    return {'source': source, 'before': before, 'files': files, 'directories': directories,
        'assets': assets, 'asset_records': asset_records, 'inputs': inputs,
        'captured': captured, 'skill_inputs': skill_inputs, 'binding': binding,
        'selected': selected, 'manifest': manifest}


def _publish_selected(transport, stage, captured):
    # Closed byte material only; no caller reader/callback or admission decision.
    files, directories = stage['files'], stage['directories']
    assets, asset_records = stage['assets'], stage['asset_records']
    manifest, inputs = stage['manifest'], stage['inputs']
    destination = transport.retained_root / 'selected-targets' / manifest['key']
    assets.update(captured)
    files.pop('agents.yml', None)
    files.update({name: (asset_records[name]['mode'], data) for name, data in assets.items()})
    files[SELECTED_MANIFEST] = 0o644, admission.canonical(manifest)
    with _tree(files, directories, destination.parent) as temporary:
        if transport.engine.package_identity(root=str(stage['source'])) != stage['before']:
            raise ValueError('original installed package changed during staging')
        identity = transport.engine.package_identity(root=str(temporary))
        if (identity['host_digest'] != transport.context['scope']['host_digest'] or
                identity['workflow'] != 'workflows/main.yml' or
                any(identity[name] != stage['before'][name] for name in ('name', 'version', 'engine_version', 'skill'))):
            raise ValueError('selected target changed protected identity')
        saved = {'manifest': manifest, 'inputs': inputs, 'identity': identity}
        if len(admission.canonical(saved)) > 1 << 20:
            raise ValueError('selected target receipt exceeds retained record bound')
        write(destination.with_suffix('.json'), saved)
        os.rename(temporary, destination)
    return identity


def _selected_stage_result(transport, stage, identity):
    if transport.engine.package_identity(root=str(stage['source'])) != stage['before']:
        raise ValueError('original installed package changed during staging')
    manifest = stage['manifest']
    destination = transport.retained_root / 'selected-targets' / manifest['key']
    component = _selected_component(transport, destination, identity, stage['inputs'],
                                    stage['binding'], stage['selected'])
    return {'root': str(destination), 'identity': identity, 'manifest': manifest,
            'inputs': stage['inputs'], 'component': component}


def _selected_stage_location(transport, stage):
    manifest = stage['manifest']
    parent = safe_directory(transport.retained_root / 'selected-targets')
    destination = parent / manifest['key']
    [input_name] = stage['skill_inputs']
    stage['inputs'][input_name] = {'directory': str(destination / stage['skill_inputs'][input_name])}
    return parent, destination, destination.with_suffix('.json')


def stage_selected(transport, prepared, roots):
    """Historical strict producer, including original deferred external capture."""
    record, binding, skill = _selected_preparation(transport, prepared)
    stage = _selected_material(transport, prepared, record, binding, skill)
    parent, destination, receipt = _selected_stage_location(transport, stage)
    with lock(parent / (stage['manifest']['key'] + '.lock')):
        if os.path.lexists(receipt):
            identity = _selected_read(receipt, destination, stage['manifest'], stage['inputs'], transport)
        else:
            if os.path.lexists(destination):
                raise ValueError('unowned selected target directory')
            identity = _publish_selected(transport, stage, skill_installation._capture(stage['captured'], roots))
        return _selected_stage_result(transport, stage, identity)


def stage_current_selected(transport, prepared, roots):
    """Fixed current initial producer; original source capture and guards."""
    record, binding, skill = _current_selected_plan(_selected_preparation_context(transport, prepared))
    stage = _selected_material(transport, prepared, record, binding, skill)
    parent, destination, receipt = _selected_stage_location(transport, stage)
    with lock(parent / (stage['manifest']['key'] + '.lock')):
        if os.path.lexists(receipt):
            identity = _selected_read(receipt, destination, stage['manifest'], stage['inputs'], transport)
        else:
            if os.path.lexists(destination):
                raise ValueError('unowned selected target directory')
            identity = _publish_selected(transport, stage, skill_installation._capture(stage['captured'], roots))
        return _selected_stage_result(transport, stage, identity)


NATIVE_CONTROL_RECIPE = 'native-control-specialization.yaml'
NATIVE_DEADLINE_OPERATIONS = [
    {'action': 'set', 'document': 'workflows/helper.yml',
     'path': ['jobs', 'action', 'steps', 0, 'caller-deadline'], 'value': 'original-context-v1'},
    {'action': 'set', 'document': 'workflows/native.yml',
     'path': ['step-definitions', 'retained-helper', 'step', 'caller-deadline'], 'value': 'original-context-v1'}]
NATIVE_CONTROL_OPERATIONS = [{
    'action': 'set', 'document': 'workflows/native.yml',
    'path': ['jobs', 'initial', 'steps', 0, 'with', 'agent', 'definitions'],
    'value': {'$value': 'definitions'},
}]


NATIVE_MODEL_OPERATIONS = [{'action': 'set',
  'document': 'workflows/native.yml',
  'path': ['jobs', 'initial', 'if'],
  'value': {'$join': {'separator': '',
                      'items': ["${{ inputs.mode == 'initial' and ",
                                {'$join': {'separator': ' and ',
                                           'items': {'$each': {'source': 'occurrences',
                                                               'as': 'occurrence',
                                                               'value': 'inputs.task_input.task.id != '
                                                                        "'@@occurrence.id@@'"}}}},
                                ' }}']}}},
 {'for_each': 'occurrences',
  'as': 'occurrence',
  'operations': [{'action': 'set',
                  'document': 'workflows/native.yml',
                  'path': ['jobs', '@@occurrence.job@@'],
                  'value': {'if': "${{ inputs.mode == 'initial' and inputs.task_input.task.id == "
                                  "'@@occurrence.id@@' }}",
                            'steps': [{'id': 'task',
                                       'uses': 'agent/run',
                                       'with': {'agent': {'select': '${{ inputs.definition }}',
                                                          'definitions': {'@@occurrence.selector@@': '@@occurrence.role@@'}},
                                                'turns': '${{ inputs.turns }}',
                                                'prompt': '${{ inputs.prompt }}',
                                                'input': '${{ inputs.task_input }}',
                                                'output': {'format': 'json',
                                                           'repair-attempts': 0,
                                                           'schema': 'task-report'},
                                                'model': {'$value': 'occurrence.model'}},
                                       'continue-on-error': True}],
                            'outputs': {'agent': '${{ steps.task.outputs.agent }}',
                                        'report': '${{ steps.task.outputs.structured }}',
                                        'status': '${{ steps.task.status }}',
                                        'error': '${{ steps.task.error }}',
                                        'failure_class': '${{ steps.task.failure_class }}',
                                        'unsafe_failure_class': '${{ steps.task.unsafe_failure_class }}'}}},
                 {'action': 'append',
                  'document': 'workflows/native.yml',
                  'path': ['jobs', 'accept', 'needs'],
                  'value': '@@occurrence.job@@'},
                 {'action': 'set',
                  'document': 'workflows/native.yml',
                  'path': ['jobs', 'accept', 'steps', 0, 'with', 'payload', 'results', '@@occurrence.job@@'],
                  'value': {'status': '${{ needs.@@occurrence.job@@.status }}',
                            'output': '${{ needs.@@occurrence.job@@.outputs }}'}}]},
 {'action': 'set',
  'document': 'workflows/native.yml',
  'path': ['jobs', 'accept', 'if'],
  'value': {'$join': {'separator': '',
                      'items': ["${{ needs.initial.status != 'failed' and needs.initial.status != "
                                "'needs_attention' and needs.retry.status != 'failed' and needs.retry.status "
                                "!= 'needs_attention' and needs.checklist.status != 'failed' and "
                                "needs.checklist.status != 'needs_attention'",
                                {'$join': {'separator': '',
                                           'items': {'$each': {'source': 'occurrences',
                                                               'as': 'occurrence',
                                                               'value': ' and '
                                                                        'needs.@@occurrence.job@@.status != '
                                                                        "'failed' and "
                                                                        'needs.@@occurrence.job@@.status != '
                                                                        "'needs_attention'"}}}},
                                ' }}']}}}]

def _native_control_assets(record, original_files):
    """Derive effort source assets only; this draft grants no execution authority.

    The caller owns source capture and semantic admission. No staging, native
    inspection, claim or recovery consumer is enabled by this pure codec.
    """
    tasks = record['tasks']
    if not isinstance(tasks, list) or len(tasks) > admission.MAX_TASKS:
        raise ValueError('native control task bound exceeded')
    controlled = []
    identifiers = set()
    occurrences = []
    for stage in record['stages']:
        for group in stage.get('groups', []):
            if not isinstance(group, list) or not all(isinstance(item, str) for item in group):
                raise ValueError('invalid native control stage association')
            occurrences.extend(group)
    for task in tasks:
        identifier = task['id']
        if not isinstance(identifier, str) or not identifier or identifier in identifiers:
            raise ValueError('invalid native control task identity')
        identifiers.add(identifier)
        if 'agent' in task:
            agent = admission.native_agent(task['agent'], 'task.agent')
            if 'reasoning_effort' in agent:
                if agent['reasoning_effort'] not in ('none', 'minimal', 'low', 'medium', 'high', 'xhigh'):
                    raise ValueError('unsupported effort definition')
                if occurrences.count(identifier) != 1:
                    raise ValueError('native control task/stage association differs')
                controlled.append((task, agent))
    if not controlled:
        return None
    if (not isinstance(original_files, dict) or len(original_files) > MAX_FILES or
            any(not isinstance(name, str) or package.local_path(name, 'native control source') != name or
                not isinstance(value, tuple) or len(value) != 2 or type(value[0]) is not int or
                not 0 <= value[0] <= 0o777 or type(value[1]) is not bytes
                for name, value in original_files.items())):
        raise ValueError('invalid native control source files')
    if sum(len(data) for _, data in original_files.values()) > MAX_BYTES:
        raise ValueError('native control source byte bound exceeded')
    try:
        closure = admission.load_json(original_files['closure.json'][1])
        actual = {name: hashlib.sha256(data).hexdigest() for name, (_, data) in original_files.items()
                  if name != 'closure.json'}
        if actual != closure['files']:
            raise ValueError('native control source closure differs')
        graph = admission.load_json(original_files['skill-graph.json'][1])
        for name in ('workflows/native.yml', NATIVE_CONTROL_RECIPE):
            if (set(graph[name]) != {'sha256', 'document'} or
                    graph[name]['sha256'] != actual[name]):
                raise ValueError('native control template source differs')
        recipe = graph[NATIVE_CONTROL_RECIPE]['document']
        if recipe != {'schema_version': 2, 'kind': 'native_control_materialization',
                      'effort_operations': NATIVE_CONTROL_OPERATIONS, 'model_operations': NATIVE_MODEL_OPERATIONS,
                      'deadline_operations': NATIVE_DEADLINE_OPERATIONS}:
            raise ValueError('unsupported native control recipe')
        documents = {'workflows/native.yml': copy.deepcopy(graph['workflows/native.yml']['document'])}
        definitions = documents['workflows/native.yml']['jobs']['initial']['steps'][0]['with']['agent']['definitions']
        expected = {role: 'agents/' + role + '.yaml' for role in admission.ADMITTED_ROLES}
        if definitions != expected or set(record['catalog']) != set(expected):
            raise ValueError('native control requires the original five roles')
        for role, name in dk_pr_fix.ROLES.items():
            content = original_files[name][1]
            if (len(content) > 1 << 20 or record['catalog'][role]['path'] != name or
                    record['catalog'][role]['sha256'] != actual[name]):
                raise ValueError('native control base definition differs')
            admission.role_definition(content, 'native control role.' + role)
        definitions = dict(definitions)
        assets, bindings, hashes, aliases = {}, [], {}, {}
        for task, requested in controlled:
            role = task['definition']
            if (role not in expected or task['kind'] != 'review' or task['writes'] is not False or
                    record['adapters'][task['adapter']]['definition'] != role or
                    task['definition_sha256'] != actual[dk_pr_fix.ROLES[role]]):
                raise ValueError('native control task/base association differs')
            base_path = dk_pr_fix.ROLES[role]
            base = original_files[base_path][1]
            key_input = {'base_role': role, 'base_sha256': actual[base_path], 'requested': requested}
            full = admission.digest(key_input)
            if not isinstance(full, str) or len(full) != 64 or any(c not in '0123456789abcdef' for c in full):
                raise ValueError('invalid native control binding hash')
            canonical = admission.canonical(key_input)
            if full in hashes and hashes[full] != canonical:
                raise ValueError('native control full hash collision')
            hashes[full] = canonical
            effort = ('reasoning-effort: ' + json.dumps(requested['reasoning_effort']) + '\n').encode()
            lines = base.splitlines(keepends=True)
            positions = [index for index, line in enumerate(lines) if line.startswith(b'reasoning-effort: ')]
            if positions:
                lines[positions[0]] = effort
            else:
                lines.append(effort)
            derived = b''.join(lines)
            if len(derived) > 1 << 20:
                raise ValueError('native control definition byte bound exceeded')
            admission.role_definition(derived, 'native control derived role')
            selector, path = role, base_path
            if derived != base:
                selector = 'controlled_' + full[:20]
                path = 'workflows/agents/' + selector + '.yaml'
                if selector in aliases and aliases[selector] != full:
                    raise ValueError('native control alias collision')
                if path in original_files:
                    raise ValueError('native control alias collides with source')
                aliases[selector] = full
                definitions[selector] = 'agents/' + selector + '.yaml'
                assets[path] = (0o644, derived)
            bindings.append({'task': task['id'], 'native_control': {'version': 1, 'binding': full, 'base_role': role,
                'base_sha256': actual[base_path], 'requested': copy.deepcopy(requested), 'selector': selector,
                'definition_path': path, 'definition_sha256': hashlib.sha256(derived).hexdigest()}})
        if assets:
            changed = skill_installation._materialize(documents, recipe['effort_operations'], {'definitions': definitions})
            if changed != {'workflows/native.yml'}:
                raise ValueError('native control recipe changed foreign documents')
            assets['workflows/native.yml'] = (0o644, skill_installation._json(documents['workflows/native.yml']))
        if len(original_files) + len(assets) > MAX_FILES or sum(len(data) for _, data in assets.values()) + sum(
                len(data) for _, data in original_files.values()) > MAX_BYTES:
            raise ValueError('native control derived package bound exceeded')
        manifest = {'schema_version': 1, 'kind': 'native_control_specialization',
                    'execution_authority': False, 'prepared_digest': admission.preparation_digest(record),
                    'source_files': _records(original_files), 'assets': _records(assets), 'bindings': bindings}
        manifest['key'] = admission.digest(manifest)
        if len(admission.canonical(manifest)) > 1 << 20:
            raise ValueError('native control manifest bound exceeded')
        return {'assets': assets, 'bindings': bindings, 'definitions': definitions, 'manifest': manifest}
    except (KeyError, TypeError, IndexError, AttributeError) as error:
        raise ValueError('invalid native control source or preparation') from error


def _native_model_assets(record, files, effort_assets, bindings):
    """Apply the closed checked recipe to literal original model occurrences."""
    plan = skills.prepared_session_plan(record)
    if any(row['skills'] for row in plan['occurrences']):
        raise ValueError('selected native control materialization remains HOLD')
    graph = admission.load_json(files['skill-graph.json'][1])
    for name in ('workflows/native.yml', 'workflows/helper.yml', NATIVE_CONTROL_RECIPE):
        if (set(graph[name]) != {'sha256', 'document'} or
                graph[name]['sha256'] != hashlib.sha256(files[name][1]).hexdigest()):
            raise ValueError('native control template source differs')
    recipe = graph[NATIVE_CONTROL_RECIPE]['document']
    if recipe != {'schema_version': 2, 'kind': 'native_control_materialization',
                  'effort_operations': NATIVE_CONTROL_OPERATIONS, 'model_operations': NATIVE_MODEL_OPERATIONS,
                  'deadline_operations': NATIVE_DEADLINE_OPERATIONS}:
        raise ValueError('unsupported native control recipe')
    native = copy.deepcopy(graph['workflows/native.yml']['document'])
    original_initial = copy.deepcopy(native['jobs']['initial'])
    assets = dict(effort_assets)
    if 'workflows/native.yml' in assets:
        native = admission.load_json(assets['workflows/native.yml'][1])
    components, occurrences, jobs = [], [], set(native['jobs'])
    hashes = {}
    for row in bindings:
        control = row['native_control']; model = control['requested'].get('model')
        job = 'initial'
        if model is not None:
            full = admission.digest(row['occurrence'])
            if (not isinstance(full, str) or len(full) != 64 or
                    any(c not in '0123456789abcdef' for c in full) or
                    (full in hashes and hashes[full] != row['occurrence'])):
                raise ValueError('native control model hash collision')
            hashes[full] = row['occurrence']
            job = 'initial_' + full[:20]
            if job in jobs:
                raise ValueError('native control model job collision')
            jobs.add(job)
            occurrences.append({'id': row['occurrence'], 'job': job, 'model': model,
                'selector': control['selector'], 'role': control['definition_path'].removeprefix('workflows/')})
        components.append({'occurrence': row['occurrence'], 'workflow': 'workflows/native.yml',
                           'job': job, 'step': 1, 'model': model})
    if occurrences:
        documents = {'workflows/native.yml': native}
        changed = skill_installation._materialize(documents, recipe['model_operations'], {'occurrences': occurrences})
        if changed != {'workflows/native.yml'}:
            raise ValueError('native control model recipe changed foreign documents')
        for occurrence in occurrences:
            expected = copy.deepcopy(original_initial)
            expected['if'] = "${{ inputs.mode == 'initial' and inputs.task_input.task.id == '" + occurrence['id'] + "' }}"
            expected['steps'][0]['with']['model'] = occurrence['model']
            expected['steps'][0]['with']['agent']['definitions'] = {occurrence['selector']: occurrence['role']}
            if native['jobs'][occurrence['job']] != expected:
                raise ValueError('native control original initial template differs')
        assets['workflows/native.yml'] = (0o644, skill_installation._json(native))
    documents = {'workflows/native.yml': native, 'workflows/helper.yml': copy.deepcopy(graph['workflows/helper.yml']['document'])}
    if skill_installation._materialize(documents, recipe['deadline_operations'], {}) != set(documents):
        raise ValueError('native caller deadline recipe changed foreign documents')
    for name, document in documents.items():
        assets[name] = (0o644, skill_installation._json(document))
    return assets, components


def stage_native_controls(prepared, source_root, retained_root):
    """Stage internal requested-control source; no acceptance or execution grant.

    Public semantic admission remains HOLD. Only the original retained compiler
    consumes this inspection-only package, and its preclaim path always refuses.
    """
    if (set(prepared) != {'preflight', 'structural', 'semantic', 'prepared', 'prepared_digest'} or
            prepared['preflight'] != 'prepared' or prepared['structural'] != 'pending' or
            prepared['semantic'] is not None or
            admission.preparation_digest(prepared['prepared']) != prepared['prepared_digest']):
        raise ValueError('native controls require intact local preparation')
    record = prepared['prepared']
    if not any('agent' in task for task in record['tasks']):
        return None
    # Import the fixed consumer from this installation, never a caller module.
    import importlib.util
    consumer_path = Path(__file__).parent / 'workflows/dk-pr-fix/workflows/helpers/prfix/native_controls.py'
    # Its relative imports require the original helper package; no second codec.
    import sys
    name = '_cf_native_control_source'
    helper = consumer_path.parent
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, helper / '__init__.py',
                                                     submodule_search_locations=[str(helper)])
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    consumer = __import__(name + '.native_controls', fromlist=['native_controls'])
    source = Path(source_root)
    retained = Path(retained_root)
    if (not source.is_absolute() or not retained.is_absolute() or
            str(source) != os.path.normpath(str(source)) or str(retained) != os.path.normpath(str(retained))):
        raise ValueError('native control package paths must be canonical absolute paths')
    if source == retained or source in retained.parents or retained in source.parents:
        raise ValueError('native control package must be separate from its source')
    files = consumer._files(source)
    if len(files) > MAX_FILES or sum(len(b) for _, b in files.values()) > MAX_BYTES:
        raise ValueError('native control source exceeds staging bounds')
    dk_pr_fix.verify_installation(source)
    # Every admitted role must belong to this captured installation, even when
    # empty/model-only controls need no derived effort assets.
    if not isinstance(record['catalog'], dict) or set(record['catalog']) != set(dk_pr_fix.ROLES):
        raise ValueError('native control requires the original five roles')
    for role, path in dk_pr_fix.ROLES.items():
        content = files[path][1]
        if (record['catalog'][role] != {'root': dk_pr_fix.INSTALL_ROOT, 'path': path,
                'sha256': hashlib.sha256(content).hexdigest()} or len(content) > 1 << 20):
            raise ValueError('native control original role catalog differs')
        admission.role_definition(content, 'native control role.' + role)
    draft = _native_control_assets(record, files)
    assets = {} if draft is None else draft['assets']
    effort = {} if draft is None else {row['task']: row['native_control'] for row in draft['bindings']}
    occurrences = {row['task']: row['occurrence'] for row in skills.prepared_session_plan(record)['occurrences']}
    bindings = []
    for task in record['tasks']:
        if 'agent' not in task:
            continue
        requested = admission.native_agent(task['agent'], 'task.agent')
        role = task['definition']; path = dk_pr_fix.ROLES[role]
        if (task['kind'] != 'review' or task['writes'] is not False or
                record['adapters'][task['adapter']]['definition'] != role or
                record['catalog'][role]['sha256'] != hashlib.sha256(files[path][1]).hexdigest() or
                task['definition_sha256'] != record['catalog'][role]['sha256']):
            raise ValueError('native control original task/role differs')
        control = effort.get(task['id'])
        if control is None:
            base = record['catalog'][role]['sha256']
            control = {'version': 1, 'binding': admission.digest({'base_role': role, 'base_sha256': base,
                'requested': requested}), 'base_role': role, 'base_sha256': base, 'requested': requested,
                'selector': role, 'definition_path': path, 'definition_sha256': base}
        bindings.append({'task': task['id'], 'occurrence': occurrences[task['id']], 'adapter': task['adapter'],
                         'assignment_sha256': task['assignment_sha256'], 'native_control': control})
    assets, components = _native_model_assets(record, files, assets, bindings)
    manifest = {'schema_version': 2, 'kind': 'native_control_specialization', 'execution_authority': False,
        'prepared_digest': prepared['prepared_digest'],
        'source_closure_sha256': hashlib.sha256(files['closure.json'][1]).hexdigest(),
        'source_files': _records(files), 'assets': _records(assets),
        'draft': None if draft is None else draft['manifest'], 'bindings': bindings,
        'components': components, 'controlled_contract': None}
    contract = __import__(name + '.native_control_contract', fromlist=['native_control_contract'])
    if contract.PATH in files or contract.PATH in assets:
        raise ValueError('controlled source contract collides with original source')
    original = admission.load_json(files['skill-graph.json'][1])['workflows/native.yml']['document']
    native_raw = assets.get('workflows/native.yml', files['workflows/native.yml'])[1]
    contract_raw = contract.build(manifest, original, native_raw)
    assets[contract.PATH] = (0o644, contract_raw)
    manifest['controlled_contract'] = {'version': 1, 'path': contract.PATH,
                                       'sha256': hashlib.sha256(contract_raw).hexdigest()}
    manifest['assets'] = _records(assets)
    manifest['key'] = admission.digest(manifest)
    if len(admission.canonical(manifest)) > 1 << 20:
        raise ValueError('native control manifest bound exceeded')
    if any(name.startswith(consumer.ORIGINALS) or name == consumer.MANIFEST for name in files):
        raise ValueError('native control originals collide with source')
    changed = dict(files)
    for name in ('closure.json', 'workflows/native.yml', 'workflows/helper.yml'):
        changed[consumer.ORIGINALS + name] = files[name]
    changed.update(assets)
    changed[consumer.MANIFEST] = (0o644, admission.canonical(manifest))
    parent = safe_directory(retained / 'packages')
    destination = parent / manifest['key']; receipt = parent / (manifest['key'] + '.json')
    result = {'root': str(destination), 'manifest': manifest}
    with lock(parent / (manifest['key'] + '.lock')):
        if os.path.lexists(receipt):
            if read(receipt) != manifest or consumer.validate_package(destination) != manifest:
                raise ValueError('retained native control source differs')
            return result
        if os.path.lexists(destination):
            raise ValueError('unowned native control package')
        with _tree(changed, {}, parent) as temporary:
            if consumer._files(source) != files:
                raise ValueError('native control source changed during staging')
            if consumer.validate_package(temporary) != manifest:
                raise ValueError('staged native control source differs')
            write(receipt, manifest)
            os.rename(temporary, destination)
    return result
