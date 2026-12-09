"""Closed installed issue factor with unchanged repository-owner documents."""
import hashlib
import json
from pathlib import Path

MANIFEST = Path(__file__).parent / 'fixtures/installed_repository_issue_inverse.json'
MANIFEST_SHA256 = '984b4d17e5ec95f6af3a0d371f11d667c8e01bedb9890e7f36b0c5600dd756a8'
ACTION = 'cf_workflows/workflows/dk-pr-fix/workflows/helpers/action.py'
INSTALLED = frozenset(('cf_workflows/installed_admission.py', 'cf_workflows/installed_workflows.py'))
CURRENT = INSTALLED | {'cf_workflows/drafting.py', 'cf_workflows/installed_plans.py'}
OWNER = '9c08c7f4d1a83156dc53371acc241268f6ced2fa'


def _witness():
    body = MANIFEST.read_bytes()
    if hashlib.sha256(body).hexdigest() != MANIFEST_SHA256:
        raise ValueError('installed issue source witness changed')
    value = json.loads(body)
    if (value['version'], value['kind'], value['source_witness_sha256'],
            value['historical_commit'], value['owner_commit'], set(value['historical']),
            set(value['current'])) != (1, 'installed-repository-issue-source-factor-v1',
            '3c20bd7169cab1fb96182ae1b20e6cd9a17e8b0b1d83f20277e34a93d4922f49',
            '2d932810449440e9210ef695e917a1968bde9bff', OWNER, INSTALLED | {ACTION}, CURRENT):
        raise ValueError('installed issue source witness scope changed')
    if any(row['owner']['commit'] != OWNER for row in value['historical'].values()):
        raise ValueError('installed issue source owner changed')
    return value


def _replace(raw, changes):
    lines = raw.decode().splitlines(keepends=True)
    for change in reversed(changes):
        start, stop = change['start'], change['stop']
        if ''.join(lines[start:stop]) != change['current']:
            raise ValueError('installed issue source seam changed')
        lines[start:stop] = change['original'].splitlines(keepends=True)
    return ''.join(lines).encode()


def restore_current(path, raw):
    """Remove this facade only, preserving independent main changes."""
    if path not in CURRENT or type(raw) is not bytes:
        raise ValueError('source is outside the installed issue current factor')
    row = _witness()['current'][path]
    observed = hashlib.sha256(raw).hexdigest()
    if observed == row['without_issue_sha256'] and len(raw) == row['without_issue_bytes']:
        return raw
    if observed != row['sha256'] or len(raw) != row['bytes']:
        raise ValueError('whole current installed issue source changed')
    result = _replace(raw, row['changes'])
    if (hashlib.sha256(result).hexdigest(), len(result)) != (
            row['without_issue_sha256'], row['without_issue_bytes']):
        raise ValueError('whole original installed issue source changed')
    return result


def restore_owner(owner, path, raw):
    """Authenticate the original shared join to its exact repository owner."""
    if owner != 'repository' or path not in INSTALLED | {ACTION} or type(raw) is not bytes:
        raise ValueError('source is outside the installed issue owner factor')
    row = _witness()['historical'][path]
    target = row['owner']
    if raw == target['source'].encode() and hashlib.sha256(raw).hexdigest() == target['sha256']:
        return raw
    if len(raw) != row['current_bytes'] or hashlib.sha256(raw).hexdigest() != row['current_sha256']:
        raise ValueError('whole shared installed issue source changed')
    result = _replace(raw, target['changes'])
    if result != target['source'].encode() or hashlib.sha256(result).hexdigest() != target['sha256']:
        raise ValueError('whole installed issue owner source changed')
    return result


def historical_source(path):
    """Rebuild the named shared document from its unchanged archived owner.

    Original line coordinates and complete SHA/length checks authenticate both
    documents without requiring the unadvertised original Git objects.
    """
    if path not in INSTALLED | {ACTION}:
        raise ValueError('source is outside the installed issue owner factor')
    row = _witness()['historical'][path]
    target = row['owner']
    original = target['source'].encode()
    if hashlib.sha256(original).hexdigest() != target['sha256']:
        raise ValueError('whole archived installed issue owner changed')
    lines = original.decode().splitlines(keepends=True)
    for change in target['changes']:
        start = change['start']
        older = change['original'].splitlines(keepends=True)
        if lines[start:start + len(older)] != older:
            raise ValueError('archived installed issue source seam changed')
        lines[start:start + len(older)] = change['current'].splitlines(keepends=True)
    result = ''.join(lines).encode()
    if len(result) != row['current_bytes'] or hashlib.sha256(result).hexdigest() != row['current_sha256']:
        raise ValueError('whole archived installed issue source changed')
    return result
