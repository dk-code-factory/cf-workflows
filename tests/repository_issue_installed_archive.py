"""Authenticate the original issue-family rows, separately from live joins.

These are the unchanged installed and closure rows from the original
repository-issue-original-source-v1 witness. They accept only their named
historical source and target documents; they do not describe current code.
"""
import hashlib
import json
from pathlib import Path

MANIFEST = Path(__file__).parent / 'fixtures/repository_issue_installed_archive.json'
MANIFEST_SHA256 = '6a20f811f2517e2d7a21bb5d55db97adf9c01e9cda26971662e47f096ebc8dee'
SOURCE_WITNESS_SHA256 = '110e47c9728ae6aafedde5ad27a5c2c5b3af65c92e951f10451882f4afd27ad9'
FILES = frozenset(('cf_workflows/drafting.py', 'cf_workflows/installed_admission.py',
    'cf_workflows/installed_plans.py', 'cf_workflows/installed_workflows.py',
    'cf_workflows/workflows/dk-pr-fix/closure.json'))
COMMIT = '21126f91181a48e509e4b69374f77e2fb2818e66'
BASE = 'f327e8fdb6c91e37f00fa2c43703ab6665d0680a'


def archive():
    raw = MANIFEST.read_bytes()
    if hashlib.sha256(raw).hexdigest() != MANIFEST_SHA256:
        raise ValueError('original installed issue witness changed')
    value = json.loads(raw)
    if set(value) != {'version', 'kind', 'commit', 'base', 'files'} or (
            value['version'], value['kind'], value['commit'], value['base'],
            set(value['files'])) != (1, 'repository-issue-original-source-v1', COMMIT, BASE, FILES):
        raise ValueError('original installed issue witness scope changed')
    return value


def restore(path, raw):
    """Apply exact original seams to an authenticated historical document."""
    if path not in FILES or type(raw) is not bytes:
        raise ValueError('source is outside the original installed issue archive')
    row = archive()['files'][path]
    observed = hashlib.sha256(raw).hexdigest()
    if observed == row['before_sha256']:
        return raw
    if observed != row['after_sha256']:
        raise ValueError('whole original installed issue source changed')
    for change in row['changes']:
        newer, older = change['new'].encode(), change['old'].encode()
        if raw.count(newer) != 1:
            raise ValueError('original installed issue seam changed')
        raw = raw.replace(newer, older, 1)
    if hashlib.sha256(raw).hexdigest() != row['before_sha256']:
        raise ValueError('whole original installed issue target differs')
    return raw
