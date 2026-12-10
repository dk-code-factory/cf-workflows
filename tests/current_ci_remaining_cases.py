"""Fixed remaining original CI cases; future engine artifacts are not admitted."""
import hashlib
from pathlib import Path

from cf_workflows import admission
from tests import current_ci_5522_owned_wait as original_wait

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = Path(__file__).with_name('fixtures') / 'current_ci_remaining_cases.json'
MANIFEST_SHA256 = '70c3ca7844b0e478503ca20a2db7b900f40210c962ce204f8f63a4e5196bd2d0'
BOUNDS = {'work_seconds': 45, 'foreground_seconds': 30,
          'cleanup_seconds': 15, 'piece_seconds': 60}


def source_binding():
    raw = MANIFEST.read_bytes()
    if hashlib.sha256(raw).hexdigest() != MANIFEST_SHA256:
        raise ValueError('remaining CI source manifest differs')
    value = admission.load_json(raw)
    if (set(value) != {'version', 'kind', 'bounds', 'engine_tuple',
                      'runtime_authorized', 'cases', 'source_files'} or
            type(value['version']) is not int or value['version'] != 1 or
            value['kind'] != 'current-ci-fixed-remaining-cases-source-only-v1' or
            value['bounds'] != BOUNDS or value['engine_tuple'] is not None or
            value['runtime_authorized'] is not False or
            value['cases'] != [['failure', 'codex'], ['configured-exception', 'codex'],
                               ['success', 'claude']]):
        raise ValueError('remaining CI source-only scope differs')
    for name, expected in value['source_files'].items():
        data = (ROOT / name).read_bytes()
        if len(data) != expected['bytes'] or hashlib.sha256(data).hexdigest() != expected['sha256']:
            raise ValueError('remaining CI original source differs: ' + name)
    return value


class CurrentCIWaitBoundary(original_wait.CurrentCIWaitBoundary):
    def __init__(self, case, name='success', host='codex'):
        # This source-only successor cannot reach any inherited allocator,
        # image/artifact read or controller setup before a genuine rebind.
        source_binding()
        raise ValueError('future current CI engine artifacts missing; runtime remains held')
