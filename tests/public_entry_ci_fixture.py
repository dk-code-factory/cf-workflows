"""Closed direct-CI literals; importing this module starts no engine or provider."""
import copy
from dataclasses import dataclass
import json
from pathlib import Path

from cf_workflows import package
from tests import installed_feedback_fixture as original

ROOT = Path(__file__).parent / 'fixtures/public_entry_ci'
SERVICES = Path(__file__).parent / 'fixtures/ci_grant'
FIXTURE = original.FIXTURE
ENTRY, WORKFLOW = 'dk-ci', 'workflows/ci.yml'
ENGINE_FINGERPRINT = original.ENGINE_FINGERPRINT
IMAGE_ID = 'sha256:bad5d4c4cbff3ef5d4f470d213b133e7f65ab4e40a987e2d02b94dde0821b1f9'
IMAGE = 'localhost/cf-ci-grant-fixture@sha256:ac2ce4f88736593cfa38e5f544d4545e17a28efbc41038fa9c16f1b8617d8f11'
CASES = ('success', 'failure', 'configured-exception')
seed, stage = original.seed, original.stage
canonical, digest = original.canonical, original.digest


def contract():
    return json.loads((ROOT / 'contract.json').read_bytes())


def transcript(name):
    if name not in CASES:
        raise ValueError('one closed CI case required')
    return contract()['transcripts']['transcripts'][name]


def commands(name):
    return tuple(tuple(row) for row in transcript(name)['argv_without_executable'])


def descriptor(name):
    transcript(name)
    return 'ci-success-v1' if name == 'success' else 'ci-failure-v1'


def deployment():
    value = original.deployment()
    value['execution']['image'] = IMAGE
    return value


def identity():
    root = Path(__file__).parents[1]
    frozen = json.loads((ROOT / 'manifest.json').read_bytes())
    return {**frozen, 'files': {name: digest((root / name).read_bytes()) for name in frozen['files']}}


def check_contract():
    original.check_contract()
    frozen = json.loads((ROOT / 'manifest.json').read_bytes())
    value = contract()
    if (identity() != frozen or value['inputs']['entry'] != ENTRY or value['inputs']['workflow'] != WORKFLOW
            or value['image']['id'] != IMAGE_ID or value['image']['reference'] != IMAGE
            or value['inputs']['explicit_timing_options'] != {}
            or [(transcript(n)['execute_helper_count'], transcript(n)['gh_count']) for n in CASES]
               != [(8, 64), (24, 216), (8, 70)]
            or any(len(commands(n)) != transcript(n)['gh_count'] for n in CASES)):
        raise ValueError('source-frozen public CI fixture differs')
    return frozen


@dataclass(frozen=True)
class Case:
    name: str
    __file__ = __file__
    FIXTURE, ENTRY, WORKFLOW = FIXTURE, ENTRY, WORKFLOW
    IMAGE_ID, IMAGE, ENGINE_FINGERPRINT = IMAGE_ID, IMAGE, ENGINE_FINGERPRINT
    canonical = staticmethod(canonical)
    seed, stage, deployment, check_contract = staticmethod(seed), staticmethod(stage), staticmethod(deployment), staticmethod(check_contract)

    def __post_init__(self):
        transcript(self.name)

    def public_request(self):
        inputs = contract()['inputs']
        configuration = inputs['configuration_for_exception'] if self.name == 'configured-exception' else None
        return {'inputs': {'schema_version': 1, 'kind': 'cf-workflows-admission', 'phase': 'run',
            'request': copy.deepcopy(inputs['request']), 'configuration': copy.deepcopy(configuration),
            'deployment': deployment()}}
