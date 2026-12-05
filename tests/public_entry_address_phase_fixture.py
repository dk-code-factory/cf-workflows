"""Test-only derived helper materialization; original workflow command bytes remain exact."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

from cf_workflows import dk_pr_fix, package, runtime_package
from tests.public_entry_address_image_component import AddressImageFixture

FIXTURE = Path(__file__).parent / 'fixtures/public_entry_address_phase'
INSERT = b'\nfrom fixture_phase_capture import observed\nhandle = observed(handle)\n'
MARKER = b'\nif __name__ == "__main__":\n'
HELPER = 'workflows/helpers/action.py'
OBSERVER = 'workflows/helpers/fixture_phase_capture.py'


def checked():
    manifest = json.loads((FIXTURE / 'manifest.json').read_bytes())
    for name, sha in manifest['test_files'].items():
        path = Path(__file__).parents[1] / name
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != sha:
            raise ValueError('fixed phase fixture source differs')
    for name, sha in manifest['original_sources'].items():
        if hashlib.sha256((package.ROOT / name).read_bytes()).hexdigest() != sha:
            raise ValueError('original phase source differs')
    package.check(package.ROOT)  # Validate every original declared byte before rewriting its closure.
    return manifest


def derive(destination):
    """Only a newly owned copied source changes; genuine closure binds both differences."""
    checked(); destination = Path(destination)
    if destination.exists() or destination.is_symlink():
        raise ValueError('phase derived source must be absent')
    shutil.copytree(package.ROOT, destination)
    helper = destination / HELPER; raw = helper.read_bytes()
    if raw.count(MARKER) != 1 or b'fixture_phase_capture' in raw:
        raise ValueError('original action entry changed')
    helper.write_bytes(raw.replace(MARKER, INSERT + MARKER))
    shutil.copyfile(FIXTURE / 'fixture_phase_capture.py', destination / OBSERVER)
    dk_pr_fix.write_closure(destination)
    package.check(destination)  # Never waive an original source/closure guard.
    return destination


def stage(destination):
    destination = Path(destination)
    with tempfile.TemporaryDirectory(prefix='address-phase-source-', dir=destination.parent) as directory:
        source = derive(Path(directory) / 'original-derived')
        return runtime_package.stage(destination, source=source)


def reserve(namespace):
    """Reserve only the fixed test evidence channel; caller owns namespace and aggregate budget."""
    from tests import dk_pr_fix as _helpers  # noqa: F401
    from prfix.core import canonical
    namespace = Path(namespace)
    if namespace != namespace.resolve(strict=True) or namespace.is_symlink():
        raise ValueError('owned canonical namespace required')
    parent = namespace / 'fixture-observations'
    if not parent.exists(): parent.mkdir(mode=0o700)
    if parent.is_symlink() or parent.stat().st_uid != os.getuid() or parent.stat().st_mode & 0o777 != 0o700:
        raise ValueError('private phase parent required')
    root = parent / 'phase'; root.mkdir(mode=0o700)
    (root / 'cells').mkdir(mode=0o700)
    budget = {'version': 1, 'phase_bytes': 4 << 20, 'legacy_bytes': 4 << 20,
              'aggregate_bytes': 8 << 20, 'rows': 2048, 'cells': 128}
    for name, raw in (('lock', b''), ('journal.jsonl', b''), ('budget.json', canonical(budget))):
        with (root / name).open('xb') as stream:
            os.fchmod(stream.fileno(), 0o600); stream.write(raw); stream.flush(); os.fsync(stream.fileno())
    return root


class RuntimeFixture(AddressImageFixture):
    """Same original image/seed/contracts; honestly derived observed helper source."""
    __file__ = __file__
    stage = staticmethod(stage)
