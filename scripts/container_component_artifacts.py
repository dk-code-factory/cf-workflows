"""Explicit container-component bundles; never an engine qualification result.

The existing CLI cache is read and verified, never extended or rewritten. A
separate cache binds its bytes to canonical static guardians from the same Git
archive. No artifact is executed. Consumers explicitly stage independent copies.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import struct
import subprocess
import tempfile

from scripts import engine_artifacts as artifacts
from scripts.check_package_build import source_fingerprint

ArtifactError = artifacts.ArtifactError
MACHINES = {'amd64': 62, 'arm64': 183}
FLAGS = ['build', '-trimpath', '-buildvcs=false', '-ldflags', '-s -w']
TARGET = './cmd/agent-workflow-guardian'
SETTINGS = ('GOVERSION', 'GOOS', 'GOARCH', 'GOAMD64', 'GOARM64', 'GOEXPERIMENT',
            'GOFIPS140', 'GOROOT', 'GOTOOLDIR')


def _digest(value):
    return hashlib.sha256(value).hexdigest()


def _require(condition, message):
    if not condition:
        raise ArtifactError(message)


def _directory(path, names):
    mode = path.lstat().st_mode
    _require(stat.S_ISDIR(mode) and stat.S_IMODE(mode) == 0o555
             and {p.name for p in path.iterdir()} == set(names),
             'bundle directory type, mode or entries differ')


def _read_json(path):
    artifacts._regular(path, 0o444)
    try:
        return json.loads(path.read_bytes())
    except ValueError:
        raise ArtifactError('invalid bundle JSON') from None


def _elf(path, machine):
    """Check complete ELF64 program headers, including absence of PT_INTERP."""
    artifacts._regular(path, 0o555)
    data = path.read_bytes()
    _require(len(data) >= 64 and data[:7] == b'\x7fELF\x02\x01\x01',
             'guardian must be a little-endian ELF64 executable')
    kind, actual_machine, version = struct.unpack_from('<HHI', data, 16)
    offset = struct.unpack_from('<Q', data, 32)[0]
    header_size, entry_size, count = struct.unpack_from('<HHH', data, 52)
    _require(kind in (2, 3) and actual_machine == machine and version == 1
             and header_size == 64 and entry_size == 56 and 0 < count < 65535
             and offset >= 64 and offset + entry_size * count <= len(data),
             'guardian ELF machine or program headers differ')
    for index in range(count):
        _require(struct.unpack_from('<I', data, offset + index * entry_size)[0] != 3,
                 'guardian must be static (no PT_INTERP)')
    return _digest(data)


def _cli_record(cli, commit, fingerprint):
    cli = Path(cli)
    _require(cli.name == 'agent-workflow', 'CLI must come from the verified CLI cache')
    record = _read_json(cli.parent / 'build.json')
    _require(isinstance(record, dict) and isinstance(record.get('build'), dict),
             'CLI build record is invalid')
    expected = record['build']
    _require(set(expected) == {'commit', 'source_fingerprint', 'identity'}
             and expected['commit'] == commit and expected['source_fingerprint'] == fingerprint,
             'CLI source identity differs')
    artifacts._identity(expected['identity'])
    artifacts._load(cli.parent, expected)
    return record


def _compiler(go, environment, work):
    result = subprocess.run([str(go), 'env', '-json', *SETTINGS], cwd=work,
                            env=environment, capture_output=True, timeout=60, check=True)
    try:
        settings = json.loads(result.stdout)
    except ValueError:
        raise ArtifactError('invalid Go toolchain inspection') from None
    _require(isinstance(settings, dict) and set(settings) == set(SETTINGS)
             and all(isinstance(v, str) for v in settings.values())
             and all(settings[k] for k in ('GOVERSION', 'GOROOT', 'GOTOOLDIR'))
             and settings['GOOS'] == 'linux' and settings['GOARCH'] == environment['GOARCH'],
             'Go toolchain inspection omitted or changed required settings')
    _require((Path(settings['GOROOT']) / 'bin' / 'go').resolve(strict=True) == go,
             'Go executable must be the resolved GOROOT driver')
    tools = {}
    for name, path in [('go', go), ('compiler', Path(settings['GOTOOLDIR']) / 'compile'),
                       ('linker', Path(settings['GOTOOLDIR']) / 'link')]:
        path = path.resolve(strict=True)
        mode = path.stat().st_mode
        _require(stat.S_ISREG(mode) and mode & 0o111, 'compiler must be a regular executable')
        tools[name] = {'sha256': _digest(path.read_bytes()), 'mode': oct(stat.S_IMODE(mode)),
                       'path_sha256': _digest(str(path).encode())}
    return {'settings': settings, 'tools': tools}


def _environments(cache, go):
    # No credentials, provider configuration, GOFLAGS or target overrides leak in.
    home = cache / '.compiler-home'
    home.mkdir(exist_ok=True)
    original_gopath = os.environ.get('GOPATH', str(Path.home() / 'go')).split(os.pathsep)[0]
    base = {'PATH': str(go.parent) + ':/usr/bin:/bin', 'HOME': str(home),
            'LANG': 'C.UTF-8', 'TZ': 'UTC', 'GOENV': 'off', 'GOTOOLCHAIN': 'local',
            'GOFLAGS': '-mod=readonly', 'GOPROXY': 'off', 'GOSUMDB': 'off', 'GOWORK': 'off',
            'GOPATH': str(cache / '.compiler-gopath'), 'GOCACHE': str(cache / '.compiler-cache'),
            'GOMODCACHE': os.environ.get('GOMODCACHE', str(Path(original_gopath) / 'pkg' / 'mod')),
            'CGO_ENABLED': '0', 'GOOS': 'linux'}
    return {arch: {**base, 'GOARCH': arch} for arch in MACHINES}


def _load(entry, expected=None, *, check_key=True):
    try:
        _directory(entry, {'agent-workflow', 'guardians', 'bundle.json'})
        guardians = entry / 'guardians'
        _directory(guardians, {'linux-' + arch for arch in MACHINES} | {'checksums.json'})
        record = _read_json(entry / 'bundle.json')
        _require(isinstance(record, dict) and set(record) == {'schema_version', 'build', 'sha256'}
                 and type(record['schema_version']) is int and record['schema_version'] == 1,
                 'bundle record schema differs')
        build = record['build']
        _require(isinstance(build, dict) and set(build) == {'commit', 'source_fingerprint', 'cli', 'guardians'}
                 and (expected is None or build == expected), 'bundle build identity differs')
        cli = build['cli']
        _require(isinstance(cli, dict) and set(cli) == {'schema_version', 'build', 'sha256'}
                 and type(cli['schema_version']) is int and cli['schema_version'] == 1
                 and isinstance(cli['build'], dict)
                 and set(cli['build']) == {'commit', 'source_fingerprint', 'identity'}
                 and cli['build']['commit'] == build['commit']
                 and cli['build']['source_fingerprint'] == build['source_fingerprint'],
                 'bundled CLI identity differs')
        artifacts._identity(cli['build']['identity'])
        guardian_build = build['guardians']
        _require(isinstance(guardian_build, dict)
                 and set(guardian_build) == {'flags', 'target', 'machines', 'toolchains', 'environment_sha256'}
                 and guardian_build['flags'] == FLAGS and guardian_build['target'] == TARGET
                 and guardian_build['machines'] == MACHINES
                 and isinstance(guardian_build['toolchains'], dict)
                 and set(guardian_build['toolchains']) == set(MACHINES)
                 and isinstance(guardian_build['environment_sha256'], dict)
                 and set(guardian_build['environment_sha256']) == set(MACHINES),
                 'guardian build contract differs')
        artifacts._regular(entry / 'agent-workflow', 0o555)
        hashes = {'agent-workflow': _digest((entry / 'agent-workflow').read_bytes())}
        checksums = _read_json(guardians / 'checksums.json')
        for arch, machine in MACHINES.items():
            hashes['guardians/linux-' + arch] = _elf(guardians / ('linux-' + arch), machine)
        _require(checksums == {name.split('/')[1]: value for name, value in hashes.items()
                               if name.startswith('guardians/')}, 'guardian checksums differ')
        hashes['guardians/checksums.json'] = _digest((guardians / 'checksums.json').read_bytes())
        _require(hashes == record['sha256'] and cli['sha256'] == hashes['agent-workflow'],
                 'bundle artifact hashes differ')
        key = _digest(artifacts._json(build))
        _require(not check_key or entry.name == key, 'bundle cache key differs')
        return record
    except (OSError, KeyError, TypeError) as error:
        raise ArtifactError('incomplete or unsafe bundle: ' + str(error)) from None


def _seal(directory):
    paths = list(directory.rglob('*'))
    for path in paths:
        _require(stat.S_ISREG(path.lstat().st_mode) or stat.S_ISDIR(path.lstat().st_mode),
                 'bundle contains an unsafe entry')
    for path in paths:
        if stat.S_ISDIR(path.lstat().st_mode):
            path.chmod(0o555)
        else:
            path.chmod(0o444 if path.suffix == '.json' else 0o555)
    directory.chmod(0o555)


def build_bundle(repository, commit, cli, cache, *, build_timeout_seconds=600, lock_timeout_seconds=30):
    """Build both canonical guardians once, returning a complete immutable bundle.

    ``cli`` must be a verified existing engine_artifacts cache entry from this
    same source pin. This adapter never calls build_cli or executes its output.
    Each compiler process has a separate deadline; all dependencies are offline.
    """
    _require(type(build_timeout_seconds) in (int, float) and 0 < build_timeout_seconds < float('inf'),
             'build timeout must be finite and positive')
    cache = Path(cache).absolute()
    cache.mkdir(parents=True, exist_ok=True)
    _require(not cache.is_symlink() and cache.is_dir(), 'bundle cache must be a regular directory')
    found = shutil.which('go')
    _require(found is not None, 'bundle build requires Go')
    go = Path(found).resolve(strict=True)
    environments = _environments(cache, go)
    with artifacts._archive(repository, commit) as (source, fingerprint):
        cli_record = _cli_record(cli, commit, fingerprint)
        compilers = {arch: _compiler(go, env, source) for arch, env in environments.items()}
        expected = {'commit': commit, 'source_fingerprint': fingerprint, 'cli': cli_record,
                    'guardians': {'flags': FLAGS, 'target': TARGET,
                        'machines': MACHINES, 'toolchains': compilers,
                        'environment_sha256': {a: _digest(artifacts._json(e)) for a, e in environments.items()}}}
        key = _digest(artifacts._json(expected))
        entry = cache / key
        with artifacts._lock(cache / (key + '.lock'), lock_timeout_seconds):
            if entry.exists() or entry.is_symlink():
                _load(entry, expected)
            else:
                staged = Path(tempfile.mkdtemp(prefix='.' + key + '-', dir=cache))
                try:
                    guardians = staged / 'guardians'
                    guardians.mkdir()
                    shutil.copyfile(cli, staged / 'agent-workflow', follow_symlinks=False)
                    (staged / 'agent-workflow').chmod(0o555)
                    checksums = {}
                    for arch, machine in MACHINES.items():
                        output = guardians / ('linux-' + arch)
                        subprocess.run([str(go), *FLAGS, '-o', str(output), TARGET], cwd=source,
                                       env=environments[arch], check=True, capture_output=True,
                                       timeout=build_timeout_seconds)
                        # Validate builder output before normalizing permissions.
                        mode = output.lstat().st_mode
                        _require(stat.S_ISREG(mode) and mode & 0o111,
                                 'guardian compiler must produce a regular executable')
                        output.chmod(0o555)
                        checksums[output.name] = _elf(output, machine)
                    (guardians / 'checksums.json').write_bytes(artifacts._json(checksums) + b'\n')
                    hashes = {'agent-workflow': _digest((staged / 'agent-workflow').read_bytes()),
                              'guardians/checksums.json': _digest((guardians / 'checksums.json').read_bytes()),
                              **{'guardians/' + name: value for name, value in checksums.items()}}
                    (staged / 'bundle.json').write_bytes(artifacts._json(
                        {'schema_version': 1, 'build': expected, 'sha256': hashes}) + b'\n')
                    _seal(staged)
                    _load(staged, expected, check_key=False)  # Complete before publication.
                    _require(source_fingerprint(repository, commit, source) == fingerprint,
                             'source changed during guardian build')
                    _require(_cli_record(cli, commit, fingerprint) == cli_record, 'CLI changed during build')
                    _require({a: _compiler(go, e, source) for a, e in environments.items()} == compilers,
                             'Go toolchain changed during guardian build')
                    os.rename(staged, entry)
                finally:
                    if staged.exists():
                        artifacts._writable(staged)
                        shutil.rmtree(staged)
            _require(_cli_record(cli, commit, fingerprint) == cli_record, 'CLI changed during lookup')
            _require({a: _compiler(go, e, source) for a, e in environments.items()} == compilers,
                     'Go toolchain changed during bundle lookup')
            _load(entry, expected)
            return entry


def stage_bundle(bundle, destination):
    """Atomically copy into an absent consumer directory, without shared inodes."""
    bundle, destination = Path(bundle), Path(destination)
    record = _load(bundle)
    _require(not destination.exists() and not destination.is_symlink(), 'stage destination must be absent')
    _require(destination.parent.is_dir() and not destination.parent.is_symlink(),
             'stage parent must be a regular directory')
    temporary = Path(tempfile.mkdtemp(prefix='.' + destination.name + '-', dir=destination.parent))
    try:
        for name in ('agent-workflow', 'bundle.json'):
            shutil.copyfile(bundle / name, temporary / name, follow_symlinks=False)
        shutil.copytree(bundle / 'guardians', temporary / 'guardians', symlinks=True)
        _seal(temporary)
        _require(_load(temporary, record['build'], check_key=False) == record
                 and _load(bundle) == record, 'bundle changed during staging')
        os.rename(temporary, destination)
        return destination / 'agent-workflow'
    finally:
        if temporary.exists():
            artifacts._writable(temporary)
            shutil.rmtree(temporary)
