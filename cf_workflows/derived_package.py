"""Retain a bounded descriptor selection over unchanged installed workflow bytes."""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile

from . import admission, dk_pr_fix, package

TARGET = 'workflows/configure-explain.yml'
MAX_FILES = 8192
MAX_BYTES = 64 << 20


def safe_directory(path):
    path = Path(path)
    if not path.is_absolute():
        raise ValueError('retained state requires an absolute path')
    for parent in [*reversed(path.parents), path]:
        if parent.is_symlink():
            raise ValueError('retained state cannot traverse a symlink')
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not path.is_dir():
        raise ValueError('retained state must be a directory')
    return path


@contextlib.contextmanager
def lock(path):
    safe_directory(path.parent)
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


def write(path, value):
    descriptor, temporary = tempfile.mkstemp(prefix='.pending-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(admission.canonical(value))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(temporary).unlink(missing_ok=True)


def read(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1 << 20:
        raise ValueError('invalid retained record')
    return admission.load_json(path.read_bytes())


def _files(root):
    def unreadable(error):
        raise ValueError('cannot completely capture installed package: ' + str(error)) from error

    files, directories, size = {}, {}, 0
    for directory, names, leaves in os.walk(root, followlinks=False, onerror=unreadable):
        for name in sorted(names + leaves):
            path = Path(directory) / name
            info = path.lstat()
            relative = path.relative_to(root).as_posix()
            if stat.S_ISDIR(info.st_mode):
                directories[relative] = stat.S_IMODE(info.st_mode)
            elif stat.S_ISREG(info.st_mode):
                size += info.st_size
                if len(files) >= MAX_FILES or size > MAX_BYTES:
                    raise ValueError('installed package exceeds staging bounds')
                content = path.read_bytes()
                if len(content) != info.st_size:
                    raise ValueError('installed package changed during capture')
                files[relative] = (stat.S_IMODE(info.st_mode), content)
            else:
                raise ValueError('installed package contains a linked or special entry')
    return files, directories


def stage(context, engine, retained_root, *, target=TARGET, public=False, prospective=False):
    """Select a shipped leaf, or retain the existing public workflow for inspection."""
    allowed = {TARGET, 'workflows/configure-change.yml', 'workflows/assess-validate.yml', 'workflows/assess-clarify.yml'}
    scope = context['scope']
    source = Path(scope['original_root'])
    if public:
        descriptor = package.parse_descriptor((source / 'plugin.yaml').read_bytes())
        selected = [item for item in descriptor['skills'] if item['name'] == context['skill']]
        if len(selected) != 1 or selected[0]['workflow'] != target:
            raise ValueError('prospective inspection must preserve the public workflow binding')
    elif prospective:
        if target != 'workflows/main.yml' or context['skill'] not in ('dk-config', 'dk-preferences'):
            raise ValueError('unsupported configuration prospective workflow')
    elif target not in allowed:
        raise ValueError('unsupported derived workflow selection')
    retained = Path(retained_root)
    if retained == source or source in retained.parents or retained in source.parents:
        raise ValueError('retained packages must be separate from the installation')
    key = admission.digest({'source': scope['original_digest'], 'host': scope['host_digest'],
                            'skill': context['skill'], 'target': target})
    parent = safe_directory(retained / 'packages')
    destination, receipt = parent / key, parent / (key + '.json')
    with lock(parent / (key + '.lock')):
        if os.path.lexists(receipt):
            record = read(receipt)
            if record.get('key') != key or not destination.is_dir() or destination.is_symlink():
                raise ValueError('original derived package is missing; restore its retained bytes')
            identity = engine.package_identity(root=str(destination))
            if identity != record.get('identity'):
                raise ValueError('original derived package differs from its retained identity')
            return str(destination), identity
        if os.path.lexists(destination):
            raise ValueError('unowned derived package directory')
        before = engine.package_identity(root=str(source))
        if before['digest'] != scope['original_digest'] or before['host_digest'] != scope['host_digest']:
            raise ValueError('original installed package identity differs')
        files, directories = _files(source)
        descriptor = package.parse_descriptor(files['plugin.yaml'][1])
        selected = [item for item in descriptor['skills'] if item['name'] == context['skill']]
        if len(selected) != 1 or not selected[0].get('host-dispatcher') or target not in files:
            raise ValueError('installed dispatcher or declared static leaf is missing')
        selected[0]['workflow'] = target
        # The workspace owns agents.yml during engine capture. The bundled file
        # is an unused deployment template, never an execution definition.
        descriptor['resources'] = [name for name in descriptor.get('resources', [])
                                   if package.local_path(name, 'derived.resources') != 'agents.yml']
        files.pop('agents.yml', None)
        mode, _ = files['plugin.yaml']
        files['plugin.yaml'] = mode, json.dumps(descriptor, sort_keys=True, indent=2).encode() + b'\n'
        temporary = Path(tempfile.mkdtemp(prefix='.package-', dir=parent))
        try:
            for name in directories:
                (temporary / name).mkdir(parents=True, exist_ok=True)
            for name, (mode, content) in files.items():
                path = temporary / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
                path.chmod(mode)
            if 'closure.json' in files:
                mode = files['closure.json'][0]
                (temporary / 'closure.json').chmod(0o600)
                dk_pr_fix.write_closure(temporary)
                (temporary / 'closure.json').chmod(mode)
            for name, mode in sorted(directories.items(), reverse=True):
                (temporary / name).chmod(mode)
            after = engine.package_identity(root=str(source))
            if after != before:
                raise ValueError('original installed package changed during staging')
            identity = engine.package_identity(root=str(temporary))
            if (identity['host_digest'] != scope['host_digest'] or identity['workflow'] != target
                    or any(identity[name] != before[name] for name in ('name', 'version', 'engine_version', 'skill'))):
                raise ValueError('derived package changed protected identity')
            # The durable receipt deliberately precedes publication of the tree.
            # Interruption leaves a hold instead of silently recreating originals.
            write(receipt, {'schema_version': 1, 'key': key, 'identity': identity})
            os.rename(temporary, destination)
            return str(destination), identity
        finally:
            if temporary.exists():
                shutil.rmtree(temporary)
