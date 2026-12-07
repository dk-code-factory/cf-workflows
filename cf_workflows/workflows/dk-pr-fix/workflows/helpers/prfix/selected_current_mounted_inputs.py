"""Fixed current initial mounted capsule observation; no claim permit."""
from dataclasses import dataclass
from pathlib import Path
from . import selected_mounted_inputs as source, retained_source_mount as mount
from . import native_controls, runtime_controls as rc

_SEAL = object()


@dataclass(frozen=True, init=False)
class CurrentSelectedMountedInputContext:
    files: tuple
    full: tuple
    capsule_json: bytes
    association_json: bytes
    mounted: tuple
    port: object
    actions_root: Path
    deadline: float
    caller_end_ns: int

    def __init__(self, files, captured, capsule, mounted, port, actions_root, *, _seal=None):
        rc._require(_seal is _SEAL and type(captured) is mount.MountedSource)
        object.__setattr__(self, 'files', tuple((p, m, b) for p, (m, b) in sorted(files.items())))
        object.__setattr__(self, 'full', captured.files)
        object.__setattr__(self, 'capsule_json', rc.go_json(capsule))
        object.__setattr__(self, 'association_json', captured.association_json)
        object.__setattr__(self, 'mounted', tuple((p, m, b) for p, (m, b) in sorted(mounted.items())))
        for name, value in (('port', port), ('actions_root', actions_root),
                            ('deadline', captured.deadline), ('caller_end_ns', port._caller_end_ns)):
            object.__setattr__(self, name, value)

    def original_inputs(self):
        mount._live(self.deadline)
        return native_controls._json(self.capsule_json)['original']

    def finish(self):
        return source._finish(self)


def read(port, raw_request, *, _actions_root=Path('/actions')):
    return source._read(port, raw_request, _actions_root=_actions_root, _family=source._CURRENT)
