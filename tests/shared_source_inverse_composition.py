"""Closed three-file join factor before the unchanged historical inverses."""
import hashlib
import json
from pathlib import Path

MANIFEST = Path(__file__).with_name('fixtures') / 'shared_source_inverse_composition.json'
ACTION = 'cf_workflows/workflows/dk-pr-fix/workflows/helpers/action.py'
FILES = frozenset(('cf_workflows/installed_admission.py', 'cf_workflows/installed_workflows.py', ACTION))
OWNERS = {'repository': '9c08c7f4d1a83156dc53371acc241268f6ced2fa',
          'selected': '4b882a6156ef469631aad66845d2808d4bd69576'}


def restore(owner, path, raw):
    from current_main_aggregate_inverse import is_current, restore as restore_join
    if is_current(path, raw):
        raw = restore_join('aggregate', path, raw)
    if owner not in OWNERS or path not in FILES or (owner == 'selected' and path != ACTION):
        raise ValueError('source is outside the closed shared join factor')
    body = MANIFEST.read_bytes()
    if hashlib.sha256(body).hexdigest() != '3c20bd7169cab1fb96182ae1b20e6cd9a17e8b0b1d83f20277e34a93d4922f49':
        raise ValueError('closed shared join witness changed')
    witness = json.loads(body)
    if (witness['version'], witness['kind'], witness['owner_commits'], set(witness['files'])) != (
            1, 'closed-three-file-shared-owner-source-inverse-v1', OWNERS, set(FILES)):
        raise ValueError('closed shared join witness scope changed')
    row = witness['files'][path]
    target = row['owners'][owner]
    if target['commit'] != OWNERS[owner]:
        raise ValueError('closed shared join owner changed')
    if raw == target['source'].encode() and hashlib.sha256(raw).hexdigest() == target['sha256']:
        return raw
    earlier = witness['earlier_action_join']
    if owner == 'selected' and path == ACTION and len(raw) == earlier['bytes'] and \
            hashlib.sha256(raw).hexdigest() == earlier['sha256']:
        for change in earlier['changes']:
            newer, older = change['new'].encode(), change['old'].encode()
            if raw.count(newer) != 1:
                raise ValueError('closed earlier repository action seam changed')
            raw = raw.replace(newer, older, 1)
        if raw != target['source'].encode() or hashlib.sha256(raw).hexdigest() != earlier['owner_sha256']:
            raise ValueError('whole earlier selected owner source changed')
        return raw
    if len(raw) != row['current_bytes'] or hashlib.sha256(raw).hexdigest() != row['current_sha256']:
        raise ValueError('whole shared join source changed')
    lines = raw.decode().splitlines(keepends=True)
    for change in reversed(target['changes']):
        start, stop = change['start'], change['stop']
        if ''.join(lines[start:stop]) != change['current']:
            raise ValueError('closed shared join seam changed')
        lines[start:stop] = change['original'].splitlines(keepends=True)
    result = ''.join(lines).encode()
    if result != target['source'].encode() or hashlib.sha256(result).hexdigest() != target['sha256']:
        raise ValueError('whole shared join owner source changed')
    return result


def restore_current_audit(path, raw):
    from current_main_aggregate_inverse import is_current, restore as restore_join
    if is_current(path, raw):
        raw = restore_join('aggregate', path, raw)
    if path != 'cf_workflows/installed_selected_state.py':
        raise ValueError('source is outside the closed current audit factor')
    body = MANIFEST.read_bytes()
    if hashlib.sha256(body).hexdigest() != '3c20bd7169cab1fb96182ae1b20e6cd9a17e8b0b1d83f20277e34a93d4922f49':
        raise ValueError('closed shared join witness changed')
    row = json.loads(body)['current_audit']
    if row['path'] != path or len(raw) != row['current_bytes'] or \
            hashlib.sha256(raw).hexdigest() != row['current_sha256']:
        raise ValueError('whole current audit source changed')
    lines = raw.decode().splitlines(keepends=True)
    for change in reversed(row['changes']):
        if ''.join(lines[change['start']:change['stop']]) != change['current']:
            raise ValueError('closed current audit seam changed')
        lines[change['start']:change['stop']] = change['original'].splitlines(keepends=True)
    result = ''.join(lines).encode()
    if result != row['original_source'].encode() or hashlib.sha256(result).hexdigest() != row['original_sha256']:
        raise ValueError('whole original current audit source changed')
    return result
