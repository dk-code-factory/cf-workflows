"""Closed a039 CLI/guardian/dispatcher observation; never starts a process."""
import hashlib
import json
import os
from pathlib import Path
import re
import threading

from tests.fixtures.repository_git_deadline import owned


def require(value, message):
    if not value:
        raise ValueError(message)


def edge(child, parent, kind):
    valid = lambda row: (type(row) is tuple and len(row) == 6 and
        all(type(x) is int for x in row) and all(x > 0 for x in row[:5]) and row[5] >= 0)
    if not valid(child) or not valid(parent):
        return False
    if child[1] != parent[0] or child[4] < parent[4] or child[5] != parent[5]:
        return False
    if kind in ('cli', 'guardian', 'reader'):
        return child[2:4] == (child[0], child[0])
    if kind == 'dispatcher':
        return child[2:4] == (child[0], parent[0])
    if kind == 'git':
        return child[2:4] == (parent[0], parent[0])
    return False


def verify_full_chain(rows, *, original_owner, original_cli):
    require(set(rows) == {'owner', 'cli', 'guardian', 'dispatcher', 'reader', 'git'},
        'complete same-call chain required')
    require(rows['owner'] == original_owner and rows['cli'] == original_cli,
        'original caller birth binding differs')
    previous = rows['owner']
    for kind in ('cli', 'guardian', 'dispatcher', 'reader', 'git'):
        require(edge(rows[kind], previous, kind), 'foreign or stale ' + kind + ' ancestry')
        previous = rows[kind]
    require(len({row[0] for row in rows.values()}) == len(rows), 'reused process coordinate')


def dispatcher_argv(argv, python, runner):
    return (type(argv) is list and len(argv) == 7 and argv[:6] ==
        [str(python), '-I', '-S', '-B', '-c', runner] and
        type(argv[-1]) is str and re.fullmatch(r'[1-9][0-9]{0,8}', argv[-1]) is not None)


def guardian_argv(argv, cli, python, runner):
    # runDispatcher has no ExtraFiles before Supervise, no cleanup command,
    # no terminal and no completion-option expansion: the lifetime fd is3.
    return (type(argv) is list and len(argv) == 11 and
        argv[:4] == [str(cli), '__agent_workflow_guardian_v1', '3', '--'] and
        dispatcher_argv(argv[4:], python, runner))


def children(parent):
    """Go can spawn from any OS thread; a leader-only children file is incomplete."""
    result = set()
    try:
        tasks = list((Path('/proc') / str(parent[0]) / 'task').iterdir())
    except (FileNotFoundError, ProcessLookupError):
        return []
    for task in tasks:
        try:
            result.update(int(x) for x in (task / 'children').read_text().split())
        except (FileNotFoundError, ProcessLookupError):
            continue
    return sorted(result)


class Prefix:
    def __init__(self, caller, argv, *, cli, python, runner, end_ns):
        self.cli, self.python, self.runner, self.end_ns = Path(cli), Path(python), runner, end_ns
        self.owner = owned.identity(os.getpid())
        self.rows = {'owner': self.owner}
        self.handles = {}
        self.errors = []
        self.source_leases = {kind: self.lease(path) for kind, path in [('cli', self.cli), ('python', self.python)]}
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.observe, daemon=True)
        root = self.capture(caller.pid, lambda actual: actual == argv, self.cli, self.owner, 'cli')
        require(root is not None, 'original CLI birth/parent/exec does not match')
        self.rows['cli'] = root

    @staticmethod
    def lease(path):
        info = Path(path).stat()
        return (info.st_dev, info.st_ino, hashlib.sha256(Path(path).read_bytes()).hexdigest())

    def capture(self, pid, arguments, executable, parent, kind):
        descriptor = None
        try:
            descriptor = owned.pidfd(pid)
            before = owned.identity(pid)
            path = Path('/proc') / str(pid)
            with (path / 'cmdline').open('rb') as stream:
                raw = stream.read(65537)
            require(len(raw) <= 65536, 'observed command exceeds fixed byte bound')
            argv = [os.fsdecode(x) for x in raw.rstrip(b'\0').split(b'\0')]
            actual_executable, expected_executable = (path / 'exe').stat(), executable.stat()
            after = owned.identity(pid)
            if (before is None or before != after or owned.exited(descriptor) or not arguments(argv) or
                    not edge(before, parent, kind) or (actual_executable.st_dev, actual_executable.st_ino) !=
                    (expected_executable.st_dev, expected_executable.st_ino)):
                return None
            self.handles[kind] = descriptor
            descriptor = None
            return before
        except (FileNotFoundError, ProcessLookupError):
            return None
        finally:
            if descriptor is not None:
                os.close(descriptor)

    def observe(self):
        try:
            while not self.stop.is_set() and owned.now() < self.end_ns:
                require(owned.identity(self.owner[0]) == self.owner, 'original observer owner changed')
                for kind, parent_kind, executable, arguments in [
                    ('guardian', 'cli', self.cli, lambda argv: guardian_argv(argv, self.cli, self.python, self.runner)),
                    ('dispatcher', 'guardian', self.python, lambda argv: dispatcher_argv(argv, self.python, self.runner))]:
                    if kind in self.rows or parent_kind not in self.rows:
                        continue
                    parent = self.rows[parent_kind]
                    if owned.identity(parent[0]) != parent:
                        continue
                    for pid in children(parent):
                        row = self.capture(pid, arguments, executable, parent, kind)
                        if row:
                            self.rows[kind] = row
                            break
                self.stop.wait(.001)
        except BaseException as error:
            self.errors.append(type(error).__name__)

    def start(self):
        self.thread.start()

    def finish(self):
        self.stop.set(); self.thread.join(1)
        require(not self.thread.is_alive() and not self.errors and
            set(self.rows) == {'owner', 'cli', 'guardian', 'dispatcher'}, 'exact live prefix was not observed')
        for kind in ('cli', 'guardian', 'dispatcher'):
            parent = self.rows[{'cli': 'owner', 'guardian': 'cli', 'dispatcher': 'guardian'}[kind]]
            require(edge(self.rows[kind], parent, kind), 'prefix ancestry changed')
            require(owned.exited(self.handles[kind]), 'original prefix process remains active')
        require(self.source_leases == {'cli': self.lease(self.cli), 'python': self.lease(self.python)},
            'observed executable source changed')
        require(owned.now() <= self.end_ns, 'prefix observation exceeded original end')
        return {'rows': self.rows, 'all_pidfds_exited': True, 'observer_sent_signals': False,
            'engine_dispatcher_runner_sha256': hashlib.sha256(self.runner.encode()).hexdigest(),
            'source_leases': self.source_leases, 'observed_end_ns': owned.now(), 'caller_end_ns': self.end_ns,
            'whole_reader_chain_observed': False}

    def close(self):
        self.stop.set(); self.thread.join(1)
        for descriptor in self.handles.values():
            os.close(descriptor)
        self.handles.clear()
