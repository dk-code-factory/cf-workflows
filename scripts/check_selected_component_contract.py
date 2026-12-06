#!/usr/bin/env python3
"""Check actual original YAML behind a selected component's parsed templates.

Complements the helper's complete finite reconstruction with an independent
YAML parser. It imports neither the producer nor the helper validator.
"""
import argparse
import copy
import hashlib
import json
from pathlib import Path

import yaml

CONTRACT = 'workflows/helpers/prfix/selected_control_contract.json'
ORIGINALS = '.selected-control-originals/'


def check(root):
    root = Path(root)
    contract = json.loads((root / CONTRACT).read_bytes())
    def require(value):
        if not value: raise ValueError('selected source YAML association differs')
    base = {name: (root / (ORIGINALS + 'specialized/' + name if name in
        ('closure.json', 'workflows/helper.yml') else name)).read_bytes()
        for name in contract['specialized_files']}
    original_native = json.loads(base['workflows/native.yml'])
    require(original_native['step-definitions']['retained-helper']['step'].pop('caller-deadline') == 'original-context-v1')
    base['workflows/native.yml'] = (json.dumps(original_native, ensure_ascii=False, indent=2) + '\n').encode()
    require(hashlib.sha256(base['workflows/native.yml']).hexdigest() ==
            contract['specialized_files']['workflows/native.yml']['sha256'])
    source = {name: base[name] if hashlib.sha256(base[name]).hexdigest() == sha else
        (root / ORIGINALS / 'source' / name).read_bytes() for name, sha in contract['source_files'].items()}
    require(all(hashlib.sha256(raw).hexdigest() == contract['source_files'][name] for name, raw in source.items()))
    graph = json.loads(source['skill-graph.json'])
    for name, row in graph.items():
        require(hashlib.sha256(source[name]).hexdigest() == row['sha256'])
        require(yaml.safe_load(source[name]) == row['document'])
    original_helper = yaml.safe_load(source['workflows/helper.yml'])
    expected_helper = copy.deepcopy(original_helper)
    expected_helper['jobs']['action']['steps'][0]['caller-deadline'] = 'original-context-v1'
    require(yaml.safe_load((root / 'workflows/helper.yml').read_bytes()) == expected_helper)
    native = yaml.safe_load((root / 'workflows/native.yml').read_bytes())
    expected = yaml.safe_load(base['workflows/native.yml'])
    expected['step-definitions']['retained-helper']['step']['caller-deadline'] = 'original-context-v1'
    require(native == expected and 'skill' not in native['jobs']['initial']['steps'][0]['with'])
    for name in ('retry', 'checklist'):
        require('skill' not in native['jobs'][name]['steps'][0]['with'])
    selected = [row for row in contract['sessions']['occurrences'] if row['skills']]
    for row in selected:
        # Independent checks use the full admitted occurrence, rather than a
        # generated selector supplied by a component request.
        raw = json.dumps(row['occurrence'], ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
        job = 'initial_' + hashlib.sha256(raw).hexdigest()[:20]
        actual = native['jobs'][job]
        require(actual['if'] == "${{ inputs.mode == 'initial' and inputs.task_input.task.id == '" + row['occurrence'] + "' }}")
        skill = actual['steps'][0]['with']['skill']
        require(skill['resources'] == row['selection']['resources'] and skill['children'] == row['selection']['children'] and
                skill['evidence'] == row['selection']['evidence'])
        require(job in native['jobs']['accept']['needs'] and job in
                native['jobs']['accept']['steps'][0]['with']['payload']['results'])
    return {'kind': 'cf-selected-source-yaml-check-v1', 'execution_authority': 'none',
        'original_documents': len(graph), 'selected_occurrences': len(selected),
        'contract_sha256': hashlib.sha256((root / CONTRACT).read_bytes()).hexdigest()}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    print(json.dumps(check(parser.parse_args().root), sort_keys=True))
