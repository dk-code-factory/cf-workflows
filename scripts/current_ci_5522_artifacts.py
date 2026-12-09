#!/usr/bin/env python3
"""Reuse the closed shared current-CI CLI; build only its canonical guardians.

This component producer does not rebuild a CLI, run a workflow or qualify a
release. The original producer receipt stays intact in the resulting evidence.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import container_component_artifacts as bundles, engine_artifacts as artifacts
from scripts import current_ci_image as image
from tests.current_ci_5522_component import current_receipt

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


def produce(output, repository, cli, receipt, go):
    expected = frozen_input()
    image.require(all(expected[name] is not None for name in ('cli_sha256', 'receipt_sha256',
        'receipt', 'tuple_sha256', 'orchestration_sha256')),
        'qualified shared CLI artifacts missing; producer remains held')
    actual_image = current_receipt()  # Reuse the existing independently inspected image.
    raw = shared_cli(cli, receipt, expected)
    original = expected['receipt']
    image.require(original['commit'] == expected['commit']
        and original['source_fingerprint'] == expected['source_fingerprint']
        and original['binary_sha256'] == expected['cli_sha256']
        and original['archive_verified_before_after'] is True,
        'shared CLI source provenance differs')
    output = Path(output).absolute()
    image.require(output == output.resolve() and not output.exists(), 'fresh canonical artifact directory required')
    output.mkdir(mode=0o700)
    compiler = original['compiler']
    identity = {'toolchain': {**compiler['tools'], 'settings_sha256': image.sha(image.canonical(compiler['settings']))},
        'flags': ['build', '-ldflags', original['flags'], './cmd/agent-workflow'],
        'environment': {'sha256': original['environment_sha256']}}
    def reuse(source, destination):
        image.require(bundles.source_fingerprint(repository, expected['commit'], source)
                      == expected['source_fingerprint'], 'shared CLI archive differs')
        image.require(shared_cli(cli, receipt, expected) == raw, 'shared CLI changed during reuse')
        destination.write_bytes(raw)
        destination.chmod(0o555)
    cached = artifacts.build_once(repository, expected['commit'], output / 'cli-cache', identity, reuse)
    image.require(Path(shutil.which('go')).resolve(strict=True) == Path(go).resolve(strict=True),
                  'explicit original Go executable required on PATH')
    bundle = bundles.build_bundle(repository, expected['commit'], cached, output / 'bundle-cache',
                                  build_timeout_seconds=60)
    bundles.stage_bundle(bundle, output / 'consumer')
    image.require(shared_cli(cli, receipt, expected) == raw, 'original shared CLI changed')
    value = {'version': 1, 'kind': 'current-ci-shared-artifacts-v1',
        'input_sha256': image.sha(INPUT.read_bytes()), 'producer_sha256': image.sha(Path(__file__).read_bytes()),
        'original_cli_producer_receipt': original, 'cli_rebuilt': False,
        'bundle': bundles._load(bundle), 'bundle_path': str(bundle),
        'cli_path': str(output / 'consumer/agent-workflow'),
        'image_receipt_sha256': image.sha(Path(os.environ['CF_CURRENT_CI_IMAGE_RECEIPT']).read_bytes()),
        'image_id': actual_image['image_id'], 'application_runtime_qualified': False, 'released': False}
    path = output / 'current-ci-artifacts.json'
    path.write_bytes(image.canonical(value) + b'\n')
    path.chmod(0o444)
    print(json.dumps({'receipt': str(path), 'sha256': image.sha(path.read_bytes()),
                      'cli': value['cli_path'], 'bundle': str(bundle)}))
    return value


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('output', 'repository', 'cli', 'receipt', 'go'):
        parser.add_argument('--' + name, type=Path, required=True)
    produce(**vars(parser.parse_args()))
