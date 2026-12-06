"""Strict selected-skill source reconstruction; no execution authority."""
import copy
import hashlib
import json
import re

from . import runtime_controls as rc
from .core import canonical, digest

CONTRACT = 'workflows/helpers/prfix/selected_control_contract.json'
ORIGINALS = '.selected-control-originals/'
_RECIPE_SHA = '4a3f6edae280834ea3c0707497336a91e97f7017e74f52c8269f124240bff62e'
_RECIPE_DOCUMENT = 'fb9d9ef50b19e40173fa7888ceea6a70837d3a8e3ba626fbc1e350f807b4d697'


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _json(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode()


def _value(values, key):
    for part in key.split('.'):
        values = values[part]
    return values


def _literal(node, values):
    if type(node) is dict:
        if set(node) == {'$value'}:
            return copy.deepcopy(_value(values, node['$value']))
        if set(node) == {'$each'}:
            spec = node['$each']
            return [_literal(spec['value'], {**values, spec['as']: item})
                    for item in _value(values, spec['source'])]
        if set(node) == {'$join'}:
            return node['$join']['separator'].join(_literal(node['$join']['items'], values))
        return {_literal(key, values): _literal(value, values) for key, value in node.items()}
    if type(node) is list:
        return [_literal(item, values) for item in node]
    if type(node) is str:
        return re.sub(r'@@([A-Za-z_][A-Za-z0-9_.]*)@@', lambda m: _value(values, m[1]), node)
    return node


def _patch(documents, operations, values):
    changed = set()
    for operation in operations:
        if 'for_each' in operation:
            for item in _value(values, operation['for_each']):
                changed |= _patch(documents, operation['operations'], {**values, operation['as']: item})
            continue
        patch = _literal(operation, values)
        target = documents[patch['document']]
        for part in patch['path'][:-1]: target = target[part]
        key = patch['path'][-1]
        if patch['action'] == 'set': target[key] = patch['value']
        elif patch['action'] == 'append': target[key].append(patch['value'])
        else: rc._require(False)
        changed.add(patch['document'])
    return changed


def _assets(contract, source):
    manifest = contract['specialization']
    graph = rc.strict_json(source['skill-graph.json'])
    rc._require(_sha(source['skill-specialization.yaml']) == _RECIPE_SHA)
    for path, entry in graph.items():
        rc._keys(entry, ('sha256', 'document'))
        rc._require(path in source and _sha(source[path]) == entry['sha256'])
    recipe = graph['skill-specialization.yaml']['document']
    rc._require(digest(recipe) == _RECIPE_DOCUMENT and
                type(recipe['schema_version']) is int and recipe['schema_version'] == 1 and
                recipe['kind'] == 'supplied_skill_materialization' and
                manifest['entry'] in {row['document'] for row in recipe['forwarding']})
    documents = {path: copy.deepcopy(row['document']) for path, row in graph.items()
                 if path != 'skill-specialization.yaml'}
    sessions = contract['sessions']; rc._keys(sessions, ('occurrences', 'with_skills', 'verification'))
    rc._require(type(sessions['occurrences']) is list and 0 < len(sessions['occurrences']) <= 40)
    selected, assets, metadata, input_names = [], {}, {}, []
    seen = set()
    for binding in sessions['occurrences']:
        rc._require(type(binding) is dict and binding['occurrence'] not in seen and
                    binding['binding'] == digest({k: v for k, v in binding.items() if k != 'binding'}))
        seen.add(binding['occurrence'])
        if not binding['skills']: continue
        rc._require(len(binding['skills']) == 1 and binding['writes'] is False and binding['publication'] is False)
        loaded = binding['skills'][0]; skill = contract['resolved_skills'][loaded['id']]
        rc._require(all(loaded[key] == skill[key] for key in
                    ('name', 'entry', 'sha256', 'files', 'resources', 'arguments')) and
                    binding['evidence']['children'] == skill['children'] and
                    loaded['sha256'] == digest(loaded['files']) and skill['entry'] == 'SKILL.md')
        name = 'supplied_' + digest(loaded['id'])[:20]
        if name not in input_names: input_names.append(name)
        for path, expected in loaded['files'].items():
            rc._require(rc._local_ref(path)); rc._sha(expected)
            captured = 'skill-inputs/' + name + '/' + path
            rc._require(captured not in assets or assets[captured] == expected)
            # Captured skill assets are introduced below from the exact
            # specialized inventory; no external directory is reopened.
            assets[captured] = expected
        model = skill.get('model'); rc._text(model)
        rc._require(not skill['children'] or model == 'claude-sonnet-4-6')
        definition = _literal(recipe['role'], {'definition': binding['definition'], 'model': model})
        role = 'workflows/agents/' + name + '_' + digest(binding['definition'])[:12] + '.yaml'
        raw = ''.join(key + ': ' + json.dumps(value, ensure_ascii=False) + '\n'
                      for key, value in definition.items()).encode()
        assets[role] = raw
        control = {**binding, 'model': model, 'input_name': name, 'definition_digest': _sha(raw)}
        control['binding'] = digest(control)
        metadata[binding['occurrence']] = {'binding': control['binding'], 'sha256': skill['sha256'],
            'name': skill['name'], 'definition_digest': control['definition_digest']}
        selection = {'input': 'skill', 'arguments': skill['arguments'], 'resources': skill['resources'],
            'evidence': {'invocation': 'required', 'children': [child['name'] for child in skill['children']]},
            'children': [{'name': child['name'], 'prompt': child['prompt'], 'description': child['description'],
                'tools': child['tools'], 'resources': child['resources'], 'model': child['model'],
                'max-turns': child['max_turns'], 'max-calls': child['max_calls'],
                'background': child['background']} for child in skill['children']]}
        rc._require(canonical(binding['selection']) == canonical(selection))
        selected.append({'id': binding['occurrence'], 'job': 'initial_' + digest(binding['occurrence'])[:20],
            'definition': binding['definition'], 'role': role.removeprefix('workflows/'),
            'binding': control['binding'], 'selection': {**selection, 'input': name}})
    rc._require(selected and sessions['with_skills'] == [row['id'] for row in selected] and
                metadata == manifest['bindings'] and contract['inputs']['supplied_bindings'] == metadata)
    verification = sessions['verification']
    reviewed = [row['occurrence'] for row in sessions['occurrences'] if row['skills'] and
                row['findings'] == 'independent_verification']
    rc._require(verification == ({'occurrence': 'finding_verification', 'definition': 'verifier', 'skills': [],
        'controls': {'skill_tool': False, 'agent_tool': False, 'agent_types': []}, 'sources': reviewed}
        if reviewed else None))
    changed = _patch(documents, recipe['operations'], {'occurrences': selected,
        'inputs': [{'name': name} for name in input_names], 'forwarding': recipe['forwarding']})
    assets.update({name: _json(documents[name]) for name in changed})
    assets['plugin.yaml'] = source['plugin.yaml'] + b'  - skill-inputs/\n  - specialization.json\n'
    rc._require(set(contract['inputs']) & {k for k in contract['inputs'] if k.startswith('supplied_') and
                k != 'supplied_bindings'} == set(input_names))
    return assets, selected


def validate(files):
    """Rebuild every selected branch, sibling and verifier from owned bytes."""
    contract = rc.strict_json(files[CONTRACT][1])
    rc._keys(contract, ('version', 'kind', 'execution_authority', 'admission_digest', 'specialization',
        'source_files', 'specialized_files', 'sessions', 'inputs', 'resolved_skills', 'anchor'))
    rc._require(type(contract['version']) is int and contract['version'] == 1 and
        contract['kind'] == 'cf-selected-source-contract-v1' and contract['execution_authority'] == 'none' and
        contract['anchor'] == digest({k: v for k, v in contract.items() if k != 'anchor'}))
    rc._sha(contract['admission_digest'])
    manifest = contract['specialization']
    rc._keys(manifest, ('schema_version', 'kind', 'source_closure', 'key', 'entry', 'bindings', 'source_files', 'assets'))
    rc._require(type(manifest['schema_version']) is int and manifest['schema_version'] == 1 and
                manifest['kind'] == 'supplied_skill_specialization')
    base = {}; expected = {CONTRACT}
    overlays = ('closure.json', 'workflows/helper.yml')
    for path, record in contract['specialized_files'].items():
        rc._require(rc._local_ref(path)); rc._keys(record, ('mode', 'sha256')); rc._sha(record['sha256'])
        rc._require(type(record['mode']) is int and 0 <= record['mode'] <= 0o777)
        saved = ORIGINALS + 'specialized/' + path if path in overlays else path
        mode, raw = files[saved]
        if path == 'workflows/native.yml':
            # The only component overlay is one appended literal deadline
            # field. Recover the exact original serialization and verify its
            # frozen SHA instead of duplicating a potentially wide graph in
            # the source complement.
            native = rc.strict_json(raw)
            step = native['step-definitions']['retained-helper']['step']
            rc._require(step.pop('caller-deadline') == 'original-context-v1' and mode == 0o644)
            raw = _json(native)
        rc._require(_sha(raw) == record['sha256'] and
                    (path == 'workflows/native.yml' or mode == (0o644 if path in overlays else record['mode'])))
        expected.add(path); expected.add(saved)
        base[path] = raw
    source = {}
    for path, sha in contract['source_files'].items():
        rc._require(rc._local_ref(path)); rc._sha(sha)
        saved = path if _sha(base[path]) == sha else ORIGINALS + 'source/' + path
        raw = base[path] if saved == path else files[saved][1]
        rc._require(_sha(raw) == sha and (saved == path or files[saved][0] == 0o644))
        source[path] = raw
        if saved != path: expected.add(saved)
    original_closure = rc.strict_json(source['closure.json'])
    rc._require(original_closure['files'] == {p: _sha(b) for p, b in source.items() if p != 'closure.json'} and
        manifest['source_files'] == original_closure['files'] and manifest['source_closure'] == digest(original_closure))
    rc._require(rc.strict_json(base['specialization.json']) == manifest and
        set(base) == set(manifest['source_files']) | set(manifest['assets']) | {'closure.json', 'specialization.json'})
    assets, selected = _assets(contract, source)
    rc._require(set(assets) == set(manifest['assets']))
    for path, value in assets.items():
        sha = value if type(value) is str else _sha(value)
        rc._require(manifest['assets'][path] == sha and _sha(base[path]) == sha)
    for path, sha in manifest['source_files'].items():
        if path not in assets: rc._require(_sha(base[path]) == sha)
    key_inputs = {k: v for k, v in contract['inputs'].items() if not k.startswith('supplied_') or k == 'supplied_bindings'}
    rc._require(manifest['key'] == digest({'source': manifest['source_closure'],
        'admission': contract['admission_digest'], 'entry': manifest['entry'], 'inputs': key_inputs,
        'assets': manifest['assets']}))
    graph = rc.strict_json(source['skill-graph.json'])
    helper = copy.deepcopy(graph['workflows/helper.yml']['document'])
    helper['jobs']['action']['steps'][0]['caller-deadline'] = 'original-context-v1'
    native = rc.strict_json(base['workflows/native.yml'])
    native['step-definitions']['retained-helper']['step']['caller-deadline'] = 'original-context-v1'
    for path, value in (('workflows/helper.yml', helper), ('workflows/native.yml', native)):
        rc._require(files[path] == (0o644, _json(value)))
    rc._require(set(files) == expected and files[CONTRACT][0] == 0o644)
    closure = rc.strict_json(files['closure.json'][1])
    rc._require(closure['files'] == {p: _sha(b) for p, (_, b) in files.items() if p != 'closure.json'})
    return contract, selected
