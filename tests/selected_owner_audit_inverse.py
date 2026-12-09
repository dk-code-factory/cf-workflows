"""Exact historical selected-owner audit relation; no live-checkout admission."""
import hashlib
import json
from pathlib import Path

MANIFEST = Path(__file__).with_name('fixtures')/'selected_owner_audit_inverse.json'
MANIFEST_SHA256 = '54717fb169684b033181af08dd969db87d974bdde30a399c2956bce70f5bfee1'
PATH = 'cf_workflows/installed_selected_state.py'
SELECTED_OWNER = '4b882a6156ef469631aad66845d2808d4bd69576'
SELECTED_SHA256 = '5b3a1fb825998f86e98267fd8da3852ec21d1ff60d2ac04effa25ca410890911'
ORIGINAL = 'f327e8fdb6c91e37f00fa2c43703ab6665d0680a'
ORIGINAL_SHA256 = 'b857b34f9e0ad15b81b3cb12d4c8a7a8fcd414d209471ee36de138c7ca317af4'


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _witness():
    body = MANIFEST.read_bytes()
    if _sha(body) != MANIFEST_SHA256:
        raise ValueError('historical selected audit witness changed')
    document = json.loads(body)
    if (set(document) != {'version', 'kind', 'current_audit'} or
            document['version'] != 1 or
            document['kind'] != 'historical-selected-owner-audit-inverse-v1'):
        raise ValueError('historical selected audit witness scope changed')
    row = document['current_audit']
    if (row['path'], row['current_owner_commit'], row['current_sha256'],
            row['original_commit'], row['original_sha256'], len(row['changes'])) != (
            PATH, SELECTED_OWNER, SELECTED_SHA256, ORIGINAL, ORIGINAL_SHA256, 2):
        raise ValueError('historical selected audit owner changed')
    original = row['original_source'].encode()
    if _sha(original) != ORIGINAL_SHA256:
        raise ValueError('historical selected audit original changed')
    return row, original


def selected_owner_source():
    """Reconstruct the named historical owner, never the current checkout."""
    row, original = _witness()
    lines = original.decode().splitlines(keepends=True)
    for change in row['changes']:
        start = change['start']
        stop = start + len(change['original'].splitlines(keepends=True))
        if ''.join(lines[start:stop]) != change['original']:
            raise ValueError('historical selected audit original seam changed')
        lines[start:stop] = change['current'].splitlines(keepends=True)
    result = ''.join(lines).encode()
    if len(result) != row['current_bytes'] or _sha(result) != SELECTED_SHA256:
        raise ValueError('historical selected audit source changed')
    return result


def restore_current_audit(path, raw):
    """Retain the original API label for the frozen two-seam source factor."""
    if path != PATH or type(raw) is not bytes:
        raise ValueError('source is outside the historical selected audit factor')
    row, original = _witness()
    if raw == original:
        return raw
    if len(raw) != row['current_bytes'] or _sha(raw) != SELECTED_SHA256:
        raise ValueError('historical selected audit source changed')
    lines = raw.decode().splitlines(keepends=True)
    for change in reversed(row['changes']):
        start, stop = change['start'], change['stop']
        if ''.join(lines[start:stop]) != change['current']:
            raise ValueError('historical selected audit seam changed')
        lines[start:stop] = change['original'].splitlines(keepends=True)
    result = ''.join(lines).encode()
    if result != original or _sha(result) != ORIGINAL_SHA256:
        raise ValueError('historical selected audit original changed')
    return result
