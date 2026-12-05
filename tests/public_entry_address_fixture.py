"""Closed original public-address fixture; no engine or authority at import."""
import json
from pathlib import Path

from cf_workflows import admission, package
from tests import installed_feedback_fixture as original
from tests import public_entry_read_fixture as read

ROOT = Path(__file__).parent / 'fixtures/public_entry_address'
FIXTURE = original.FIXTURE
ENTRY = 'dk-pr-feedback-address'
WORKFLOW = 'workflows/feedback-address.yml'
SKILLS = ['read-feedback', 'reconcile-decisions', 'address-feedback']
REQUEST = {'pr': original.REQUEST['pr'], 'instructions':
    'Address the complete fixture feedback and reconcile settled decisions. Make only required focused source fixes. '
    'Do not publish, push or merge. This frozen fixture has no actionable feedback; preserve its source and Git history.',
    'authorizations': {}}
OPERATIONS = ['snapshot_request', 'prepare', 'alignment_gate', *(['claim', 'native_accept', 'task_status'] * 3),
              'decisions_gate', 'decisions_status', 'coverage', 'completion']
ENGINE_FINGERPRINT = original.ENGINE_FINGERPRINT
IMAGE_ID, IMAGE = original.IMAGE_ID, original.IMAGE
seed, deployment, stage = original.seed, original.deployment, original.stage
canonical, digest = original.canonical, original.digest


def public_request():
    return {**original.public_request(), 'inputs': {**original.public_request()['inputs'], 'request': REQUEST}}


def identity():
    return {'version': 1, 'entry': ENTRY, 'workflow': WORKFLOW, 'skills': SKILLS,
        'work_seconds': 45, 'cleanup_seconds': 15, 'cap_seconds': 60, 'execute_operations': OPERATIONS,
        'original_contract_sha256': digest(canonical(original.check_contract())),
        'read_contract_sha256': digest((read.FIXTURE / 'contract.json').read_bytes()),
        'files': {p.name: digest(p.read_bytes()) for p in sorted(ROOT.iterdir())
                  if p.is_file() and p.name != 'manifest.json' and p.suffix != '.pyc'}}


def check_contract():
    read.check_contract()
    frozen = json.loads((ROOT / 'manifest.json').read_bytes())
    contract = json.loads((ROOT / 'contract.json').read_bytes())
    if (frozen != identity() or contract['adapters'] != {k: admission.BASELINE_ADAPTERS[k] for k in SKILLS}
            or contract['instructions'] != REQUEST['instructions'] or contract['checklist'] != admission.CHECKLIST
            or contract['read_contract_sha256'] != digest((read.FIXTURE / 'contract.json').read_bytes())
            or contract['decisions_source_sha256'] != digest((package.ROOT / 'workflows/helpers/prfix/decisions.py').read_bytes())):
        raise ValueError('original address fixture/assignment source changed')
    return frozen


def provider_files():
    return {'hold_codex.py': ROOT / 'terminal_codex.py',
        'hold_protocol.py': original.FIXTURE / 'hold_codex.py',
        'read_terminal.py': read.FIXTURE / 'terminal_codex.py',
        'contract.json': read.FIXTURE / 'contract.json',
        'address-contract.json': ROOT / 'contract.json'}
