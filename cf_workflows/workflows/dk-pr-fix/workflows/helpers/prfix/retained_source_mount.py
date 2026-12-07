"""Fixed captured-source v2 reader. Source evidence grants no execution authority.

The original byte-complement RPC/readers are unchanged. This private reader is
not installed into an action route and has no physical runtime qualification.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import stat

from . import native_controls, retained_source as original, runtime_controls as rc

_MOUNT = '/engine-captured-source'
_MOUNTINFO = '/proc/self/mountinfo'
_MOUNTINFO_BYTES = 64 << 10
_ANCHOR = 'workflows/helpers/prfix/runtime_controls.py'
_SEAL = object()


def _live(end):
    rc._require(rc.time.monotonic() < end)


def _owner(mapping):
    rc._keys(mapping, ('version', 'kind', 'uid', 'gid'))
    rc._require(type(mapping['version']) is int and mapping['version'] == 1 and
        mapping['kind'] == 'local-podman-keepid-engine-owner-v1')
    for key in ('uid', 'gid'):
        rc._require(type(mapping[key]) is int and 0 < mapping[key] < (1 << 32) - 1)
    rc._require(os.getuid() == os.geteuid() == mapping['uid'] and
                os.getgid() == os.getegid() == mapping['gid'])
    return mapping['uid'], mapping['gid']


def _metadata(proof, before, port):
    rc._keys(proof, ('version', 'kind', 'execution_authority', 'current_run', 'capture_identity',
                     'source_manifest', 'helper_capture', 'source_mount'))
    rc._require(type(proof['version']) is int and proof['version'] == 2 and
        proof['kind'] == 'helper-source-mount-v2' and proof['execution_authority'] == 'none' and
        rc.go_json(proof['current_run']) == rc.go_json(before))
    prefix = original.current(proof['current_run'], port)
    rc._sha(proof['capture_identity'])
    inventory = original._inventory(proof['source_manifest'])
    mount = proof['source_mount']
    rc._keys(mount, ('version', 'mount_root', 'origin_run_id', 'bundle_id', 'mapping', 'owner_mapping'))
    rc._require(type(mount['version']) is int and mount['version'] == 2 and
        mount['mount_root'] == _MOUNT == '/engine-captured-source' and
        mount['origin_run_id'] == before['root_run_id'] and
        mount['bundle_id'] == proof['source_manifest']['id'] and mount['mapping'] == 'identity-relative-v1')
    owner = _owner(mount['owner_mapping'])
    return inventory, prefix, owner


def _mount_path(value):
    # Linux mountinfo's only accepted path escapes; malformed/unknown escapes
    # cannot hide a descendant overmount behind an alternative spelling.
    result = ''; index = 0
    escapes = {'040': ' ', '011': '\t', '012': '\n', '134': '\\'}
    while index < len(value):
        if value[index] != '\\': result += value[index]; index += 1
        else:
            code = value[index + 1:index + 4]
            rc._require(code in escapes); result += escapes[code]; index += 4
    return result


def _mountinfo(root_info, deadline):
    _live(deadline)
    with open(_MOUNTINFO, 'rb') as stream: raw = stream.read(_MOUNTINFO_BYTES + 1)
    rc._require(0 < len(raw) <= _MOUNTINFO_BYTES and raw.endswith(b'\n'))
    found = 0; identifiers = set()
    for line in raw.decode('ascii').splitlines():
        _live(deadline)
        split = line.split(' - '); rc._require(len(split) == 2)
        fields, tail = split[0].split(), split[1].split()
        rc._require(len(fields) >= 6 and len(tail) == 3)
        rc._require(fields[0].isdigit() and int(fields[0]) > 0 and int(fields[0]) not in identifiers and
                    fields[1].isdigit())
        identifiers.add(int(fields[0]))
        device = fields[2].split(':')
        rc._require(len(device) == 2 and all(v.isdigit() for v in device))
        root, target = _mount_path(fields[3]), _mount_path(fields[4])
        rc._require(root.startswith('/') and target.startswith('/') and not target.startswith(_MOUNT + '/'))
        for field in fields[6:]:
            if field == 'unbindable': continue
            pair = field.split(':')
            rc._require(len(pair) == 2 and pair[0] in ('shared', 'master', 'propagate_from') and
                        pair[1].isdigit() and int(pair[1]) > 0)
        if target == _MOUNT:
            options = fields[5].split(','); found += 1
            rc._require(options.count('ro') == 1 and 'rw' not in options and
                tuple(map(int, device)) == (os.major(root_info.st_dev), os.minor(root_info.st_dev)))
    rc._require(found == 1)
    return raw


def _signature(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid,
            info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _directory(info, owner):
    rc._require(stat.S_ISDIR(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o555 and
                (info.st_uid, info.st_gid) == owner)


@contextmanager
def _held_tree(root, inventory, owner, deadline):
    """Read complete manifested bytes from a held root; no kernel-RO claim here."""
    held = []; associations = []; total = 0; files = {}; seen = set()
    root_info = os.fstat(root); _directory(root_info, owner)
    required = set(inventory)
    for path in inventory:
        parts = path.split('/')
        required.update('/'.join(parts[:index]) for index in range(1, len(parts)))
    rc._require(len(required) <= original._MAX_FILES)
    def check():
        _live(deadline); rc._require(_signature(os.fstat(root)) == _signature(root_info))
        for fd, parent, name, before in associations:
            _live(deadline)
            rc._require(_signature(os.fstat(fd)) == before and
                _signature(os.stat(name, dir_fd=parent, follow_symlinks=False)) == before)
    def walk(fd, prefix):
        nonlocal total
        _live(deadline); directory_info = os.fstat(fd); _directory(directory_info, owner)
        directory_before = _signature(directory_info)
        for name in sorted(os.listdir(fd)):
            _live(deadline); rc._require(name not in ('', '.', '..') and '/' not in name)
            path = prefix + name; rc._require(path in required and path not in seen)
            seen.add(path); info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode):
                rc._require(path not in inventory or inventory[path]['kind'] == 'directory')
                child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
                held.append(child); opened = os.fstat(child); _directory(opened, owner)
                rc._require(_signature(opened) == _signature(info))
                associations.append((child, fd, name, _signature(info))); walk(child, path + '/')
            else:
                entry = inventory[path]
                rc._require(entry['kind'] == 'file' and stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and
                    (info.st_uid, info.st_gid) == owner and
                    stat.S_IMODE(info.st_mode) == (0o555 if entry['mode'] & 0o111 else 0o444) and
                    info.st_size == entry['size'])
                total += info.st_size; rc._require(total <= original._MAX_BYTES)
                child = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=fd)
                held.append(child); rc._require(_signature(os.fstat(child)) == _signature(info))
                associations.append((child, fd, name, _signature(info)))
                with os.fdopen(child, 'rb', closefd=False) as stream: raw = stream.read(info.st_size + 1)
                _live(deadline)
                rc._require(len(raw) == info.st_size and hashlib.sha256(raw).hexdigest() == entry['sha256'])
                files[path] = (entry['mode'], raw)
        _live(deadline); rc._require(_signature(os.fstat(fd)) == directory_before)
    try:
        walk(root, ''); rc._require(seen == required); check()
        yield files, check
        check()
    finally:
        for fd in reversed(held): os.close(fd)


@contextmanager
def _capture(inventory, owner, deadline):
    # Only one fixed engine root is accepted, without a caller path option.
    rc._require(_MOUNT == '/engine-captured-source')
    parent = os.open('/', os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    root = None
    try:
        root = os.open('engine-captured-source', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                       dir_fd=parent)
        info = os.fstat(root); _directory(info, owner)
        rc._require(_signature(os.stat('engine-captured-source', dir_fd=parent, follow_symlinks=False)) ==
                    _signature(info) and os.fstatvfs(root).f_flag & os.ST_RDONLY)
        first = _mountinfo(info, deadline)
        def check():
            _live(deadline); _owner({'version': 1, 'kind': 'local-podman-keepid-engine-owner-v1',
                                     'uid': owner[0], 'gid': owner[1]})
            rc._require(_signature(os.fstat(root)) == _signature(info) and
                _signature(os.stat('engine-captured-source', dir_fd=parent, follow_symlinks=False)) ==
                    _signature(info) and os.fstatvfs(root).f_flag & os.ST_RDONLY and
                _mountinfo(info, deadline) == first)
        with _held_tree(root, inventory, owner, deadline) as (files, tree_check):
            check(); yield files, lambda: (check(), tree_check()); check()
    finally:
        if root is not None: os.close(root)
        os.close(parent)


def _decode(proof, before, mounted, full, prefix):
    """Join actual aliases and the complete original host/package inventory."""
    inventory = original._inventory(proof['source_manifest'])
    rc._require(set(full) == {path for path, entry in inventory.items() if entry['kind'] == 'file'})
    helper = proof['helper_capture']; rc._keys(helper, ('workflow', 'bundle', 'aliases'))
    rc._require(helper['workflow'] == before['original_action']['workflow'])
    bundle = helper['bundle']; rc._keys(bundle, ('origin_run_id', 'id', 'files'))
    rc._require(bundle['origin_run_id'] == before['root_run_id']); rc._sha(bundle['id'])
    rows = bundle['files']; aliases = helper['aliases']
    rc._require(type(rows) is list and type(aliases) is list and 0 < len(rows) == len(aliases) <= original._MAX_FILES)
    by_mount = {}; encoded = []
    for row in rows:
        rc._keys(row, ('path', 'mode', 'size', 'sha256')); original._path(row['path'])
        rc._require(not by_mount or row['path'] > next(reversed(by_mount)))
        rc._require(type(row['mode']) is int and row['mode'] in (0o444, 0o555))
        rc._integer(row['size']); rc._sha(row['sha256']); by_mount[row['path']] = row
        encoded.append(original._ordered(row, ('path', 'mode', 'size', 'sha256')))
    rc._require(hashlib.sha256(b'[' + b','.join(encoded) + b']').hexdigest() == bundle['id'] and
                set(mounted) == set(by_mount))
    seen = []; sources = set()
    for alias in aliases:
        rc._keys(alias, ('source_path', 'mount_path')); original._path(alias['source_path']); original._path(alias['mount_path'])
        source, mount = alias['source_path'], alias['mount_path']
        rc._require(source in full and source not in sources and mount in by_mount and mount not in seen)
        sources.add(source); seen.append(mount)
        mode, raw = full[source]; captured = by_mount[mount]
        rc._require(mode == inventory[source]['mode'] and mounted[mount] == (captured['mode'], raw) and
            captured['mode'] == (0o555 if mode & 0o111 else 0o444) and captured['size'] == len(raw) and
            captured['sha256'] == hashlib.sha256(raw).hexdigest())
    rc._require(seen == list(by_mount) and
        {'source_path': prefix + _ANCHOR, 'mount_path': _ANCHOR.removeprefix('workflows/')} in aliases)
    # Keep every captured host/descriptor/compiler byte in the sealed result;
    # the authenticated native capture binds those bytes to the original host
    # digest. A package closure is additionally checked, never substituted for
    # the complete source inventory.
    closure_path = prefix + 'closure.json'; rc._require(closure_path in full)
    closure = rc.strict_json(full[closure_path][1])
    rc._keys(closure, ('schema_version', 'kind', 'suite', 'workflow', 'entry', 'files'))
    rc._require(type(closure['schema_version']) is int and closure['schema_version'] == 1 and
        closure['kind'] == 'resource_closure' and closure['suite'] == 'cf-workflows' and
        closure['workflow'] == 'cf-workflows:dk-pr-fix' and closure['entry'] == 'workflows/main.yml' and
        type(closure['files']) is dict and 'closure.json' not in closure['files'])
    package = {'closure.json': full[closure_path]}
    for path, sha in closure['files'].items():
        original._path(path); rc._sha(sha); rc._require(prefix + path in full)
        package[path] = full[prefix + path]; rc._require(hashlib.sha256(package[path][1]).hexdigest() == sha)
    return package


@dataclass(frozen=True, init=False)
class MountedSource:
    """Detached immutable bytes; no claim, reuse, permission or execution grant."""
    files: tuple
    package: tuple
    association_json: bytes
    deadline: float

    def __init__(self, files, package, association, deadline, *, _seal=None):
        rc._require(_seal is _SEAL)
        object.__setattr__(self, 'files', tuple((p, m, b) for p, (m, b) in sorted(files.items())))
        object.__setattr__(self, 'package', tuple((p, m, b) for p, (m, b) in sorted(package.items())))
        object.__setattr__(self, 'association_json', rc.go_json(association))
        object.__setattr__(self, 'deadline', deadline)


def read(port, *, _actions_root):
    """One bounded current capability read; all old source routes stay intact."""
    try:
        rc._require(type(port) is rc.RuntimeComponentPort)
        deadline = port._inspection_deadline(2.0, require_caller=True)
        before = rc._rpc(port._descriptor, {'operation': 'get_current_run'}, deadline)
        original.current(before, port)
        proof = rc._rpc(port._descriptor, {'operation': 'get_current_source_mount_v2'}, deadline)
        inventory, prefix, owner = _metadata(proof, before, port)
        mounted = native_controls._files(_actions_root); _live(deadline)
        with _capture(inventory, owner, deadline) as (full, check):
            package = _decode(proof, before, mounted, full, prefix); check()
            final = rc._rpc(port._descriptor, {'operation': 'get_current_source_mount_v2'}, deadline)
            _metadata(final, before, port)
            rc._require(rc.go_json(final) == rc.go_json(proof))
            after = rc._rpc(port._descriptor, {'operation': 'get_current_run'}, deadline)
            original.current(after, port)
            rc._require(rc.go_json(after) == rc.go_json(before) and
                        native_controls._files(_actions_root) == mounted)
            check(); _live(deadline)
            return MountedSource(full, package, {'kind': 'cf-authenticated-mounted-source-v2',
                'execution_authority': 'none', 'current_run': before, 'capture_identity': proof['capture_identity'],
                'source_manifest_id': proof['source_manifest']['id'], 'helper_bundle_id': proof['helper_capture']['bundle']['id'],
                'owner_mapping': proof['source_mount']['owner_mapping'], 'package_prefix': prefix}, deadline, _seal=_SEAL)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, UnicodeError, rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('captured source mount unavailable') from None
