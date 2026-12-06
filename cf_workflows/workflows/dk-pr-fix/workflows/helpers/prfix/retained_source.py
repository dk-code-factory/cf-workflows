"""Closed authenticated retained-source decoder; no caller path authority."""
import base64
import hashlib
from dataclasses import dataclass

from . import native_controls, runtime_controls as rc

_MAX_FILES = 4096
_MAX_BYTES = 32 << 20
_HELPER = 'workflows/helper.yml'
_CONTRACT = 'workflows/helpers/prfix/native_control_contract.json'
_VALIDATED = object()


@dataclass(frozen=True, init=False)
class ControlledSourceContext:
    """Immutable authenticated bytes for this physical preparation only."""
    files: tuple
    association_json: bytes
    deadline: float

    def __init__(self, files, association, deadline, *, _seal=None):
        rc._require(_seal is _VALIDATED)
        object.__setattr__(self, 'files', tuple((path, mode, raw) for path, (mode, raw) in sorted(files.items())))
        object.__setattr__(self, 'association_json', rc.go_json(association))
        object.__setattr__(self, 'deadline', deadline)

    def project(self, task, requested, *, base_assignment):
        rc._require(rc.time.monotonic() < self.deadline)
        files = {path: (mode, raw) for path, mode, raw in self.files}
        manifest = native_controls._validate_v2(files)
        projected = native_controls._project_task(task, requested, manifest, base_assignment=base_assignment)
        rc._require(rc.time.monotonic() < self.deadline)
        return projected


def _path(value):
    rc._require(rc._local_ref(value) and len(value.encode('utf-8')) <= 4096 and '${{' not in value)


def _ordered(value, fields):
    # These engine-owned records are typed Go structs, not encoding/json maps.
    return b'{' + b','.join(rc.go_json(key) + b':' + rc.go_json(value[key])
                           for key in fields if key in value) + b'}'


def current(value, port):
    """Validate original ownership without rewriting the engine's evidence."""
    original = value.get('original_action', {}) if type(value) is dict else {}
    workflow = original.get('workflow')
    _path(workflow)
    rc._require(workflow == _HELPER or workflow.endswith('/' + _HELPER))
    prefix = workflow[:-len(_HELPER)]
    normalized = rc.strict_json(rc.go_json(value))
    normalized['original_action']['workflow'] = _HELPER
    rc._current(normalized, port._context, port._owner, port._phase)
    return prefix


def _inventory(value):
    rc._keys(value, ('version', 'origin_run_id', 'id', 'entries'))
    rc._require(type(value['version']) is int and value['version'] == 1 and value['origin_run_id'] == '')
    rc._sha(value['id'])
    entries = value['entries']
    rc._require(type(entries) is list and 0 < len(entries) <= _MAX_FILES)
    by_path = {}; directories = set(); total = 0; encoded = []
    for entry in entries:
        rc._keys(entry, ('path', 'kind', 'mode', 'size'), ('sha256',))
        _path(entry['path']); path = entry['path']
        rc._require(not by_path or path > next(reversed(by_path)))
        rc._require(type(entry['mode']) is int and 0 <= entry['mode'] <= 0o777)
        rc._integer(entry['size'])
        if entry['kind'] == 'file':
            rc._sha(entry.get('sha256')); total += entry['size']
            rc._require(total <= _MAX_BYTES)
        else:
            rc._require(entry['kind'] == 'directory' and entry['size'] == 0 and 'sha256' not in entry)
            directories.add(path)
        parts = path.split('/')
        directories.update('/'.join(parts[:i]) for i in range(1, len(parts)))
        by_path[path] = entry
        encoded.append(_ordered(entry, ('path', 'kind', 'mode', 'size', 'sha256')))
    rc._require(len(set(by_path) | directories) <= _MAX_FILES and
                all(path not in by_path or by_path[path]['kind'] == 'directory' for path in directories))
    raw = b'{"version":1,"entries":[' + b','.join(encoded) + b']}'
    rc._require(hashlib.sha256(raw).hexdigest() == value['id'])
    return by_path


def _decode_owned(proof, before, port, mounted, contract_path):
    """Shared owned inventory checks; typed consumers fix their own anchor."""
    rc._keys(proof, ('version', 'kind', 'execution_authority', 'current_run', 'capture_identity',
                     'source_manifest', 'helper_capture', 'sources'))
    rc._require(type(proof['version']) is int and proof['version'] == 1 and
                proof['kind'] == 'helper-source-closure-v1' and proof['execution_authority'] == 'none' and
                rc.go_json(proof['current_run']) == rc.go_json(before))
    prefix = current(proof['current_run'], port)
    rc._sha(proof['capture_identity'])
    return _decode_inventory(proof, before, mounted, contract_path, prefix)


def _decode_inventory(proof, before, mounted, contract_path, prefix):
    """Pure reconstruction after a fixed typed reader authenticated current."""
    inventory = _inventory(proof['source_manifest'])
    helper = proof['helper_capture']; rc._keys(helper, ('workflow', 'bundle', 'aliases'))
    rc._require(helper['workflow'] == before['original_action']['workflow'])
    bundle = helper['bundle']; rc._keys(bundle, ('origin_run_id', 'id', 'files'))
    rc._require(bundle['origin_run_id'] == before['root_run_id'])
    rc._sha(bundle['id'])
    rows = bundle['files']; aliases = helper['aliases']
    rc._require(type(rows) is list and type(aliases) is list and 0 < len(rows) == len(aliases) <= _MAX_FILES)
    by_mount = {}; encoded = []
    for row in rows:
        rc._keys(row, ('path', 'mode', 'size', 'sha256')); _path(row['path'])
        rc._require(not by_mount or row['path'] > next(reversed(by_mount)))
        rc._require(type(row['mode']) is int and row['mode'] in (0o444, 0o555))
        rc._integer(row['size']); rc._sha(row['sha256'])
        by_mount[row['path']] = row
        encoded.append(_ordered(row, ('path', 'mode', 'size', 'sha256')))
    rc._require(hashlib.sha256(b'[' + b','.join(encoded) + b']').hexdigest() == bundle['id'] and
                set(mounted) == set(by_mount))
    full = {}; seen_mounts = []
    for alias in aliases:
        rc._keys(alias, ('source_path', 'mount_path')); _path(alias['source_path']); _path(alias['mount_path'])
        source, mount = alias['source_path'], alias['mount_path']
        rc._require(source in inventory and source not in full and mount in by_mount and mount not in seen_mounts)
        seen_mounts.append(mount)
        original = inventory[source]; captured = by_mount[mount]; mode, data = mounted[mount]
        rc._require(original['kind'] == 'file' and captured['mode'] == mode ==
                    (0o555 if original['mode'] & 0o111 else 0o444) and
                    original['size'] == captured['size'] == len(data) and
                    original['sha256'] == captured['sha256'] == hashlib.sha256(data).hexdigest())
        full[source] = (original['mode'], data)
    rc._require(seen_mounts == list(by_mount) and
                any(row == {'source_path': prefix + contract_path,
                            'mount_path': contract_path.removeprefix('workflows/')} for row in aliases))
    sources = proof['sources']; rc._require(type(sources) is list)
    expected = [path for path, entry in inventory.items() if entry['kind'] == 'file' and path not in full]
    rc._require(len(sources) == len(expected))
    for row, path in zip(sources, expected):
        rc._keys(row, ('path', 'data')); rc._require(row['path'] == path and type(row['data']) is str)
        raw = row['data'].encode('ascii'); data = base64.b64decode(raw, validate=True)
        entry = inventory[path]
        rc._require(base64.b64encode(data) == raw and len(data) == entry['size'] and
                    hashlib.sha256(data).hexdigest() == entry['sha256'])
        full[path] = (entry['mode'], data)
    # The original physical helper and authenticated contract alias fix the
    # package prefix. Its captured closure fixes the complete package subset.
    closure_path = prefix + 'closure.json'
    rc._require(closure_path in full)
    closure = rc.strict_json(full[closure_path][1])
    rc._keys(closure, ('schema_version', 'kind', 'suite', 'workflow', 'entry', 'files'))
    rc._require(type(closure['schema_version']) is int and closure['schema_version'] == 1 and
                closure['kind'] == 'resource_closure' and closure['suite'] == 'cf-workflows' and
                closure['workflow'] == 'cf-workflows:dk-pr-fix' and closure['entry'] == 'workflows/main.yml' and
                type(closure['files']) is dict and 'closure.json' not in closure['files'])
    package = {'closure.json': full[closure_path]}
    for path, sha in closure['files'].items():
        _path(path); rc._sha(sha); rc._require(prefix + path in full)
        package[path] = full[prefix + path]
        rc._require(hashlib.sha256(package[path][1]).hexdigest() == sha)
    return package, {'kind': 'cf-authenticated-retained-source-v1', 'execution_authority': 'none',
        'capture_identity': proof['capture_identity'], 'source_manifest_id': proof['source_manifest']['id'],
        'helper_bundle_id': bundle['id'], 'package_prefix': prefix,
        'native_plan_identity': before['native_plan_identity']}


def _decode(proof, before, port, mounted):
    """The ordinary reader remains closed to native-control version 2."""
    package, association = _decode_owned(proof, before, port, mounted, _CONTRACT)
    native_controls._validate_v2(package)
    return package, association


def read(port, before, deadline, *, _actions_root):
    """Read only the current engine-owned closure under the original read end."""
    rc._require(type(port) is rc.RuntimeComponentPort and rc.time.monotonic() < deadline)
    proof = rc._rpc(port._descriptor, {'operation': 'get_current_source_closure_v1'}, deadline)
    mounted = native_controls._files(_actions_root)
    files, association = _decode(proof, before, port, mounted)
    rc._require(rc.time.monotonic() < deadline)
    return files, mounted, association


def read_selected(port, before, deadline, *, _actions_root):
    """Separate selected graph, using only authenticated retained inventory."""
    from . import selected_source
    rc._require(type(port) is rc.RuntimeComponentPort and rc.time.monotonic() < deadline)
    proof = rc._rpc(port._descriptor, {'operation': 'get_current_source_closure_v1'}, deadline)
    mounted = native_controls._files(_actions_root)
    files, association = _decode_owned(proof, before, port, mounted, selected_source.CONTRACT)
    contract, selected = selected_source.validate(files)
    rc._require(rc.time.monotonic() < deadline)
    return files, mounted, association, contract, selected


def preparation(port, *, _actions_root, _timeout=2.0):
    """Fence the exact full source for an original controlled prepare action."""
    try:
        rc._require(type(port) is rc.RuntimeComponentPort and port._operation == 'prepare' and port._phase == 'execute')
        deadline = port._inspection_deadline(_timeout, require_caller=True)
        before = rc._rpc(port._descriptor, {'operation': 'get_current_run'}, deadline)
        current(before, port)
        files, mounted, association = read(port, before, deadline, _actions_root=_actions_root)
        after = rc._rpc(port._descriptor, {'operation': 'get_current_run'}, deadline)
        current(after, port)
        rc._require(rc.go_json(after) == rc.go_json(before) and rc.time.monotonic() < deadline and
                    native_controls._files(_actions_root) == mounted and rc.time.monotonic() < deadline)
        return ControlledSourceContext(files, association, deadline, _seal=_VALIDATED)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('controlled preparation source unavailable') from None
