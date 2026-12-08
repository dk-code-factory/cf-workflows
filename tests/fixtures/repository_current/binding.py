"""CURRENT source preparation only; no runtime authority or artifact fallback."""
import hashlib
import json
from pathlib import Path
import stat

ROOT = Path(__file__).resolve().parents[3]
MANIFEST = Path(__file__).with_name('manifest.json')
MANIFEST_SHA256 = '55f1c38cc801d5771a595256da81f71f520b8d02aa19d956b1c9fa793e4581eb'
PROFILE = 'codex-repository-current-original-v1'
BASE = '1098cc43a49d4fe56e8b1d1c4789f09fccf6953a'
LIMITS = {'original_root': 180, 'shorter_reentry': 2, 'piece': 240,
          'ready': 30, 'dispatch': 45, 'build': 60}


def source_manifest():
    raw = MANIFEST.read_bytes()
    if hashlib.sha256(raw).hexdigest() != MANIFEST_SHA256:
        raise ValueError('CURRENT repository source manifest differs')
    value = json.loads(raw)
    if (set(value) != {'version', 'kind', 'base', 'profile', 'limits', 'sources',
                      'actual_artifacts', 'runtime_approved'} or
            value['version'] != 1 or value['kind'] != 'repository-current-source-only-v1' or
            value['base'] != BASE or value['profile'] != PROFILE or value['limits'] != LIMITS or
            value['actual_artifacts'] is not None or value['runtime_approved'] is not False):
        raise ValueError('CURRENT repository source preparation scope differs')
    return value


def check_source(root=ROOT):
    """Check fixed consumed bytes, never infer engine or execution authority."""
    root = Path(root)
    value = source_manifest()
    for relative, expected in value['sources'].items():
        path = root / relative
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode):
            raise ValueError('CURRENT repository source is not regular: ' + relative)
        raw = path.read_bytes()
        if len(raw) != expected['size'] or hashlib.sha256(raw).hexdigest() != expected['sha256']:
            raise ValueError('CURRENT repository consumed source differs: ' + relative)
    return value


def require_runtime():
    # Intrinsic HOLD precedes inherited setup and all artifact effects.
    # A future reviewed successor must bind one genuine same-source common tuple;
    # neither environment variables nor caller metadata can replace this gate.
    raise ValueError('CURRENT repository runtime HOLD: matching common artifacts are NULL')
