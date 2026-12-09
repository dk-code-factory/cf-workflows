"""Authenticate the issue admission factor before older whole-source proofs.

The original issue row keeps its exact historical targets. The current join
removes that same guard from the merged depth and persistence implementation;
it neither removes those independent guards nor supplies runtime authority.
"""
import hashlib
import json
from pathlib import Path

PATH = 'cf_workflows/admission.py'
PREFIX = 'cf_workflows/workflows/dk-pr-fix/workflows/helpers/'
BACKEND = frozenset(PREFIX + name for name in (
    'action.py', 'prfix/app.py', 'prfix/drafting.py', 'prfix/preparation.py',
    'prfix/prepare.py', 'prfix/publication.py', 'prfix/publishing.py'))
MANIFEST = Path(__file__).parent / 'fixtures/repository_issue_original_inverse.json'
MANIFEST_SHA256 = '2c74441e26b2568abcb0389bf4da0831827d3624693ec49c7aed5ef7e10bab7a'


def _witness():
    body = MANIFEST.read_bytes()
    if hashlib.sha256(body).hexdigest() != MANIFEST_SHA256:
        raise AssertionError('repository issue inverse witness changed')
    witness = json.loads(body)
    if (witness['version'], witness['kind'], witness['commit'], witness['base'], set(witness['files'])) != (
            1, 'repository-issue-original-source-v1', '21126f91181a48e509e4b69374f77e2fb2818e66',
            'f327e8fdb6c91e37f00fa2c43703ab6665d0680a', {PATH, *BACKEND}):
        raise AssertionError('repository issue inverse scope changed')
    if set(witness['current_backend']) != BACKEND:
        raise AssertionError('repository issue backend inverse scope changed')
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


def restore_backend(name, raw):
    """Remove only the issue delta, retaining current main's other guards."""
    if name not in BACKEND or type(raw) is not bytes:
        raise ValueError('source is outside the repository issue backend factor')
    if name == PREFIX + 'action.py':
        import selected_current_continuation_inverse as continuation
        raw = continuation.before_repository_backend(name, raw)
    witness = _witness()
    row, current = witness['files'][name], witness['current_backend'][name]
    observed = hashlib.sha256(raw).hexdigest()
    changes = row['changes']
    if observed in (row['before_sha256'], current['without_issue_sha256']):
        return raw
    if observed == current['sha256']:
        if len(raw) != current['bytes']:
            raise ValueError('current repository issue backend byte count differs')
        expected, size = current['without_issue_sha256'], current['without_issue_bytes']
        changes = current.get('changes', changes)
    elif observed == row['after_sha256']:
        expected, size = row['before_sha256'], None
    else:
        raise ValueError('whole repository issue backend source changed')
    for change in changes:
        newer, older = change['new'].encode(), change['old'].encode()
        if raw.count(newer) != 1:
            raise ValueError('repository issue backend guard seam changed')
        raw = raw.replace(newer, older, 1)
    if hashlib.sha256(raw).hexdigest() != expected or size is not None and len(raw) != size:
        raise ValueError('whole original repository issue backend differs')
    return raw


def original(case, name, raw):
    if name == PATH:
        return restore_admission(raw)
    if name not in BACKEND:
        return raw
    try:
        return restore_backend(name, raw)
    except ValueError as error:
        # Preserve the existing frozen action/app refusal categories.
        if name == PREFIX + 'action.py':
            raise
        raise AssertionError(str(error)) from error
