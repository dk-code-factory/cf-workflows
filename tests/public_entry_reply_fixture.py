"""One original granted-reply fixture; content identity is not runtime authority."""
import json
from pathlib import Path
import yaml
from cf_workflows import admission, package
from tests import installed_feedback_fixture as original
from tests import public_entry_read_fixture as read

ROOT = Path(__file__).parent / 'fixtures/public_entry_reply'
FIXTURE = original.FIXTURE
ENTRY, WORKFLOW = 'dk-pr-feedback-reply', 'workflows/feedback-reply.yml'
CONTRACT = json.loads((ROOT / 'contract.json').read_bytes())
REQUEST = {'pr': original.REQUEST['pr'], 'instructions': CONTRACT['instructions'],
           'authorizations': CONTRACT['authorization']}
OPERATIONS = ['snapshot_request','prepare','alignment_gate','claim','native_accept','task_status',
              'publication_list','publication_prepare','claim']
ENGINE_FINGERPRINT = original.ENGINE_FINGERPRINT
IMAGE_ID = 'bad5d4c4cbff3ef5d4f470d213b133e7f65ab4e40a987e2d02b94dde0821b1f9'
IMAGE = 'localhost/cf-ci-grant-fixture@sha256:ac2ce4f88736593cfa38e5f544d4545e17a28efbc41038fa9c16f1b8617d8f11'
CONTENT_RECEIPT_SHA256 = 'a85c2272d6b5273771f7e8147c2a824fd7b08c0ffdac2bb07a5fe00d57b8ed50'
# A future separately reviewed join must bind both; no old CLI/image fallback.
RUNTIME_BINDING = None
IMAGE_RECEIPT_COMPATIBILITY = None
canonical, digest, seed, stage = original.canonical, original.digest, original.seed, original.stage


def deployment(*args, **kwargs):
    value = original.deployment(*args, **kwargs)
    value['execution']['image'] = IMAGE
    return value


def public_request():
    value = original.public_request()
    value['inputs']['request'] = REQUEST
    value['inputs']['invocation'] = {'permissions': {'reply': True}}
    value['inputs']['entry_inputs'] = {'options': {'resolve_answered_threads': False}}
    value['inputs']['deployment'] = deployment()
    return value


def expected_commands():
    value = json.loads((ROOT / 'expected-gh.json').read_bytes())
    return tuple(tuple(row['argv']) for phase in value['phases']
                 for _ in range(phase['captures']) for row in value['capture'])


def identity():
    return {'version':1,'entry':ENTRY,'workflow':WORKFLOW,'work_seconds':45,'cleanup_seconds':15,
        'cap_seconds':60,'execute_operations':OPERATIONS,'runtime_binding':RUNTIME_BINDING,
        'image_receipt_compatibility':IMAGE_RECEIPT_COMPATIBILITY,'image_id':IMAGE_ID,
        'image_reference':IMAGE,'content_receipt_sha256':CONTENT_RECEIPT_SHA256,
        'original_contract_sha256':digest(canonical(original.check_contract())),
        'd2_sha256':digest((Path(__file__).parent / 'ci_grant_witness.py').read_bytes()),
        'hook_sha256':digest((Path(__file__).parent / 'installed_feedback_component.py').read_bytes()),
        'files':{p.name:digest(p.read_bytes()) for p in sorted(ROOT.iterdir())
                 if p.is_file() and p.name != 'manifest.json' and p.suffix != '.pyc'}}


def check_contract():
    read.check_contract()
    native = yaml.safe_load((package.ROOT / 'workflows/native.yml').read_bytes())
    c = json.loads((ROOT / 'contract.json').read_bytes())
    if (json.loads((ROOT / 'manifest.json').read_bytes()) != identity()
            or c['adapter'] != admission.BASELINE_ADAPTERS['reply-feedback']
            or c['schema'] != native['schemas']['task-report'] or c['checklist'] != admission.CHECKLIST
            or any(c['definitions'][n] != digest((package.ROOT / f'workflows/agents/{n}.yaml').read_bytes())
                   or c['role_instructions'][n] != yaml.safe_load((package.ROOT / f'workflows/agents/{n}.yaml').read_bytes())['instructions']
                   for n in ('leaf','audience'))):
        raise ValueError('frozen original reply contract differs')
    return identity()


def provider_files():
    return {'hold_codex.py':ROOT / 'terminal_codex.py', 'hold_protocol.py':original.FIXTURE / 'hold_codex.py',
            'read_terminal.py':read.FIXTURE / 'terminal_codex.py',
            'contract.json':read.FIXTURE / 'contract.json', 'reply-contract.json':ROOT / 'contract.json'}
