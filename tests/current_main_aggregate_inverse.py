"""Closed source-only composition of separately reviewed main and aggregate factors.

The fixed data retains exact old documents from both original commits. It grants
no runtime authority, package identity, admission or qualification evidence.
"""
import hashlib
import json
from pathlib import Path

MANIFEST = Path(__file__).with_name('fixtures') / 'current_main_aggregate_inverse.json'
MANIFEST_SHA256 = 'c3b36ddbf7c0c523d28fd0c43a3005dd2230745c298b6d6fa4f1c1b98babf8ef'
FILES = frozenset(('cf_workflows/installed_selected_state.py',
    'cf_workflows/installed_workflows.py',
    'cf_workflows/workflows/dk-pr-fix/workflows/helpers/action.py',
    'cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix/runtime_controls.py',
    'cf_workflows/workflows/dk-pr-fix/closure.json'))


def _witness():
    with MANIFEST.open('rb') as stream:
        raw = stream.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024 or hashlib.sha256(raw).hexdigest() != MANIFEST_SHA256:
        raise ValueError('main and aggregate source witness changed')
    value = json.loads(raw)
    if (set(value) != {'version', 'kind', 'aggregate', 'component', 'files'} or
            type(value['version']) is not int or value['version'] != 1 or
            value['kind'] != 'current-main-aggregate-source-factor-v1' or
            value['aggregate'] != '37ffe12857e716ffc8816b1ed2dd666cf035c1ce' or
            value['component'] != 'e9108c088f0bb5b5ea7ba735d6e78eebd1dde333' or
            set(value['files']) != FILES):
        raise ValueError('main and aggregate source witness scope changed')
    return value


def is_current(path, raw):
    row = _witness()['files'].get(path)
    return row is not None and type(raw) is bytes and len(raw) == row['current_bytes'] and \
        hashlib.sha256(raw).hexdigest() == row['current_sha256']


def restore(owner, path, raw):
    document = _witness()
    if type(owner) is not str or owner not in ('aggregate', 'component') or path not in FILES or type(raw) is not bytes:
        raise ValueError('unknown main and aggregate source factor')
    row = document['files'][path]
    target = row['targets'].get(owner)
    if target is None or target['commit'] != document[owner] or type(target['text']) is not str:
        raise ValueError('main and aggregate source factor owner differs')
    original = target['text'].encode()
    if len(original) != target['bytes'] or hashlib.sha256(original).hexdigest() != target['sha256']:
        raise ValueError('whole original main and aggregate source changed')
    if raw != original and not is_current(path, raw):
        raise ValueError('whole current main and aggregate source changed')
    return original
