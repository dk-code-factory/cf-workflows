"""Closed current selected checklist mounted source; no worker or prompt grant."""
from dataclasses import dataclass
from pathlib import Path

from . import (ordinary_checklist_source as native, native_controls, retained_source,
    retained_source_mount as mount, runtime_controls as rc, selected_current_claim_inputs,
    selected_mounted_inputs)

_SEAL = object()


def _metadata(proof, before, port):
    rc._keys(proof, ('version', 'kind', 'execution_authority', 'current_run', 'capture_identity',
                     'source_manifest', 'helper_capture', 'source_mount'))
    rc._require(type(proof['version']) is int and proof['version'] == 2 and
        proof['kind'] == 'helper-source-mount-v2' and proof['execution_authority'] == 'none' and
        rc.go_json(proof['current_run']) == rc.go_json(before))
    prefix = native.current(proof['current_run'], port)
    rc._sha(proof['capture_identity'])
    inventory = retained_source._inventory(proof['source_manifest'])
    value = proof['source_mount']
    rc._keys(value, ('version', 'mount_root', 'origin_run_id', 'bundle_id', 'mapping', 'owner_mapping'))
    rc._require(type(value['version']) is int and value['version'] == 2 and
        value['mount_root'] == mount._MOUNT == '/engine-captured-source' and
        value['origin_run_id'] == before['root_run_id'] and
        value['bundle_id'] == proof['source_manifest']['id'] and value['mapping'] == 'identity-relative-v1')
    return inventory, prefix, mount._owner(value['owner_mapping'])


def _graph(files, selected):
    # Selected generation may add only its fixed initial job. The original
    # prepare/checklist jobs and original caller-end opt-in remain exact.
    native._declarations(files)
    from . import selected_native_accept_source
    selected_native_accept_source._graph(files, selected)


@dataclass(frozen=True, init=False)
class CurrentSelectedCheckPrepareContext:
    files: tuple
    full: tuple
    mounted: tuple
    capsule_json: bytes
    association_json: bytes
    before_json: bytes
    inventory_json: bytes
    port: object
    actions_root: Path
    deadline: float
    caller_end_ns: int

    def __init__(self, files, full, mounted, capsule, association, inventory, port, actions_root, end, *, _seal=None):
        rc._require(_seal is _SEAL and type(port) is native.CheckPreparePort)
        for name, value in (('files', files), ('full', full), ('mounted', mounted)):
            object.__setattr__(self, name, tuple((p, m, b) for p, (m, b) in sorted(value.items())))
        for name, value in (('capsule_json', capsule), ('association_json', association),
                            ('before_json', association['current_run']), ('inventory_json', inventory)):
            object.__setattr__(self, name, rc.go_json(value))
        for name, value in (('port', port), ('actions_root', actions_root), ('deadline', end),
                            ('caller_end_ns', port._caller_end_ns)):
            object.__setattr__(self, name, value)

    def original_inputs(self):
        mount._live(self.deadline)
        return rc.strict_json(self.capsule_json)['original']

    def recheck_local(self):
        mount._live(self.deadline)
        rc._require(self.port._caller_end_ns == self.caller_end_ns and
            native_controls._files(self.actions_root) == {p: (m, b) for p, m, b in self.mounted})
        mount._live(self.deadline)

    def finish(self):
        rc._require(type(self) is CurrentSelectedCheckPrepareContext and
            self.port._caller_end_ns == self.caller_end_ns)
        fresh = _observe(self.port, self.actions_root, self.deadline)
        rc._require(fresh.files == self.files and fresh.full == self.full and
            fresh.mounted == self.mounted and fresh.capsule_json == self.capsule_json and
            fresh.association_json == self.association_json and fresh.before_json == self.before_json and
            fresh.inventory_json == self.inventory_json)
        mount._live(self.deadline)


def _observe(port, actions_root, end):
    rc._require(type(port) is native.CheckPreparePort and
        port._phase in ('execute', 'reconcile', 'validate_checkpoint'))
    mount._live(end)
    before = rc._rpc(port._descriptor, {'operation': 'get_current_run'}, end)
    native.current(before, port)
    proof = rc._rpc(port._descriptor, {'operation': 'get_current_source_mount_v2'}, end)
    inventory, prefix, owner = _metadata(proof, before, port)
    mounted = native_controls._files(actions_root); mount._live(end)
    with mount._capture(inventory, owner, end) as (full, check):
        package = mount._decode(proof, before, mounted, full, prefix)
        files, capsule = selected_current_claim_inputs.validate(package)
        from . import selected_source
        _, selected = selected_source.validate(files)
        _graph(files, selected)
        selected_mounted_inputs._current_request(capsule, before, capsule['original']['raw_request'])
        check()
        final = rc._rpc(port._descriptor, {'operation': 'get_current_source_mount_v2'}, end)
        _metadata(final, before, port)
        rc._require(rc.go_json(final) == rc.go_json(proof))
        after = rc._rpc(port._descriptor, {'operation': 'get_current_run'}, end)
        native.current(after, port)
        rc._require(rc.go_json(after) == rc.go_json(before) and
            native_controls._files(actions_root) == mounted)
        check(); mount._live(end)
        association = {'kind': 'cf-authenticated-mounted-source-v2', 'execution_authority': 'none',
            'current_run': before, 'capture_identity': proof['capture_identity'],
            'source_manifest_id': proof['source_manifest']['id'],
            'helper_bundle_id': proof['helper_capture']['bundle']['id'],
            'owner_mapping': proof['source_mount']['owner_mapping'], 'package_prefix': prefix}
        result = CurrentSelectedCheckPrepareContext(files, full, mounted, capsule, association,
            inventory, port, actions_root, end, _seal=_SEAL)
        check(); mount._live(end)
        return result


def read(port, *, _actions_root=Path('/actions')):
    rc._require(type(port) is native.CheckPreparePort and port._phase == 'execute')
    return _observe(port, _actions_root, rc._read_deadline(port._caller_end_ns, 2.0, required=True))


def read_replay(port, *, _actions_root=Path('/actions')):
    rc._require(type(port) is native.CheckPreparePort and port._phase in ('reconcile', 'validate_checkpoint'))
    return _observe(port, _actions_root, rc._read_deadline(port._caller_end_ns, 2.0, required=True))
