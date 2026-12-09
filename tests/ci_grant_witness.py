"""CI/grant-only witness ownership; no actual runtime selector or image approval."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import signal
import stat
import tempfile
import time

from cf_workflows import admission, dk_pr_fix
from tests.installed_feedback_component import FeedbackBoundary
from tests.installed_session_component import writable

FIXTURE = Path(__file__).parent / 'fixtures/ci_grant'
PHASES = ('live', 'failure', 'stopped')
FIELDS = {'accepted', 'case', 'descriptor_sha256', 'argv_sha256', 'category', 'method', 'route_sha256'}
BODY_LIMIT = 131072
# Exact reviewed dd0 learning fixture inherited by provenance integration baaff.
MANIFEST_SHA256 = '38374b3e20bfe7df539b87cc08975a1695dded388308edc92d33fb138208716a'


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def identity(info):
    return (info.st_dev, info.st_ino, info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode))


def closed_schedule(rows, expected, schedule):
    """Consume chronological rows under one closed, original-position schedule."""
    if schedule is None:
        if rows != expected:
            raise ValueError('closed witness transcript differs')
        return
    if (type(schedule) is not list or not 1 <= len(schedule) <= 256
            or len(rows) != len(expected) or not 1 <= len(expected) <= 256):
        raise ValueError('closed finite schedule required')

    def indexes(value):
        if (type(value) is not list or not value or len(value) > 256
                or any(type(index) is not int or not 0 <= index < len(expected)
                       for index in value)):
            raise ValueError('exact bounded integer indexes required')
        return value

    cursor = 0
    for segment in schedule:
        if type(segment) is not dict or set(segment) not in ({'serial'}, {'capture'}):
            raise ValueError('closed schedule segment required')
        if 'serial' in segment:
            serial = indexes(segment['serial'])
            if serial != list(range(cursor, cursor + len(serial))):
                raise ValueError('serial indexes must cover next original span')
            if rows[cursor:cursor + len(serial)] != expected[cursor:cursor + len(serial)]:
                raise ValueError('serial transcript differs')
            cursor += len(serial)
            continue
        epoch = segment['capture']
        if type(epoch) is not dict or set(epoch) != {'prefix', 'branches', 'suffix'}:
            raise ValueError('closed capture epoch required')
        prefix, suffix = indexes(epoch['prefix']), indexes(epoch['suffix'])
        branches = epoch['branches']
        if (len(prefix) != 2 or len(suffix) != 1
                or type(branches) is not list or len(branches) != 4):
            raise ValueError('original metadata/viewer/four-branch/metadata shape required')
        branches = [indexes(branch) for branch in branches]
        flat = prefix + [index for branch in branches for index in branch] + suffix
        if flat != list(range(cursor, cursor + len(flat))):
            raise ValueError('epoch must cover exact original canonical span')
        vectors = [[expected[index] for index in branch] for branch in branches]
        for a in range(4):
            for b in range(a):
                if any(row in vectors[b] for row in vectors[a]):
                    raise ValueError('ambiguous cross-branch schedule')
        if list(rows[cursor:cursor + 2]) != [expected[index] for index in prefix]:
            raise ValueError('initial metadata/viewer bracket differs')
        cursor += 2
        positions = [0, 0, 0, 0]
        for _ in range(sum(len(vector) for vector in vectors)):
            matches = [i for i in range(4) if positions[i] < len(vectors[i])
                       and vectors[i][positions[i]] == rows[cursor]]
            if len(matches) != 1:
                raise ValueError('missing, foreign or out-of-order branch row')
            positions[matches[0]] += 1
            cursor += 1
        if list(rows[cursor:cursor + 1]) != [expected[suffix[0]]]:
            raise ValueError('final metadata bracket differs')
        cursor += 1
    if cursor != len(expected):
        raise ValueError('schedule did not consume every original row')


class _DelegatedEvidenceDeadline(BaseException):
    """Unwind only the original failure collector's catch-and-continue blocks."""


class OwnedDirectory:
    """No implicit deletion; only this boundary's verified finish can release it."""
    def __init__(self, prefix):
        self.name = tempfile.mkdtemp(prefix=prefix)
        self.reserved = identity(os.stat(self.name, follow_symlinks=False))
        self.allowed = False

    def cleanup(self):
        if not self.allowed:
            return False
        if identity(os.stat(self.name, follow_symlinks=False)) != self.reserved:
            raise ValueError('owned base changed')
        writable(Path(self.name))
        import shutil
        shutil.rmtree(self.name)
        return True


class WitnessBoundary(FeedbackBoundary):
    """Only future reviewed CI/grant cases may supply exact compiled transcripts."""
    def __init__(self, case):
        self.preserve_reason = None
        self.work_failed = False
        self.cleanup_end = self.stopped_end = None
        self.final_attempted = self.eligible = False
        self.witnesses = []
        self.reservation = None
        super().__init__(case, 'pending-reentry')
        self.base_identity = identity(self.base.lstat())
        self.evidence_identity = identity(self.evidence.lstat())

    def prepare(self):
        raise NotImplementedError('CI/grant image, pin, transcript and runtime proposal required')

    def execute(self):
        raise NotImplementedError('CI/grant scenario requires separate runtime approval')

    def _temporary_directory(self, prefix):
        return OwnedDirectory(prefix)

    def _dispose_base(self):
        self.receipt['base_disposal'] = 'deferred'

    def deny(self, reason):
        if self.preserve_reason is None:
            self.preserve_reason = reason
        self.eligible = False
        self.receipt['witness_preservation'] = {'reason': self.preserve_reason, 'base': str(self.base)}

    @contextmanager
    def bounded(self, end, *, abort_delegated=False):
        """One-shot local alarm, preserving delegated abort through nested copies."""
        entered = time.monotonic()
        handler, timer = signal.getsignal(signal.SIGALRM), signal.getitimer(signal.ITIMER_REAL)
        due = entered + timer[0] if timer[0] else None
        end = min(end, due) if due is not None else end
        prior_abort = getattr(self, '_delegated_evidence_abort', False)
        delegated = abort_delegated or prior_abort
        def exhausted(reason):
            self.deny(reason)
            if delegated:
                raise _DelegatedEvidenceDeadline()
            raise TimeoutError('retained witness deadline exhausted')
        def expired(*_):
            exhausted('deadline-exhausted')
        if end <= entered:
            exhausted('deadline-exhausted')
        self._delegated_evidence_abort = delegated
        try:
            signal.signal(signal.SIGALRM, expired)
            signal.setitimer(signal.ITIMER_REAL, end - entered)
            yield
        finally:
            try:
                signal.setitimer(signal.ITIMER_REAL, 0)
                signal.signal(signal.SIGALRM, handler)
                if due is not None:
                    left = due - time.monotonic()
                    if left > 0:
                        signal.setitimer(signal.ITIMER_REAL, left, timer[1])
                    else:
                        exhausted('earlier-alarm-exhausted')
            finally:
                self._delegated_evidence_abort = prior_abort

    def phase_end(self):
        end = self.stopped_end if self.cleanup_end is not None else self.deadline
        if end is None:
            raise ValueError('original stopped evidence timer missing')
        return min(end, self.cleanup_end or end, time.monotonic() + .25)

    def directory(self, path):
        """Walk absolute coordinates without following any ancestor symlink."""
        path = Path(path)
        if not path.is_absolute() or path != path.resolve():
            raise ValueError('canonical directory required')
        fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for part in path.parts[1:]:
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd); fd = child
            return fd
        except BaseException:
            os.close(fd); raise

    def opened(self, path, *, reserved=None):
        path = Path(path)
        root, expected = (self.evidence, self.evidence_identity) if path == self.evidence / 'receipt.json' else (self.base, self.base_identity)
        if root != root.resolve() or not path.is_relative_to(root):
            raise ValueError('fixed owned coordinate required')
        fd = self.directory(root)
        chain = [identity(os.fstat(fd))]
        try:
            if chain[0] != expected or chain[0][2:4] != (os.getuid(), os.getgid()):
                raise ValueError('owned root changed')
            for part in path.relative_to(root).parts[:-1]:
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd); fd = child
                info = os.fstat(fd)
                if info.st_uid != os.getuid() or info.st_gid != os.getgid():
                    raise ValueError('owned ancestor changed')
                chain.append(identity(info))
            source = os.open(path.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=fd)
            info = os.fstat(source)
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
                    info.st_uid != os.getuid() or info.st_gid != os.getgid()):
                os.close(source)
                raise ValueError('one owned witness required')
            record = (chain, identity(info))
            if reserved is not None and record != reserved:
                os.close(source)
                raise ValueError('reserved witness coordinate changed')
            return source, record
        finally:
            os.close(fd)

    def read(self, path, limit, reserved=None):
        fd, coordinate = self.opened(path, reserved=reserved)
        with os.fdopen(fd, 'rb') as stream:
            before = os.fstat(stream.fileno())
            raw = stream.read(limit + 1)
            after = os.fstat(stream.fileno())
        check, current = self.opened(path, reserved=coordinate)
        try:
            final = os.fstat(check)
            stable = lambda info: (identity(info), info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            if stable(before) != stable(after) or stable(after) != stable(final):
                raise ValueError('witness changed during read')
        finally:
            os.close(check)
        return raw, coordinate, before

    def _fixture_binding(self, case):
        """Private finite override; original CI/reply cases retain their exact defaults."""
        if case not in ('ci-success-v1', 'ci-failure-v1', 'reply-held-v1'):
            raise ValueError('one fixed fixture case required')
        return FIXTURE, MANIFEST_SHA256, None

    def witness_schedule(self):
        return None

    def reserve_fixture_witness(self, case, expected_commands):
        if self.reservation is not None:
            raise ValueError('one fixed fixture case required')
        if type(expected_commands) is not tuple or any(type(row) is not tuple for row in expected_commands):
            raise ValueError('source-frozen tuple transcript required')
        fixture, manifest_sha256, accepted = self._fixture_binding(case)
        if accepted is not None and (type(accepted) is not tuple or not 1 <= len(accepted) <= 256 or
                len(accepted) != len(expected_commands) or any(type(value) is not bool for value in accepted)):
            raise ValueError('source-frozen acceptance tuple required')
        schedule = self.witness_schedule()
        if schedule is not None:
            schedule = admission.load_json(admission.canonical(schedule))
            closed_schedule(expected_commands, expected_commands, schedule)
        expected = dk_pr_fix.state_namespace(Path(self.environment['XDG_STATE_HOME']), self.workspace)
        if self.namespace != expected or not expected.is_relative_to(self.base):
            raise ValueError('original namespace differs')
        marker = expected / dk_pr_fix.STATE_MARKER
        marker_raw, marker_coordinate, _ = self.read(marker, 1024)
        if admission.load_json(marker_raw) != {'format': dk_pr_fix.STATE_FORMAT}:
            raise ValueError('original state ownership marker differs')
        manifest_raw = (fixture / 'manifest.json').read_bytes()
        if sha(manifest_raw) != manifest_sha256:
            raise ValueError('reviewed fixture manifest differs')
        frozen = admission.load_json(manifest_raw)
        for name, digest in frozen['files'].items():
            if sha((fixture / name).read_bytes()) != digest:
                raise ValueError('reviewed fixture bytes differ')
        allowed = admission.load_json((fixture / 'allowset.json').read_bytes())
        descriptor = self.workspace / '.fixture-observations/scenario.json'
        raw, descriptor_coordinate, info = self.read(descriptor, 1024)
        if (descriptor_coordinate[0][-1][-1] != 0o700 or stat.S_IMODE(info.st_mode) != 0o444 or sha(raw) != allowed[case][0] or
                raw != (fixture / (case + '.descriptor.json')).read_bytes()):
            raise ValueError('fixed descriptor differs')
        parent = self.namespace / 'fixture-observations'
        namespace_fd = self.directory(self.namespace)
        try:
            if identity(os.fstat(namespace_fd)) != marker_coordinate[0][-1]:
                raise ValueError('namespace changed before reservation')
            os.mkdir('fixture-observations', mode=0o700, dir_fd=namespace_fd)
            parent_fd = os.open('fixture-observations', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=namespace_fd)
            try:
                fd = os.open('gh.jsonl', os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent_fd)
                os.close(fd)
            finally:
                os.close(parent_fd)
        finally:
            os.close(namespace_fd)
        log = parent / 'gh.jsonl'
        fd, coordinate = self.opened(log)
        os.close(fd)
        self.reservation = {'case': case, 'descriptor': descriptor, 'descriptor_coordinate': descriptor_coordinate,
            'descriptor_stat': (info.st_size, info.st_mtime_ns), 'descriptor_sha256': sha(raw),
            'log': log, 'coordinate': coordinate, 'expected': expected_commands}
        if accepted is not None:
            self.reservation['accepted'] = accepted
        self.receipt['fixture_witness_reservation'] = {'case': case, 'descriptor_sha256': sha(raw),
            'namespace': str(self.namespace), 'log': str(log), 'coordinate': coordinate}
        if schedule is not None:
            self.reservation['schedule'] = schedule
            self.receipt['fixture_witness_reservation']['schedule_sha256'] = sha(admission.canonical(schedule))

    def immutable(self, name, raw):
        if self.evidence != self.evidence.resolve() or self.evidence.stat().st_mode & 0o777 != 0o700:
            raise ValueError('private evidence destination required')
        directory = self.directory(self.evidence)
        try:
            if identity(os.fstat(directory)) != self.evidence_identity or self.evidence_identity[2:4] != (os.getuid(), os.getgid()):
                raise ValueError('evidence owner changed')
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
            with os.fdopen(fd, 'wb') as stream:
                stream.write(raw); stream.flush()
                os.fchmod(stream.fileno(), 0o400); os.fsync(stream.fileno())
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory)
            with os.fdopen(fd, 'rb') as stream:
                info = os.fstat(stream.fileno())
                if (info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o400 or
                        info.st_uid != os.getuid() or info.st_gid != os.getgid() or stream.read(len(raw) + 1) != raw):
                    raise ValueError('immutable evidence differs')
        finally:
            os.close(directory)
        return str(self.evidence / name)

    def snapshot_witness(self, phase):
        record = {'phase': phase, 'status': 'error'}
        self.witnesses.append(record)
        try:
            if phase not in PHASES or len(self.witnesses) > 16 or self.reservation is None:
                raise ValueError('witness capture selection or count')
            with self.bounded(self.phase_end()):
                r = self.reservation
                descriptor, _, info = self.read(r['descriptor'], 1024, r['descriptor_coordinate'])
                if sha(descriptor) != r['descriptor_sha256'] or (info.st_size, info.st_mtime_ns) != r['descriptor_stat']:
                    raise ValueError('descriptor association changed')
                raw, _, info = self.read(r['log'], BODY_LIMIT, r['coordinate'])
                truncated = len(raw) > BODY_LIMIT or info.st_size > BODY_LIMIT
                raw = raw[:BODY_LIMIT]
                record.update(bytes=len(raw), sha256=sha(raw), complete=not truncated and len(raw) == info.st_size,
                    truncated=truncated, source_stat=(info.st_size, info.st_mtime_ns))
                name = 'fixture-gh-' + phase + '-' + format(len(self.witnesses), '02')
                record['path'] = self.immutable(name + '.jsonl', raw)
                self.immutable(name + '.json', admission.canonical({**record, 'case': r['case'],
                    'descriptor_sha256': r['descriptor_sha256'], 'source': str(r['log']),
                    'coordinate': r['coordinate'], 'ordinal': len(self.witnesses)}) + b'\n')
                if truncated:
                    raise ValueError('witness body bound')
                record['status'] = 'captured'
        except Exception as error:
            record['error_type'] = type(error).__name__
            self.deny('witness-capture-' + record['error_type'])
        self.receipt['fixture_witnesses'] = self.witnesses
        return record

    def verdict(self, record):
        if record['status'] != 'captured' or not record['complete']:
            raise ValueError('complete stopped witness required')
        raw = Path(record['path']).read_bytes()
        if sha(raw) != record['sha256'] or not raw.endswith(b'\n'):
            raise ValueError('immutable complete framing required')
        lines = raw.splitlines()
        if not 1 <= len(lines) <= 256 or any(len(line) + 1 > 1024 for line in lines):
            raise ValueError('finite witness rows required')
        r = self.reservation
        expected = []
        for index, argv in enumerate(r['expected']):
            expected.append({'accepted': r['accepted'][index] if 'accepted' in r else True, 'case': r['case'], 'descriptor_sha256': r['descriptor_sha256'],
                'argv_sha256': sha(admission.canonical(list(argv))), 'category': 'api' if argv[:1] == ('api',) else 'command',
                'method': argv[4] if argv[:1] == ('api',) else '',
                'route_sha256': sha((argv[5] if argv[:1] == ('api',) else '').encode())})
        rows = [admission.load_json(line) for line in lines]
        if any(type(row) is not dict or set(row) != FIELDS or type(row['accepted']) is not bool for row in rows):
            raise ValueError('closed witness transcript differs')
        closed_schedule(rows, expected, r.get('schedule'))
        return raw

    def finalize_witness(self):
        if self.final_attempted:
            return
        self.final_attempted = True
        record = self.snapshot_witness('stopped')
        try:
            with self.bounded(self.phase_end()):
                raw = self.verdict(record)
                if self.preserve_reason:
                    raise ValueError('earlier witness failure retained')
                r = self.reservation
                current, _, info = self.read(r['log'], BODY_LIMIT, r['coordinate'])
                if current != raw or (info.st_size, info.st_mtime_ns) != record['source_stat']:
                    raise ValueError('final witness changed')
                descriptor, _, info = self.read(r['descriptor'], 1024, r['descriptor_coordinate'])
                if sha(descriptor) != r['descriptor_sha256'] or (info.st_size, info.st_mtime_ns) != r['descriptor_stat']:
                    raise ValueError('descriptor association changed')
                parent = r['log'].parent
                namespace_fd = self.directory(self.namespace)
                try:
                    if identity(os.fstat(namespace_fd)) != r['coordinate'][0][-2]:
                        raise ValueError('namespace changed before disposition')
                    fd = os.open('fixture-observations', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=namespace_fd)
                    try:
                        with os.scandir(fd) as entries:
                            names = []
                            for entry in entries:
                                names.append(entry.name)
                                if len(names) == 2: break
                        if names != ['gh.jsonl'] or identity(os.fstat(fd)) != r['coordinate'][0][-1]:
                            raise ValueError('unknown fixture instrumentation entry')
                        os.unlink('gh.jsonl', dir_fd=fd)
                    finally:
                        os.close(fd)
                    os.rmdir('fixture-observations', dir_fd=namespace_fd)
                finally:
                    os.close(namespace_fd)
                self.immutable('fixture-gh-disposition.json', admission.canonical({'log': str(r['log']),
                    'sha256': sha(raw), 'removed': ['gh.jsonl', 'fixture-observations']}) + b'\n')
                self.eligible = True
        except Exception as error:
            self.deny('witness-disposition-' + type(error).__name__)

    def capture_materials(self, label):
        self.snapshot_witness('live')
        return super().capture_materials(label)

    def capture_failure_evidence(self):
        # Parent installed its original failure2s timer before this hook.
        prior = self.stopped_end
        remaining = signal.getitimer(signal.ITIMER_REAL)[0]
        self.stopped_end = min(time.monotonic() + remaining, self.cleanup_end) if remaining else None
        try:
            self.snapshot_witness('failure')
            # Original evidence keeps its own phase budget, capped by the same
            # retained absolute end; unlike new raw copies, this is not a .25s phase.
            try:
                with self.bounded(self.stopped_end, abort_delegated=True):
                    return super().capture_failure_evidence()
            except _DelegatedEvidenceDeadline:
                # Convert only after the original collector has fully unwound.
                raise TimeoutError('retained delegated evidence deadline exhausted') from None
        finally:
            self.stopped_end = prior

    def capture_stable(self, label):
        if self.stopped_end is None:
            remaining = signal.getitimer(signal.ITIMER_REAL)[0]
            if not remaining:
                self.deny('original-evidence-timer-missing')
                raise ValueError('original stopped evidence timer missing')
            self.stopped_end = min(time.monotonic() + remaining, self.cleanup_end)
        self.snapshot_witness('stopped')
        try:
            with self.bounded(min(self.stopped_end, self.cleanup_end)):
                return super().capture_stable(label)
        finally:
            self.snapshot_witness('stopped')

    def leftovers(self):
        values = super().leftovers()
        if (not values and self.receipt.get('final_stable_capture', {}).get('status') == 'captured' and
                not (self.workspace / '.agent-workflow/controller.address').exists()):
            self.finalize_witness()
        else:
            self.deny('original-stop-or-closure-unproven')
        if not self.eligible or self.preserve_reason:
            values.append('fixture-witness-preserved')
        return values

    def cleanup_short_tmp(self):
        if self.cleanup_end is not None and self.cleanup_end - time.monotonic() >= 2:
            return super().cleanup_short_tmp()
        self.deny('scratch-cleanup-budget-exhausted')
        self.receipt['short_tmp'].update(removed=False, cleanup_error='RemainingCleanupDeadline')
        if getattr(self, 'short_tmp_fd', None) is not None:
            os.close(self.short_tmp_fd); self.short_tmp_fd = None

    def _write_receipt(self):
        with self.bounded(self.phase_end()):
            return super()._write_receipt()

    def dispose_verified_base(self, decision_end):
        """Default release after the original stop, witness and eligibility checks."""
        with self.bounded(decision_end):
            raw, _, _ = self.read(self.evidence / 'receipt.json', 1048576)
            if len(raw) > 1048576:
                raise ValueError('parent receipt bound')
            self.immutable('fixture-gh-deletion-decision.json', admission.canonical({
                'base': str(self.base), 'receipt_sha256': sha(raw), 'decision': 'release'}) + b'\n')
        with self.bounded(self.cleanup_end):
            if not isinstance(self.temp, OwnedDirectory):
                raise ValueError('guarded allocation missing')
            self.temp.allowed = True
            self.temp.cleanup()
            self.receipt['base_disposal'] = 'removed'

    def finish(self):
        if self.cleanup_end is None:
            entered = time.monotonic()
            self.cleanup_end = min(self.started + 60, entered + 15)
            if self.previous_alarm[0]:
                self.cleanup_end = min(self.cleanup_end, self.started + self.previous_alarm[0])
        try:
            super().finish()
            decision_end = self.phase_end()
            with self.bounded(decision_end):
                if not self.completed and not self.work_failed:
                    self.deny('work-outcome-unknown')
                if self.preserve_reason or not self.eligible:
                    raise ValueError('base disposal remains denied')
            self.dispose_verified_base(decision_end)
        except Exception as error:
            if isinstance(self.temp, OwnedDirectory):
                self.temp.allowed = False
            self.deny('finish-' + type(error).__name__)
            if not self.work_failed:
                raise
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, self.previous_handler)
            if self.previous_alarm[0]:
                remaining = self.started + self.previous_alarm[0] - time.monotonic()
                if remaining > 0:
                    signal.setitimer(signal.ITIMER_REAL, remaining, self.previous_alarm[1])
                else:
                    self.deny('pre-case-alarm-exhausted')
                    if not self.work_failed:
                        raise TimeoutError('pre-case alarm exhausted')
