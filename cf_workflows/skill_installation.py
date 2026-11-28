"""Immutable graph specialization for engine-owned supplied-skill execution.

Only admitted literal controls differ from the installed YAML. The parsed
source templates are generated at development time, hash-bound to the verified
source closure, and need no YAML dependency at runtime. JSON is valid YAML for
the engine. This module never runs a workflow, controller or provider.
"""
import base64
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

from . import admission, skills

TEMPLATE = 'skill-graph.json'
MANIFEST = 'specialization.json'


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


def prepare(admitted, install, namespace, roots, inputs, entry):
    """Return a content-addressed derived install plus its exact staged bytes; no writes."""
    from .dk_pr_fix import closure_digests, verify_installation
    source_digest = verify_installation(install)
    bindings = [item for item in skills.session_plan(admitted)['occurrences'] if item['skills']]
    if not bindings:
        return None
    install, namespace = Path(install), Path(namespace)
    source_files = closure_digests(install)
    templates = admission.load_json((install / TEMPLATE).read_bytes())
    for path, record in templates.items():
        if source_files.get(path) != record['sha256']:
            raise ValueError('stale supplied-skill graph template: ' + path)
    documents = {path: copy.deepcopy(record['document']) for path, record in templates.items()}
    selected = {}
    assets = {}
    metadata = {}
    skill_inputs = {}
    resolved = admitted['snapshot']['resources']['skills']
    for binding in bindings:
        skill = resolved[binding['skills'][0]['id']]
        model = skill.get('model')
        if not model:
            raise ValueError('supplied skill ' + skill['id'] + ' needs an explicit pinned model')
        if skill['children'] and model != 'claude-sonnet-4-6':
            raise ValueError('supplied skill with a child requires model claude-sonnet-4-6')
        if binding['writes']:
            raise ValueError('shipped supplied-skill profiles support read-only tasks only')
        if admitted['snapshot']['adapters'][binding['adapter']]['kind'] == admission.ALTERNATIVES_KIND:
            raise ValueError('supplied skills cannot replace the multi-session alternatives procedure')
        name = 'supplied_' + admission.digest(skill['id'])[:20]
        source = Path(roots[skill['root']]) / skill['path']
        captured_bytes = 0
        for path, expected in skill['files'].items():
            candidate = source / path
            # Repeat admission's no-link boundary while taking the exact bytes to stage.
            if candidate.is_symlink() or any(p.is_symlink() for p in candidate.parents if p != source.parent):
                raise ValueError('supplied skill source traverses a symlink')
            data = admission.read_file(source, path, 'supplied skill ' + skill['id'])
            captured_bytes += len(data)
            # Agent Workflow helper_assets.go/skill.go bounds each captured skill at 32 MiB.
            if captured_bytes > 32 << 20:
                raise ValueError('supplied skill exceeds engine 32 MiB retained source bound')
            if hashlib.sha256(data).hexdigest() != expected:
                raise ValueError('supplied skill source changed after admission: ' + path)
            assets['skill-inputs/' + name + '/' + path] = data
        skill_inputs[name] = 'skill-inputs/' + name
        # The selected definition has the role's reporting boundary, without
        # unsupported effort overrides or a blanket child prohibition.
        definition = {
            'name': 'supplied-' + binding['definition'],
            'description': 'Perform one admitted supplied-skill task occurrence.',
            'instructions': ('Perform this occurrence using only its admitted supplied skill. '
                             'Follow the exact task assignment and report contract. Never publish, commit, '
                             'launch provider processes or coordinate workflow stages. Use child agents only '
                             'under the engine-admitted declaration. Preserve original finding and source IDs.'),
            'model': model,
        }
        role_path = 'workflows/agents/' + name + '_' + admission.digest(binding['definition'])[:12] + '.yaml'
        role_bytes = ''.join(key + ': ' + json.dumps(value, ensure_ascii=False) + '\n'
                             for key, value in definition.items()).encode()
        assets[role_path] = role_bytes
        control = {**binding, 'model': model, 'input_name': name,
                   'definition_digest': hashlib.sha256(role_bytes).hexdigest()}
        control['binding'] = admission.digest(control)
        selected[binding['occurrence']] = (name, control, role_path)
        metadata[binding['occurrence']] = {
            'binding': control['binding'], 'sha256': skill['sha256'], 'name': skill['name'],
            'definition_digest': control['definition_digest'],
        }
    native = documents['workflows/native.yml']
    initial = native['jobs']['initial']
    checks = ['inputs.task_input.task.id != ' + repr(ident) for ident in selected]
    initial['if'] = "${{ inputs.mode == 'initial' and " + ' and '.join(checks) + ' }}'
    result_map = native['jobs']['accept']['steps'][0]['with']['payload']['results']
    for ident, (name, binding, role_path) in selected.items():
        job_name = 'initial_' + admission.digest(ident)[:20]
        branch = copy.deepcopy(initial)
        branch['if'] = "${{ inputs.mode == 'initial' and inputs.task_input.task.id == '" + ident + "' }}"
        step = branch['steps'][0]['with']
        step['agent']['definitions'] = {binding['definition']: role_path.removeprefix('workflows/')}
        step['skill'] = {**binding['selection'], 'input': name}
        branch['outputs']['skill_binding'] = binding['binding']
        native['jobs'][job_name] = branch
        native['jobs']['accept']['needs'].append(job_name)
        result_map[job_name] = {'status': '${{ needs.' + job_name + '.status }}',
                                'output': '${{ needs.' + job_name + '.outputs }}'}
        native['jobs']['accept']['if'] = native['jobs']['accept']['if'][:-3] + (
            " and needs." + job_name + ".status != 'failed' and needs." + job_name + ".status != 'needs_attention' }}")
    # Propagate literal input names along every reusable call that can reach native.yml.
    reaches = {'workflows/native.yml'}
    while True:
        more = {path for path, document in documents.items()
                if any(job.get('uses') in reaches for job in document.get('jobs', {}).values())}
        if more <= reaches:
            break
        reaches |= more
    if entry not in reaches:
        raise ValueError('selected entry has no native occurrence path')
    for path in reaches:
        document = documents[path]
        call = document['on']['workflow_call']
        for name in skill_inputs:
            call.setdefault('inputs', {})[name] = {'type': 'skill', 'required': True}
        call['inputs']['supplied_bindings'] = {'type': 'object', 'required': True}
        for job in document['jobs'].values():
            if job.get('uses') in reaches:
                job.setdefault('with', {}).update({name: '${{ inputs.' + name + ' }}' for name in skill_inputs})
                job['with']['supplied_bindings'] = '${{ inputs.supplied_bindings }}'
        if path == 'workflows/main.yml':
            document['jobs']['prepare']['with']['payload']['controls']['supplied_bindings'] = '${{ inputs.supplied_bindings }}'
        assets[path] = _json(document)
    # Generated sources and provenance are explicit resources of the derived package.
    descriptor = (install / 'plugin.yaml').read_text()
    descriptor += '  - skill-inputs/\n  - ' + MANIFEST + '\n'
    assets['plugin.yaml'] = descriptor.encode()
    outputs = {key: _selected(value) if key in ('tasks', 'finalizers', 'reviewers') else value
               for key, value in inputs.items()}
    outputs['supplied_bindings'] = metadata
    # The content key binds every source file, generated control and captured byte.
    key = admission.digest({'source': source_digest, 'admission': admitted['snapshot_digest'], 'entry': entry, 'inputs': outputs,
                            'assets': {path: hashlib.sha256(data).hexdigest() for path, data in assets.items()}})
    root = namespace / 'specializations' / key
    for name, relative in skill_inputs.items():
        outputs[name] = {'directory': str(root / relative)}
    manifest = {'kind': 'supplied_skill_specialization', 'source_closure': source_digest,
                'key': key, 'entry': entry, 'bindings': metadata,
                'source_files': source_files,
                'assets': {path: hashlib.sha256(data).hexdigest() for path, data in assets.items()}}
    return {'root': str(root), 'entry': entry, 'source_root': str(install.resolve()),
            'manifest': manifest, 'inputs': outputs,
            'assets': {path: base64.b64encode(data).decode() for path, data in assets.items()}}


def verify(specialization):
    """Verify retained original artifacts; never regenerate or reopen supplied sources."""
    from .dk_pr_fix import closure_digests, verify_installation
    root = Path(specialization['root'])
    if root.is_symlink() or not root.is_dir():
        raise ValueError('original supplied-skill specialization is unavailable')
    manifest = specialization['manifest']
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
    if os.path.lexists(root):
        return verify(specialization)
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
        receipt.write_text(specialization['manifest']['key'])
        return result
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)
