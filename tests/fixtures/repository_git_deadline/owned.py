"""Finite Git-index fault and read-only process observation, never a launcher."""
from contextlib import contextmanager
import ctypes
import errno
import hashlib
import os
from pathlib import Path
import select
import signal
import stat
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[3]
READER = ROOT / 'cf_workflows/workflows/dk-pr-fix/workflows/helpers/repository_drafting_read.py'
GIT = Path('/usr/bin/git')


def now():
    return time.clock_gettime_ns(time.CLOCK_MONOTONIC)


def identity(pid):
    try:
        root = Path('/proc') / str(pid)
        fields = (root / 'stat').read_text().rsplit(')', 1)[1].split()
        return (pid, int(fields[1]), int(fields[2]), int(fields[3]), int(fields[19]), root.stat().st_uid)
    except (FileNotFoundError, ProcessLookupError):
        return None


def belongs(value, parent, leader):
    """All immutable process coordinates matter, not just a numeric PID."""
    valid = lambda item: (type(item) is tuple and len(item) == 6 and
        all(type(x) is int for x in item) and all(x > 0 for x in item[:5]) and item[5] >= 0)
    return (all(valid(item) for item in (value, parent, leader)) and
        value[1] == parent[0] and value[2:4] == (leader[0], leader[0]) and
        value[4] >= leader[4] and value[5] == parent[5] == leader[5])


def _syscall(number, *args):
    # These real kernel interfaces also work on the supported Python minors
    # whose interpreter builds omit the convenience pidfd wrappers. No stub
    # or weaker PID-based signal replaces a missing kernel capability.
    if os.uname().sysname != 'Linux' or os.uname().machine != 'x86_64':
        raise RuntimeError('Git deadline fixture requires Linux x86_64')
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    result = libc.syscall(number, *args)
    if result < 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))
    return result


def pidfd(pid):
    return _syscall(434, ctypes.c_int(pid), ctypes.c_uint(0))


def exited(descriptor):
    return bool(select.select([descriptor], [], [], 0)[0])


@contextmanager
def subreaper():
    libc = ctypes.CDLL(None, use_errno=True)
    old = ctypes.c_int()
    if libc.prctl(37, ctypes.byref(old), 0, 0, 0) != 0 or libc.prctl(36, 1, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), 'required owned subreaper refused')
    try:
        yield
    finally:
        if libc.prctl(36, old.value, 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), 'original subreaper setting was not restored')


@contextmanager
def index_fifo(repository):
    """Restore the original inode/bytes/mode; rename necessarily changes ctime."""
    index = Path(repository) / '.git/index'
    original = index.with_name('index.original-deadline-fixture')
    info = index.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or
            info.st_nlink != 1 or os.path.lexists(original)):
        raise ValueError('original private repository index required')
    before = hashlib.sha256(index.read_bytes()).hexdigest()
    index.rename(original)
    try:
        os.mkfifo(index, 0o600)
        fifo = index.lstat()
        yield {'index_sha256': before, 'original_inode': info.st_ino, 'fifo_inode': fifo.st_ino}
    finally:
        if os.path.lexists(index):
            observed = index.lstat()
            if (not stat.S_ISFIFO(observed.st_mode) or observed.st_uid != os.getuid() or
                    (observed.st_dev, observed.st_ino) != (fifo.st_dev, fifo.st_ino)):
                raise ValueError('owned index FIFO was replaced; refusing restore')
            index.unlink()
        held = original.lstat()
        if ((held.st_dev, held.st_ino, held.st_mode, held.st_uid, held.st_nlink) !=
                (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_nlink) or
                hashlib.sha256(original.read_bytes()).hexdigest() != before):
            raise ValueError('original retained index changed; refusing restore')
        original.rename(index)
        after = index.lstat()
        if ((after.st_dev, after.st_ino, after.st_mode, after.st_uid, after.st_size, after.st_mtime_ns) !=
                (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_size, info.st_mtime_ns) or
                hashlib.sha256(index.read_bytes()).hexdigest() != before):
            raise ValueError('original index inode/bytes/mode changed')


class Observation:
    """Observe only two fixed original commands, using real pidfds and ancestry."""
    def __init__(self, repository, end_ns, *, reader=None):
        self.repository = Path(repository).resolve(strict=True)
        self.end_ns = end_ns
        self.parent = identity(os.getpid())
        self.git_argv = ['git', '-c', 'core.fsmonitor=false', '-C', str(self.repository), 'ls-files', '--unmerged']
        if reader is None:
            self.root_argv = [str(GIT), *self.git_argv[1:]]
        else:
            reader = Path(reader)
            if reader.name != READER.name or reader.is_symlink() or reader.read_bytes() != READER.read_bytes():
                raise ValueError('fixed original reader bytes required')
            self.root_argv = [sys.executable, '-B', str(reader)]
        self.direct_git = reader is None
        self.root = None
        self.git = None
        self.handles = {}
        self.errors = []
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._observe, daemon=True)
        self.backstop_used = False

    def _children(self, parent):
        try:
            return [int(value) for value in (Path('/proc') / str(parent[0]) / 'task' /
                str(parent[0]) / 'children').read_text().split()]
        except (FileNotFoundError, ProcessLookupError):
            return []

    def _capture(self, pid, argv, parent, leader=None):
        descriptor = None
        try:
            descriptor = pidfd(pid)
            before = identity(pid)
            command = (Path('/proc') / str(pid) / 'cmdline').read_bytes().rstrip(b'\0').split(b'\0')
            command = [os.fsdecode(value) for value in command]
            after = identity(pid)
            if before is None or before != after or exited(descriptor) or command != argv:
                return None
            leader = leader or before
            if not belongs(before, parent, leader):
                return None
            self.handles[pid] = descriptor
            descriptor = None
            return before
        except (FileNotFoundError, ProcessLookupError):
            return None
        finally:
            if descriptor is not None:
                os.close(descriptor)

    def _observe(self):
        try:
            while not self.stop.is_set() and now() < self.end_ns:
                if identity(self.parent[0]) != self.parent:
                    raise AssertionError('original observer parent identity changed')
                if self.root is None:
                    for child in self._children(self.parent):
                        self.root = self._capture(child, self.root_argv, self.parent)
                        if self.root:
                            if self.direct_git:
                                self.git = self.root
                            break
                elif self.git is None:
                    for child in self._children(self.root):
                        self.git = self._capture(child, self.git_argv, self.root, self.root)
                        if self.git:
                            break
                self.stop.wait(.001)
        except BaseException as error:
            self.errors.append(type(error).__name__)

    def __enter__(self):
        self.thread.start()
        return self

    def finish(self):
        """Acceptance cleanup comes only from the original production owner."""
        self.stop.set()
        self.thread.join(max(0, (self.end_ns - now()) / 1e9))
        if self.thread.is_alive() or self.errors or self.root is None or self.git is None:
            raise AssertionError('original reader/Git observation was not complete: ' + repr(self.errors))
        while not all(exited(fd) for fd in self.handles.values()):
            left = self.end_ns - now()
            if left <= 0:
                raise AssertionError('original caller end passed before owned process exit')
            select.select(list(self.handles.values()), [], [], min(.001, left / 1e9))
        reaped = []
        # The production owner reaped its leader. Reap only positively captured
        # descendants adopted by this test; never waitpid(-1) across other work.
        for pid in self.handles:
            while True:
                try:
                    result, _ = os.waitpid(pid, os.WNOHANG)
                except ChildProcessError:
                    break
                if result:
                    reaped.append(pid)
                    break
                if now() >= self.end_ns:
                    raise AssertionError('owned Git was not reaped before the original end')
        if now() > self.end_ns:
            raise AssertionError('original caller end passed before observation completed')
        return {'root_identity': self.root, 'git_identity': self.git, 'adopted_reaped': reaped,
            'all_pidfds_exited': True, 'observed_before_end_ns': now(), 'caller_end_ns': self.end_ns,
            'observer_sent_signals': False, 'backstop_used': self.backstop_used}

    def __exit__(self, kind, value, traceback):
        self.stop.set()
        self.thread.join(1)
        failure = None
        try:
            for pid, descriptor in self.handles.items():
                if not exited(descriptor):
                    self.backstop_used = True
                    # Failure-only disposal targets the captured task via its
                    # real pidfd, never a possibly recycled PID/process group.
                    try:
                        _syscall(424, ctypes.c_int(descriptor), ctypes.c_int(signal.SIGKILL),
                            ctypes.c_void_p(), ctypes.c_uint(0))
                    except OSError as error:
                        if error.errno != errno.ESRCH:
                            raise
                end = now() + 1_000_000_000
                while True:
                    try:
                        reaped, _ = os.waitpid(pid, os.WNOHANG)
                    except ChildProcessError:
                        break
                    if reaped:
                        break
                    if now() >= end:
                        raise AssertionError('failed proof disposal could not reap captured task')
                    threading.Event().wait(.001)
        except BaseException as error:
            failure = error
        finally:
            for descriptor in self.handles.values():
                os.close(descriptor)
        if failure is not None:
            if value is None:
                raise failure
            value.add_note('failed Git proof disposal: ' + type(failure).__name__)
