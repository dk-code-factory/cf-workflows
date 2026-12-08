"""Closed mounted Section A observation; no claim or execution permission.

The complete canonical host/package stays at its original captured paths.  The
existing byte-complement reader and selected capsule parser are unchanged.
"""
from dataclasses import dataclass
from pathlib import Path
import hashlib

from . import native_controls, retained_source, retained_source_mount as mount
from . import runtime_controls as rc, selected_claim_inputs as original

_SEAL = object()
_LEGACY = object()
_CURRENT = object()


def _current_request(capsule, before, raw_request):
    value = capsule['original']; scope = value['scope']
    provenance = {'version': scope['version'], 'purpose': 'workflow', 'skill': scope['skill'],
        'request_id': scope['request_id'], 'request_digest': scope['request_digest'],
        'source_digest': scope['original_digest'], 'host_digest': scope['host_digest'],
        'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest()}
    rc._require(before['provenance'] == provenance and scope['skill'] == 'dk-pr-fix' and
        rc.go_json(raw_request) == rc.go_json(value['raw_request']) and
        value['raw_request_value_sha256'] == original.digest(raw_request))


def _claim_port(port):
    rc._require(type(port) is rc.RuntimeComponentPort and port._phase == 'execute' and
                port._operation == 'claim')


@dataclass(frozen=True, init=False)
class SelectedMountedInputContext:
    """Detached exact bytes plus fresh same-end checks; never a claim permit."""
    files: tuple
    full: tuple
    capsule_json: bytes
    association_json: bytes
    mounted: tuple
    port: object
    actions_root: Path
    deadline: float
    caller_end_ns: int

    def __init__(self, files, source, capsule, mounted, port, actions_root, *, _seal=None):
        rc._require(_seal is _SEAL and type(source) is mount.MountedSource)
        object.__setattr__(self, 'files', tuple((p, m, b) for p, (m, b) in sorted(files.items())))
        object.__setattr__(self, 'full', source.files)
        object.__setattr__(self, 'capsule_json', rc.go_json(capsule))
        object.__setattr__(self, 'association_json', source.association_json)
        object.__setattr__(self, 'mounted', tuple((p, m, b) for p, (m, b) in sorted(mounted.items())))
        for name, value in (('port', port), ('actions_root', actions_root),
                            ('deadline', source.deadline), ('caller_end_ns', port._caller_end_ns)):
            object.__setattr__(self, name, value)

    def original_inputs(self):
        mount._live(self.deadline)
        return native_controls._json(self.capsule_json)['original']

    def finish(self):
        return _finish(self)


def read(port, raw_request, *, _actions_root=Path('/actions')):
    return _read(port, raw_request, _actions_root=_actions_root, _family=_LEGACY)


def _read(port, raw_request, *, _actions_root, _family):
    """Exact initial Codex claim observation; no action route is enabled."""
    try:
        rc._require(_family is _LEGACY or _family is _CURRENT)
        if _family is _CURRENT:
            from . import selected_current_action
            selected_current_action.current_claim_port(port)
        else:
            _claim_port(port)
        # Same fixed source protocol/validators as the existing reader. Keep
        # held bytes and aliases checked through capsule validation as well.
        end = port._inspection_deadline(2.0, require_caller=True)
        before = rc._rpc(port._descriptor, {'operation': 'get_current_run'}, end)
        retained_source.current(before, port)
        proof = rc._rpc(port._descriptor, {'operation': 'get_current_source_mount_v2'}, end)
        inventory, prefix, owner = mount._metadata(proof, before, port)
        mounted = native_controls._files(_actions_root); mount._live(end)
        with mount._capture(inventory, owner, end) as (full, check):
            package = mount._decode(proof, before, mounted, full, prefix)
            base, capsule = _parse_family(_family, package)
            _current_request(capsule, before, raw_request); check()
            final = rc._rpc(port._descriptor, {'operation': 'get_current_source_mount_v2'}, end)
            mount._metadata(final, before, port)
            rc._require(rc.go_json(final) == rc.go_json(proof))
            after = rc._rpc(port._descriptor, {'operation': 'get_current_run'}, end)
            retained_source.current(after, port)
            rc._require(rc.go_json(after) == rc.go_json(before) and
                        native_controls._files(_actions_root) == mounted)
            check(); mount._live(end)
            source = mount.MountedSource(full, package, {
                'kind': 'cf-authenticated-mounted-source-v2', 'execution_authority': 'none',
                'current_run': before, 'capture_identity': proof['capture_identity'],
                'source_manifest_id': proof['source_manifest']['id'],
                'helper_bundle_id': proof['helper_capture']['bundle']['id'],
                'owner_mapping': proof['source_mount']['owner_mapping'],
                'package_prefix': prefix}, end, _seal=mount._SEAL)
            if _family is _LEGACY:
                result = SelectedMountedInputContext(base, source, capsule, mounted, port,
                    _actions_root, _seal=_SEAL)
            else:
                from . import selected_current_mounted_inputs as current
                result = current.CurrentSelectedMountedInputContext(base, source, capsule, mounted,
                    port, _actions_root, _seal=current._SEAL)
            check(); mount._live(end)
            return result
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError,
            UnicodeError, rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('selected mounted input capsule unavailable') from None


def _family(context):
    from .selected_current_mounted_inputs import CurrentSelectedMountedInputContext
    if type(context) is SelectedMountedInputContext: return _LEGACY
    rc._require(type(context) is CurrentSelectedMountedInputContext)
    return _CURRENT


def _parse_family(family, package):
    if family is _LEGACY: return original.validate(package)
    rc._require(family is _CURRENT)
    from . import selected_current_claim_inputs
    return selected_current_claim_inputs.validate(package)


def _parse(context, package):
    return _parse_family(_family(context), package)


def _finish(self):
    """Repeat actual source/owner/tree observation within the SAME first end."""
    try:
        family = _family(self)
        if family is _CURRENT:
            from . import selected_current_action
            selected_current_action.current_claim_port(self.port)
            mount._live(self.deadline)
        else:
            _claim_port(self.port); mount._live(self.deadline)
        rc._require(self.port._caller_end_ns == self.caller_end_ns)
        before = rc._rpc(self.port._descriptor, {'operation': 'get_current_run'}, self.deadline)
        retained_source.current(before, self.port)
        proof = rc._rpc(self.port._descriptor, {'operation': 'get_current_source_mount_v2'}, self.deadline)
        inventory, prefix, owner = mount._metadata(proof, before, self.port)
        mounted = native_controls._files(self.actions_root); mount._live(self.deadline)
        association = native_controls._json(self.association_json)
        rc._require(rc.go_json(before) == rc.go_json(association['current_run']) and
            proof['capture_identity'] == association['capture_identity'] and
            proof['source_manifest']['id'] == association['source_manifest_id'] and
            proof['helper_capture']['bundle']['id'] == association['helper_bundle_id'] and
            proof['source_mount']['owner_mapping'] == association['owner_mapping'] and
            prefix == association['package_prefix'] and
            mounted == {p: (m, b) for p, m, b in self.mounted})
        with mount._capture(inventory, owner, self.deadline) as (full, check):
            package = mount._decode(proof, before, mounted, full, prefix)
            base, capsule = _parse(self, package)
            rc._require(full == {p: (m, b) for p, m, b in self.full} and
                base == {p: (m, b) for p, m, b in self.files} and
                rc.go_json(capsule) == self.capsule_json)
            check()
            final = rc._rpc(self.port._descriptor, {'operation': 'get_current_source_mount_v2'}, self.deadline)
            mount._metadata(final, before, self.port)
            rc._require(rc.go_json(final) == rc.go_json(proof))
            after = rc._rpc(self.port._descriptor, {'operation': 'get_current_run'}, self.deadline)
            retained_source.current(after, self.port)
            rc._require(rc.go_json(after) == rc.go_json(before) and
                native_controls._files(self.actions_root) == mounted and
                self.port._caller_end_ns == self.caller_end_ns)
            check(); mount._live(self.deadline)
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError,
            UnicodeError, rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('selected mounted input capsule unavailable') from None
