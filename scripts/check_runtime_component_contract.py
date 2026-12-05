#!/usr/bin/env python3
"""Generate/check the owned initial native contract; development uses PyYAML only."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / 'cf_workflows/workflows/dk-pr-fix/workflows'
RESOURCE = Path('helpers/prfix/native_contract.json')
DEFINITIONS = {name: 'agents/' + name + '.yaml'
               for name in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')}
INPUTS = {
    'plan': {'type': 'string', 'required': True},
    'claim': {'type': 'string', 'required': True},
    'mode': {'type': 'string', 'default': 'initial'},
    'definition': {'type': 'string', 'default': ''},
    'agent': {'type': 'string', 'default': ''},
    'prompt': {'type': 'string', 'default': ''},
    'task_input': {'type': 'object', 'default': {}},
    'round': {'type': 'number', 'default': 0},
    'publication': {'type': 'string', 'default': ''},
    'turns': {'type': 'number', 'default': 8},
}


def derive(workflows=WORKFLOWS):
    native = (workflows / 'native.yml').read_bytes()
    document = yaml.safe_load(native)
    if json.dumps(document['on']['workflow_call']['inputs'], sort_keys=True) != json.dumps(INPUTS, sort_keys=True):
        raise ValueError('unsupported native input declarations')
    initial = document['jobs']['initial']
    step = initial['steps'][0]
    expected = {'id': 'task', 'uses': 'agent/run', 'with': {
        'agent': {'select': '${{ inputs.definition }}', 'definitions': DEFINITIONS},
        'turns': '${{ inputs.turns }}', 'prompt': '${{ inputs.prompt }}',
        'input': '${{ inputs.task_input }}',
        'output': {'format': 'json', 'repair-attempts': 0, 'schema': 'task-report'}},
        'continue-on-error': True}
    if (initial['if'] != "${{ inputs.mode == 'initial' }}" or json.dumps(initial['steps'], sort_keys=True) != json.dumps([expected], sort_keys=True)
            or set(initial) != {'if', 'steps', 'outputs'}):
        raise ValueError('unsupported initial native component')
    for job, mode in [('prepare', 'checklist'), ('retry', 'retry'), ('checklist', 'checklist')]:
        if document['jobs'][job]['if'] != "${{ inputs.mode == '" + mode + "' }}":
            raise ValueError('unsupported native guard')
    helper = yaml.safe_load((workflows / 'helper.yml').read_bytes())
    if helper['jobs']['action']['container']['files'] != ['helpers/', 'agents/', 'native.yml']:
        raise ValueError('helper must capture actual native.yml beside helpers and agents at /actions')
    if document['jobs']['accept']['container']['files'] != ['helpers/', 'agents/', 'native.yml']:
        raise ValueError('native accept must capture actual native.yml beside helpers and agents at /actions')
    task = yaml.safe_load((workflows / 'task.yml').read_bytes())
    claim = task['jobs']['prepare']
    native_call = task['jobs']['native']
    expected_call = {
        'plan': '${{ inputs.plan }}', 'claim': '${{ needs.prepare.outputs.result.claim }}',
        'publication': '${{ inputs.publication }}',
        'definition': '${{ needs.prepare.outputs.result.definition }}',
        'prompt': '${{ needs.prepare.outputs.result.prompt }}',
        'task_input': '${{ needs.prepare.outputs.result.task_input }}', 'turns': '${{ inputs.turns }}'}
    if (task['on']['workflow_call']['inputs']['turns'] != {'type': 'number', 'default': 8}
            or claim['uses'] != 'workflows/helper.yml' or claim['with']['operation'] != 'claim'
            or claim['with']['payload'].get('turns') != '${{ inputs.turns }}'
            or native_call['uses'] != 'workflows/native.yml' or native_call['with'] != expected_call):
        raise ValueError('unsupported concrete task-to-native route/defaults')
    return {'version': 1, 'coordinate': 'workflows/native.yml/jobs/initial/steps/1',
            'native_sha256': hashlib.sha256(native).hexdigest(), 'inputs': INPUTS,
            'definitions': {name: {'path': path, 'sha256': hashlib.sha256(
                (workflows / path).read_bytes()).hexdigest()} for name, path in DEFINITIONS.items()},
            'output_contract': {'format': 'json', 'schema': document['schemas']['task-report']}}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true')
    args = parser.parse_args(argv)
    try:
        expected = json.dumps(derive(), ensure_ascii=False, indent=2) + '\n'
        if args.write:
            (WORKFLOWS / RESOURCE).write_text(expected)
        elif (WORKFLOWS / RESOURCE).read_text() != expected:
            raise ValueError('owned native contract differs; inspect source drift before regeneration')
    except (ValueError, KeyError, OSError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
