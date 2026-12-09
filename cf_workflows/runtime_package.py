"""Stage canonical Python sources for the engine's captured host dispatcher.

The repository descriptor remains a directly checkable workflow project. Build
staging adds the bounded host route and its exact source closure; it never
generates workflow orchestration or an engine bootstrap.
"""
from . import persistence
import os
import json
from pathlib import Path
import shutil
import stat

from . import dk_pr_fix, package

ENTRYPOINT = 'host/main.py'
MODULES = 'host/cf_workflows'
SKILL = 'dk-config'
WORKFLOW_FIXTURES = 'testdata/workflow-fixtures'
ENTRY_SOURCE = b'from cf_workflows.installed_dispatch import dispatch\n'


def stage(destination, *, source=package.ROOT, modules=None):
    """Copy one project and its canonical runtime into a new, owned build root."""
    source, destination = Path(source), Path(destination)
    modules = Path(__file__).resolve().parent if modules is None else Path(modules)
    package.check(source)
    if destination.exists():
        raise package.PackageError(str(destination), 'staging destination must be absent')
    if (source / 'host').exists():
        raise package.PackageError('host', 'runtime staging refuses an existing host directory')
    shutil.copytree(source, destination)
    # Source installations can be read-only. Only this newly owned copy changes.
    for directory, _, files in os.walk(destination):
        Path(directory).chmod(0o755)
        for name in files:
            path = Path(directory) / name
            path.chmod(0o755 if path.stat().st_mode & 0o111 else 0o644)
    target = destination / MODULES
    target.mkdir(parents=True)
    for path in sorted(modules.glob('*.py')):
        if path.is_symlink() or not stat.S_ISREG(path.stat().st_mode):
            raise package.PackageError(str(path), 'runtime source must be a regular file')
        (target / path.name).write_bytes(path.read_bytes())
    # The captured host loader executes in memory (captured: paths), so its
    # finite pure codecs must be ordinary declared host bytes, not disk imports.
    from .helper_sources import NAMES
    codecs = {name: (source / ('workflows/helpers/prfix/' + name + '.py')).read_bytes() for name in NAMES}
    (target / '_retained_helper_sources.py').write_text('SOURCES = ' + repr(codecs) + '\n')
    if not (target / 'installed_dispatch.py').is_file():
        raise package.PackageError('installed_dispatch.py', 'canonical dispatcher source is missing')
    bootstrap = modules / 'bootstrap'
    for path in sorted(bootstrap.iterdir()):
        if path.is_symlink() or not path.is_file():
            raise package.PackageError(str(path), 'bootstrap source must be a regular file')
        (target / 'bootstrap').mkdir(exist_ok=True)
        (target / 'bootstrap' / path.name).write_bytes(path.read_bytes())
    (destination / ENTRYPOINT).write_bytes(ENTRY_SOURCE)
    descriptor = (destination / package.DESCRIPTOR).read_text()
    for binding in package.parse_descriptor(descriptor.encode())['skills']:
        marker = '    workflow: ' + binding['workflow'] + '\n'
        if descriptor.count(marker) != 1:
            raise package.PackageError(package.DESCRIPTOR, 'runtime target binding is ambiguous')
        descriptor = descriptor.replace(marker, marker + '    host-dispatcher:\n'
                                        '      protocol-version: 1\n'
                                        '      entrypoint: ' + ENTRYPOINT + '\n'
                                        '      dependencies: [' + MODULES + ']\n')
    # The fixture interpreter admits workflow skills directly. A host-controlled
    # skill must reject that bypass. Preserve the developer fixtures as data in
    # distributions; qualify their workflow behavior on the original project,
    # and qualify the public host route through the separate recorded-CLI gate.
    fixture_resource = '  - fixtures/\n'
    if descriptor.count(fixture_resource) != 1:
        raise package.PackageError(package.DESCRIPTOR, 'workflow fixture declaration is ambiguous')
    descriptor = descriptor.replace(fixture_resource, '  - ' + WORKFLOW_FIXTURES + '/\n')
    (destination / WORKFLOW_FIXTURES).parent.mkdir(exist_ok=True)
    shutil.move(str(destination / 'fixtures'), destination / WORKFLOW_FIXTURES)
    (destination / package.DESCRIPTOR).write_text(descriptor)
    # Toolchain generation rewrites the descriptor and appends invocation guidance
    # to skill entries. Retain their developer bytes inside the captured host
    # closure, so local admission can distinguish these from changed resources.
    original = {WORKFLOW_FIXTURES + name[len('fixtures'):] if name.startswith('fixtures/') else name: digest
                for name, digest in persistence.loads((source / dk_pr_fix.CLOSURE).read_bytes())['files'].items()}
    entries = package.parse_descriptor((source / package.DESCRIPTOR).read_bytes())['skills']
    record = {'version': 1, 'files': original, 'descriptor': descriptor,
              'entries': {skill['path']: (source / skill['path']).read_text() for skill in entries}}
    (target / 'source-installation.json').write_text(persistence.dumps(record, sort_keys=True, indent=2) + '\n')
    dk_pr_fix.write_closure(destination)
    package.check(destination)
    return destination
