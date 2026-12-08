"""Original finalizer observer and artifact policy rules on literal retained data."""
import copy
from contextlib import contextmanager, ExitStack
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import tests.dk_pr_fix
from prfix import core  # Preload observe()'s original ledger-path dependency.
from tests import issue_finalizer_original_artifacts as artifacts
from tests import issue_finalizer_original_observer as observer

ROOT = Path('/unit/finalizer-original')


def encoded(value): return json.dumps(value).encode()
def sha(raw): return hashlib.sha256(raw).hexdigest()


class FilePort:
    """Narrow retained bytes and directory-listing port; no disk fallback."""
    def __init__(self, name, files): self.name, self.files = Path(name), files
    def __truediv__(self, relative): return FilePort(self.name / relative, self.files)
    def __str__(self): return str(self.name)
    def is_absolute(self): return self.name.is_absolute()
    def read_bytes(self): return self.files[str(self.name)]
    def is_dir(self):
        assert self.name == ROOT / 'issue-assessments'
        return True
    def glob(self, pattern):
        assert self.name == ROOT / 'issue-assessments' and pattern == '*/issue.alignment.sqlite'
        return iter([ROOT / 'issue-assessments/original/issue.alignment.sqlite'])


def observer_values():
    root, identity = 'a' * 32, 'b' * 64
    scope = {'finalized': True, 'root_run_id': root, 'native_plan_identity': identity,
        'scope_digest': 'c' * 64, 'capture_identity': 'd' * 64, 'handles': []}
    output = {'finalized': True, 'disposal': 'held', 'native_handles': scope,
        'terminal': 'terminal.json', 'receipt': {'operation': 'original-finalize',
            'input': 'original-input', 'intent': 'intent.json'}}
    data = {'runs': [{'id': root, 'record': encoded({'status': 'succeeded'}),
        'snapshot': json.dumps({'caller_deadline': {'end_ns': 100}})}],
        'action_attempts': [], 'attempts': [], 'workers': [], 'messages': [],
        'native_handle_workers': [], 'native_handle_scopes': []}
    for step, operation, payload, begin in (
            ('finalize', 'issue_alternatives_finalize', {}, '2026-12-06T12:00:00Z'),
            ('commit_finalization', 'issue_alternatives_commit_finalization', {'closure': output}, '2026-12-06T12:00:01Z')):
        attempt = step + '-attempt'
        data['action_attempts'].append({'record': encoded({'context': {'run_id': root,
            'job_id': 'finalize_assessments', 'step_id': step, 'iteration': 1, 'attempt_id': attempt},
            'attempt': {'id': attempt, 'status': 'succeeded', 'started_at': begin, 'finished_at': '2026-12-06T12:00:01Z'},
            'state': 'completed', 'input': {'operation': operation, 'payload': payload}, 'result': {'output': output}})})
    for i in range(5):
        attempt, agent, worker, message, session = (f'attempt-{i}', f'agent-{i}', f'worker-{i}', f'message-{i}', f'session-{i}')
        scope['handles'].append({'attempt_id': attempt, 'agent': agent, 'closed': True,
            'attempt_status': 'succeeded', 'message_owner_attempt_id': attempt,
            'messages': [{'message_id': message, 'generation': 1, 'status': 'succeeded',
                'terminal': True, 'cleanup_confirmed': True, 'session_fingerprint': sha(session.encode())}]})
        data['attempts'].append({'id': attempt, 'status': 'succeeded', 'record': encoded({'agent_task': {'agent': agent}})})
        data['workers'].append({'id': worker, 'status': 'closed'})
        data['messages'].append({'id': message, 'record': encoded({'status': 'succeeded',
            'execution_generation': 1, 'result': {'session_id': session}})})
        data['native_handle_workers'].append({'worker_id': worker, 'scope_id': scope['scope_digest']})
    # Action records are serialized after all five handles have been declared.
    for row in data['action_attempts']:
        value = json.loads(row['record']); value['result']['output'] = output
        if value['context']['step_id'] == 'commit_finalization': value['input']['payload']['closure'] = output
        row['record'] = encoded(value)
    data['native_handle_scopes'].append({'id': scope['scope_digest'], 'record': encoded({
        'root_run_id': root, 'native_plan_identity': identity, 'capture_identity': scope['capture_identity'],
        'job': 'finalize_assessments', 'step': 'finalize'})})
    operations = [{'id': 'original-finalize', 'kind': 'issue_alternatives_finalize',
        'input': 'original-input', 'state': 'complete', 'result': 'committed.json'},
        {'id': 'intent-original', 'kind': 'issue_assessment_finalization', 'state': 'complete', 'result': 'intent.json'}]
    attempted = encoded({'attempted': True, 'workflow': {'expected_identity': identity}, 'binding': {'identity': {'digest': 'original-package'}}})
    files = {str(ROOT / 'terminal.json'): encoded({'attempts': list(range(5)), 'owner': 'owner.json', 'source': 'source.json'}),
        str(ROOT / 'owner.json'): encoded({'root_run_id': root, 'native_plan_identity': identity, 'package': {'digest': 'original-package'}}),
        str(ROOT / 'source.json'): encoded({'plan': {'pr': None}}),
        str(ROOT / 'committed.json'): encoded({'operation': 'original-finalize', 'result': {'output': output}})}
    calls = [{'caller_deadline': {'end_ns': 90}, 'runtime_owner': {'run_id': root}}]
    return data, operations, root, identity, attempted, files, calls


def artifact_values():
    producer = {name: sha(('producer:' + name).encode()) for name in artifacts.PRODUCER}
    profile = {'version': 1, 'kind': 'issue-original-authored-finalizer-v1',
        'engine_commit': artifacts.COMMIT, 'engine_source_fingerprint': artifacts.FINGERPRINT,
        'source_files': {name: sha(('source:' + name).encode()) for name in artifacts.SOURCES},
        'producer_sources': producer, 'bounds': copy.deepcopy(artifacts.BOUNDS),
        'runtime_execution_authorized': False, 'public_disposal': 'held-unregistered',
        'stock_image_consumed': False, 'declared_fixture_image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64}
    profile['source_files']['cf_workflows/workflows/dk-pr-fix/workflows/issue-alternatives-repository.yml'] = artifacts.ACTIVE
    files = {}
    def item(name, value):
        raw = value if isinstance(value, bytes) else encoded(value)
        path = str(ROOT / name); files[path] = raw
        return {'path': path, 'sha256': sha(raw)}
    items = {'cli': item('cli', b'literal cli bytes'), 'controller': item('controller', b'literal controller bytes')}
    receipt = {'commit': artifacts.COMMIT, 'source_fingerprint': artifacts.FINGERPRINT,
        'fixture_sources': producer, 'cli_sha256': items['cli']['sha256'], 'binary_sha256': items['controller']['sha256']}
    items['controller_receipt'] = item('receipt.json', receipt)
    hashes = {value['path']: value['sha256'] for value in items.values()}
    common = {'commit': artifacts.COMMIT, 'source_fingerprint': artifacts.FINGERPRINT,
        'cli': items['cli']['path'], 'authenticated_controller': items['controller']['path'], 'sha256': hashes,
        'version_output': {'commit': artifacts.COMMIT, 'source_fingerprint': artifacts.FINGERPRINT, 'dirty': 'false', 'version': '0.2.20'}}
    items['tuple'] = item('tuple.json', common); items['six_tuple'] = item('six.json', common)
    items['coordinator_verification'] = item('verification.json', {'kind': 'unit-no-authority'})
    profile['common_artifacts'] = items
    digests = {str(artifacts.SOURCE / name): value for name, value in profile['source_files'].items()}
    digests.update({str(artifacts.ROOT / ('original_engine.py' if name == 'runtime_test.py' else name)): value for name, value in producer.items()})
    digests[str(artifacts.package.ROOT / 'workflows/issue-alternatives-repository.yml')] = artifacts.ACTIVE
    digests.update({path: sha(raw) for path, raw in files.items()})
    return profile, files, digests


class FinalizerOriginalObserverRules(unittest.TestCase):
    def setUp(self):
        self.data, self.operations, self.root, self.identity, self.attempted, self.files, self.calls = observer_values()
        paths = patch.object(observer, 'Path', side_effect=lambda value: FilePort(value, self.files))
        paths.start(); self.addCleanup(paths.stop)

    def check(self):
        return observer.check(self.data, self.operations, self.root, self.identity,
            self.attempted, ROOT, 200, self.calls)

    def test_literal_closed_sessions_and_receipts_join_without_application_setup(self):
        proof = self.check()
        self.assertEqual(proof['kind'], 'actual-original-finalizer-before-recovery')
        self.assertEqual(proof['sessions'], [f'session-{i}' for i in range(5)])

    def test_missing_or_uncertain_application_receipt_never_qualifies_closed_engine_labels(self):
        self.check()
        next(row for row in self.operations if row['kind'] == 'issue_assessment_finalization')['state'] = 'uncertain'
        with self.assertRaisesRegex(AssertionError, 'incomplete'): self.check()

    def test_actual_open_worker_refuses_even_when_finalizer_output_claims_closed(self):
        self.check(); self.data['workers'][0]['status'] = 'ready'
        with self.assertRaisesRegex(AssertionError, 'writer remains'): self.check()

    def test_wrong_physical_action_order_refuses_before_recovery(self):
        self.check(); value = json.loads(self.data['action_attempts'][1]['record'])
        value['attempt']['started_at'] = '2026-12-06T11:59:59Z'
        self.data['action_attempts'][1]['record'] = encoded(value)
        with self.assertRaisesRegex(AssertionError, 'source order'): self.check()

    def test_actual_helper_end_cannot_exceed_earlier_persisted_root_bound(self):
        self.check(); self.calls[0]['caller_deadline']['end_ns'] = 101
        with self.assertRaisesRegex(AssertionError, 'persisted original root bound'): self.check()

    def test_successful_private_read_expiring_same_end_cannot_publish_inventory(self):
        clock = [100.]
        execute = Mock(return_value=iter(self.operations))
        @contextmanager
        def read_store(path):
            yield SimpleNamespace(execute=execute), {}
            clock[0] = 102.
        with patch.dict('sys.modules', {'dk_pr_fix': tests.dk_pr_fix}), \
                patch.object(observer, 'time', SimpleNamespace(monotonic=lambda: clock[0])), \
                patch.object(observer.cuts, 'engine', return_value=self.data), \
                patch.object(observer.issue_assessment_recovery, '_read_store', side_effect=read_store), \
                patch.object(observer.cuts, '_write_original_injury_inventory') as inventory:
            with self.assertRaisesRegex(AssertionError, 'same original'):
                observer.observe(SimpleNamespace(base=ROOT), ROOT, ROOT, self.root, self.identity,
                    self.attempted, 101., self.calls)
            inventory.assert_not_called()
        execute.assert_called_once_with('SELECT * FROM operations ORDER BY rowid')


class FinalizerOriginalArtifactRules(unittest.TestCase):
    def setUp(self):
        self.profile, self.files, self.digests = artifact_values()
        ports = ExitStack(); self.addCleanup(ports.close)
        ports.enter_context(patch.object(artifacts, 'PROFILE', SimpleNamespace(read_bytes=lambda: encoded(self.profile))))
        ports.enter_context(patch.object(artifacts, 'Path', side_effect=lambda value: FilePort(value, self.files)))
        ports.enter_context(patch.object(artifacts, 'sha', side_effect=lambda value: self.digests[str(value)]))
        profile, items, receipt, version = artifacts.require_artifacts()
        self.assertEqual((profile, items, version), (self.profile, self.profile['common_artifacts'], '0.2.20'))
        self.assertEqual(receipt['fixture_sources'], self.profile['producer_sources'])

    def test_null_artifacts_refuse_before_original_fixture_import(self):
        self.profile['common_artifacts'] = None
        with self.assertRaisesRegex(ValueError, 'artifacts missing'): artifacts.require_artifacts()

    def test_foreign_source_refuses_before_original_fixture_import(self):
        self.profile['engine_commit'] = '0' * 40
        with self.assertRaisesRegex(ValueError, 'source hold'): artifacts.require_artifacts()

    def test_foreign_producer_refuses_before_original_fixture_import(self):
        self.profile['producer_sources']['bridge.go'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'producer source'): artifacts.require_artifacts()

    def test_current_source_removal_refuses_before_original_fixture_import(self):
        self.profile['source_files'].pop('tests/issue_finalizer_source.py')
        with self.assertRaisesRegex(ValueError, 'current source'): artifacts.require_artifacts()

    def test_changed_original_end_or_permission_profile_refuses_before_original_fixture_import(self):
        self.profile['bounds']['original_caller_seconds'] = 181
        with self.assertRaisesRegex(ValueError, 'bounds'): artifacts.require_artifacts()
