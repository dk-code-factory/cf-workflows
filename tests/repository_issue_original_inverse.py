"""Authenticate the issue admission factor before older whole-source proofs.

The original issue row keeps its exact historical targets. The current join
removes that same guard from the merged depth and persistence implementation;
it neither removes those independent guards nor supplies runtime authority.
"""
import hashlib
import json
from pathlib import Path

PATH = 'cf_workflows/admission.py'
MANIFEST = Path(__file__).parent / 'fixtures/repository_issue_original_inverse.json'
MANIFEST_SHA256 = 'a5fc0c7bd967c9e316eebfe75eae043afa9f73e984fb909685c2e71be2b7349c'


def _witness():
    body = MANIFEST.read_bytes()
    if hashlib.sha256(body).hexdigest() != MANIFEST_SHA256:
        raise AssertionError('repository issue inverse witness changed')
    witness = json.loads(body)
    if (witness['version'], witness['kind'], witness['commit'], witness['base'], set(witness['files'])) != (
            1, 'repository-issue-original-source-v1', '21126f91181a48e509e4b69374f77e2fb2818e66',
            'f327e8fdb6c91e37f00fa2c43703ab6665d0680a', {PATH}):
        raise AssertionError('repository issue admission inverse scope changed')
    return witness


def restore_admission(raw):
    witness = _witness()
    row, current = witness['files'][PATH], witness['current_admission']
    observed = hashlib.sha256(raw).hexdigest()
    if observed in (row['before_sha256'], current['without_issue_sha256']):
        return raw
    if observed == current['sha256']:
        if len(raw) != current['bytes']:
            raise AssertionError('current issue admission byte count differs')
        expected, size = current['without_issue_sha256'], current['without_issue_bytes']
    elif observed == row['after_sha256']:
        expected, size = row['before_sha256'], None
    else:
        raise AssertionError('whole issue admission source changed')
    for change in row['changes']:
        newer, older = change['new'].encode(), change['old'].encode()
        if raw.count(newer) != 1:
            raise AssertionError('issue admission guard seam changed')
        raw = raw.replace(newer, older, 1)
    if hashlib.sha256(raw).hexdigest() != expected or size is not None and len(raw) != size:
        raise AssertionError('whole original issue admission source differs')
    return raw


def original(case, name, raw):
    return restore_admission(raw) if name == PATH else raw
