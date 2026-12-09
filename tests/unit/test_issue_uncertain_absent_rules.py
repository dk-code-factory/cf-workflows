"""Fixed observer and artifact policies over literal envelope/byte read ports."""
import copy
import hashlib
import json
from pathlib import PurePosixPath
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import tests.dk_pr_fix
from prfix import runtime_controls as runtime
from tests import issue_uncertain_absent_artifacts as artifacts
from tests.fixtures.issue_alternatives.uncertain_absent import observer

COMMIT = 'e6130f84ef893bff105eed467641ff18b46e50af'
FINGERPRINT = 'dd287d8f114b29f004fe0724ca7c51f67b7b697adfdbd83dd067345d05f82127'


def encoded(value): return json.dumps(value, sort_keys=True).encode()
def sha(raw): return hashlib.sha256(raw).hexdigest()


class BytePath:
    def __init__(self, name, files): self.path = PurePosixPath(str(name)); self.files = files
    def __str__(self): return str(self.path)
    @property
    def name(self): return self.path.name
    @property
    def parent(self): return BytePath(self.path.parent, self.files)
    def __truediv__(self, name): return BytePath(self.path / name, self.files)
    def is_absolute(self): return self.path.is_absolute()
    def is_file(self): return str(self) in self.files
    def read_bytes(self): return self.files[str(self)]
    def iterdir(self):
        return [BytePath(name, self.files) for name in sorted(self.files) if PurePosixPath(name).parent == self.path]


def observation_envelope():
    context = {'run_id': 'a' * 32, 'job_id': 'finalize_assessments', 'step_id': 'dispose', 'iteration': 1,
        'attempt_id': 'b' * 32, 'attempt': 1, 'generation': 1, 'operation_key': 'original-dispose'}
    owner = {'run_id': 'c' * 32, 'generation': 2}
    return {'protocol': 'action-v1', 'phase': 'execute', 'context': context, 'runtime_owner': owner,
        'input': {'operation': 'issue_alternatives_dispose_finalized', 'payload': {}},
        'caller_deadline': {'version': 1, 'clock': 'linux-clock-monotonic-v1', 'end_ns': 11_000_000_000,
            'scope': {'phase': 'execute', 'context': copy.deepcopy(context), 'runtime_owner': copy.deepcopy(owner)}}}


class ControlReadBoundary(BaseException):
    pass


class ObserverEntryRules(unittest.TestCase):
    def test_expired_carrier_and_foreign_coordinate_or_control_refuse_before_effect(self):
        envelope = observation_envelope()
        def opened(path, flags):
            self.assertEqual((str(path), flags), ('/unit/control', 7)); raise ControlReadBoundary
        directory = SimpleNamespace(O_RDONLY=1, O_DIRECTORY=2, O_NOFOLLOW=4, open=opened)
        with patch.object(runtime, 'time', SimpleNamespace(monotonic_ns=lambda: 10_000_000_000)), patch.object(observer, 'os', directory):
            with self.assertRaises(ControlReadBoundary):
                with observer.observe(runtime, None, None, None, None, '/unit/control', envelope): self.fail('read bypassed')
            for field, value in (('phase', 'unknown'), ('job_id', 'foreign'), ('step_id', 'foreign'),
                    ('operation', 'foreign'), ('end_ns', 1)):
                bad = copy.deepcopy(envelope)
                if field == 'phase': bad['phase'] = value
                elif field in ('job_id', 'step_id'): bad['context'][field] = value
                elif field == 'operation': bad['input']['operation'] = value
                else: bad['caller_deadline'][field] = value
                with self.subTest(field=field), self.assertRaises(ValueError):
                    with observer.observe(runtime, None, None, None, None, '/unit/control', bad): self.fail('foreign entry')
            with self.assertRaisesRegex(ValueError, 'absolute'):
                with observer.observe(runtime, None, None, None, None, 'relative/control', envelope): self.fail('relative entry')


class ArtifactPolicyRules(unittest.TestCase):
    def setUp(self):
        self.files = {}
        names = ('controller.go', 'controller_test.go', 'bridge.go', 'helper.py', 'provider.py', 'reports.py', 'lost_ack.py', 'original_engine.py')
        for name in names: self.files['/unit/f4_runtime/' + name] = ('original fixture ' + name).encode()
        for name in names[:3]: self.files['/unit/f4_disposition/' + name] = ('separate fixture ' + name).encode()
        for name in ('observer.py', 'driver.py', 'post_rmdir_rollback.py'):
            self.files['/unit/uncertain_absent/' + name] = ('fixed fixture ' + name).encode()
        source = {name: sha(self.files['/unit/f4_runtime/' + name]) for name in names if name != 'original_engine.py'}
        source['runtime_test.py'] = sha(self.files['/unit/f4_runtime/original_engine.py'])
        separate = {**source, **{name: sha(self.files['/unit/f4_disposition/' + name]) for name in names[:3]}}
        self.common = {}
        def descriptor(group, name, raw):
            path = '/unit/artifacts/' + group + '/' + name; self.files[path] = raw
            return {'path': path, 'sha256': sha(raw)}
        self.common['cli'] = descriptor('common', 'cli', b'literal common CLI')
        self.common['controller'] = descriptor('common', 'controller', b'literal common controller')
        receipt = {'commit': COMMIT, 'source_fingerprint': FINGERPRINT, 'cli_sha256': self.common['cli']['sha256'],
            'binary_sha256': self.common['controller']['sha256'], 'fixture_sources': source}
        self.common['controller_receipt'] = descriptor('common', 'receipt', encoded(receipt))
        common_tuple = {'commit': COMMIT, 'source_fingerprint': FINGERPRINT, 'cli': self.common['cli']['path'],
            'version_output': {'commit': COMMIT, 'source_fingerprint': FINGERPRINT, 'dirty': 'false', 'version': '0.2.20'},
            'sha256': {value['path']: value['sha256'] for value in self.common.values()}}
        self.common['tuple'] = descriptor('common', 'tuple', encoded(common_tuple))
        self.common['coordinator_verification'] = descriptor('common', 'verification', b'literal common verification')
        self.derived = {'controller': descriptor('separate', 'controller', b'literal separate controller')}
        receipt = {**receipt, 'binary_sha256': self.derived['controller']['sha256'], 'fixture_sources': separate}
        self.derived['controller_receipt'] = descriptor('separate', 'receipt', encoded(receipt))
        separate_tuple = {'kind': 'issue-f4-three-docker-controller-v1', 'commit': COMMIT, 'source_fingerprint': FINGERPRINT,
            'common_tuple': self.common['tuple']['path'], 'common_tuple_sha256': self.common['tuple']['sha256'],
            'sha256': {value['path']: value['sha256'] for value in self.derived.values()}}
        self.derived['tuple'] = descriptor('separate', 'tuple', encoded(separate_tuple))
        self.derived['coordinator_verification'] = descriptor('separate', 'verification', b'literal separate verification')
        self.profile = {'version': 1, 'kind': 'issue-f4-original-runtime-profile-v1', 'status': 'source-ready-awaiting-runtime-approval',
            'engine_commit': COMMIT, 'engine_source_fingerprint': FINGERPRINT, 'common_artifacts': self.common,
            'disposition_artifacts': self.derived, 'original_caller_seconds': 180, 'piece_seconds': 240,
            'authenticated_read_seconds': 2, 'transaction_hold_seconds': .5, 'controller_ready_seconds': 30,
            'runtime_execution_authorized': False, 'public_disposal': 'held-unregistered',
            'retained_sources': {name: sha(self.files['/unit/f4_runtime/' + name]) for name in names},
            'fixed_fixture_sources': {PurePosixPath(name).name: sha(raw) for name, raw in self.files.items()
                if PurePosixPath(name).parent == PurePosixPath('/unit/uncertain_absent')}}
        self.profile_path = '/unit/uncertain_absent/profile.json'; self.publish()
        for name, value in (('ROOT', BytePath('/unit/f4_runtime', self.files)), ('PROFILE', BytePath(self.profile_path, self.files))):
            port = patch.object(artifacts, name, value); port.start(); self.addCleanup(port.stop)
        port = patch.object(artifacts, 'Path', side_effect=lambda name: BytePath(name, self.files))
        port.start(); self.addCleanup(port.stop)

    def publish(self): self.files[self.profile_path] = encoded(self.profile)

    def test_SCRIPTED_missing_mutated_foreign_derivative_refuses_real_reader(self):
        value, common, derived, receipt, version = artifacts.require_disposition_artifacts()
        self.assertEqual((value, common, derived, version), (self.profile, self.common, self.derived, '0.2.20'))
        baseline = copy.deepcopy(self.profile)
        for field in ('tuple', 'controller', 'controller_receipt', 'coordinator_verification'):
            self.profile = copy.deepcopy(baseline); self.profile['disposition_artifacts'][field]['sha256'] = '0' * 64; self.publish()
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'artifact bytes'): artifacts.require_disposition_artifacts()
        for field in ('controller', 'controller_receipt'):
            self.profile = copy.deepcopy(baseline); self.profile['disposition_artifacts'][field] = copy.deepcopy(self.common[field]); self.publish()
            with self.subTest(foreign=field), self.assertRaisesRegex(ValueError, 'tuple bytes'): artifacts.require_disposition_artifacts()
        self.profile = copy.deepcopy(baseline); self.profile['disposition_artifacts']['extra'] = {'path': '/foreign', 'sha256': '0' * 64}; self.publish()
        with self.assertRaisesRegex(ValueError, 'artifact closure'): artifacts.require_disposition_artifacts()
        self.profile = copy.deepcopy(baseline); self.profile.update(disposition_artifacts=None, status='source-only-artifacts-missing'); self.publish()
        with self.assertRaisesRegex(ValueError, 'separate F4 disposition controller is missing'): artifacts.require_disposition_artifacts()

    def test_closed_source_hold_and_exact_typed_consumer_bounds(self):
        self.assertEqual(artifacts.contract(), self.profile); baseline = copy.deepcopy(self.profile)
        for field, value in (('engine_commit', '0' * 40), ('engine_source_fingerprint', '0' * 64),
                ('runtime_execution_authorized', True), ('public_disposal', 'allowed'), ('version', True),
                ('original_caller_seconds', True), ('piece_seconds', 241), ('authenticated_read_seconds', 3),
                ('controller_ready_seconds', 31), ('transaction_hold_seconds', 1)):
            self.profile = {**baseline, field: value}; self.publish()
            with self.subTest(field=field), self.assertRaises(ValueError): artifacts.contract()

    def test_artifact_descriptor_is_closed_absolute_and_bound_to_exact_bytes(self):
        descriptor = self.common['cli']; self.assertEqual(str(artifacts._artifact(descriptor)), descriptor['path'])
        for value in (None, {**descriptor, 'extra': True}, {**descriptor, 'path': 'relative'},
                {**descriptor, 'sha256': True}, {**descriptor, 'sha256': 'A' * 64}, {**descriptor, 'sha256': '0' * 64}):
            with self.subTest(value=value), self.assertRaises(ValueError): artifacts._artifact(value)

    def test_actual_version_and_separate_common_tuple_associations_are_required(self):
        artifacts.require_disposition_artifacts()
        common_path = self.common['tuple']['path']; original = json.loads(self.files[common_path])
        for version in (True, '0.2', 'unknown'):
            value = copy.deepcopy(original); value['version_output']['version'] = version
            self.files[common_path] = encoded(value); self.profile['common_artifacts']['tuple']['sha256'] = sha(self.files[common_path]); self.publish()
            with self.subTest(version=version), self.assertRaisesRegex(ValueError, 'version absent'): artifacts.require_artifacts()
        self.files[common_path] = encoded(original); self.profile['common_artifacts']['tuple']['sha256'] = sha(self.files[common_path])
        path = self.derived['tuple']['path']; value = json.loads(self.files[path]); value['common_tuple_sha256'] = '0' * 64
        self.files[path] = encoded(value); self.profile['disposition_artifacts']['tuple']['sha256'] = sha(self.files[path]); self.publish()
        with self.assertRaisesRegex(ValueError, 'common tuple association'): artifacts.require_disposition_artifacts()
