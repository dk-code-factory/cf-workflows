"""Authenticate the original Reply helper bundle; no current runtime authority."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import tempfile

from cf_workflows import package


_JOIN_SHA256 = '0731158091a62d3149d911c5ab3a6e0b5d614619acc8d6521c8c5355755f78c2'


def _joined_source(name, raw, expected, error):
    """Join sealed current bytes to the unchanged historical witness layer."""
    if hashlib.sha256(raw).hexdigest() == expected:
        return raw
    path = Path(__file__).parent / 'fixtures/issue_alternatives/historical_source_join.json'
    document = path.read_bytes()
    if hashlib.sha256(document).hexdigest() != _JOIN_SHA256:
        raise ValueError('historical Issue source join differs')
    value = json.loads(document)
    if (value.get('version'), value.get('kind'), value.get('witness_sha256')) != (
            1, 'historical-issue-current-source-join-v1',
            '732c0f8aee1e3fe41fc2ef4be2429a0e8028fdd2eb456878e73ac9ddd07fcc1e'):
        raise ValueError('historical Issue source join scope differs')
    row = value['files'].get(name)
    if row is None or row['current_sha256'] != hashlib.sha256(raw).hexdigest() or row['target_sha256'] != expected:
        raise ValueError(error)
    lines = raw.decode().splitlines(keepends=True)
    for cut in reversed(row['changes']):
        if ''.join(lines[cut['start']:cut['stop']]) != cut['current']:
            raise ValueError('historical Issue current source seam differs')
        lines[cut['start']:cut['stop']] = cut['original'].splitlines(keepends=True)
    joined = ''.join(lines).encode()
    if hashlib.sha256(joined).hexdigest() != expected:
        raise ValueError('whole historical Issue source join target differs')
    return joined


def reply_helper_manifest():
    """Return the fixed original manifest DATA, never a current helper claim."""
    path = Path(__file__).parent / 'fixtures/issue_alternatives/historical_reply_helper_manifest.json'
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != '732c0f8aee1e3fe41fc2ef4be2429a0e8028fdd2eb456878e73ac9ddd07fcc1e':
        raise ValueError('historical Reply helper manifest differs')
    value = json.loads(raw)
    if (value['version'], value['kind'], value['source_commit'], len(value['files'])) != (
            1, 'historical-reply-canonical-helper-manifest-v1',
            'f327e8fdb6c91e37f00fa2c43703ab6665d0680a', 82):
        raise ValueError('historical Reply helper manifest scope differs')
    return value


@contextmanager
def reply_helpers():
    """Stage the exact old 82-file helper bundle by closed literal inverses."""
    witness = reply_helper_manifest()
    with tempfile.TemporaryDirectory(prefix='cf-original-reply-helpers-') as temporary:
        target = Path(temporary) / 'helpers'
        target.mkdir()
        for name, expected in witness['files'].items():
            relative = Path(name)
            if relative.is_absolute() or any(p in ('.', '..') for p in relative.parts):
                raise ValueError('historical Reply helper path differs')
            raw = (package.ROOT / 'workflows/helpers' / relative).read_bytes()
            change = witness['changed_files'].get(name)
            expected_current = change['current_sha256'] if change is not None else expected
            raw = _joined_source(name, raw, expected_current, 'whole current Reply helper source differs')
            if change is not None:
                if hashlib.sha256(raw).hexdigest() != change['current_sha256']:
                    raise ValueError('whole current Reply helper source differs')
                lines = raw.decode().splitlines(keepends=True)
                for cut in reversed(change['changes']):
                    if ''.join(lines[cut['start']:cut['stop']]) != cut['current']:
                        raise ValueError('historical Reply helper seam differs')
                    lines[cut['start']:cut['stop']] = cut['original'].splitlines(keepends=True)
                raw = ''.join(lines).encode()
            if hashlib.sha256(raw).hexdigest() != expected:
                raise ValueError('whole historical Reply helper source differs')
            path = target / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
        yield target
