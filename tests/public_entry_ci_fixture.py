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
    for name in CASES:
        _checked_schedule(value, name)
    return frozen


# These positions are independently frozen from the original serial vectors.
CAPTURE_STARTS = {'success': [0, 7, 14, 21, 32, 39, 46, 57], 'failure': [0, 7, 14, 21, 36, 43, 50, 57, 72, 79, 86, 93, 108, 115, 122, 129, 144, 151, 158, 165, 180, 187, 194, 209], 'configured-exception': [0, 7, 14, 21, 35, 42, 49, 63]}
BRANCH_ORDER = ('comments', 'reviews', 'inline', 'threads')
CAPTURE_COMMANDS = [['api', '--hostname', 'github.com', '--method', 'GET', 'repos/fixture/one-leaf/pulls/17'], ['api', '--hostname', 'github.com', '--method', 'GET', 'user'], ['api', '--hostname', 'github.com', '--method', 'GET', 'repos/fixture/one-leaf/issues/17/comments?per_page=100&page=1'], ['api', '--hostname', 'github.com', '--method', 'GET', 'repos/fixture/one-leaf/pulls/17/reviews?per_page=100&page=1'], ['api', '--hostname', 'github.com', '--method', 'GET', 'repos/fixture/one-leaf/pulls/17/comments?per_page=100&page=1'], ['api', '--hostname', 'github.com', '--method', 'POST', 'graphql', '--include', '--input', '-'], ['api', '--hostname', 'github.com', '--method', 'GET', 'repos/fixture/one-leaf/pulls/17']]


def _checked_schedule(value, name):
    from tests.ci_grant_witness import closed_schedule
    if name not in CASES:
        raise ValueError('one closed CI case required')
    spec = value['witness_schedules']
    if (type(spec) is not dict or set(spec) != {'version', 'branch_order', 'cases'}
            or type(spec['version']) is not int or spec['version'] != 1
            or spec['branch_order'] != list(BRANCH_ORDER)
            or type(spec['cases']) is not dict or set(spec['cases']) != set(CASES)):
        raise ValueError('fixed CI witness schedule required')
    vector = value['transcripts']['transcripts'][name]['argv_without_executable']
    schedule = spec['cases'][name]
    # Canonical execution validates every index/type/range and exact coverage.
    closed_schedule(vector, vector, schedule)
    epochs = [segment['capture'] for segment in schedule if 'capture' in segment]
    if [epoch['prefix'][0] for epoch in epochs] != CAPTURE_STARTS[name]:
        raise ValueError('original CI capture positions differ')
    block = value['transcripts']['blocks']['capture']
    if (block != CAPTURE_COMMANDS or len(block) != 7 or block[0] != block[6]
            or block[1] != ['api', '--hostname', 'github.com', '--method', 'GET', 'user']
            or [row[4:6] for row in block[2:6]] != [
                ['GET', 'repos/fixture/one-leaf/issues/17/comments?per_page=100&page=1'],
                ['GET', 'repos/fixture/one-leaf/pulls/17/reviews?per_page=100&page=1'],
                ['GET', 'repos/fixture/one-leaf/pulls/17/comments?per_page=100&page=1'],
                ['POST', 'graphql']]):
        raise ValueError('original CI capture routes differ')
    for epoch in epochs:
        flat = epoch['prefix'] + [i for branch in epoch['branches'] for i in branch] + epoch['suffix']
        if ([len(branch) for branch in epoch['branches']] != [1, 1, 1, 1]
                or [vector[i] for i in flat] != block):
            raise ValueError('original CI branch vectors differ')
    return copy.deepcopy(schedule)


def witness_schedule(name):
    check_contract()
    return _checked_schedule(contract(), name)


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
