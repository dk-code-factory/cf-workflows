"""Opt-in full original address boundary with raw phase retention and certificate."""
from contextlib import closing, contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import signal
import sqlite3
import stat
import time
from unittest.mock import patch

from cf_workflows import admission
from tests import installed_feedback_component as feedback
from tests import public_entry_address_component as address
from tests import public_entry_address_phase_certificate as certificate
from tests import public_entry_address_phase_fixture as fixture
from tests.address_phase_evidence_collector import FixedAddressClosure
from tests.ci_grant_witness import WitnessBoundary, _DelegatedEvidenceDeadline
from tests.public_entry_address_image_component import AddressImageCodexTerminal, CASE, FIXTURE, MANIFEST_SHA256, commands
from tests.public_entry_address_image_claude_terminal_component import AddressImageClaudeTerminal


def identity(info):
    return (info.st_dev, info.st_ino, info.st_uid, info.st_gid, info.st_mode, info.st_nlink)


RUNTIME_BINDING_SHA256 = 'f81eab2ad227426142d6fc8a103d3f0d5b354e040602e1117351dc6da1d807d3'


def runtime_contract(value=None):
    """One source-frozen artifact tuple; it never supplies runtime authority."""
    if value is None:
        value = certificate.strict((certificate.FIXTURE / 'manifest.json').read_bytes())['runtime_binding']
    certificate.require(type(value) is dict and set(value) == {'version', 'kind', 'engine', 'image', 'staged_source'}
        and type(value['version']) is int and value['version'] == 1
        and value['kind'] == 'address-phase-runtime-artifacts-v1'
        and certificate.sha(admission.canonical(value)) == RUNTIME_BINDING_SHA256,
        'fixed runtime artifact tuple differs')
    return value


def runtime_binding():
    """Check exact consumed engine/image inputs before the original runtime case."""
    value = runtime_contract(); engine = value['engine']
    certificate.require(os.environ.get('CF_PLAN_ENGINE') == engine['CLI']
        and os.environ.get('CF_F03F_BUNDLE') == engine['bundle'], 'runtime artifact coordinates differ')
    for item in engine['files']:
        path = Path(item['path']); descriptors = []
        try:
            directory = os.open('/', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW); descriptors.append(directory)
            for part in path.parts[1:-1]:
                directory = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                descriptors.append(directory)
            fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(fd, 'rb') as stream:
                before = os.fstat(stream.fileno())
                certificate.require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1
                    and stat.S_IMODE(before.st_mode) == int(item['mode'], 8) and before.st_size == item['bytes'])
                digest = hashlib.sha256(); size = 0
                while size <= item['bytes']:
                    block = stream.read(min(65536, item['bytes'] + 1 - size))
                    if not block: break
                    digest.update(block); size += len(block)
                after = os.fstat(stream.fileno())
            stable = lambda s: (s.st_dev, s.st_ino, s.st_uid, s.st_gid, s.st_mode, s.st_nlink,
                s.st_size, s.st_mtime_ns, s.st_ctime_ns)
            certificate.require(size == item['bytes'] and digest.hexdigest() == item['sha256']
                and stable(before) == stable(after) == stable(os.stat(path.name, dir_fd=directory, follow_symlinks=False)),
                'runtime artifact bytes or identity differ')
            for index, part in enumerate(path.parts[1:-1]):
                certificate.require(stable(os.stat(part, dir_fd=descriptors[index], follow_symlinks=False)) ==
                    stable(os.fstat(descriptors[index + 1])), 'runtime artifact ancestor differs')
        finally:
            for descriptor in reversed(descriptors): os.close(descriptor)
    # Original image_prerequisite performs its complete seven-document/content
    # and current store/image checks. This tuple does not replace those checks.
    return value


def checked_staged_source(root):
    """Check the actual original stager result, without creating another project."""
    root = Path(root); value = runtime_contract()['staged_source']; expected = value['files']
    certificate.require(root == root.resolve(strict=True) and not root.is_symlink())
    root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW); found = {}
    expected_directories = {str(parent) for name in expected for parent in Path(name).parents if str(parent) != '.'}
    stable_directory = lambda info: (identity(info), info.st_mtime_ns, info.st_ctime_ns)
    root_identity = stable_directory(os.fstat(root_fd))
    def visit(directory, prefix=''):
        before = os.fstat(directory)
        certificate.require(before.st_uid == os.getuid() and before.st_gid == os.getgid())
        names = sorted(os.listdir(directory))
        for name in names:
            relative = prefix + name; info = os.stat(name, dir_fd=directory, follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode):
                certificate.require(relative in expected_directories, 'extra staged directory')
                child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                try:
                    certificate.require(stable_directory(info) == stable_directory(os.fstat(child)))
                    visit(child, relative + '/')
                    certificate.require(stable_directory(info) == stable_directory(os.fstat(child)) ==
                        stable_directory(os.stat(name, dir_fd=directory, follow_symlinks=False)), 'staged directory association changed')
                finally: os.close(child)
            else:
                certificate.require(relative in expected or relative == 'closure.json', 'extra staged source')
                certificate.require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.getuid()
                    and info.st_gid == os.getgid(), 'owned single-link staged source required')
                maximum = expected[relative]['bytes'] if relative in expected else value['closure_bytes']
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
                with os.fdopen(fd, 'rb') as stream:
                    held = os.fstat(stream.fileno()); raw = stream.read(maximum + 1); after = os.fstat(stream.fileno())
                stable = lambda s: (identity(s), s.st_size, s.st_mtime_ns, s.st_ctime_ns)
                certificate.require(stable(info) == stable(held) == stable(after) ==
                    stable(os.stat(name, dir_fd=directory, follow_symlinks=False)) and len(raw) == maximum,
                    'staged source identity or size differs')
                actual = {'sha256': certificate.sha(raw), 'bytes': len(raw), 'executable': bool(info.st_mode & 0o111)}
                if relative == 'closure.json':
                    certificate.require(actual == {'sha256': value['closure_sha256'], 'bytes': value['closure_bytes'],
                        'executable': False} and certificate.strict(raw)['files'] ==
                        {path: item['sha256'] for path, item in expected.items()}, 'staged closure differs')
                else: certificate.require(actual == expected[relative], 'staged source bytes differ')
                found[relative] = actual
        certificate.require(names == sorted(os.listdir(directory)) and stable_directory(before) == stable_directory(os.fstat(directory)),
            'staged directory changed')
    try:
        visit(root_fd)
        certificate.require(root_identity == stable_directory(os.fstat(root_fd)) == stable_directory(root.lstat()),
            'staged root association changed')
    finally: os.close(root_fd)
    certificate.require(set(found) == {*expected, 'closure.json'}, 'staged source inventory differs')
    return root


class PhaseEvidence:
    """Scoped evidence seams only; original execution and alarm methods are inherited."""

    def public_fixture(self):
        class BoundRuntimeFixture(fixture.RuntimeFixture):
            @staticmethod
            def stage(destination):
                return checked_staged_source(fixture.RuntimeFixture.stage(destination))
        return BoundRuntimeFixture

    def witness_schedule(self):
        return certificate.witness_schedule()

    def _fixture_binding(self, case):
        certificate.require(case == CASE)
        return FIXTURE, MANIFEST_SHA256, (True,) * 236 + (False,)

    def reserve_fixture_witness(self, case, expected_commands):
        certificate.require(case == CASE and expected_commands == commands())
        WitnessBoundary.reserve_fixture_witness(self, case, certificate.commands())
        root = fixture.reserve(self.namespace)
        self.phase_root = root
        self.phase_reserved = self._phase_inventory(reserve=True)
        self.phase_captures = []
        self._phase_barrier = self._phase_expected = self._phase_certificate = None
        self._phase_certificate_record = None
        self._stopped_phase_ready = False
        self.receipt['phase_reservation'] = {'root': str(root), 'coordinates': self.phase_reserved,
            'source_union': 'e88c8f23a04a5f28273248eb2ab4b4583359a13d',
            'collector_rows': 1024, 'page_rows': 512, 'default_Closure_rows': 512}

    def _phase_open(self, name, *, directory=False, reserved=None):
        certificate.require(self.phase_root == self.namespace / 'fixture-observations/phase')
        path = self.phase_root if name == '.' else self.phase_root / name
        if directory:
            fd = self.directory(path)
            try:
                info = os.fstat(fd)
                certificate.require(stat.S_IMODE(info.st_mode) == 0o700 and info.st_uid == os.getuid()
                    and info.st_gid == os.getgid(), 'private phase directory required')
                coordinate = identity(info)
            except BaseException:
                os.close(fd); raise
        else:
            fd, chain = self.opened(path)
            try:
                info = os.fstat(fd); coordinate = (chain, identity(info))
                certificate.require(stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 1,
                    'private single-link phase file required')
            except BaseException:
                os.close(fd); raise
        if reserved is not None:
            try:
                certificate.require(coordinate == reserved, 'reserved phase coordinate differs')
            except BaseException:
                os.close(fd); raise
        return fd, coordinate

    def _phase_inventory(self, *, reserve=False):
        coordinates = {}
        for name in ('.', 'cells', 'lock', 'budget.json', 'journal.jsonl'):
            expected = None if reserve else self.phase_reserved[name]
            fd, coordinate = self._phase_open(name, directory=name in ('.', 'cells'), reserved=expected)
            try:
                coordinates[name] = coordinate
                if name == '.':
                    certificate.require(set(os.listdir(fd)) == {'cells', 'lock', 'budget.json', 'journal.jsonl'},
                        'unknown phase entry')
                elif name == 'cells':
                    names = os.listdir(fd)
                    certificate.require(len(names) <= certificate.MAX_CELLS
                        and all(certificate._HEX.fullmatch(n) for n in names), 'phase cell inventory limit')
            finally:
                os.close(fd)
        return coordinates

    @contextmanager
    def _phase_lock(self, *, disposition=False):
        self._phase_inventory()
        fd, _ = self._phase_open('lock', reserved=self.phase_reserved['lock'])
        try:
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB); break
                except BlockingIOError:
                    certificate.require(time.monotonic() < self.phase_end(), 'phase observation lock deadline')
                    time.sleep(.002)
            self._phase_inventory()
            yield
            if not disposition:
                self._phase_inventory()
        finally:
            os.close(fd)

    def _raw_phase(self):
        """Read exact owned raw data without interpreting journal correctness."""
        self._phase_inventory()
        directory, _ = self._phase_open('cells', directory=True, reserved=self.phase_reserved['cells'])
        try:
            names = sorted(os.listdir(directory))
        finally:
            os.close(directory)
        files = {}; metadata = {}
        for name in ('budget.json', 'journal.jsonl', 'lock', *('cells/' + n for n in names)):
            reserved = self.phase_reserved.get(name)
            fd, coordinate = self._phase_open(name, reserved=reserved)
            with os.fdopen(fd, 'rb') as stream:
                before = os.fstat(stream.fileno())
                maximum = certificate.PHASE_BYTES if name == 'journal.jsonl' else certificate.BODY
                certificate.require(before.st_size <= maximum, 'phase raw body limit')
                raw = stream.read(maximum + 1); after = os.fstat(stream.fileno())
            stable = lambda i: (identity(i), i.st_size, i.st_mtime_ns, i.st_ctime_ns)
            certificate.require(stable(before) == stable(after) and len(raw) == before.st_size)
            check, _ = self._phase_open(name, reserved=coordinate)
            try:
                certificate.require(stable(os.fstat(check)) == stable(after), 'phase raw source changed')
            finally:
                os.close(check)
            files[name] = raw
            metadata[name] = {'coordinate': coordinate, 'size': len(raw), 'mtime_ns': after.st_mtime_ns,
                'ctime_ns': after.st_ctime_ns, 'sha256': certificate.sha(raw)}
        certificate.require(sum(map(len, files.values())) <= certificate.PHASE_BYTES, 'phase raw total limit')
        self._phase_inventory()
        return files, metadata

    def capture_phase(self, label):
        records = getattr(self, 'phase_captures', None)
        if records is None:
            return None  # Original prepare may fail before reserving any phase path.
        record = {'label': label, 'status': 'error'}
        records.append(record)
        try:
            certificate.require(len(records) <= 16, 'phase snapshot16 limit')
            with self.bounded(self.phase_end()):
                with self._phase_lock():
                    files, metadata = self._raw_phase()
                    raw = certificate.pack(files)
                    name = 'phase-' + format(len(records), '02')
                    record.update(pack=self.immutable(name + '.pack', raw), bytes=len(raw), sha256=certificate.sha(raw),
                        source=str(self.phase_root), source_metadata=metadata)
                    # Persist raw identity before parsing, including malformed prefixes.
                    record['receipt'] = self.immutable(name + '.json', admission.canonical(record) + b'\n')
                    record['status'] = 'captured'
        except Exception as error:
            record.update(error_type=type(error).__name__, error=str(error))
            self.deny('phase-capture-' + type(error).__name__)
        self.receipt['phase_captures'] = records
        return record

    def _phase_files(self, record):
        certificate.require(record is not None and record['status'] == 'captured', 'durable phase raw capture required')
        raw, info = self._evidence_read(Path(record['pack']), certificate.PHASE_BYTES)
        certificate.require(len(raw) == record['bytes'] == info.st_size and certificate.sha(raw) == record['sha256'])
        receipt, _ = self._evidence_read(Path(record['receipt']), certificate.BODY)
        saved = certificate.strict(receipt)
        certificate.require(saved['sha256'] == record['sha256'] and saved['source_metadata'] ==
            json.loads(admission.canonical(record['source_metadata'])), 'phase capture receipt differs')
        return certificate.unpack(raw)

    def _evidence_read(self, path, maximum):
        """Read the external evidence root through held no-follow descriptors."""
        certificate.require(path.is_relative_to(self.evidence) and path != self.evidence)
        directory = self.directory(self.evidence)
        from tests.ci_grant_witness import identity as witness_identity
        try:
            certificate.require(witness_identity(os.fstat(directory)) == self.evidence_identity)
            for part in path.relative_to(self.evidence).parts[:-1]:
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                os.close(directory); directory = child
                certificate.require(os.fstat(directory).st_uid == os.getuid())
            fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(fd, 'rb') as stream:
                before = os.fstat(stream.fileno())
                certificate.require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1
                    and before.st_uid == os.getuid() and before.st_size <= maximum)
                raw = stream.read(maximum + 1); after = os.fstat(stream.fileno())
            certificate.require((identity(before), before.st_size, before.st_mtime_ns, before.st_ctime_ns) ==
                (identity(after), after.st_size, after.st_mtime_ns, after.st_ctime_ns) and len(raw) == before.st_size)
            current = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
            certificate.require(identity(current) == identity(after) and current.st_mtime_ns == after.st_mtime_ns
                and current.st_ctime_ns == after.st_ctime_ns and current.st_size == after.st_size)
            return raw, after
        finally:
            os.close(directory)

    @contextmanager
    def _collector(self):
        """Only actual original Address/Feedback calls opt into the accepted collector."""
        owner = self
        class RetainedCollector(FixedAddressClosure):
            def __init__(collector, *args, **kwargs):
                super().__init__(*args, **kwargs)
                owner._last_phase_collector = collector
        with patch.object(address, 'Closure', RetainedCollector), patch.object(feedback, 'Closure', RetainedCollector):
            yield

    def _captured_files(self, closure):
        root = Path(closure['directory']); files = {}
        for reference in closure['references']:
            name = reference.replace('/', '-')
            raw, _ = self._evidence_read(root / name, certificate.BODY)
            certificate.require(certificate.sha(raw) == closure['files'][name]['sha256'])
            files[reference] = raw
        for name in closure['preparation_receipts']:
            raw, _ = self._evidence_read(root / ('preparation-' + name), certificate.BODY)
            files['preparations/' + name] = raw
        return files

    def _expected(self, barrier):
        saved = self.require_materials()
        projection = self.receipt['result']['workflow_result']['workflow'] if 'result' in self.receipt else None
        roots = [certificate.strict(certificate.json_body(r['record'])) for r in barrier['engine']['runs']
                 if r['id'] == self.receipt['terminal_closures'][-1]['root_id']]
        certificate.require(len(roots) == 1)
        root_id = roots[0]['id']
        snapshot = certificate.strict(certificate.json_body(next(r['snapshot'] for r in barrier['engine']['runs'] if r['id'] == root_id)))
        package = snapshot['package']; provenance = package['dispatch']
        actual_package = {'name': package['name'], 'version': package['package_version'],
            'engine_version': package['engine_version'], 'skill': package['skill'], 'workflow': package['workflow'],
            'digest': package['digest'], 'host_digest': provenance['host_digest']}
        certificate.require(actual_package['digest'] == saved['binding']['identity']['digest']
            and actual_package['skill'] == 'dk-pr-feedback-address')
        if projection is not None:
            certificate.require(projection['package'] == actual_package and projection['provenance'] == provenance)
        return {'root': root_id, 'native_plan': roots[0]['native_plan_sha'], 'package': actual_package,
            'provenance': provenance, 'owner': {'run_id': root_id, 'generation': next(r['generation'] for r in barrier['engine']['runs'] if r['id'] == root_id)}}

    def _aggregate(self, closure, record, *, certificate_record=None):
        legacy = closure['bytes']
        metadata = len(admission.canonical(closure))
        retained = certificate_record if certificate_record is not None else getattr(self, '_phase_certificate_record', None)
        certificate_bytes = retained['bytes'] if retained is not None else 0
        certificate_metadata_bytes = len(admission.canonical(retained)) if retained is not None else 0
        phase = record['bytes'] + certificate_bytes + certificate_metadata_bytes
        certificate.require(legacy + metadata <= certificate.PHASE_BYTES and phase <= certificate.PHASE_BYTES
            and legacy + metadata + phase <= certificate.TOTAL_BYTES, 'phase/legacy/certificate aggregate8MiB limit')
        physical = sum(p.stat().st_size for p in Path(closure['directory']).glob('*.sqlite'))
        self.receipt.setdefault('phase_aggregate', []).append({'legacy_decoded_reference_bytes': legacy,
            'closure_metadata_bytes': metadata, 'phase_pack_bytes': record['bytes'],
            'certificate_bytes': certificate_bytes, 'certificate_metadata_bytes': certificate_metadata_bytes,
            'physical_sqlite_bytes': physical,
            'archive_bytes_are_separate': True})

    def _read_certificate(self, expected):
        record = self._phase_certificate_record
        certificate.require(type(record) is dict and set(record) == {'path', 'bytes', 'sha256', 'coordinate', 'mtime_ns', 'ctime_ns'},
            'durable phase certificate record required')
        path = self.evidence / 'phase-certificate.json'
        certificate.require(record['path'] == str(path))
        raw, info = self._evidence_read(path, certificate.BODY)
        certificate.require(stat.S_IMODE(info.st_mode) == 0o400 and info.st_uid == os.getuid()
            and info.st_gid == os.getgid() and info.st_nlink == 1 and record['bytes'] == len(raw)
            and record['sha256'] == certificate.sha(raw) and raw == expected
            and admission.canonical(record['coordinate']) == admission.canonical(identity(info))
            and record['mtime_ns'] == info.st_mtime_ns and record['ctime_ns'] == info.st_ctime_ns,
            'durable phase certificate body or identity differs')
        certificate.require(admission.canonical(certificate.strict(raw)) == raw, 'canonical phase certificate required')
        return raw

    def _record_certificate(self, proof, closure, record):
        """Retain original canonical bytes once, then recheck the same owned artifact."""
        try:
            with self.bounded(self.phase_end()):
                certificate.require(type(proof) is bytes and len(proof) <= certificate.BODY
                    and admission.canonical(certificate.strict(proof)) == proof, 'original canonical certificate required')
                retained = getattr(self, '_phase_certificate_record', None)
                if retained is None:
                    path = Path(self.immutable('phase-certificate.json', proof))
                    directory = self.directory(self.evidence)
                    try:
                        from tests.ci_grant_witness import identity as witness_identity
                        certificate.require(witness_identity(os.fstat(directory)) == self.evidence_identity)
                        os.fsync(directory)
                    finally: os.close(directory)
                    raw, info = self._evidence_read(path, certificate.BODY)
                    certificate.require(raw == proof and stat.S_IMODE(info.st_mode) == 0o400
                        and info.st_gid == os.getgid(), 'certificate write/readback differs')
                    retained = {'path': str(path), 'bytes': len(raw), 'sha256': certificate.sha(raw),
                        'coordinate': identity(info), 'mtime_ns': info.st_mtime_ns, 'ctime_ns': info.st_ctime_ns}
                    # Charge actual body and actual record metadata to the original
                    # phase/aggregate caps before it can authorize any disposition.
                    self._aggregate(closure, record, certificate_record=retained)
                    self._phase_certificate_record = retained
                    self.receipt['phase_certificate'] = retained
                else:
                    self._read_certificate(proof)
                    self._aggregate(closure, record, certificate_record=retained)
                self._read_certificate(proof)
                self._phase_certificate = proof
        except BaseException as error:
            self.deny('certificate-retention-' + type(error).__name__)
            raise

    def terminal_evidence(self, label, run_id):
        record = self.capture_phase('terminal-' + label)
        with self._collector():
            barrier = address.AddressCodexTerminal.terminal_evidence(self, label, run_id)
        closure = self.receipt['terminal_closures'][-1]
        self._aggregate(closure, record)
        hooks, gh = certificate.parse(self._phase_files(record))
        expected = self._expected(barrier)
        proof = certificate.validate(hooks, gh, barrier, self._captured_files(closure), expected, certificate.replay())
        self.verdict(self.snapshot_witness('live'))
        if self._phase_barrier is not None:
            certificate.require(self._phase_barrier == barrier and self._phase_expected == expected
                and self._phase_certificate == proof, 'original terminal/reentry phase barrier changed')
        self._phase_barrier, self._phase_expected = barrier, expected
        self._record_certificate(proof, closure, record)
        return {**barrier, 'phase_certificate_sha256': certificate.sha(proof), 'phase_pack_sha256': record['sha256']}

    def capture_materials(self, label):
        self.capture_phase('materials-' + label)
        return super().capture_materials(label)

    def capture_failure_evidence(self):
        # Preserve raw before the accepted delegated-abort parent handles diagnostics.
        prior = self.stopped_end
        remaining = signal.getitimer(signal.ITIMER_REAL)[0]
        self.stopped_end = min(time.monotonic() + remaining, self.cleanup_end) if remaining else None
        try:
            self.capture_phase('failure')
            return super().capture_failure_evidence()
        finally:
            self.stopped_end = prior

    def capture_stable(self, label):
        if self.stopped_end is None:
            remaining = signal.getitimer(signal.ITIMER_REAL)[0]
            certificate.require(remaining > 0, 'original stopped evidence timer missing')
            self.stopped_end = min(time.monotonic() + remaining, self.cleanup_end)
        self.capture_phase('stopped-before-' + label)
        try:
            with self._collector():
                closure = super().capture_stable(label)
            record = self.capture_phase('stopped-after-' + label)
            self._aggregate(closure, record)
            certificate.require(self._phase_barrier is not None, 'original terminal barrier absent')
            barrier = self._stopped_barrier(closure)
            hooks, gh = certificate.parse(self._phase_files(record))
            proof = certificate.validate(hooks, gh, barrier, self._captured_files(closure),
                self._phase_expected, certificate.replay(), stopped=True)
            certificate.require(barrier == self._phase_barrier and proof == self._phase_certificate,
                'fresh stopped original barrier differs')
            self._read_certificate(proof)
            self._stopped_phase_ready = True
            self._stopped_phase_record = record
            return closure
        except BaseException:
            self._stopped_phase_ready = False
            self.deny('stopped-phase-certificate-unproven')
            raise

    def _stopped_barrier(self, closure):
        """Read every original table from this new stopped capture, never stale PASS."""
        root = Path(closure['directory'])
        # Reuse this capture's actual immutable cache and cumulative counter.
        # No reset or second collector can hide physical terminal query rows.
        capture = self._last_phase_collector
        certificate.require(capture.target == root and capture._root == self._phase_expected['root'])
        def rows(path, table):
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=0)) as database:
                database.row_factory = sqlite3.Row
                return [dict(row) for row in capture.query(database, 'SELECT * FROM ' + table)]
        engine = {table: rows(root / 'engine.sqlite', table) for table in
            ('runs', 'attempts', 'action_attempts', 'workers', 'messages', 'invocations', 'admission_requests')}
        certificate.require(len(closure['ledgers']) == 1)
        ledger = {table: rows(root / ('ledger-' + closure['ledgers'][0]), table)
            for table in ('claims', 'submissions', 'accepted_reports', 'operations')}
        # The original barrier also carries repository/Record/provider facts.
        # Re-read their independently retained original source rather than copying a verdict.
        provider = self.capture_provider_witness('phase-stopped-provider')
        raw, _ = self._evidence_read(Path(provider['path']), certificate.BODY)
        certificate.require(provider['complete'] and certificate.sha(raw) == provider['sha256'])
        decision_path = root / ('reconciliation-' + closure['reconciliations'][0])
        decisions = rows(decision_path, 'results'); certificate.require(len(decisions) == 1 and not rows(decision_path, 'answers'))
        return {'repository': self.repository_state(), 'engine': engine, 'ledger': ledger, 'decisions': decisions[0],
            'artifacts': {ref: closure['files'][ref.replace('/', '-')]['sha256'] for ref in closure['references']},
            'provider_sha256': certificate.sha(raw)}

    def finalize_witness(self):
        try:
            certificate.require(self._stopped_phase_ready and self._phase_certificate is not None
                and not self.preserve_reason, 'stopped phase proof required before disposition')
            record = self._stopped_phase_record
            with self.bounded(self.phase_end()):
                self._read_certificate(self._phase_certificate)
                files = self._phase_files(record)
                with self._phase_lock(disposition=True):
                    current, metadata = self._raw_phase()
                    certificate.require(current == files and metadata == record['source_metadata'],
                        'stopped phase source changed before disposition')
                    self.immutable('phase-disposition-intent.json', admission.canonical({'certificate_sha256':
                        certificate.sha(self._phase_certificate), 'certificate': self._phase_certificate_record,
                        'pack': record['pack'], 'metadata': metadata}) + b'\n')
                    directory, _ = self._phase_open('cells', directory=True, reserved=self.phase_reserved['cells'])
                    try:
                        for name in sorted(os.listdir(directory)):
                            os.unlink(name, dir_fd=directory)
                        os.fsync(directory)
                    finally:
                        os.close(directory)
                    phase, _ = self._phase_open('.', directory=True, reserved=self.phase_reserved['.'])
                    try:
                        os.rmdir('cells', dir_fd=phase)
                        for name in ('journal.jsonl', 'budget.json', 'lock'):
                            os.unlink(name, dir_fd=phase)
                        os.fsync(phase)
                    finally:
                        os.close(phase)
                parent = self.directory(self.phase_root.parent)
                try:
                    os.rmdir('phase', dir_fd=parent); os.fsync(parent)
                finally:
                    os.close(parent)
                self.immutable('phase-disposition.json', admission.canonical({'pack': record['pack'],
                    'sha256': record['sha256'], 'removed': sorted(files) + ['cells', 'phase']}) + b'\n')
                WitnessBoundary.finalize_witness(self)
        except Exception as error:
            self.deny('phase-disposition-' + type(error).__name__)


class AuthenticatedAddressCodex(PhaseEvidence, AddressImageCodexTerminal):
    """Future generated Codex full three-role selector; no implicit execution."""


class AuthenticatedAddressClaude(PhaseEvidence, AddressImageClaudeTerminal):
    """Future generated Claude full three-role selector; SCRIPTED Codex MODEL."""
