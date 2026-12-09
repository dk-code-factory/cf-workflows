"""Closed DATA-only codec factor for immutable historical source proofs.

This authenticates the checkout before joining fixed historical source
documents. It grants no execution, installed package identity, source authority,
or acceptance evidence.
"""
import hashlib
import json
from pathlib import Path

MANIFEST = Path(__file__).with_name('fixtures') / 'runtime_json_scalar_inverse.json'
MANIFEST_SHA256 = '00b3a357aeecfd21b82b4804bc4db65a22f8dcfa9cc4a4ad838b4041e384d553'
FILES = ('cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix/runtime_controls.py',
         'cf_workflows/workflows/dk-pr-fix/closure.json')


def _witness():
    with MANIFEST.open('rb') as stream:
        body = stream.read(256 * 1024 + 1)
    if len(body) > 256 * 1024 or hashlib.sha256(body).hexdigest() != MANIFEST_SHA256:
        raise ValueError('runtime JSON scalar inverse witness changed')
    document = json.loads(body)
    if (set(document) != {'version', 'kind', 'current', 'base', 'component', 'files'} or
            type(document['version']) is not int or document['version'] != 1 or
            document['kind'] != 'runtime-json-scalar-original-source-v1' or
            document['current'] != 'c8aedd86674e9c0e7f8fc4873693bb5cb693f83b' or
            document['base'] != '0441802afb3a7a22eb19362fbd6c001bf6759705' or
            document['component'] != 'e9108c088f0bb5b5ea7ba735d6e78eebd1dde333' or
            set(document['files']) != set(FILES)):
        raise ValueError('runtime JSON scalar inverse witness schema changed')
    for name, row in document['files'].items():
        sides = ('checkout', 'current', 'original') + (('component',) if name == FILES[0] else ())
        if set(row) != {*sides, 'changes'}:
            raise ValueError('runtime JSON scalar inverse row changed')
        for side in sides:
            entry = row[side]
            if (set(entry) != {'sha256', 'bytes', 'text'} or type(entry['text']) is not str or
                    type(entry['bytes']) is not int):
                raise ValueError('runtime JSON scalar inverse source descriptor changed')
            raw = entry['text'].encode('utf-8')
            if len(raw) != entry['bytes'] or hashlib.sha256(raw).hexdigest() != entry['sha256']:
                raise ValueError('runtime JSON scalar inverse whole source changed')
        raw = row['current']['text'].encode('utf-8')
        if type(row['changes']) is not list or not row['changes']:
            raise ValueError('runtime JSON scalar inverse replacements changed')
        for change in row['changes']:
            if (set(change) != {'new', 'old'} or type(change['new']) is not str or
                    not change['new'] or type(change['old']) is not str):
                raise ValueError('runtime JSON scalar inverse replacement changed')
            newer, older = change['new'].encode('utf-8'), change['old'].encode('utf-8')
            if raw.count(newer) != 1:
                raise ValueError('runtime JSON scalar inverse seam is not unique')
            raw = raw.replace(newer, older, 1)
        if raw != row['original']['text'].encode('utf-8'):
            raise ValueError('runtime JSON scalar inverse did not restore whole original')
    return document


def restore(path, raw):
    if type(path) is not str or path not in FILES or type(raw) is not bytes:
        raise ValueError('unknown runtime JSON scalar inverse source')
    row = _witness()['files'][path]
    original, current = (row[side]['text'].encode('utf-8') for side in ('original', 'current'))
    if raw == original:
        return raw
    # Authenticate this checkout before joining the immutable historical factor.
    if raw == row['checkout']['text'].encode('utf-8'):
        raw = current
    if raw != current:
        raise ValueError('runtime JSON scalar inverse current source changed')
    for change in row['changes']:
        newer, older = change['new'].encode('utf-8'), change['old'].encode('utf-8')
        if raw.count(newer) != 1:
            raise ValueError('runtime JSON scalar inverse seam is not unique')
        raw = raw.replace(newer, older, 1)
    if raw != original:
        raise ValueError('runtime JSON scalar inverse did not restore whole original')
    return raw


def restore_component(path, raw):
    """Join only the runtime reader to its exact pre-cache component source."""
    if type(path) is not str or path != FILES[0] or type(raw) is not bytes:
        raise ValueError('unknown runtime JSON component source')
    row = _witness()['files'][path]
    target = row['component']['text'].encode('utf-8')
    if raw not in (row['checkout']['text'].encode('utf-8'), target):
        raise ValueError('runtime JSON component current source changed')
    return target
