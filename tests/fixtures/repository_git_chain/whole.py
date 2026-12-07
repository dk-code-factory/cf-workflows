"""Finite same-call observer; production owners alone stop and reap the chain."""
import hashlib
from pathlib import Path

from tests.fixtures.repository_git_chain import chain
from tests.fixtures.repository_git_deadline import owned


def simultaneous(rows, *, owner, cli, current, active):
    chain.verify_full_chain(rows, original_owner=owner, original_cli=cli)
    chain.require(current == rows and set(active) == set(rows) - {'owner'} and
                  all(type(value) is bool and value for value in active.values()),
                  'complete current live chain required')


class Whole(chain.Prefix):
    def __init__(self, caller, argv, *, reader, repository, **kwargs):
        self.reader = Path(reader)
        chain.require(not self.reader.is_symlink() and self.reader.read_bytes() == owned.READER.read_bytes(),
                      'captured original fixed reader source differs')
        self.reader_lease = self.lease(self.reader)
        self.git_lease = self.lease(owned.GIT)
        self.repository = Path(repository).resolve(strict=True)
        self.simultaneous = None
        self.milestones = []
        super().__init__(caller, argv, **kwargs)
        self.milestone('captured', 'cli', self.rows['cli'])

    def milestone(self, event, kind, identity):
        chain.require(event in ('captured', 'simultaneous', 'observation-stopped') and
                      kind in ('cli', 'guardian', 'dispatcher', 'reader', 'git', 'chain') and
                      len(self.milestones) < 8, 'closed milestone inventory differs')
        self.milestones.append({'event': event, 'kind': kind, 'monotonic_ns': owned.now(), 'identity': identity})

    def observe(self):
        try:
            while not self.stop.is_set() and owned.now() < self.end_ns:
                chain.require(owned.identity(self.owner[0]) == self.owner, 'original observer owner changed')
                candidates = [
                    ('guardian', 'cli', self.cli,
                     lambda argv: chain.guardian_argv(argv, self.cli, self.python, self.runner)),
                    ('dispatcher', 'guardian', self.python,
                     lambda argv: chain.dispatcher_argv(argv, self.python, self.runner)),
                    ('reader', 'dispatcher', self.python,
                     lambda argv: argv == [str(self.python), '-B', str(self.reader)]),
                    ('git', 'reader', owned.GIT,
                     lambda argv: argv == ['git', '-c', 'core.fsmonitor=false', '-C', str(self.repository),
                                           'ls-files', '--unmerged'])]
                for kind, parent_kind, executable, arguments in candidates:
                    if kind in self.rows or parent_kind not in self.rows:
                        continue
                    parent = self.rows[parent_kind]
                    if owned.identity(parent[0]) != parent:
                        continue
                    for pid in chain.children(parent):
                        row = self.capture(pid, arguments, executable, parent, kind)
                        if row:
                            self.rows[kind] = row
                            self.milestone('captured', kind, row)
                            break
                if set(self.rows) == {'owner', 'cli', 'guardian', 'dispatcher', 'reader', 'git'}:
                    before = {key: owned.identity(row[0]) for key, row in self.rows.items()}
                    active = {kind: not owned.exited(fd) for kind, fd in self.handles.items()}
                    after = {key: owned.identity(row[0]) for key, row in self.rows.items()}
                    simultaneous(self.rows, owner=self.owner, cli=self.rows['cli'], current=before, active=active)
                    simultaneous(self.rows, owner=self.owner, cli=self.rows['cli'], current=after, active=active)
                    chain.require(self.reader_lease == self.lease(self.reader), 'captured reader source changed')
                    self.simultaneous = {'rows': dict(self.rows), 'first_current': before, 'second_current': after,
                                         'all_pidfds_live': active, 'observed_ns': owned.now()}
                    self.milestone('simultaneous', 'chain', None)
                    return
                self.stop.wait(.001)
        except BaseException as error:
            self.errors.append(type(error).__name__)

    def finish(self):
        self.stop.set(); self.thread.join(max(0, (self.end_ns - owned.now()) / 1e9))
        chain.require(not self.thread.is_alive() and not self.errors and self.simultaneous is not None,
                      'simultaneous original full chain was not observed')
        exited = {kind: owned.exited(fd) for kind, fd in self.handles.items()}
        reaped = {kind: owned.identity(row[0]) != row for kind, row in self.rows.items() if kind != 'owner'}
        # Sample only after EVERY owned pidfd/current-birth check above. Final
        # no-effects source hashing must still match, but cannot date kernel exit.
        observed_end = owned.now()
        chain.require(all(exited.values()) and all(reaped.values()), 'original full chain has not exited and reaped')
        chain.require(observed_end <= self.end_ns, 'full chain observation exceeded same caller end')
        chain.require(self.source_leases == {'cli': self.lease(self.cli), 'python': self.lease(self.python)} and
                      self.reader_lease == self.lease(self.reader) and self.git_lease == self.lease(owned.GIT),
                      'original executable or reader source changed')
        source_validation_finished = owned.now()
        return {'simultaneous': self.simultaneous, 'pidfds_exited': exited, 'original_coordinates_reaped': reaped,
                'observed_end_ns': observed_end, 'caller_end_ns': self.end_ns,
                'source_validation_finished_ns': source_validation_finished,
                'observer_sent_signals': False, 'reader_lease': self.reader_lease, 'git_lease': self.git_lease,
                'milestones': list(self.milestones), 'per_rpc_timing_observed': False,
                'dispatcher_runner_sha256': hashlib.sha256(self.runner.encode()).hexdigest()}

    def close(self):
        # Construction captures the owned CLI before the watcher is started.
        # A later setup failure must still release that descriptor safely.
        self.stop.set()
        if self.thread.ident is not None:
            self.thread.join(1)
        for descriptor in self.handles.values():
            __import__('os').close(descriptor)
        self.handles.clear()
