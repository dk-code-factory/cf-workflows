"""Immutable graph specialization for engine-owned supplied-skill execution.

The checked-in YAML recipe defines all materialized orchestration. Only its
literal placeholders are expanded here. Parsed source templates are generated at development time, hash-bound to the verified
source closure, and need no YAML dependency at runtime. JSON is valid YAML for
the engine. This module never runs a workflow, controller or provider.
"""
import base64
import copy
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import tempfile

from . import admission, skills

TEMPLATE = 'skill-graph.json'
MANIFEST = 'specialization.json'
MATERIALIZATION = 'skill-specialization.yaml'


def _json(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode()


def _selected(raw):
    """Remove only the skill reference; the helper receives its occurrence binding separately."""
    if isinstance(raw, list):
        return [_selected(item) for item in raw]
    if not isinstance(raw, dict):
        return raw
    return {key: _selected(value) if key == 'reviewers' else value
            for key, value in raw.items() if key != 'skill' or 'task' not in raw}


def _lookup(values, name):
    value = values
    for part in name.split('.'):
        value = value[part]
    return value


def _literal(node, values):
    """Expand only data placeholders; templates contain no executable expressions."""
    if isinstance(node, dict):
        if set(node) == {'$value'}:
            return copy.deepcopy(_lookup(values, node['$value']))
        if set(node) == {'$each'}:
            spec = node['$each']
            return [_literal(spec['value'], {**values, spec['as']: item})
                    for item in _lookup(values, spec['source'])]
        if set(node) == {'$join'}:
            spec = node['$join']
            return spec['separator'].join(_literal(spec['items'], values))
        return {_literal(key, values): _literal(value, values) for key, value in node.items()}
    if isinstance(node, list):
        return [_literal(value, values) for value in node]
    if isinstance(node, str):
        def substitute(match):
            value = _lookup(values, match.group(1))
            if not isinstance(value, str):
                raise ValueError('materialization text placeholder requires a literal string')
            return value
        return re.sub(r'@@([A-Za-z_][A-Za-z0-9_.]*)@@', substitute, node)
    return node


def _materialize(documents, operations, values):
    """Apply checked-in declarative field substitutions; never define graph topology."""
    changed = set()
    for operation in operations:
        if 'for_each' in operation:
            for item in _lookup(values, operation['for_each']):
                changed.update(_materialize(documents, operation['operations'],
                                           {**values, operation['as']: item}))
            continue
        patch = _literal(operation, values)
        target = documents[patch['document']]
        for part in patch['path'][:-1]:
            target = target[part]
        key = patch['path'][-1]
        if patch['action'] == 'set':
            target[key] = patch['value']
        elif patch['action'] == 'append':
            target[key].append(patch['value'])
        else:
            raise ValueError('unsupported supplied-skill materialization action')
        changed.add(patch['document'])
    return changed


def _manifest(specialization):
    manifest = specialization['manifest']
    if (not isinstance(manifest, dict) or set(manifest) != {
            'schema_version', 'kind', 'source_closure', 'key', 'entry', 'bindings', 'source_files', 'assets'}
            or type(manifest.get('schema_version')) is not int or manifest['schema_version'] != 1
            or manifest.get('kind') != 'supplied_skill_specialization'):
        raise ValueError('unsupported supplied-skill specialization schema')
    return manifest


def _retain(receipt, key):
    """Persist the no-recapture guard even after interruption following rename."""
    from .dk_pr_fix import _atomic_write
    if os.path.lexists(receipt):
        if receipt.is_symlink() or not receipt.is_file() or receipt.read_text() != key:
            raise ValueError('original supplied-skill retained receipt differs')
    else:
        _atomic_write(receipt, key.encode())
    descriptor = os.open(receipt.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def prepare(admitted, install, namespace, roots, inputs, entry):
    """Return a content-addressed derived install plus its exact staged bytes; no writes."""
    from .dk_pr_fix import closure_digests, verify_installation
    source_digest = verify_installation(install)
    bindings = [item for item in skills.session_plan(admitted)['occurrences'] if item['skills']]
    if not bindings:
        return None
    install, namespace = Path(install), Path(namespace)
    source_files = closure_digests(install)
    assets, outputs, metadata, skill_inputs, captured = _materialization(
        bindings, admitted['snapshot']['resources']['skills'], admitted['snapshot']['adapters'],
        install, source_files, inputs, entry)
    assets.update(_capture(captured, roots))
    descriptor = (install / 'plugin.yaml').read_text()
    descriptor += '  - skill-inputs/\n  - ' + MANIFEST + '\n'
    assets['plugin.yaml'] = descriptor.encode()
    # The content key binds every source file, generated control and captured byte.
    key = admission.digest({'source': source_digest, 'admission': admitted['snapshot_digest'], 'entry': entry, 'inputs': outputs,
                            'assets': {path: hashlib.sha256(data).hexdigest() for path, data in assets.items()}})
    root = namespace / 'specializations' / key
    for name, relative in skill_inputs.items():
        outputs[name] = {'directory': str(root / relative)}
    manifest = {'schema_version': 1, 'kind': 'supplied_skill_specialization', 'source_closure': source_digest,
                'key': key, 'entry': entry, 'bindings': metadata,
                'source_files': source_files,
                'assets': {path: hashlib.sha256(data).hexdigest() for path, data in assets.items()}}
    return {'root': str(root), 'entry': entry, 'source_root': str(install.resolve()),
            'manifest': manifest, 'inputs': outputs,
            'assets': {path: base64.b64encode(data).decode() for path, data in assets.items()}}


def _capture(captured, roots):
    """Read only the resolved, digest-bound file set through admission's boundary."""
    assets, sizes = {}, {}
    for target, (skill, path, expected) in captured.items():
        root = Path(roots[skill['root']]).resolve()
        data = admission.read_file(root, skill['path'] + '/' + path, 'supplied skill ' + skill['id'])
        sizes[skill['id']] = sizes.get(skill['id'], 0) + len(data)
        if sizes[skill['id']] > 32 << 20:
            raise ValueError('supplied skill exceeds engine 32 MiB retained source bound')
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError('supplied skill source changed after admission: ' + path)
        assets[target] = data
    return assets


def _materialization(bindings, resolved, adapters, install, source_files, inputs, entry):
    """Expand the verified recipe; external skill roots are deliberately not opened."""
    templates = admission.load_json((install / TEMPLATE).read_bytes())
    for path, record in templates.items():
        if (source_files.get(path) != record['sha256'] or
                hashlib.sha256(admission.read_file(install, path, 'skill template')).hexdigest() != record['sha256']):
            raise ValueError('stale supplied-skill graph template: ' + path)
    documents = {path: copy.deepcopy(record['document']) for path, record in templates.items()}
    recipe = documents.pop(MATERIALIZATION)
    if (type(recipe.get('schema_version')) is not int or recipe['schema_version'] != 1
            or recipe.get('kind') != 'supplied_skill_materialization'):
        raise ValueError('unsupported supplied-skill materialization schema')
    captured = {}
    selected = []
    assets = {}
    metadata = {}
    skill_inputs = {}
    for binding in bindings:
        skill = resolved[binding['skills'][0]['id']]
        model = skill.get('model')
        if not model:
            raise ValueError('supplied skill ' + skill['id'] + ' needs an explicit pinned model')
        if skill['children'] and model != 'claude-sonnet-4-6':
            raise ValueError('supplied skill with a child requires model claude-sonnet-4-6')
        if binding['writes']:
            raise ValueError('shipped supplied-skill profiles support read-only tasks only')
        if adapters[binding['adapter']]['kind'] == admission.ALTERNATIVES_KIND:
            raise ValueError('supplied skills cannot replace the multi-session alternatives procedure')
        name = 'supplied_' + admission.digest(skill['id'])[:20]
        for path, expected in skill['files'].items():
            captured['skill-inputs/' + name + '/' + path] = (skill, path, expected)
        skill_inputs[name] = 'skill-inputs/' + name
        definition = _literal(recipe['role'], {'definition': binding['definition'], 'model': model})
        role_path = 'workflows/agents/' + name + '_' + admission.digest(binding['definition'])[:12] + '.yaml'
        role_bytes = ''.join(key + ': ' + json.dumps(value, ensure_ascii=False) + '\n'
                             for key, value in definition.items()).encode()
        assets[role_path] = role_bytes
        control = {**binding, 'model': model, 'input_name': name,
                   'definition_digest': hashlib.sha256(role_bytes).hexdigest()}
        control['binding'] = admission.digest(control)
        selected.append({'id': binding['occurrence'],
                         'job': 'initial_' + admission.digest(binding['occurrence'])[:20],
                         'definition': binding['definition'], 'role': role_path.removeprefix('workflows/'),
                         'binding': control['binding'], 'selection': {**binding['selection'], 'input': name}})
        metadata[binding['occurrence']] = {
            'binding': control['binding'], 'sha256': skill['sha256'], 'name': skill['name'],
            'definition_digest': control['definition_digest'],
        }
    # All branch topology, guards, dependencies, result maps and forwarding
    # paths are visible in the checked-in YAML. This is literal materialization.
    if entry not in {caller['document'] for caller in recipe['forwarding']}:
        raise ValueError('selected entry has no declared supplied-skill materialization')
    changed = _materialize(documents, recipe['operations'], {
        'occurrences': selected, 'inputs': [{'name': name} for name in skill_inputs],
        'forwarding': recipe['forwarding']})
    assets.update({path: _json(documents[path]) for path in changed})
    # Generated sources and provenance are explicit resources of the derived package.
    outputs = {key: _selected(value) if key in ('tasks', 'finalizers', 'reviewers') else value
               for key, value in inputs.items()}
    outputs['supplied_bindings'] = metadata
    return assets, outputs, metadata, skill_inputs, captured


def verify(specialization):
    """Verify retained original artifacts; never regenerate or reopen supplied sources."""
    from .dk_pr_fix import closure_digests, verify_installation
    root = Path(specialization['root'])
    if root.is_symlink() or not root.is_dir():
        raise ValueError('original supplied-skill specialization is unavailable')
    manifest = _manifest(specialization)
    if admission.load_json((root / MANIFEST).read_bytes()) != manifest:
        raise ValueError('original supplied-skill manifest differs')
    actual = closure_digests(root)
    actual.pop(MANIFEST, None)
    expected = {**manifest['source_files'], **manifest['assets']}
    if actual != expected:
        raise ValueError('original supplied-skill artifacts are unavailable or changed')
    return verify_installation(root)


def stage(specialization):
    """Stage once atomically; an existing original must verify exactly."""
    from .dk_pr_fix import verify_installation, write_closure
    root = Path(specialization['root'])
    receipt = root.parent / (root.name + '.retained')
    if root.parent.is_symlink() or receipt.is_symlink():
        raise ValueError('supplied-skill state must not traverse a symlink')
    _manifest(specialization)
    if os.path.lexists(root):
        result = verify(specialization)
        _retain(receipt, specialization['manifest']['key'])
        return result
    if receipt.exists():
        raise ValueError('original supplied-skill specialization is unavailable; restore its original artifacts')
    source = Path(specialization['source_root'])
    if verify_installation(source) != specialization['manifest']['source_closure']:
        raise ValueError('source installation changed before specialization staging')
    root.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if root.parent.is_symlink():
        raise ValueError('supplied-skill state must not traverse a symlink')
    temporary = Path(tempfile.mkdtemp(prefix='.specializing-', dir=root.parent))
    try:
        shutil.copytree(source, temporary, dirs_exist_ok=True)
        for directory, _, files in os.walk(temporary):
            Path(directory).chmod(0o700)
            for filename in files:
                target = Path(directory) / filename
                target.chmod(0o700 if target.stat().st_mode & 0o111 else 0o600)
        for path, raw in specialization['assets'].items():
            data = base64.b64decode(raw, validate=True)
            if hashlib.sha256(data).hexdigest() != specialization['manifest']['assets'][path]:
                raise ValueError('specialization asset differs from admitted digest')
            target = temporary / path
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            target.write_bytes(data)
            target.chmod(0o644)
        (temporary / MANIFEST).write_bytes(_json(specialization['manifest']))
        write_closure(temporary)
        try:
            temporary.rename(root)
        except OSError:
            if not root.is_dir():
                raise
        result = verify(specialization)
        _retain(receipt, specialization['manifest']['key'])
        return result
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)
