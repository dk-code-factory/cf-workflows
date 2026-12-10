#!/usr/bin/env python3
"""Reuse the closed current-CI CLI and its frozen canonical guardian bundle.

This component producer never compiles an artifact, runs a workflow or qualifies
a release. Original CLI and guardian provenance stays intact in staged copies.
"""
import argparse
import json
import os
from pathlib import Path
import stat
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import container_component_artifacts as bundles, engine_artifacts as artifacts
from scripts import current_ci_image as image
from tests.current_ci_5522_component import current_receipt, engine_binding

INPUT = ROOT / 'tests/fixtures/current_ci_5522/shared-cli.json'
INPUT_SHA256 = 'c472aee4b9c1c072e7bf948b9fa4b7255f1dabec4264209b027f2bd5d269fe47'


def frozen_input():
    raw = INPUT.read_bytes()
    image.require(image.sha(raw) == INPUT_SHA256, 'closed shared CLI input differs')
    value = json.loads(raw)
    image.require(set(value) == {'version', 'kind', 'commit', 'source_fingerprint', 'cli_sha256',
        'receipt_sha256', 'receipt', 'tuple_sha256', 'orchestration_sha256'}
        and type(value['version']) is int and value['version'] == 1
        and value['kind'] == 'current-ci-shared-cli-v1', 'closed shared CLI input required')
    return value


def shared_cli(cli, receipt, expected):
    def read(path, mode, limit):
        path = Path(path)
        before = path.lstat()
        image.require(path == path.resolve(strict=True) and stat.S_ISREG(before.st_mode)
            and stat.S_IMODE(before.st_mode) == mode and before.st_uid == os.getuid()
            and before.st_nlink == 1 and before.st_size <= limit, 'immutable shared input required')
        raw = path.read_bytes()
        image.require(image.stable(before) == image.stable(path.lstat())
                      and len(raw) == before.st_size, 'shared input changed')
        return raw
    record = read(receipt, 0o444, 262144)
    image.require(image.sha(record) == expected['receipt_sha256']
        and json.loads(record) == expected['receipt'], 'original shared CLI receipt differs')
    binary = read(cli, 0o555, 128 * 1024 * 1024)
    image.require(image.sha(binary) == expected['cli_sha256'], 'shared CLI bytes differ')
    return binary


def frozen_bundle(path, expected, shared):
    path = Path(path).absolute()
    image.require(path == path.resolve(strict=True), 'canonical frozen bundle path required')
    before = {}
    for directory in (path, path / 'guardians'):
        info = directory.lstat()
        image.require(stat.S_ISDIR(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o555
                      and info.st_uid == os.getuid(), 'immutable owned bundle directory required')
        before[directory] = image.stable(info)
    for name in ('bundle.json', *expected['sha256']):
        artifact = path / name
        info = artifact.lstat()
        mode, limit = (0o444, 262144) if artifact.suffix == '.json' else (0o555, 128 * 1024 * 1024)
        image.require(stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == mode
            and info.st_uid == os.getuid() and info.st_nlink == 1 and info.st_size <= limit,
            'bounded immutable owned bundle artifact required')
        before[artifact] = image.stable(info)
    record = bundles._load(path)
    image.require(record == expected and record['build']['commit'] == shared['commit']
        and record['build']['source_fingerprint'] == shared['source_fingerprint']
        and record['sha256']['agent-workflow'] == shared['cli_sha256'],
        'original frozen bundle provenance differs')
    image.require(all(image.stable(item.lstat()) == identity for item, identity in before.items()),
                  'frozen bundle changed during verification')
    return record


def produce(output, repository, cli, receipt, bundle):
    expected = frozen_input()
    image.require(all(expected[name] is not None for name in ('cli_sha256', 'receipt_sha256',
        'receipt', 'tuple_sha256', 'orchestration_sha256')),
        'qualified shared CLI artifacts missing; producer remains held')
    frozen = engine_binding()['bundle']
    image.require(frozen is not None, 'qualified current engine artifacts missing; producer remains held')
    actual_image = current_receipt()  # Reuse the existing independently inspected image.
    raw = shared_cli(cli, receipt, expected)
    original = expected['receipt']
    image.require(original['commit'] == expected['commit']
        and original['source_fingerprint'] == expected['source_fingerprint']
        and original['binary_sha256'] == expected['cli_sha256']
        and original['archive_verified_before_after'] is True,
        'shared CLI source provenance differs')
    record = frozen_bundle(bundle, frozen, expected)
    output = Path(output).absolute()
    image.require(output == output.resolve() and not output.exists(), 'fresh canonical artifact directory required')
    # Verify the same closed archive before and after copying. Its context also
    # verifies source bytes at exit; no compiler or artifact execution occurs.
    with artifacts._archive(repository, expected['commit']) as (source, fingerprint):
        image.require(fingerprint == expected['source_fingerprint'], 'shared CLI archive differs')
        output.mkdir(mode=0o700)
        staged = output / bundles._digest(artifacts._json(record['build']))
        bundles.stage_bundle(bundle, staged)
        image.require(shared_cli(cli, receipt, expected) == raw, 'original shared CLI changed')
        image.require(frozen_bundle(bundle, frozen, expected) == record
            and frozen_bundle(staged, frozen, expected) == record, 'frozen bundle changed during reuse')
        image.require(bundles.source_fingerprint(repository, expected['commit'], source)
                      == expected['source_fingerprint'], 'shared CLI archive differs after reuse')
    value = {'version': 1, 'kind': 'current-ci-shared-artifacts-v1',
        'input_sha256': image.sha(INPUT.read_bytes()), 'producer_sha256': image.sha(Path(__file__).read_bytes()),
        'original_cli_producer_receipt': original, 'cli_rebuilt': False,
        'bundle': record, 'bundle_path': str(staged),
        'cli_path': str(staged / 'agent-workflow'),
        'image_receipt_sha256': image.sha(Path(os.environ['CF_CURRENT_CI_IMAGE_RECEIPT']).read_bytes()),
        'image_id': actual_image['image_id'], 'application_runtime_qualified': False, 'released': False}
    path = output / 'current-ci-artifacts.json'
    path.write_bytes(image.canonical(value) + b'\n')
    path.chmod(0o444)
    print(json.dumps({'receipt': str(path), 'sha256': image.sha(path.read_bytes()),
                      'cli': value['cli_path'], 'bundle': str(staged)}))
    return value


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('output', 'repository', 'cli', 'receipt', 'bundle'):
        parser.add_argument('--' + name, type=Path, required=True)
    produce(**vars(parser.parse_args()))
