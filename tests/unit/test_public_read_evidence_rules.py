"""Actual public Read profile admission, traversal and accounting over memory ports."""
import copy
import hashlib
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission
from tests import installed_feedback_evidence as evidence
from tests import public_read_evidence as profile


ROOT = 'a' * 32
NATIVE = 'b' * 64
PREFIX = ['jobs', 'feedback', 'child_jobs', 'cycles', 'child_jobs', 'stages', 'outputs', 'items', 0,
    'jobs', 'tasks', 'child_jobs', 'groups', 'outputs', 'items', 0, 'jobs', 'tasks', 'outputs', 'items', 0,
    'jobs', 'native', 'child_jobs', 'initial', 'iterations', 0, 'steps', 'task', 'outputs']


def nest(path, value):
    for key in reversed(path): value = [value] if key == 0 else {key: value}
    return value


def closure(bound=True):
    value = object.__new__(profile._OriginalReadClosure)
    value.__dict__.update(base=Path('/unit'), namespace=Path('/unit/namespace'), target=Path('/unit/capture'),
        deadline=5.0, bytes=0, nodes=0, rows=0, files={}, pending=[], references=set(),
        preparations=set(), logical_runs=set(), snapshot_requests=set(), request_coordinates={},
        ledger_producer_seen=False, _read_binding=None, _source_proof=SimpleNamespace(stable=lambda: True),
        _capture_active=False)
    if bound:
        value._read_binding = {'root': ROOT, 'native_sha': NATIVE, 'engine': Path('/unit/capture/engine.sqlite'),
            'engine_identity': ('literal private file identity',),
            'root_record_sha256': hashlib.sha256(b'{"root":"literal"}').hexdigest(),
            'native_plan_sha256': hashlib.sha256(b'{"native":"literal"}').hexdigest(),
            'declarations': [(Path('/unit/assets/workflows/feedback-read.yml'), 'c' * 64, ('literal immutable coordinate',))]}
    return value


class Cursor:
    def __init__(self, values): self.values = iter(values); self.closed = False
    def __iter__(self): return self.values
    def close(self): self.closed = True


class MemoryDatabase:
    def __init__(self):
        self.admissions = [(ROOT,)]
        self.runs = [(ROOT,)]
        self.rows = [(b'{"root":"literal"}', b'{"native":"literal"}')]
        self.calls = []
        self.cursors = []
        self.closed = False

    def set_progress_handler(self, *args): pass
    def close(self): self.closed = True
    def execute(self, sql, args=()):
        self.calls.append((sql, args))
        if sql == 'SELECT run_id FROM admission_requests LIMIT 2': values = self.admissions
        elif sql == 'SELECT id FROM runs LIMIT 1': values = self.runs
        elif sql.startswith('SELECT CASE WHEN length(CAST(record AS BLOB))<=1048576 THEN record END, '):
            assert args == (ROOT,)
            values = self.rows
        else: raise AssertionError('unexpected Read memory query: ' + sql)
        cursor = Cursor(values); self.cursors.append(cursor); return cursor


class DeclarationReadReached(BaseException):
    """Validated metadata reaches the separately tested immutable source reader."""


class PublicReadEvidenceRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('Read rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        clock = patch('time.monotonic', return_value=1.0)
        clock.start(); self.addCleanup(clock.stop)

    def capture(self, bound=True):
        value = closure(bound)
        self.database = MemoryDatabase()
        ports = [(profile.sqlite3, 'connect', {'return_value': self.database}),
            (value, '_owned_identity', {'return_value': ('literal private file identity',)}),
            (value, '_declaration', {'return_value': (b'file bytes are a separate reader port', ('literal immutable coordinate',))})]
        for target, name, options in ports:
            port = patch.object(target, name, **options); port.start(); self.addCleanup(port.stop)
        return value

    def test_literal_report_geometry_retains_default32_and_bound36_depth(self):
        report = {'complete': True, 'evidence': [{'id': 'source', 'path': 'source.txt', 'sha256': 'c' * 64}],
            'findings': [], 'blockers': []}
        full = nest(PREFIX, {'structured': report, 'text': admission.canonical(report).decode(),
            'response': admission.canonical(report).decode()})
        self.assertEqual(len(PREFIX), 30)
        value = self.capture(); value.scan(nest(PREFIX, {'structured': report})); value.scan(full)
        self.assertEqual(value._depth_limit(), 36)
        for text in (False, True):
            value = self.capture()
            body = nest([0] * (34 if text else 36), '{"leaf":0}' if text else 'leaf')
            value.scan(body)
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, 'depth limit'): value.scan([body])
        default = self.capture(False); default.scan(nest([0] * 32, 0))
        self.assertEqual(default._depth_limit(), 32)
        with self.assertRaisesRegex(ValueError, 'depth limit'): default.scan(nest([0] * 33, 0))
        with self.assertRaisesRegex(ValueError, 'depth limit'): default.scan(full)
        self.assertEqual(profile.PROFILE, {'version': 1, 'profile': 'original-public-read-terminal-v1',
            'depth': 36, 'default_depth': 32})

    def test_profile_retains_all_resource_limits_with_explicit_overflow(self):
        value = self.capture(); self.assertEqual(value.decode(b'{}'), {})
        with self.assertRaisesRegex(ValueError, '1MiB'): value.decode(b'x' * (1048576 + 1))
        for field, maximum in (('bytes', 8388608), ('nodes', 50000), ('rows', 512)):
            value = self.capture(); setattr(value, field, maximum); value.check()
            setattr(value, field, maximum + 1)
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'byte/node/row'): value.check()
        value = self.capture(); value.bytes = 8388607
        with self.assertRaisesRegex(ValueError, 'byte/node/row'): value.decode(b'{}')
        value = self.capture(); value.nodes = 49999
        with self.assertRaisesRegex(ValueError, 'byte/node/row'): value.scan([0])
        value = self.capture(False); value.rows = 511
        db = Mock(set_progress_handler=Mock(), execute=Mock(return_value=Cursor([(1,), (2,)])))
        with self.assertRaisesRegex(ValueError, 'byte/node/row'): list(value.query(db, 'literal query'))
        value = self.capture(); value.files = {str(i): {} for i in range(128)}
        with patch.object(evidence, 'owned_descriptor') as opened, self.assertRaisesRegex(ValueError, 'file limit'):
            value.copy_json(Path('/unit/source'), 'too-many.json')
        opened.assert_not_called()
        value = self.capture(); value.files = {str(i): {} for i in range(127)}
        with patch.object(evidence, 'owned_descriptor', side_effect=DeclarationReadReached) as opened:
            with self.assertRaises(DeclarationReadReached): value.copy_json(Path('/unit/source'), 'last.json')
            opened.assert_called_once()
        value = self.capture(); refs = ['artifacts/' + format(i, '064x') + '.json' for i in range(128)]
        value.scan(refs); self.assertEqual(len(value.references), 128)
        with self.assertRaisesRegex(ValueError, 'reference limit'): value.scan('requests/' + 'f' * 64 + '.json')
        value = self.capture(); value.deadline = 1.0
        with self.assertRaisesRegex(TimeoutError, 'deadline'): value.scan(0)
        self.assertEqual((evidence.MAX_BODY, evidence.MAX_BYTES, evidence.MAX_NODES, evidence.MAX_ROWS,
            evidence.MAX_FILES, evidence.DIRECTORY_ENTRIES, evidence.MAX_DEPTH), (1048576, 8388608, 50000, 512, 128, 32, 32))

    def test_malformed_references_refuse_while_duplicate_and_json_text_references_remain_exact(self):
        reference = 'artifacts/' + 'c' * 64 + '.json'
        value = self.capture(); value.scan([reference, reference, admission.canonical({'ref': reference}).decode()])
        self.assertEqual(value.references, {reference}); self.assertEqual(value.pending, [reference])
        for raw in ('artifacts/invalid.json', 'requests/' + 'a' * 63 + '.json', 'artifacts/../outside.json'):
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, 'malformed'): value.scan(raw)

    def test_admission_metadata_is_exact_before_any_declaration_read(self):
        geometry = {name: (10 + i, format(i + 1, '064x')) for i, name in enumerate(profile._WORKFLOWS)}
        root = {'id': ROOT, 'origin_run_id': ROOT, 'workflow_ref': 'workflows/feedback-read.yml', 'native_plan_sha': NATIVE}
        native = {'version': 1, 'sha256': NATIVE, 'source': {'version': 1, 'origin_run_id': ROOT,
            'id': 'f' * 64, 'entries': [{'path': name, 'kind': 'file', 'mode': 0o644, 'size': size, 'sha256': sha}
                for name, (size, sha) in geometry.items()]}}
        for injury in ('valid', 'missing-admission', 'foreign-admission', 'wrong-root', 'wrong-workflow',
                'wrong-native-sha', 'foreign-source-origin', 'wrong-source-sha', 'duplicate-entry', 'missing-entry'):
            value = self.capture(False); changed_root = copy.deepcopy(root); changed_native = copy.deepcopy(native)
            if injury == 'missing-admission': self.database.admissions = []
            elif injury == 'foreign-admission': self.database.admissions = [('foreign',)]
            elif injury == 'wrong-root': changed_root['origin_run_id'] = 'c' * 32
            elif injury == 'wrong-workflow': changed_root['workflow_ref'] = 'workflows/main.yml'
            elif injury == 'wrong-native-sha': changed_native['sha256'] = '0' * 64
            elif injury == 'foreign-source-origin': changed_native['source']['origin_run_id'] = 'c' * 32
            elif injury == 'wrong-source-sha': changed_native['source']['entries'][0]['sha256'] = '0' * 64
            elif injury == 'duplicate-entry': changed_native['source']['entries'].append(copy.deepcopy(changed_native['source']['entries'][0]))
            elif injury == 'missing-entry': changed_native['source']['entries'].pop()
            self.database.rows = [(admission.canonical(changed_root), admission.canonical(changed_native))]
            # Only already-retained database, frozen expected geometry/source proof and
            # immutable declaration readers are ports; backup's metadata rules run.
            with patch.object(evidence.Closure, 'backup', return_value=Path('/unit/capture/engine.sqlite')), \
                    patch.object(profile, '_source_bound', return_value={'evidence_profile': copy.deepcopy(profile.PROFILE)}), \
                    patch.object(profile, '_geometry', return_value=geometry), \
                    patch.object(value, '_declaration', side_effect=DeclarationReadReached) as declaration:
                if injury == 'valid':
                    with self.assertRaises(DeclarationReadReached): value.backup(Path('/unit/engine.sqlite'), 'engine.sqlite')
                    declaration.assert_called_once()
                else:
                    with self.subTest(injury=injury), self.assertRaises(ValueError): value.backup(Path('/unit/engine.sqlite'), 'engine.sqlite')
                    declaration.assert_not_called()
                self.assertIsNone(value._read_binding)

    def test_bound_run_record_requires_same_origin_native_sha_and_declared_workflow(self):
        value = self.capture()
        record = {'id': 'c' * 32, 'origin_run_id': ROOT, 'workflow_ref': 'workflows/native.yml', 'native_plan_sha': NATIVE}
        value._scan_record('runs', record)
        for change in ({'id': 'foreign'}, {'origin_run_id': 'd' * 32}, {'workflow_ref': 'foreign.yml'}, {'native_plan_sha': 'e' * 64}):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'profile binding differs'):
                value._scan_record('runs', {**record, **change})
        value._read_binding = None
        with self.assertRaisesRegex(ValueError, 'profile binding differs'): value._scan_record('runs', record)

    def test_same_cut_root_and_native_hashes_are_checked_once_per_scan(self):
        value = self.capture(); value.scan([0] * 1000)
        self.assertEqual(value.nodes, 1001); self.assertEqual(len(self.database.calls), 1)
        self.assertTrue(all(cursor.closed for cursor in self.database.cursors)); self.assertTrue(self.database.closed)
        for rows in ([], [(b'changed root', b'{"native":"literal"}')],
                     [(b'{"root":"literal"}', b'changed native')], [(None, b'{}')],
                     [(b'{}', b'{}'), (b'{}', b'{}')]):
            value = self.capture(); self.database.rows = rows
            with self.subTest(rows=rows), self.assertRaisesRegex(ValueError, 'profile binding differs'): value.scan(0)
