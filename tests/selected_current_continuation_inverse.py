"""Authenticated continuation source joins and exact whole-source inverses."""
import ast
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT/'tests/fixtures/selected_current_continuation/inverse.json'
MANIFEST_SHA256 = '06804cb3025625d81702c02c5bcee0401aee99364a47ee33b01f4a48ea1413fa'
JOIN = MANIFEST.with_name('current_join.json')
JOIN_SHA256 = '0927d29a7524b9c32ea9ae2140c5381fbe6aa67af2722ace7254e7efeaca1b2d'
PREFIX = 'cf_workflows/workflows/dk-pr-fix/workflows/helpers/'
HISTORY = PREFIX+'prfix/selected_checklist_history.py'
APPLIED = PREFIX+'prfix/selected_applied.py'
JOIN_PATHS = {PREFIX+'action.py', PREFIX+'prfix/selected_current_action.py'}


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _seams(raw, changes):
    lines = raw.decode().splitlines(keepends=True)
    for change in reversed(changes):
        start, stop = change['start'], change['stop']
        if ''.join(lines[start:stop]) != change['current']:
            raise ValueError('current selected continuation seam changed')
        lines[start:stop] = change['original'].splitlines(keepends=True)
    return ''.join(lines).encode()


def restore_current(path, raw, *, pre_activation=False):
    """Remove only authenticated later guards from the historical proof input."""
    witness = JOIN.read_bytes()
    if _sha(witness) != JOIN_SHA256:
        raise ValueError('selected continuation join witness changed')
    document = json.loads(witness)
    if (document['version'] != 1 or document['kind'] != 'selected-continuation-current-join'
            or document['owner'] != 'selected'
            or document['owner_commits'] != {'selected': '4b882a6156ef469631aad66845d2808d4bd69576'}
            or set(document['files']) != JOIN_PATHS
            or path not in (document['pre_activation'] if pre_activation else JOIN_PATHS)):
        raise ValueError('selected continuation join owner changed')
    rows = document['pre_activation'] if pre_activation else document['files']
    if pre_activation and set(rows) != {PREFIX+'action.py', PREFIX+'prfix/selected_applied.py'}:
        raise ValueError('selected continuation prior owner changed')
    row = rows[path]
    if _sha(raw) == row['target_sha256'] and len(raw) == row['target_size']:
        return raw
    earlier = document['earlier_action_join']
    if (not pre_activation and path == PREFIX+'action.py'
            and _sha(raw) == earlier['sha256'] and len(raw) == earlier['bytes']):
        for change in earlier['changes']:
            newer, older = change['new'].encode(), change['old'].encode()
            if raw.count(newer) != 1:
                raise ValueError('earlier selected owner seam changed')
            raw = raw.replace(newer, older, 1)
        if _sha(raw) != row['target_sha256'] or _sha(raw) != earlier['owner_sha256']:
            raise ValueError('earlier selected owner source changed')
        return raw
    if _sha(raw) != row['current_sha256'] or len(raw) != row['current_size']:
        raise ValueError('current selected continuation source changed')
    result = _seams(raw, row['changes'])
    if _sha(result) != row['target_sha256'] or len(result) != row['target_size']:
        raise ValueError('selected continuation join target changed')
    return result


def restore(path, raw):
    witness = MANIFEST.read_bytes()
    if _sha(witness) != MANIFEST_SHA256:
        raise ValueError('selected continuation source witness changed')
    row = json.loads(witness)['files'][path]
    if path in JOIN_PATHS:
        raw = restore_current(path, raw)
    elif path == APPLIED:
        raw = _restore_terminal_source(path, raw)
    if _sha(raw) != row['current_sha256']:
        raise ValueError('current selected continuation source changed')
    result = _seams(raw, row['changes'])
    if (result != row['original'].encode() or _sha(result) != row['original_sha256']
            or ast.dump(ast.parse(result)) != ast.dump(ast.parse(row['original']))):
        raise ValueError('whole original selected action source changed')
    return result


def before_repository_backend(path, raw):
    """Remove this activation before the independent repository source factor."""
    witness = JOIN.read_bytes()
    if _sha(witness) != JOIN_SHA256:
        raise ValueError('selected continuation join witness changed')
    document = json.loads(witness)
    row = document['pre_activation'].get(path)
    if row is not None and _sha(raw) == row['current_sha256']:
        return restore_current(path, raw, pre_activation=True)
    return raw


def _restore_terminal_source(path, raw):
    """Remove only exact optional-terminal integration from its original source."""
    witness = JOIN.read_bytes()
    if (_sha(witness) != JOIN_SHA256 or path not in {HISTORY, APPLIED}
            or type(raw) is not bytes):
        raise ValueError('selected checklist history witness changed')
    row = json.loads(witness)[{HISTORY: 'checklist_history', APPLIED: 'checklist_applied'}[path]]
    if _sha(raw) == row['target_sha256'] and len(raw) == row['target_size']:
        return raw
    if _sha(raw) != row['current_sha256'] or len(raw) != row['current_size']:
        raise ValueError('whole selected checklist history changed')
    original = _seams(raw, row['changes'])
    if _sha(original) != row['target_sha256'] or len(original) != row['target_size']:
        raise ValueError('original selected checklist history changed')
    return original


def restore_checklist_history(path, raw):
    """Authenticate current terminal handling into the exact preactivation history."""
    if path != HISTORY:
        raise ValueError('selected checklist history path changed')
    return _restore_terminal_source(path, raw)
