"""Fixed strict declaration; no model input or accepted authority is synthesized."""
import json
from pathlib import Path

import yaml

from tests import installed_minigraph_fixture as original

FIXTURE = original.FIXTURE
SKILL = original.SKILL
REQUEST = original.REQUEST
CONTRACT = 'cf-initial-assignment-v1'
canonical = original.canonical
seed = original.seed


def strict_graph():
    graph = yaml.safe_load((FIXTURE / 'minigraph.yml').read_text())
    graph['jobs']['prepare']['with']['payload']['controls']['assignment_contract'] = CONTRACT
    return graph


def stage(destination, namespace):
    destination = original.stage(destination, namespace)
    (destination / 'workflows/f03c-minigraph.yml').write_text(yaml.safe_dump(strict_graph(), sort_keys=False))
    fixed = destination / 'host/fixed-input.json'
    value = json.loads(fixed.read_bytes())
    fixed.write_bytes(canonical({**value, 'scoped_reuse': True}))
    return destination


def change_unused(configuration):
    """The complete allowlist is exactly one unused configured role's model."""
    value = json.loads(json.dumps(configuration))
    if 'unused' not in value['agents'] or value['agents']['unused']['model'] != 'unused-seed-model':
        raise ValueError('original unused-role configuration required')
    value['agents']['unused']['model'] = 'unused-reuse-model'
    return value


def check_contract():
    frozen = original.check_contract()
    graph = strict_graph()
    restored = json.loads(json.dumps(graph))
    del restored['jobs']['prepare']['with']['payload']['controls']['assignment_contract']
    assert restored == yaml.safe_load((FIXTURE / 'minigraph.yml').read_text())
    return {'contract': CONTRACT, 'original': frozen, 'phases': ['seed', 'reuse'],
            'execute_counts': [4, 3], 'native_counts': [1, 0], 'work_seconds': 45,
            'cleanup_seconds': 15, 'candidate_equality_B': 'production scoped-path control-flow inference'}
