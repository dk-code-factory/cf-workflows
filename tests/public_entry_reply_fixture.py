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
IMAGE_ID = 'sha256:bad5d4c4cbff3ef5d4f470d213b133e7f65ab4e40a987e2d02b94dde0821b1f9'
IMAGE = 'localhost/cf-ci-grant-fixture@sha256:ac2ce4f88736593cfa38e5f544d4545e17a28efbc41038fa9c16f1b8617d8f11'
CONTENT_RECEIPT_SHA256 = 'a85c2272d6b5273771f7e8147c2a824fd7b08c0ffdac2bb07a5fe00d57b8ed50'
# Content compatibility is bound; current-pin runtime authority remains absent.
RUNTIME_BINDING = None
IMAGE_RECEIPT_COMPATIBILITY = {'kind': 'fixed-historical-seven-files-content-only',
 'compatibility_source': 'fc570255e88e365d9c41660be0a57bf0386f3524',
 'validator': 'tests/ci_grant_image_prerequisite.py',
 'validator_sha256': 'd21987473ecaf01143298af18da8f4d1931a6ac0b5da5886de2e7d1077963ea7',
 'producer_source': {'commit': 'e38de204dfc797b37c0ee7cbe94ab6877dfedd81',
                     'fingerprint': '4daa17ad22db20ec55a4830a7034a5488933803311c1ad8c6c41d20f098b2210',
                     'runtime_qualification': False,
                     'mechanical_ROOT_verification_pending': True},
 'documents': {'phase-A-receipt.json': '1247c591ca0ee0148fcfde478ef8a36d0d8e6badbe356c594af9190e8d14a0c8',
               'phase-B-receipt.json': 'a85c2272d6b5273771f7e8147c2a824fd7b08c0ffdac2bb07a5fe00d57b8ed50',
               'podman-info.json': '68fb5724eee3142c422ce6b04b1bede1df3ac54b3ce3955b84100f0dda5fb440',
               'image-inspect.json': 'ea017e95228c6816d8a5f745868609b41270bce2a58cfaa2b2b083065bf371e1',
               'root-phase-A-acceptance.json': 'c15de3c74df80670c94cd98e9bca6d354f83fdd6d0b3b91d23e4b8c26ec6d48f',
               'root-phase-B-acceptance.json': '0c173293b176ad6508b039873d70ff8a8226f0741ff815be0f2de1b12397450f',
               'producer-binding.json': 'bbd5d2d01436f40b518e223a7fcebea2f31a115bbf40ef45e7b10e6cb26104d3'},
 'source_equivalence': {'tests/fixtures/ci_grant/fake_gh.py': '2fa3c3f1bfcc3a249e52c559e7b288e260951e61590471ac9eaea07cee492e32',
                        'tests/fixtures/ci_grant/ci-success-v1.json': 'd81563db1980cb4f2ba43594ddac4891405201134e077c0c51ac1603a0d3b106',
                        'tests/fixtures/ci_grant/ci-failure-v1.json': '081d74ef00aae1993ffd2d3e8306da25ab089d7cae2f2ab1c18bd5e3fe81137d',
                        'tests/fixtures/ci_grant/reply-held-v1.json': '7c9ac1fb8b237a29c645c3d6f805a3cb910cc9391925562d8dd198a4b515de25'},
 'application_runtime_qualified': False}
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


# One fixed reply fixture, not a caller-supplied target or schedule option.
REPLY_CAPTURE = [['api', '--hostname', 'github.com', '--method', 'GET', 'repos/fixture/one-leaf/pulls/17'], ['api', '--hostname', 'github.com', '--method', 'GET', 'user'], ['api', '--hostname', 'github.com', '--method', 'GET', 'repos/fixture/one-leaf/issues/17/comments?per_page=100&page=1'], ['api', '--hostname', 'github.com', '--method', 'GET', 'repos/fixture/one-leaf/pulls/17/reviews?per_page=100&page=1'], ['api', '--hostname', 'github.com', '--method', 'GET', 'repos/fixture/one-leaf/pulls/17/comments?per_page=100&page=1'], ['api', '--hostname', 'github.com', '--method', 'POST', 'graphql', '--include', '--input', '-'], ['api', '--hostname', 'github.com', '--method', 'GET', 'repos/fixture/one-leaf/pulls/17']]
REPLY_PHASE_CAPTURES = [('snapshot_request', 0), ('prepare', 1), ('alignment_gate', 1), ('claim', 2), ('native_accept', 2), ('task_status', 0), ('publication_list', 2), ('publication_prepare', 4), ('claim', 2)]
REPLY_CAPTURE_STARTS = [0, 7, 14, 21, 28, 35, 42, 49, 56, 63, 70, 77, 84, 91]


def witness_schedule():
    from copy import deepcopy
    from tests.ci_grant_witness import closed_schedule
    check_contract()
    value = json.loads((ROOT / 'expected-gh.json').read_bytes())
    spec = value['witness_schedule']
    if (type(spec) is not dict or set(spec) != {'version','branch_order','segments'}
            or type(spec['version']) is not int or spec['version'] != 1
            or spec['branch_order'] != ['comments','reviews','inline','threads']
            or value['case'] != 'reply-held-v1'
            or [(row['operation'],row['captures']) for row in value['phases']] != REPLY_PHASE_CAPTURES
            or [row['argv'] for row in value['capture']] != REPLY_CAPTURE
            or [row['operation'] for row in value['phases']] != OPERATIONS):
        raise ValueError('fixed original reply schedule required')
    commands = expected_commands()
    if len(commands) != 98:
        raise ValueError('complete original reply transcript required')
    segments = spec['segments']
    closed_schedule(commands, commands, segments)
    if (any(set(segment) != {'capture'} for segment in segments)
            or [segment['capture']['prefix'][0] for segment in segments] != REPLY_CAPTURE_STARTS):
        raise ValueError('original reply capture positions differ')
    for segment in segments:
        epoch = segment['capture']
        flat = epoch['prefix'] + [i for branch in epoch['branches'] for i in branch] + epoch['suffix']
        if ([len(branch) for branch in epoch['branches']] != [1,1,1,1]
                or [list(commands[i]) for i in flat] != REPLY_CAPTURE):
            raise ValueError('original reply branch routes differ')
    return deepcopy(segments)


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
    if (digest((Path(__file__).resolve().parents[1] / IMAGE_RECEIPT_COMPATIBILITY['validator']).read_bytes())
            != IMAGE_RECEIPT_COMPATIBILITY['validator_sha256']
            or json.loads((ROOT / 'manifest.json').read_bytes()) != identity()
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


def current_contract():
    """Copy the fixed fixture contract and bind the current helper implementation."""
    check_contract()
    from tests import dk_pr_fix as _helpers  # Installed helper import setup.
    from prfix.prepare import _helper_manifest
    from prfix.core import digest as helper_digest
    value = json.loads((ROOT / 'contract.json').read_bytes())
    value['implementation'] = helper_digest(_helper_manifest(package.ROOT / 'workflows/helpers'))
    return value


def stage_provider(directory):
    """Stage the current MODEL contract without changing the fixed fixture bytes."""
    directory = Path(directory)
    value = current_contract()
    for name, source in provider_files().items():
        (directory / name).write_bytes(source.read_bytes())
    (directory / 'reply-contract.json').write_bytes(canonical(value))
