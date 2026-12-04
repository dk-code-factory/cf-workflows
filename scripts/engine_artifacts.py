"""Reuse immutable binaries built from an independently checked Git archive.

This is a local build-cache seam, not an engine qualification result. The caller
supplies the complete compiler/flags/environment identity and a trusted bounded
builder. That builder receives a verified source archive and an output path; it
must use the declared identity and manage its own process deadline and cleanup.
The cache independently verifies source bytes/modes before and after building,
and checks the recorded binary bytes/mode on every reuse. It never stores a
runtime directory, credential, provider response or execution receipt.
"""
from contextlib import contextmanager
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import time

from scripts.check_package_build import source_fingerprint


class ArtifactError(ValueError):
    pass


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def _identity(value):
    """Require an explicit caller-owned compiler/flags/environment contract."""
    if (not isinstance(value, dict) or set(value) != {'toolchain', 'flags', 'environment'}
            or not isinstance(value['toolchain'], dict) or not value['toolchain']
            or not all(isinstance(k, str) and k and isinstance(v, str) and v
                       for k, v in value['toolchain'].items())
            or not isinstance(value['flags'], list)
            or not all(isinstance(v, str) for v in value['flags'])
            or not isinstance(value['environment'], dict)
            or not all(isinstance(k, str) and k and isinstance(v, str)
                       for k, v in value['environment'].items())):
        raise ArtifactError('declare toolchain, flags and environment identity')
    # Freeze caller-owned mutable objects before they enter a build or cache key.
    return json.loads(_json(value))


def _git(repository, *args):
    return subprocess.run(['git', '-C', str(repository), *args], capture_output=True,
                          check=True, timeout=60).stdout


def _writable(root):
    for directory, _, _ in os.walk(root):
        os.chmod(directory, 0o700)


@contextmanager
def _archive(repository, commit):
    if not isinstance(commit, str) or re.fullmatch('[0-9a-f]{40}', commit) is None:
        raise ArtifactError('source commit must be a full Git object ID')
    with tempfile.TemporaryDirectory(prefix='cf engine source ') as temporary:
        source = Path(temporary) / 'source'
        archive = _git(repository, 'archive', '--format=tar', commit)
        with tarfile.open(fileobj=io.BytesIO(archive)) as stream:
            stream.extractall(source, filter='data')
        try:
            fingerprint = source_fingerprint(repository, commit, source)
            for directory, _, files in os.walk(source):
                for name in files:
                    path = Path(directory) / name
                    path.chmod(0o555 if path.stat().st_mode & 0o111 else 0o444)
                Path(directory).chmod(0o555)
            yield source, fingerprint
            if source_fingerprint(repository, commit, source) != fingerprint:
                raise ArtifactError('source changed during build')
        finally:
            _writable(source)


@contextmanager
def _lock(path, timeout_seconds):
    if (isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float))
            or not 0 < timeout_seconds < float('inf')):
        raise ArtifactError('lock timeout must be finite and positive')
    deadline = time.monotonic() + timeout_seconds
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'a+b') as handle:
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise ArtifactError('timed out waiting for artifact builder') from None
                time.sleep(min(0.01, max(0, deadline - time.monotonic())))
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _regular(path, mode):
    actual = path.lstat().st_mode
    if not stat.S_ISREG(actual) or stat.S_IMODE(actual) != mode:
        raise ArtifactError(f'{path.name}: artifact type or mode differs')


def _load(entry, expected):
    if (entry.is_symlink() or not entry.is_dir()
            or stat.S_IMODE(entry.stat().st_mode) != 0o555
            or {p.name for p in entry.iterdir()} != {'agent-workflow', 'build.json'}):
        raise ArtifactError('artifact directory differs')
    binary, record = entry / 'agent-workflow', entry / 'build.json'
    _regular(binary, 0o555)
    _regular(record, 0o444)
    try:
        value = json.loads(record.read_bytes())
    except (ValueError, OSError):
        raise ArtifactError('artifact record is invalid') from None
    if (not isinstance(value, dict) or set(value) != {'schema_version', 'build', 'sha256'}
            or type(value['schema_version']) is not int or value['schema_version'] != 1
            or value['build'] != expected
            or value['sha256'] != hashlib.sha256(binary.read_bytes()).hexdigest()):
        raise ArtifactError('artifact bytes or build identity differs')
    return binary


def build_once(repository, commit, cache, identity, builder, *, lock_timeout_seconds=30):
    """Return a read-only binary, invoking ``builder(source, output)`` on a miss.

    ``identity`` has toolchain (nonempty string mapping), flags (string list),
    and environment (string mapping). The caller must include all build-affecting
    compiler inputs, modes and environment, without secrets. The callback owns
    actual compiler provenance and bounds; a declared identity is not independent
    compiler verification. No existing package builder is rewired by this seam.
    """
    identity = _identity(identity)
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    if cache.is_symlink() or not cache.is_dir():
        raise ArtifactError('cache must be an owned regular directory')
    with _archive(repository, commit) as (source, fingerprint):
        expected = {'commit': commit, 'source_fingerprint': fingerprint, 'identity': identity}
        key = hashlib.sha256(_json(expected)).hexdigest()
        entry = cache / key
        with _lock(cache / (key + '.lock'), lock_timeout_seconds):
            if entry.exists() or entry.is_symlink():
                return _load(entry, expected)
            staged = Path(tempfile.mkdtemp(prefix='.' + key + '-', dir=cache))
            try:
                binary = staged / 'agent-workflow'
                builder(source, binary)
                mode = binary.lstat().st_mode
                if not stat.S_ISREG(mode) or not mode & 0o111:
                    raise ArtifactError('builder must produce a regular executable')
                if source_fingerprint(repository, commit, source) != fingerprint:
                    raise ArtifactError('source changed during build')
                if {p.name for p in staged.iterdir()} != {'agent-workflow'}:
                    raise ArtifactError('builder produced undeclared artifact files')
                binary.chmod(0o555)
                record = {'schema_version': 1, 'build': expected,
                          'sha256': hashlib.sha256(binary.read_bytes()).hexdigest()}
                (staged / 'build.json').write_bytes(_json(record) + b'\n')
                (staged / 'build.json').chmod(0o444)
                staged.chmod(0o555)
                os.rename(staged, entry)
                return _load(entry, expected)
            finally:
                if staged.exists():
                    _writable(staged)
                    shutil.rmtree(staged)
