"""One read-only Git capture for repository admission and installed drafting."""
from dataclasses import asdict, dataclass
import base64
import hashlib
import os
from pathlib import Path
import stat
import subprocess

from . import persistence

canonical = persistence.canonical
digest = persistence.digest
MAX_PATCH = 256 << 10


class Blocked(ValueError):
    def __init__(self, path, message):
        super().__init__(f'{path}: {message}')
        self.path, self.message = path, message


def require(condition, path, message):
    if not condition:
        raise Blocked(path, message)


@dataclass(frozen=True)
class LocalChanges:
    head: str | None
    staged: str
    unstaged: str
    untracked: list[str]
    paths: list[str]
    truncated: bool
    content: str
    raw: dict | None = None

    def document(self):
        value = asdict(self)
        if self.raw is None:
            del value['raw']
        return value


def git(repository, *args, check=True):
    """Read-only Git: optional locks, filesystem monitors, external diffs and lazy fetches are off."""
    result = subprocess.run(['git', '-c', 'core.fsmonitor=false', '-C', str(repository), *args],
                            capture_output=True, timeout=60,
                            env={**os.environ, 'GIT_OPTIONAL_LOCKS': '0', 'GIT_NO_LAZY_FETCH': '1',
                                 'GIT_TERMINAL_PROMPT': '0'})
    if check and result.returncode:
        raise Blocked('git', 'git ' + args[0] + ' failed: ' + result.stderr.decode(errors='replace')[:400])
    return result.stdout


def _bounded(data, limit):
    value = data.decode('utf-8', 'replace') if isinstance(data, bytes) else data
    return (value[:limit], True) if len(value) > limit else (value, False)


def _raw_source(data):
    return {'encoding': 'base64', 'bytes': len(data),
            'sha256': hashlib.sha256(data).hexdigest(),
            'data': base64.b64encode(data).decode('ascii')}


def _untracked_digest(repository, names, *, retained=None):
    """The original content hash; the closed repository mode retains those SAME read bytes."""
    total = hashlib.sha256()
    root = os.fsencode(str(repository))
    retained_size = len(canonical(retained)) if retained is not None else 0
    for raw in names:
        path = os.path.join(root, raw)
        item = hashlib.sha256()
        if retained is not None:
            # No new item/file cap: the existing immutable JSON artifact ceiling
            # bounds all encoded raw evidence together, including paths/metadata.
            limit = 16 << 20
            require(raw and not raw.startswith(b'/') and
                    all(part not in (b'', b'.', b'..') for part in raw.split(b'/')),
                    'untracked', 'noncanonical raw Git path')
            require(os.fsencode(str(Path(repository).resolve(strict=True))) == root,
                    'untracked', 'canonical repository required')
            stable = lambda info: (info.st_dev, info.st_ino, info.st_mode, info.st_uid,
                info.st_gid, info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            coordinate = lambda info: (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid)
            parts = raw.split(b'/')
            def open_directory():
                current = os.open(b'/', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                chain = [coordinate(os.fstat(current))]
                try:
                    for part in root.split(b'/')[1:] + parts[:-1]:
                        child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=current)
                        os.close(current); current = child
                        chain.append(coordinate(os.fstat(current)))
                    return current, chain
                except BaseException:
                    os.close(current)
                    raise
            directory, parents = open_directory()
            try:
                before = os.stat(parts[-1], dir_fd=directory, follow_symlinks=False)
                if stat.S_ISREG(before.st_mode):
                    descriptor = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                         dir_fd=directory)
                    with os.fdopen(descriptor, 'rb') as handle:
                        require(stable(os.fstat(handle.fileno())) == stable(before),
                                'untracked', 'source changed before read')
                        remaining = max(0, (limit - retained_size) * 3 // 4)
                        chunks, size = [], 0
                        for chunk in iter(lambda: handle.read(min(1 << 20, remaining - size + 1)), b''):
                            size += len(chunk)
                            require(size <= remaining, 'untracked', 'raw evidence exceeds artifact byte limit')
                            item.update(chunk); chunks.append(chunk)
                        data = b''.join(chunks)
                        require(stable(os.fstat(handle.fileno())) == stable(before),
                                'untracked', 'source changed during read')
                    kind = 'regular'
                elif stat.S_ISLNK(before.st_mode):
                    data = os.readlink(parts[-1], dir_fd=directory)
                    item.update(b'link\0' + data)
                    kind = 'symlink'
                else:
                    raise Blocked('untracked', 'unsupported source kind')
                require(stable(os.stat(parts[-1], dir_fd=directory, follow_symlinks=False)) == stable(before),
                        'untracked', 'source coordinate changed after read')
                check, current = open_directory()
                try:
                    require(current == parents, 'untracked', 'ancestor coordinate changed')
                    require(stable(os.stat(parts[-1], dir_fd=check, follow_symlinks=False)) == stable(before),
                            'untracked', 'source path changed after read')
                finally:
                    os.close(check)
                record = {'path_base64': base64.b64encode(raw).decode('ascii'),
                    'kind': kind, 'content': _raw_source(data)}
                retained_size += len(canonical(record)) + bool(retained['untracked'])
                require(retained_size <= limit, 'untracked', 'raw evidence exceeds artifact byte limit')
                retained['untracked'].append(record)
            finally:
                os.close(directory)
        else:
            try:
                mode = os.lstat(path).st_mode
                if stat.S_ISLNK(mode):
                    item.update(b'link\0' + os.readlink(path))
                elif stat.S_ISREG(mode):
                    with open(path, 'rb') as handle:
                        for chunk in iter(lambda: handle.read(1 << 20), b''):
                            item.update(chunk)
                else:
                    item.update(b'other')
            except OSError as error:
                item.update(b'unreadable\0' + type(error).__name__.encode())
        total.update(raw + b'\0' + item.digest())
    return total.hexdigest()


def local_changes(repository, *, retain_untracked=False):
    """Read-only capture of HEAD, staged and unstaged patches and untracked paths; never refreshes the index.

    content binds the whole patches and the untracked files' content, past the text bounds.
    """
    head = git(repository, 'rev-parse', '--verify', '--quiet', 'HEAD^{commit}', check=False).decode().strip() or None
    require(not git(repository, 'ls-files', '--unmerged'), 'changes', 'the index has unresolved conflicts')
    diff = ('diff', '--no-ext-diff', '--no-textconv', '--no-color', '--find-renames')
    staged = git(repository, *diff, '--cached')
    unstaged = git(repository, *diff)
    names = set()
    for args in (('--cached',), ()):
        # Git names are raw bytes: a non-UTF-8 name is shown with replacement characters.
        listed = git(repository, 'diff', '--no-ext-diff', '--name-only', '-z', *args).decode(errors='replace')
        names.update(item for item in listed.split('\x00') if item)
    raw = sorted(item for item in git(repository, 'ls-files', '--others', '--exclude-standard', '-z')
                 .split(b'\x00') if item)
    untracked = sorted(item.decode(errors='replace') for item in raw)
    staged_text, staged_cut = _bounded(staged, MAX_PATCH)
    unstaged_text, unstaged_cut = _bounded(unstaged, MAX_PATCH)
    retained = {'staged': _raw_source(staged), 'unstaged': _raw_source(unstaged), 'untracked': []} if retain_untracked else None
    if retained is not None:
        require(len(canonical(retained)) <= 16 << 20, 'changes', 'raw evidence exceeds artifact byte limit')
    content = digest({'staged': hashlib.sha256(staged).hexdigest(), 'unstaged': hashlib.sha256(unstaged).hexdigest(),
                      'untracked': _untracked_digest(repository, raw, retained=retained)})
    return LocalChanges(head, staged_text, unstaged_text, untracked,
                        sorted(names | set(untracked)), staged_cut or unstaged_cut,
                        content, retained).document()
