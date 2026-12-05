"""Closed internal effort-source projection; controlled execution always holds.

A staged definition is requested configuration, never observed native behavior.
No public route, claim, reservation, reuse or acceptance is authorized here.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import stat

from .core import canonical, digest

PACKAGE = Path(__file__).absolute().parents[3]
MANIFEST = 'native-controls.json'
ORIGINALS = '.native-control-originals/'
ROLES = ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')
EFFORTS = ('none', 'minimal', 'low', 'medium', 'high', 'xhigh')
FIELDS = {'version', 'binding', 'base_role', 'base_sha256', 'requested', 'selector',
          'definition_path', 'definition_sha256'}


def require(value, message='native control projection differs'):
    if not value:
        raise ValueError(message)


def agent(raw):
    require(type(raw) is dict and not set(raw) - {'model', 'reasoning_effort'}, 'invalid task.agent')
    for key, value in raw.items():
        require(type(value) is str and value.strip() == value and value and
                not any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in value), 'invalid task.agent.' + key)
        if key == 'model':
            require(len(value.encode('utf-8')) <= 512 and '${' not in value and '{{' not in value, 'invalid task.agent.model')
        else:
            require(value in (*EFFORTS, 'max', 'ultra'), 'invalid task.agent.reasoning_effort')
    return copy.deepcopy(raw)


def _signature(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid,
            info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _files(root):
    """Capture only this closed mounted package with held no-follow ancestry."""
    root = Path(root)
    require(root.is_absolute() and str(root) == os.path.normpath(str(root)))
    held = [(os.open('/', os.O_RDONLY | os.O_DIRECTORY), None, None)]
    associations = []
    files, total = {}, [0]
    try:
        for part in root.parts[1:]:
            parent = held[-1][0]
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            info = os.fstat(child)
            held.append((child, parent, part)); associations.append((child, parent, part, _signature(info)))

        def walk(directory, prefix):
            before = _signature(os.fstat(directory))
            require(os.fstat(directory).st_uid == os.getuid(), 'foreign native control package owner')
            for name in sorted(os.listdir(directory)):
                require(name not in ('', '.', '..') and '/' not in name)
                relative = prefix + name
                info = os.stat(name, dir_fd=directory, follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                    try:
                        original = _signature(os.fstat(fd)); require(original == _signature(info))
                        walk(fd, relative + '/')
                        require(_signature(os.fstat(fd)) == original and
                                _signature(os.stat(name, dir_fd=directory, follow_symlinks=False)) == original,
                                'native control directory association changed')
                    finally:
                        os.close(fd)
                else:
                    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.getuid() and
                            len(files) < 8192 and info.st_size <= (64 << 20), 'invalid native control package file')
                    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
                    try:
                        original = _signature(os.fstat(fd)); require(original == _signature(info))
                        total[0] += info.st_size; require(total[0] <= 64 << 20, 'native control byte bound exceeded')
                        with os.fdopen(fd, 'rb', closefd=False) as stream:
                            content = stream.read(info.st_size + 1)
                        require(len(content) == info.st_size and _signature(os.fstat(fd)) == original and
                                _signature(os.stat(name, dir_fd=directory, follow_symlinks=False)) == original,
                                'native control file association changed')
                        files[relative] = (stat.S_IMODE(info.st_mode), content)
                    finally:
                        os.close(fd)
            require(_signature(os.fstat(directory)) == before, 'native control package changed during capture')
        walk(held[-1][0], '')
        for fd, parent, name, original in associations:
            # Ancestors outside this owned package can gain unrelated siblings.
            # Bind their identity/type/owner; the package itself retains all
            # change metadata so a transient package-directory replacement holds.
            limit = None if fd == held[-1][0] else 5
            require(_signature(os.fstat(fd))[:limit] == original[:limit] and
                    _signature(os.stat(name, dir_fd=parent, follow_symlinks=False))[:limit] == original[:limit],
                    'native control ancestor association changed')
        return files
    except OSError as error:
        raise ValueError('native control source unavailable') from error
    finally:
        for fd, _, _ in reversed(held):
            os.close(fd)


def records(files):
    return {name: {'mode': mode, 'sha256': hashlib.sha256(raw).hexdigest()}
            for name, (mode, raw) in files.items()}


def _json(raw):
    require(type(raw) is bytes and len(raw) <= 1 << 20, 'native control manifest bound exceeded')
    def pairs(items):
        value = {}
        for key, item in items:
            require(key not in value, 'duplicate native control field'); value[key] = item
        return value
    return json.loads(raw.decode('utf-8'), object_pairs_hook=pairs,
                      parse_constant=lambda _: require(False))


def _validate_v1(root=PACKAGE):
    """Verify current retained bytes, never recreate or query original authority."""
    try:
        files = _files(root)
        manifest = _json(files[MANIFEST][1])
        require(type(manifest) is dict and set(manifest) == {'schema_version', 'kind', 'execution_authority',
            'prepared_digest', 'source_closure_sha256', 'source_files', 'assets', 'draft', 'bindings', 'key'})
        require(type(manifest['schema_version']) is int and manifest['schema_version'] == 1 and
                manifest['kind'] == 'native_control_specialization' and manifest['execution_authority'] is False)
        require(manifest['key'] == digest({k: v for k, v in manifest.items() if k != 'key'}))
        for key in ('prepared_digest', 'source_closure_sha256'):
            require(type(manifest[key]) is str and re.fullmatch('[0-9a-f]{64}', manifest[key]))
        source = {name: files[ORIGINALS + name.split('/')[-1]] if name in ('closure.json', 'workflows/native.yml')
                  else files[name] for name in manifest['source_files']}
        require(records(source) == manifest['source_files'])
        require(hashlib.sha256(source['closure.json'][1]).hexdigest() == manifest['source_closure_sha256'])
        closure = _json(source['closure.json'][1])
        require(closure['files'] == {n: hashlib.sha256(b).hexdigest() for n, (_, b) in source.items()
                                     if n != 'closure.json'}, 'original native control closure differs')
        graph = _json(source['skill-graph.json'][1])
        native = copy.deepcopy(graph['workflows/native.yml']['document'])
        require(graph['workflows/native.yml']['sha256'] == hashlib.sha256(source['workflows/native.yml'][1]).hexdigest())
        definitions = native['jobs']['initial']['steps'][0]['with']['agent']['definitions']
        require(definitions == {r: 'agents/' + r + '.yaml' for r in ROLES})
        expected_assets, draft_bindings, tasks, occurrences = {}, [], set(), set()
        bindings = manifest['bindings']
        require(type(bindings) is list and 0 < len(bindings) <= 40)
        for row in bindings:
            require(type(row) is dict and set(row) == {'task', 'occurrence', 'adapter', 'assignment_sha256', 'native_control'})
            require(type(row['task']) is str and row['task'] not in tasks and
                    type(row['occurrence']) is str and re.fullmatch('task_[0-9a-f]{24}', row['occurrence']) and
                    row['occurrence'] not in occurrences)
            tasks.add(row['task']); occurrences.add(row['occurrence'])
            control = row['native_control']; require(type(control) is dict and set(control) == FIELDS)
            requested = agent(control['requested']); role = control['base_role']
            require(role in ROLES and type(control['version']) is int and control['version'] == 1)
            base_path = 'workflows/agents/' + role + '.yaml'; base = source[base_path][1]
            require(len(base) <= 1 << 20 and control['base_sha256'] == hashlib.sha256(base).hexdigest())
            full = digest({'base_role': role, 'base_sha256': control['base_sha256'], 'requested': requested})
            require(control['binding'] == full)
            derived = base
            if 'reasoning_effort' in requested:
                require(requested['reasoning_effort'] in EFFORTS, 'unsupported effort definition')
                lines = base.splitlines(keepends=True)
                replacement = ('reasoning-effort: ' + json.dumps(requested['reasoning_effort']) + '\n').encode()
                indexes = [i for i, line in enumerate(lines) if line.startswith(b'reasoning-effort: ')]
                if indexes: lines[indexes[0]] = replacement
                else: lines.append(replacement)
                derived = b''.join(lines)
            require(len(derived) <= 1 << 20)
            selector = role if derived == base else 'controlled_' + full[:20]
            path = base_path if derived == base else 'workflows/agents/' + selector + '.yaml'
            require(control['selector'] == selector and control['definition_path'] == path and
                    control['definition_sha256'] == hashlib.sha256(derived).hexdigest())
            if derived != base:
                require(path not in source and (path not in expected_assets or expected_assets[path] == (0o644, derived)))
                expected_assets[path] = (0o644, derived); definitions[selector] = 'agents/' + selector + '.yaml'
            if 'reasoning_effort' in requested:
                draft_bindings.append({'task': row['task'], 'native_control': control})
        if expected_assets:
            expected_assets['workflows/native.yml'] = (0o644, (json.dumps(native, ensure_ascii=False, indent=2) + '\n').encode())
        require(records(expected_assets) == manifest['assets'])
        for name, entry in expected_assets.items(): require(files[name] == entry)
        draft = manifest['draft']
        if draft_bindings:
            require(type(draft) is dict and set(draft) == {'schema_version', 'kind', 'execution_authority',
                'prepared_digest', 'source_files', 'assets', 'bindings', 'key'})
            require(draft['schema_version'] == 1 and type(draft['schema_version']) is int and
                    draft['kind'] == manifest['kind'] and draft['execution_authority'] is False and
                    draft['prepared_digest'] == manifest['prepared_digest'] and
                    draft['source_files'] == manifest['source_files'] and draft['assets'] == manifest['assets'] and
                    draft['bindings'] == draft_bindings and draft['key'] == digest({k: v for k, v in draft.items() if k != 'key'}))
        else:
            require(draft is None and not expected_assets)
        expected = set(source) | set(expected_assets) | {MANIFEST, ORIGINALS + 'closure.json', ORIGINALS + 'native.yml'}
        require(set(files) == expected, 'foreign native control package file')
        for name, value in source.items():
            if name != 'closure.json' and name not in expected_assets: require(files[name] == value)
        require(files['closure.json'][0] == source['closure.json'][0] and files[MANIFEST][0] == 0o644)
        final_closure = _json(files['closure.json'][1])
        require(final_closure['files'] == {n: hashlib.sha256(b).hexdigest() for n, (_, b) in files.items()
                                          if n != 'closure.json'}, 'current native control closure differs')
        return manifest
    except (KeyError, TypeError, UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError('invalid native control projection') from error


def project(task, requested, root=PACKAGE, *, base_assignment=None):
    return _project_task(task, requested, validate_package(root), base_assignment=base_assignment)


def _project_task(task, requested, manifest, *, base_assignment=None):
    """Project only an already reconstructed manifest; creates no authority."""
    requested = agent(requested)
    matches = [row for row in manifest['bindings'] if row['occurrence'] == task['id']]
    require(len(matches) == 1, 'native control occurrence differs')
    row = matches[0]; control = row['native_control']
    from .prepare import TASK_ALIASES
    require(task['kind'] == 'review' and task['writes'] is False and
            TASK_ALIASES.get(task['skill'], task['skill']) == row['adapter'] and
            task['definition'] == control['base_role'] and task['definition_digest'] == control['base_sha256'] and
            requested == control['requested'] and
            (base_assignment is None or hashlib.sha256(base_assignment.encode()).hexdigest() == row['assignment_sha256']),
            'native control task/source binding differs')
    return {**copy.deepcopy(control), 'manifest': manifest['key'], 'task': row['task'],
            'assignment_sha256': hashlib.sha256(task['assignment'].encode()).hexdigest()}


def inspection_only(root=PACKAGE):
    """Fixed mounted coordinates survive removal of mutable task markers.

    The retained-original directory also prevents a missing manifest from
    silently converting this inspection-only package into an ordinary one.
    """
    root = Path(root)
    if not (os.path.lexists(root / MANIFEST) or os.path.lexists(root / ORIGINALS)):
        return False
    validate_package(root)
    return True


def validate_task(task, root=PACKAGE):
    return _validate_task_manifest(task, validate_package(root))


def _validate_task_manifest(task, manifest):
    require('agent' in task and 'native_control' in task, 'native control marker is missing')
    require(task['native_control'] == _project_task(task, task['agent'], manifest), 'native control task marker differs')
    return task['native_control']


def _associate_call(plan, task, assignment, call, inputs):
    """Compare original producer values only; authenticate no capture or history.

    Legacy keeps the complete original procedure context. Only the existing
    strict renderer owns its declared internal metadata projection.
    """
    from . import initial_candidate, runtime_controls
    from .core import ARTIFACT
    try:
        require(all(type(value) is dict for value in (plan, task, assignment, call, inputs)))
        runtime_controls.go_json(assignment)
        runtime_controls.go_json(call)
        require(set(call) == {'plan', 'claim', 'mode', 'definition', 'agent', 'prompt',
                              'task_input', 'round', 'publication', 'turns'})
        require(initial_candidate.FIELDS <= set(assignment))
        matches = [row for row in plan['tasks'] if row['id'] == task['id']]
        require(len(matches) == 1 and canonical(matches[0]) == canonical(task) and
                canonical(assignment['task']) == canonical(task), 'original complete task differs')
        require(inputs['task'] == task['id'] and type(inputs['plan']) is str and
                ARTIFACT.fullmatch(inputs['plan']) and call['plan'] == inputs['plan'] and
                inputs['plan'] == 'artifacts/' + digest(plan) + '.json', 'original plan reference differs')
        require(type(call['mode']) is str and call['mode'] == 'initial' and
                type(call['agent']) is str and call['agent'] == '' and
                type(call['round']) is int and call['round'] == 0 and
                type(call['publication']) is str and
                call['publication'] == inputs.get('publication', ''))
        require(type(call['claim']) is str and bool(call['claim']) and call['claim'] == assignment['claim'])
        require(type(assignment['invocation']) is int and assignment['invocation'] >= 0)
        require(all(type(value) is int and value > 0 for value in
                    (call['turns'], inputs['turns'], plan['turns'])) and
                call['turns'] == inputs['turns'] == plan['turns'])
        for field, expected in (('format', plan['format']), ('instructions', plan['instructions']),
                                ('settings', plan.get('settings', {})),
                                ('authorization', plan.get('authorizations', {}))):
            require(canonical(assignment[field]) == canonical(expected), 'original assignment plan differs')
        require(type(call['prompt']) is str and call['prompt'] == initial_candidate.original_prompt(task)
                and call['definition'] == task['definition'], 'original native prompt or definition differs')
        require(type(call['task_input']) is dict and
                len(call['prompt'].encode('utf-8')) + len(canonical(call['task_input'])) <= 900 << 10,
                'assignment exceeds native prompt allowance')
        contract = initial_candidate.validate_plan(plan)
        if contract == initial_candidate.CONTRACT:
            require(initial_candidate.supports(plan, task, inputs), 'unsupported strict original context')
            rendered = initial_candidate.render(assignment, turns=plan['turns'])
            require(rendered is not None and rendered['definition'] == call['definition'] and
                    rendered['turns'] == call['turns'] and rendered['prompt'] == call['prompt'])
            expected = rendered['task_input']
        else:
            expected = assignment
        require(canonical(call['task_input']) == canonical(expected), 'original complete native input differs')
        return contract
    except (KeyError, TypeError, AttributeError, UnicodeError, RecursionError, OverflowError) as error:
        raise ValueError('invalid original native call association') from error


def project_call(plan, task, original_assignment, original_call, *, original_inputs, root=PACKAGE):
    """Project requested source only; the application preclaim HOLD stays exact.

    All original producer arguments remain necessary; this pure association is
    neither a current candidate inspector nor selected-skill admission.
    """
    return _project_call_manifest(plan, task, original_assignment, original_call,
                                  original_inputs, validate_package(root))


def _project_call_manifest(plan, task, original_assignment, original_call, original_inputs, manifest):
    """Same complete call association for an already reconstructed source map."""
    try:
        control = _validate_task_manifest(task, manifest)
        require('supplied_skill' not in task, 'selected native control inspection remains HOLD')
        contract = _associate_call(plan, task, original_assignment, original_call, original_inputs)
        delivery = copy.deepcopy(original_call)
        delivery['definition'] = control['selector']
        model = control['requested'].get('model')
        if manifest['schema_version'] == 2:
            expected = {'occurrence': task['id'], 'workflow': 'workflows/native.yml',
                        'job': 'initial_' + digest(task['id'])[:20] if model is not None else 'initial',
                        'step': 1, 'model': model}
            require([row for row in manifest['components'] if row['occurrence'] == task['id']] == [expected],
                    'native control call component differs')
        return {'version': 1, 'kind': 'cf-native-call-projection-v1', 'execution_authority': 'none',
                'manifest': control['manifest'], 'binding': control['binding'], 'task': task['id'],
                'base_role': control['base_role'], 'base_sha256': control['base_sha256'],
                'definition_path': control['definition_path'],
                'definition_sha256': control['definition_sha256'],
                'original_call': copy.deepcopy(original_call), 'delivery_call': delivery,
                'requested_model': model,
                'prospective_component': {'workflow': 'workflows/native.yml',
                    'job': 'initial_' + digest(task['id'])[:20] if model is not None else 'initial', 'step': 1},
                'original_assignment_sha256': digest(original_assignment), 'assignment_contract': contract}
    except (KeyError, TypeError, AttributeError, UnicodeError, RecursionError, OverflowError) as error:
        raise ValueError('invalid native control call projection') from error



def _validate_v2(files):
    """Independently reconstruct the complete allowed source graph overlay."""
    manifest = _json(files[MANIFEST][1])
    require(type(manifest) is dict and set(manifest) == {'schema_version', 'kind', 'execution_authority',
        'prepared_digest', 'source_closure_sha256', 'source_files', 'assets', 'draft', 'bindings',
        'components', 'controlled_contract', 'key'})
    require(type(manifest['schema_version']) is int and manifest['schema_version'] == 2 and
            manifest['kind'] == 'native_control_specialization' and manifest['execution_authority'] is False)
    require(manifest['key'] == digest({k: v for k, v in manifest.items() if k != 'key'}))
    for key in ('prepared_digest', 'source_closure_sha256'):
        require(type(manifest[key]) is str and re.fullmatch('[0-9a-f]{64}', manifest[key]))
    originals = {'closure.json', 'workflows/native.yml'}
    if 'workflows/helper.yml' in manifest['assets']:
        originals.add('workflows/helper.yml')
    source = {name: files[ORIGINALS + name] if name in originals
              else files[name] for name in manifest['source_files']}
    require(not any(name == MANIFEST or name.startswith(ORIGINALS) for name in source))
    require(records(source) == manifest['source_files'])
    require(hashlib.sha256(source['closure.json'][1]).hexdigest() == manifest['source_closure_sha256'])
    closure = _json(source['closure.json'][1])
    require(closure['files'] == {n: hashlib.sha256(b).hexdigest() for n, (_, b) in source.items()
                                 if n != 'closure.json'}, 'original native control closure differs')
    graph = _json(source['skill-graph.json'][1])
    for name in ('workflows/native.yml', 'native-control-specialization.yaml'):
        require(set(graph[name]) == {'sha256', 'document'} and
                graph[name]['sha256'] == hashlib.sha256(source[name][1]).hexdigest())
    recipe = graph['native-control-specialization.yaml']['document']
    require(type(recipe) is dict and set(recipe) in ({'schema_version', 'kind', 'effort_operations', 'model_operations'},
            {'schema_version', 'kind', 'effort_operations', 'model_operations', 'deadline_operations'}) and
            type(recipe['schema_version']) is int and recipe['schema_version'] == 2 and
            recipe['kind'] == 'native_control_materialization')
    # The runtime reconstructs graph semantics below and never executes recipe
    # operations or trusts the producer's generated document.
    original = graph['workflows/native.yml']['document']
    _check_recipe_v2(recipe, original)
    native = copy.deepcopy(original)
    definitions = native['jobs']['initial']['steps'][0]['with']['agent']['definitions']
    require(definitions == {r: 'agents/' + r + '.yaml' for r in ROLES})
    expected_assets, draft_bindings, components = {}, [], []
    tasks, occurrences, aliases, hashes = set(), set(), {}, {}
    bindings = manifest['bindings']
    require(type(bindings) is list and 0 < len(bindings) <= 40)
    for row in bindings:
        require(type(row) is dict and set(row) == {'task', 'occurrence', 'adapter', 'assignment_sha256', 'native_control'})
        require(type(row['task']) is str and row['task'] and row['task'] not in tasks and
                type(row['occurrence']) is str and re.fullmatch('task_[0-9a-f]{24}', row['occurrence']) and
                row['occurrence'] not in occurrences and type(row['adapter']) is str and
                type(row['assignment_sha256']) is str and re.fullmatch('[0-9a-f]{64}', row['assignment_sha256']))
        tasks.add(row['task']); occurrences.add(row['occurrence'])
        control = row['native_control']; require(type(control) is dict and set(control) == FIELDS)
        requested = agent(control['requested']); role = control['base_role']
        require(role in ROLES and type(control['version']) is int and control['version'] == 1)
        base_path = 'workflows/agents/' + role + '.yaml'; base = source[base_path][1]
        require(len(base) <= 1 << 20 and control['base_sha256'] == hashlib.sha256(base).hexdigest())
        full = digest({'base_role': role, 'base_sha256': control['base_sha256'], 'requested': requested})
        require(control['binding'] == full)
        derived = base
        if 'reasoning_effort' in requested:
            require(requested['reasoning_effort'] in EFFORTS, 'unsupported effort definition')
            lines = base.splitlines(keepends=True)
            replacement = ('reasoning-effort: ' + json.dumps(requested['reasoning_effort']) + '\n').encode()
            indexes = [i for i, line in enumerate(lines) if line.startswith(b'reasoning-effort: ')]
            if indexes: lines[indexes[0]] = replacement
            else: lines.append(replacement)
            derived = b''.join(lines)
        require(len(derived) <= 1 << 20)
        selector = role if derived == base else 'controlled_' + full[:20]
        path = base_path if derived == base else 'workflows/agents/' + selector + '.yaml'
        require(control['selector'] == selector and control['definition_path'] == path and
                control['definition_sha256'] == hashlib.sha256(derived).hexdigest())
        if derived != base:
            require(selector not in aliases or aliases[selector] == full, 'native control alias collision')
            aliases[selector] = full
            require(path not in source and (path not in expected_assets or expected_assets[path] == (0o644, derived)))
            expected_assets[path] = (0o644, derived); definitions[selector] = 'agents/' + selector + '.yaml'
        if 'reasoning_effort' in requested:
            draft_bindings.append({'task': row['task'], 'native_control': control})
        model = requested.get('model')
        job = 'initial'
        if model is not None:
            full_job = digest(row['occurrence'])
            require(full_job not in hashes or hashes[full_job] == row['occurrence'])
            hashes[full_job] = row['occurrence']
            job = 'initial_' + full_job[:20]
        components.append({'occurrence': row['occurrence'], 'workflow': 'workflows/native.yml',
                           'job': job, 'step': 1, 'model': model})
    effort_assets = dict(expected_assets)
    if effort_assets:
        effort_assets['workflows/native.yml'] = (0o644, (json.dumps(native, ensure_ascii=False, indent=2) + '\n').encode())
    draft = manifest['draft']
    if draft_bindings:
        expected_draft = {'schema_version': 1, 'kind': manifest['kind'], 'execution_authority': False,
                         'prepared_digest': manifest['prepared_digest'], 'source_files': manifest['source_files'],
                         'assets': records(effort_assets), 'bindings': draft_bindings}
        expected_draft['key'] = digest(expected_draft)
        require(canonical(draft) == canonical(expected_draft), 'native control intermediate effort draft differs')
    else:
        require(draft is None and not effort_assets)
    require(canonical(manifest['components']) == canonical(components), 'native control component coordinates differ')
    models = [(row, component) for row, component in zip(bindings, components) if component['model'] is not None]
    if models:
        exclusions = ["inputs.task_input.task.id != '" + row['occurrence'] + "'" for row, _ in models]
        native['jobs']['initial']['if'] = "${{ inputs.mode == 'initial' and " + ' and '.join(exclusions) + ' }}'
        for row, component in models:
            job = component['job']; control = row['native_control']
            require(job not in native['jobs'], 'native control model job collision')
            new = copy.deepcopy(original['jobs']['initial'])
            new['if'] = "${{ inputs.mode == 'initial' and inputs.task_input.task.id == '" + row['occurrence'] + "' }}"
            new['steps'][0]['with']['model'] = component['model']
            new['steps'][0]['with']['agent']['definitions'] = {
                control['selector']: control['definition_path'].removeprefix('workflows/')}
            native['jobs'][job] = new
            native['jobs']['accept']['needs'].append(job)
            native['jobs']['accept']['steps'][0]['with']['payload']['results'][job] = {
                'status': '${{ needs.' + job + '.status }}', 'output': '${{ needs.' + job + '.outputs }}'}
        extra = ''.join(" and needs." + component['job'] + ".status != 'failed' and needs." + component['job'] +
                        ".status != 'needs_attention'" for _, component in models)
        native['jobs']['accept']['if'] = ("${{ needs.initial.status != 'failed' and needs.initial.status != 'needs_attention' and "
            "needs.retry.status != 'failed' and needs.retry.status != 'needs_attention' and "
            "needs.checklist.status != 'failed' and needs.checklist.status != 'needs_attention'" + extra + ' }}')
    deadline = 'deadline_operations' in recipe
    if deadline:
        helper = graph['workflows/helper.yml']
        require(helper['sha256'] == hashlib.sha256(source['workflows/helper.yml'][1]).hexdigest())
        helper_document = copy.deepcopy(helper['document'])
        require(helper_document['jobs']['action']['steps'][0]['protocol'] == 'action-v1' and
                native['step-definitions']['retained-helper']['step']['protocol'] == 'action-v1')
        helper_document['jobs']['action']['steps'][0]['caller-deadline'] = 'original-context-v1'
        native['step-definitions']['retained-helper']['step']['caller-deadline'] = 'original-context-v1'
        expected_assets['workflows/helper.yml'] = (0o644, (json.dumps(helper_document, ensure_ascii=False, indent=2) + '\n').encode())
    if expected_assets or models:
        expected_assets['workflows/native.yml'] = (0o644, (json.dumps(native, ensure_ascii=False, indent=2) + '\n').encode())
    descriptor = manifest['controlled_contract']
    if descriptor is not None:
        from . import native_control_contract as contract
        require(type(descriptor) is dict and set(descriptor) == {'version', 'path', 'sha256'} and
                type(descriptor['version']) is int and descriptor['version'] == 1 and descriptor['path'] == contract.PATH and
                contract.PATH not in source, 'invalid controlled source contract descriptor')
        native_raw = expected_assets.get('workflows/native.yml', source['workflows/native.yml'])[1]
        contract_raw = contract.build(manifest, original, native_raw)
        require(descriptor['sha256'] == hashlib.sha256(contract_raw).hexdigest())
        expected_assets[contract.PATH] = (0o644, contract_raw)
    require(records(expected_assets) == manifest['assets'])
    for name, entry in expected_assets.items(): require(files[name] == entry, 'native control reconstructed graph differs')
    expected = set(source) | set(expected_assets) | {MANIFEST, ORIGINALS + 'closure.json', ORIGINALS + 'workflows/native.yml'}
    if deadline:
        expected.add(ORIGINALS + 'workflows/helper.yml')
    require(set(files) == expected, 'foreign native control package file')
    for name, value in source.items():
        if name != 'closure.json' and name not in expected_assets: require(files[name] == value)
    require(files['closure.json'][0] == source['closure.json'][0] and files[MANIFEST][0] == 0o644)
    final_closure = _json(files['closure.json'][1])
    require(final_closure['files'] == {n: hashlib.sha256(b).hexdigest() for n, (_, b) in files.items()
                                      if n != 'closure.json'}, 'current native control closure differs')
    return manifest


def validate_package(root=PACKAGE):
    """Frozen v1 remains inspection-only; new v2 reconstructs literal model jobs."""
    try:
        files = _files(root)
        manifest = _json(files[MANIFEST][1])
        require(type(manifest) is dict and type(manifest.get('schema_version')) is int)
        if manifest['schema_version'] == 1:
            return _validate_v1(root)
        require(manifest['schema_version'] == 2, 'unsupported native control source schema')
        return _validate_v2(files)
    except (KeyError, TypeError, IndexError, AttributeError, UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError('invalid native control projection') from error



def _check_recipe_v2(recipe, original):
    """Check the finite recipe without importing its host-side materializer."""
    effort = [{'action': 'set', 'document': 'workflows/native.yml',
               'path': ['jobs', 'initial', 'steps', 0, 'with', 'agent', 'definitions'],
               'value': {'$value': 'definitions'}}]
    job = copy.deepcopy(original['jobs']['initial'])
    job['if'] = "${{ inputs.mode == 'initial' and inputs.task_input.task.id == '@@occurrence.id@@' }}"
    job['steps'][0]['with']['model'] = {'$value': 'occurrence.model'}
    job['steps'][0]['with']['agent']['definitions'] = {'@@occurrence.selector@@': '@@occurrence.role@@'}
    model = [
        {'action': 'set', 'document': 'workflows/native.yml', 'path': ['jobs', 'initial', 'if'],
         'value': {'$join': {'separator': '', 'items': ["${{ inputs.mode == 'initial' and ",
             {'$join': {'separator': ' and ', 'items': {'$each': {'source': 'occurrences', 'as': 'occurrence',
                 'value': "inputs.task_input.task.id != '@@occurrence.id@@'"}}}}, ' }}']}}},
        {'for_each': 'occurrences', 'as': 'occurrence', 'operations': [
            {'action': 'set', 'document': 'workflows/native.yml', 'path': ['jobs', '@@occurrence.job@@'], 'value': job},
            {'action': 'append', 'document': 'workflows/native.yml', 'path': ['jobs', 'accept', 'needs'],
             'value': '@@occurrence.job@@'},
            {'action': 'set', 'document': 'workflows/native.yml',
             'path': ['jobs', 'accept', 'steps', 0, 'with', 'payload', 'results', '@@occurrence.job@@'],
             'value': {'status': '${{ needs.@@occurrence.job@@.status }}',
                       'output': '${{ needs.@@occurrence.job@@.outputs }}'}}]},
        {'action': 'set', 'document': 'workflows/native.yml', 'path': ['jobs', 'accept', 'if'],
         'value': {'$join': {'separator': '', 'items': [
             "${{ needs.initial.status != 'failed' and needs.initial.status != 'needs_attention' and "
             "needs.retry.status != 'failed' and needs.retry.status != 'needs_attention' and "
             "needs.checklist.status != 'failed' and needs.checklist.status != 'needs_attention'",
             {'$join': {'separator': '', 'items': {'$each': {'source': 'occurrences', 'as': 'occurrence',
                 'value': " and needs.@@occurrence.job@@.status != 'failed' and needs.@@occurrence.job@@.status != 'needs_attention'"}}}},
             ' }}']}}}]
    require(canonical(recipe['effort_operations']) == canonical(effort) and
            canonical(recipe['model_operations']) == canonical(model), 'unsupported native control recipe')
    if 'deadline_operations' in recipe:
        deadline = [
            {'action': 'set', 'document': 'workflows/helper.yml',
             'path': ['jobs', 'action', 'steps', 0, 'caller-deadline'], 'value': 'original-context-v1'},
            {'action': 'set', 'document': 'workflows/native.yml',
             'path': ['step-definitions', 'retained-helper', 'step', 'caller-deadline'], 'value': 'original-context-v1'}]
        require(canonical(recipe['deadline_operations']) == canonical(deadline), 'unsupported native deadline recipe')
