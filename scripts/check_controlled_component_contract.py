#!/usr/bin/env python3
"""Independently check staged controlled source graphs using their actual YAML."""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import stat
import sys

import yaml

CONTRACT = 'workflows/helpers/prfix/native_control_contract.json'
ROLES = ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def digest(value):
    return sha(canonical(value))


def require(value, message):
    if not value:
        raise ValueError(message)


def check(root):
    root = Path(root)
    manifest = json.loads((root / 'native-controls.json').read_bytes())
    require(type(manifest['schema_version']) is int and manifest['schema_version'] == 2 and
            manifest['execution_authority'] is False, 'requires inspection-only version 2')
    require(manifest['key'] == digest({k: v for k, v in manifest.items() if k != 'key'}), 'manifest key differs')
    source = {}
    for name, record in manifest['source_files'].items():
        originals = {'closure.json', 'workflows/native.yml'}
        if 'workflows/helper.yml' in manifest['assets']:
            originals.add('workflows/helper.yml')
        path = root / ('.native-control-originals/' + name if name in originals else name)
        require(path.is_file() and not path.is_symlink(), 'missing original source: ' + name)
        raw = path.read_bytes()
        require(record == {'mode': stat.S_IMODE(path.stat().st_mode), 'sha256': sha(raw)}, 'original source differs: ' + name)
        source[name] = raw
    require(sha(source['closure.json']) == manifest['source_closure_sha256'], 'original closure differs')
    require(json.loads(source['closure.json'])['files'] == {n: sha(b) for n, b in source.items() if n != 'closure.json'},
            'original source closure differs')
    original = yaml.safe_load(source['workflows/native.yml'])
    recipe = yaml.safe_load(source['native-control-specialization.yaml'])
    graph = json.loads(source['skill-graph.json'])
    require(recipe == graph['native-control-specialization.yaml']['document'] and recipe['schema_version'] == 2,
            'recipe source differs')
    require(original == graph['workflows/native.yml']['document'], 'original parsed native differs')
    expected = copy.deepcopy(original)
    require(set(expected['on']['workflow_call']['inputs']) == {'plan', 'claim', 'mode', 'definition', 'agent',
            'prompt', 'task_input', 'round', 'publication', 'turns'}, 'native declarations differ')
    definitions = expected['jobs']['initial']['steps'][0]['with']['agent']['definitions']
    require(definitions == {role: 'agents/' + role + '.yaml' for role in ROLES}, 'base definitions differ')
    rows, models, components = [], [], []
    require(len(manifest['bindings']) == len(manifest['components']) <= 40, 'occurrence bound differs')
    for binding, component in zip(manifest['bindings'], manifest['components']):
        control = binding['native_control']; role = control['base_role']
        base_path = 'workflows/agents/' + role + '.yaml'; base = source[base_path]
        require(control['base_sha256'] == sha(base), 'base role differs')
        requested = control['requested']
        key = digest({'base_role': role, 'base_sha256': sha(base), 'requested': requested})
        require(control['binding'] == key, 'control binding differs')
        definition = base
        if 'reasoning_effort' in requested:
            replacement = ('reasoning-effort: ' + json.dumps(requested['reasoning_effort']) + '\n').encode()
            lines = base.splitlines(keepends=True)
            positions = [i for i, line in enumerate(lines) if line.startswith(b'reasoning-effort: ')]
            if positions: lines[positions[0]] = replacement
            else: lines.append(replacement)
            definition = b''.join(lines)
        selector = role if definition == base else 'controlled_' + key[:20]
        path = base_path if definition == base else 'workflows/agents/' + selector + '.yaml'
        require(control['selector'] == selector and control['definition_path'] == path and
                control['definition_sha256'] == sha(definition) and (root / path).read_bytes() == definition,
                'effort source differs')
        if definition != base:
            definitions[selector] = path.removeprefix('workflows/')
        occurrence = binding['occurrence']; model = requested.get('model')
        job = 'initial' if model is None else 'initial_' + digest(occurrence)[:20]
        coordinate = {'workflow': 'workflows/native.yml', 'job': job, 'step': 1}
        require(canonical(component) == canonical({'occurrence': occurrence, **coordinate, 'model': model}),
                'component coordinate differs')
        components.append(component)
        rows.append({'task': binding['task'], 'occurrence': occurrence, 'adapter': binding['adapter'],
            'assignment_sha256': binding['assignment_sha256'], 'base_role': role, 'base_path': base_path,
            'base_sha256': sha(base), 'selector': selector, 'definition_path': path,
            'definition_sha256': sha(definition), 'component': coordinate, 'model': model})
        if model is not None:
            require(job not in expected['jobs'], 'model job collision')
            new = copy.deepcopy(original['jobs']['initial'])
            new['if'] = "${{ inputs.mode == 'initial' and inputs.task_input.task.id == '" + occurrence + "' }}"
            new['steps'][0]['with']['model'] = model
            new['steps'][0]['with']['agent']['definitions'] = {selector: path.removeprefix('workflows/')}
            expected['jobs'][job] = new
            expected['jobs']['accept']['needs'].append(job)
            expected['jobs']['accept']['steps'][0]['with']['payload']['results'][job] = {
                'status': '${{ needs.' + job + '.status }}', 'output': '${{ needs.' + job + '.outputs }}'}
            models.append(component)
    if models:
        expected['jobs']['initial']['if'] = "${{ inputs.mode == 'initial' and " + ' and '.join(
            "inputs.task_input.task.id != '" + row['occurrence'] + "'" for row in models) + ' }}'
        expected['jobs']['accept']['if'] = ("${{ needs.initial.status != 'failed' and needs.initial.status != 'needs_attention' and "
            "needs.retry.status != 'failed' and needs.retry.status != 'needs_attention' and "
            "needs.checklist.status != 'failed' and needs.checklist.status != 'needs_attention'" + ''.join(
                " and needs." + row['job'] + ".status != 'failed' and needs." + row['job'] + ".status != 'needs_attention'"
                for row in models) + ' }}')
    deadline = 'deadline_operations' in recipe
    if deadline:
        expected['step-definitions']['retained-helper']['step']['caller-deadline'] = 'original-context-v1'
        original_helper = yaml.safe_load(source['workflows/helper.yml'])
        expected_helper = copy.deepcopy(original_helper)
        expected_helper['jobs']['action']['steps'][0]['caller-deadline'] = 'original-context-v1'
        require(canonical(yaml.safe_load((root / 'workflows/helper.yml').read_bytes())) == canonical(expected_helper),
                'complete helper deadline graph differs')
    native = (root / 'workflows/native.yml').read_bytes()
    require(canonical(yaml.safe_load(native)) == canonical(expected), 'complete native graph differs')
    contract_raw = (root / CONTRACT).read_bytes()
    contract = {'version': 1, 'kind': 'cf-native-controlled-contract-v1', 'execution_authority': 'none',
        'prepared_digest': manifest['prepared_digest'], 'source_closure_sha256': manifest['source_closure_sha256'],
        'original_native_sha256': sha(source['workflows/native.yml']), 'native_sha256': sha(native),
        'inputs': original['on']['workflow_call']['inputs'], 'output_contract': original['schemas']['task-report'],
        'bindings': rows}
    contract['anchor'] = digest(contract)
    require(contract_raw == canonical(contract), 'complete controlled contract differs')
    require(canonical(manifest['controlled_contract']) == canonical({'version': 1, 'path': CONTRACT, 'sha256': sha(contract_raw)}),
            'controlled contract descriptor differs')
    actual = {}
    for path in root.rglob('*'):
        require(not path.is_symlink(), 'linked staged path')
        if path.is_file():
            actual[path.relative_to(root).as_posix()] = {'mode': stat.S_IMODE(path.stat().st_mode), 'sha256': sha(path.read_bytes())}
    expected_paths = set(manifest['source_files']) | set(manifest['assets']) | {
        'native-controls.json', '.native-control-originals/closure.json', '.native-control-originals/workflows/native.yml'}
    if deadline:
        expected_paths.add('.native-control-originals/workflows/helper.yml')
    require(set(actual) == expected_paths, 'unexpected staged paths')
    require(all(actual[name] == value for name, value in manifest['assets'].items()), 'asset inventory differs')
    require(json.loads((root / 'closure.json').read_bytes())['files'] == {
        name: record['sha256'] for name, record in actual.items() if name != 'closure.json'}, 'final closure differs')
    return {'execution_authority': 'none', 'bindings': len(rows), 'anchor': contract['anchor']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(check(args.root), sort_keys=True))
    except (ValueError, KeyError, TypeError, OSError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
