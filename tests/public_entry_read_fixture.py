"""Closed read-only public runtime scenarios; no execution or authority at import."""
import json
from pathlib import Path

import yaml

from cf_workflows import admission, package
from tests import installed_feedback_fixture as original

FIXTURE = Path(__file__).parent / 'fixtures/public_entry_read'
OPERATIONS = ['snapshot_request', 'prepare', 'alignment_gate', 'claim',
              'native_accept', 'task_status', 'coverage', 'completion']


def identity():
    return {'version': 1, 'entry': original.ENTRY, 'workflow': original.WORKFLOW,
        'cases': {'codex': 'terminal', 'claude': 'pending-reentry'},
        'work_seconds': 45, 'cleanup_seconds': 15, 'cap_seconds': 60,
        'execute_operations': OPERATIONS,
        'original_contract_sha256': original.digest(original.canonical(original.check_contract())),
        'files': {p.name: original.digest(p.read_bytes()) for p in sorted(FIXTURE.iterdir())
            if p.is_file() and p.name != 'manifest.json' and p.suffix != '.pyc'}}


def check_contract():
    frozen = json.loads((FIXTURE / 'manifest.json').read_bytes())
    if frozen != identity():
        raise ValueError('closed read runtime fixture differs from frozen source')
    contract = json.loads((FIXTURE / 'contract.json').read_bytes())
    native = yaml.safe_load((package.ROOT / 'workflows/native.yml').read_bytes())
    leaf = package.ROOT / 'workflows/agents/leaf.yaml'
    if (contract['schema'] != native['schemas']['task-report']
            or contract['adapter'] != admission.BASELINE_ADAPTERS['read-feedback']
            or contract['definition_digest'] != original.digest(leaf.read_bytes())
            or contract['instructions'] != original.REQUEST['instructions']):
        raise ValueError('original read assignment contract changed')
    return frozen
