"""Closed requested-control source contracts; no engine or execution authority."""
import copy
import hashlib
import re

from .core import canonical, digest

PATH = 'workflows/helpers/prfix/native_control_contract.json'
FIELDS = {'version', 'kind', 'execution_authority', 'prepared_digest', 'source_closure_sha256',
          'original_native_sha256', 'native_sha256', 'inputs', 'output_contract', 'bindings', 'anchor'}


def require(value, message='controlled source contract differs'):
    if not value:
        raise ValueError(message)


def build(manifest, original, native_raw):
    """Derive source association only; exclude final manifest key to avoid a cycle."""
    bindings = []
    require(type(manifest['schema_version']) is int and manifest['schema_version'] == 2)
    require(len(manifest['bindings']) == len(manifest['components']) <= 40)
    for row, component in zip(manifest['bindings'], manifest['components']):
        control = row['native_control']
        require(row['occurrence'] == component['occurrence'])
        bindings.append({'task': row['task'], 'occurrence': row['occurrence'], 'adapter': row['adapter'],
            'assignment_sha256': row['assignment_sha256'], 'base_role': control['base_role'],
            'base_path': 'workflows/agents/' + control['base_role'] + '.yaml',
            'base_sha256': control['base_sha256'], 'selector': control['selector'],
            'definition_path': control['definition_path'], 'definition_sha256': control['definition_sha256'],
            'component': {key: component[key] for key in ('workflow', 'job', 'step')}, 'model': component['model']})
    contract = {'version': 1, 'kind': 'cf-native-controlled-contract-v1', 'execution_authority': 'none',
        'prepared_digest': manifest['prepared_digest'], 'source_closure_sha256': manifest['source_closure_sha256'],
        'original_native_sha256': manifest['source_files']['workflows/native.yml']['sha256'],
        'native_sha256': hashlib.sha256(native_raw).hexdigest(),
        'inputs': copy.deepcopy(original['on']['workflow_call']['inputs']),
        'output_contract': copy.deepcopy(original['schemas']['task-report']), 'bindings': bindings}
    contract['anchor'] = digest(contract)
    raw = canonical(contract)
    require(len(raw) <= 1 << 20, 'controlled source contract bound exceeded')
    return raw


def parse(root, task, projection):
    """Read and verify the full staged source; return no admitted runtime object."""
    from . import native_controls as controls
    return _parse_files(controls._files(root), task, projection)


def _parse_files(files, task, projection):
    """Validate bytes from the source reader, never caller-provided authority."""
    from . import native_controls as controls
    try:
        header = controls._json(files[controls.MANIFEST][1])
        require(type(header.get('schema_version')) is int and header['schema_version'] == 2,
                'controlled source contract requires retained version 2')
        manifest = controls._validate_v2(files)
        descriptor = manifest['controlled_contract']
        require(type(descriptor) is dict, 'controlled source contract is missing')
        contract = controls._json(files[PATH][1])
        require(set(contract) == FIELDS and type(contract['version']) is int and contract['version'] == 1)
        control = controls._validate_task_manifest(task, manifest)
        require(control['manifest'] == manifest['key'])
        rows = [row for row in contract['bindings'] if row['occurrence'] == task['id']]
        require(len(rows) == 1)
        row = rows[0]
        require(type(projection) is dict and projection['version'] == 1 and type(projection['version']) is int and
                projection['kind'] == 'cf-native-call-projection-v1' and projection['execution_authority'] == 'none' and
                projection['manifest'] == manifest['key'] and projection['binding'] == control['binding'] and
                projection['task'] == task['id'] and projection['base_role'] == row['base_role'] and
                projection['base_sha256'] == row['base_sha256'] and
                projection['definition_path'] == row['definition_path'] and
                projection['definition_sha256'] == row['definition_sha256'] and
                projection['requested_model'] == row['model'] and
                canonical(projection['prospective_component']) == canonical(row['component']))
        from . import initial_candidate
        from .core import ARTIFACT
        require(set(projection) == {'version', 'kind', 'execution_authority', 'manifest', 'binding', 'task',
            'base_role', 'base_sha256', 'definition_path', 'definition_sha256', 'original_call', 'delivery_call',
            'requested_model', 'prospective_component', 'original_assignment_sha256', 'assignment_contract'})
        original = projection['original_call']; delivery = copy.deepcopy(original)
        require(type(original) is dict and set(original) == {'plan', 'claim', 'mode', 'definition', 'agent',
            'prompt', 'task_input', 'round', 'publication', 'turns'} and original['definition'] == row['base_role'] and
            original['prompt'] == initial_candidate.original_prompt(task) and original['mode'] == 'initial' and
            original['agent'] == '' and type(original['round']) is int and original['round'] == 0 and
            type(original['turns']) is int and original['turns'] > 0 and type(original['claim']) is str and
            original['claim'] and type(original['plan']) is str and ARTIFACT.fullmatch(original['plan']) and
            type(original['publication']) is str and type(original['task_input']) is dict and
            type(projection['original_assignment_sha256']) is str and
            re.fullmatch('[0-9a-f]{64}', projection['original_assignment_sha256']))
        assignment_contract = initial_candidate.version(projection['assignment_contract'])
        expected_task = copy.deepcopy(task)
        if assignment_contract == initial_candidate.CONTRACT:
            expected_task.pop('runtime_fingerprint', None); expected_task.pop('assignment_contract', None)
            require(original['task_input']['payload_contract'] == assignment_contract)
        else:
            require(projection['original_assignment_sha256'] == digest(original['task_input']) and
                    original['task_input']['claim'] == original['claim'])
        require(canonical(original['task_input']['task']) == canonical(expected_task))
        delivery['definition'] = row['selector']
        require(canonical(projection['delivery_call']) == canonical(delivery))
        return {'version': 1, 'kind': 'cf-native-controlled-source-v1', 'execution_authority': 'none',
                'manifest': manifest['key'], 'anchor': contract['anchor'], 'task': task['id'],
                'binding': control['binding'], 'component': copy.deepcopy(row['component']),
                'requested_model': row['model'], 'definition_sha256': row['definition_sha256']}
    except (KeyError, TypeError, AttributeError, UnicodeError, RecursionError) as error:
        raise ValueError('invalid controlled source contract') from error


def parse_capture(source_root, actions_root, task, projection):
    """Join the fixed read-only helper layout to independently checked full source.

    Both roots are private source-reader arguments, never engine authority or
    caller input. The full-stage prerequisite cannot be replaced by a compact
    contract, a path or a dictionary. Runtime authentication remains separate.
    """
    from . import native_controls as controls
    files = controls._files(source_root)
    actual = controls._files(actions_root)
    source = _parse_capture_files(files, actual, task, projection)
    require(controls._files(source_root) == files, 'controlled source changed during capture association')
    return source


def _parse_capture_files(files, actual, task, projection):
    """Apply unchanged capture checks to source bytes owned by a reader."""
    from . import native_controls as controls
    source = _parse_files(files, task, projection)
    manifest = controls._validate_v2(files)
    require(manifest['key'] == source['manifest'])
    graph = controls._json(files['skill-graph.json'][1])
    helper = graph['workflows/helper.yml']
    original_helper = files.get(controls.ORIGINALS + 'workflows/helper.yml', files['workflows/helper.yml'])
    require(helper['sha256'] == hashlib.sha256(original_helper[1]).hexdigest() and
            helper['document']['jobs']['action']['container']['files'] == ['helpers/', 'agents/', 'native.yml'],
            'unsupported controlled helper capture declaration')
    expected = {}
    for name, (mode, raw) in files.items():
        if name == 'workflows/native.yml' or name.startswith(('workflows/helpers/', 'workflows/agents/')):
            expected[name.removeprefix('workflows/')] = (0o555 if mode & 0o111 else 0o444, raw)
    require(actual == expected, 'controlled captured source or read-only modes differ')
    return {**source, 'kind': 'cf-native-controlled-capture-source-v1',
            'capture_files': controls.records(actual)}
