"""Real canonical semantic/capsule/files; RPC and kernel mount are SCRIPTED.

Actual held-FD inventory/alias validation is exercised. No physical Podman,
engine335-v2 capability, hard2s latency or selected execution is credited.
"""
import base64
from contextlib import contextmanager
import copy
import importlib
import json
import os
from unittest.mock import patch

from test_selected_input_capsule import SelectedCapsule
from test_retained_source_mount import MountedReader
from test_admission import Fixture
from test_installed_selected_semantics import SelectedChecks, ScriptedPort
from test_selected_skill_target import local_preparation
from cf_workflows import runtime_package, dk_pr_fix, selected_claim_inputs as selected
from cf_workflows.installed_sessions import EngineTransport


class SelectedMountedInputs(Fixture):
    def setUp(self):
        super().setUp()
        self.install = runtime_package.stage(self.base / 'installation')
        self.roles = dk_pr_fix.role_catalog(self.install)
        self.roots[dk_pr_fix.INSTALL_ROOT] = self.install
        self.engine = ScriptedPort(self.install, self.repo)
        identity = self.engine.package_identity(root=str(self.install))
        scope = {'version': 1, 'skill': 'dk-pr-fix', 'workspace': str(self.repo),
            'original_root': str(self.install), 'original_digest': identity['digest'],
            'host_digest': identity['host_digest'], 'request_id': 'original', 'request_digest': '3' * 64}
        self.transport = EngineTransport({'skill': 'dk-pr-fix', 'scope': scope}, self.engine,
            roots=self.roots, install=self.install, retained_root=self.base / 'retained')
        self.prepared = local_preparation(self)
        SelectedChecks.setup_transport(self)
        original = self.transport
        self.transport = selected.SelectedClaimTransport(original.context, self.engine,
            roots=self.roots, install=self.install, retained_root=original.retained_root)
    capsule = SelectedCapsule.capsule
    captured = SelectedCapsule.captured
    assess = SelectedCapsule.assess
    project = SelectedCapsule.project
    accepted = SelectedCapsule.accepted
    no_target = SelectedCapsule.no_target
    tree = MountedReader.tree
    held = MountedReader.held

    def fixture(self):
        result, old, port = self.captured()
        self.consumer = importlib.import_module(self.module.__package__ + '.selected_mounted_inputs')
        self.reader = self.consumer.mount
        inventory = {r['path']: r for r in old['source_manifest']['entries']}
        mounted = self.module.native_controls._files(self.actions)
        self.full = {r['source_path']: (inventory[r['source_path']]['mode'], mounted[r['mount_path']][1])
                     for r in old['helper_capture']['aliases']}
        self.full.update({r['path']: (inventory[r['path']]['mode'], base64.b64decode(r['data']))
                          for r in old['sources']})
        self.proof_v2 = {k: copy.deepcopy(v) for k, v in old.items() if k != 'sources'}
        self.proof_v2.update(version=2, kind='helper-source-mount-v2', source_mount={
            'version': 2, 'mount_root': '/engine-captured-source',
            'origin_run_id': old['current_run']['root_run_id'], 'bundle_id': old['source_manifest']['id'],
            'mapping': 'identity-relative-v1', 'owner_mapping': {'version': 1,
                'kind': 'local-podman-keepid-engine-owner-v1', 'uid': os.getuid(), 'gid': os.getgid()}})
        self.root = self.tree(); self.calls = []
        return result, old, port

    def rpc(self, descriptor, query, end):
        self.calls.append((query['operation'], end))
        value = self.proof_v2 if query['operation'] == 'get_current_source_mount_v2' else self.proof_v2['current_run']
        raw = self.rc.go_json(value)
        self.assertLessEqual(len(raw), 1 << 20)
        return copy.deepcopy(value)

    @contextmanager
    def mounted_source(self):
        # Only the kernel-mount acquisition is scripted; every complete file is
        # read through the original actual held-FD validator and brackets.
        with patch.object(self.reader, '_capture', side_effect=lambda inv, owner, end:
                self.held(self.root, inv, owner, end)), patch.object(self.rc, '_rpc', side_effect=self.rpc):
            yield

    def read(self, port, raw=None):
        return self.consumer.read(port, self.transport.context['request'] if raw is None else raw,
                                  _actions_root=self.actions)

    def test_actual_full_capsule_mount_replaces_oversized_wire_without_omitting_host_or_granting_claim(self):
        result, old, port = self.fixture()
        self.assertGreater(len(json.dumps(old, separators=(',', ':')).encode()), 1 << 20)
        with self.assertRaises(self.rc.RuntimeUnavailable): self.rc.go_json(old)
        self.assertLess(len(self.rc.go_json(self.proof_v2)), 1 << 20)
        with self.mounted_source():
            context = self.read(port); context.finish()
        self.assertEqual(context.original_inputs(), result['capsule']['original'])
        self.assertEqual({p: (m, b) for p, m, b in context.full}, self.full)
        self.assertTrue(any('host/cf_workflows/' in p for p, _, _ in context.full))
        self.assertEqual([op for op, _ in self.calls],
            ['get_current_run', 'get_current_source_mount_v2', 'get_current_source_mount_v2', 'get_current_run'] * 2)
        self.assertEqual(len({end for _, end in self.calls}), 1)
        self.assertLessEqual(context.deadline, port._caller_end_ns / 1_000_000_000)
        self.assertFalse(hasattr(context, 'before_reserve')); self.no_target()

    def test_changed_request_values_refuse_with_actual_retained_original_journal_unchanged(self):
        _, _, port = self.fixture(); raw = copy.deepcopy(self.transport.context['request'])
        raw['inputs']['request']['instructions'] += ' changed'
        with self.mounted_source(), self.assertRaises(self.rc.RuntimeUnavailable): self.read(port, raw)
        self.no_target()

    def test_changed_authenticated_original_host_digest_refuses_without_resealing(self):
        _, _, port = self.fixture()
        self.proof_v2['current_run']['provenance']['host_digest'] = 'f' * 64
        with self.mounted_source(), self.assertRaises(self.rc.RuntimeUnavailable): self.read(port)
        self.no_target()

    def test_actual_non_alias_host_byte_injury_refuses_before_context_publication(self):
        _, _, port = self.fixture()
        name = next(p for p in self.full if 'host/cf_workflows/' in p)
        path = self.root / name; path.chmod(0o600); path.write_bytes(path.read_bytes() + b'actual injury')
        self.assertTrue(path.read_bytes().endswith(b'actual injury'))
        with self.mounted_source(), self.assertRaises(self.rc.RuntimeUnavailable): self.read(port)
        self.assertTrue(path.read_bytes().endswith(b'actual injury')); self.no_target()

    def test_actual_alias_byte_injury_after_read_is_refused_by_same_end_finish(self):
        _, _, port = self.fixture()
        with self.mounted_source():
            context = self.read(port)
            path = self.actions / 'helpers/prfix/selected_input_capsule.json'
            path.chmod(0o600); path.write_bytes(path.read_bytes() + b'actual injury')
            self.assertTrue(path.read_bytes().endswith(b'actual injury'))
            with self.assertRaises(self.rc.RuntimeUnavailable): context.finish()
        self.no_target()

    def test_changed_owner_after_capture_refuses_at_final_original_fence(self):
        _, _, port = self.fixture(); real = self.rpc
        def changed(d, q, e):
            value = real(d, q, e)
            if len(self.calls) == 4: value['runtime_owner']['generation'] += 1
            return value
        with self.mounted_source(), patch.object(self.rc, '_rpc', side_effect=changed), self.assertRaises(self.rc.RuntimeUnavailable):
            self.read(port)

    def test_changed_capture_between_reentry_reads_refuses_without_repair_or_new_end(self):
        _, _, port = self.fixture()
        with self.mounted_source():
            context = self.read(port); end = context.deadline
            self.proof_v2['capture_identity'] = 'a' * 64
            with self.assertRaises(self.rc.RuntimeUnavailable): context.finish()
        self.assertEqual(context.deadline, end); self.no_target()

    def test_missing_or_expired_original_carrier_refuses_before_any_rpc(self):
        _, _, port = self.fixture()
        for end in (None, 1):
            object.__setattr__(port, '_caller_end_ns', end)
            with patch.object(self.rc, '_rpc', side_effect=AssertionError('expired RPC')):
                with self.assertRaises(self.rc.RuntimeUnavailable): self.read(port)

    def test_expiry_after_real_held_bytes_before_sealing_refuses_without_new_allowance(self):
        _, _, port = self.fixture(); real = self.consumer._current_request
        def expire(*args):
            real(*args)
            self.clock_patch = patch.object(self.rc.time, 'monotonic', return_value=port._caller_end_ns / 1_000_000_000 + 1)
            self.clock_patch.start(); self.addCleanup(self.clock_patch.stop)
        with self.mounted_source(), patch.object(self.consumer, '_current_request', side_effect=expire), self.assertRaises(self.rc.RuntimeUnavailable):
            self.read(port)
        self.assertEqual(len(self.calls), 2)

    def test_arbitrary_ports_operations_and_direct_context_constructor_cannot_grant_authority(self):
        _, _, port = self.fixture()
        with self.assertRaises(ValueError): self.consumer.SelectedMountedInputContext({}, None, {}, {}, port, self.actions)
        for field, value in [('_phase', 'reconcile'), ('_operation', 'native_accept')]:
            old = getattr(port, field); object.__setattr__(port, field, value)
            with patch.object(self.rc, '_rpc', side_effect=AssertionError('foreign operation RPC')):
                with self.assertRaises(self.rc.RuntimeUnavailable): self.read(port)
            object.__setattr__(port, field, old)

    def test_legacy_selected_and_source_reader_blobs_are_exact_originals(self):
        root = __import__('pathlib').Path(__file__).parents[1]
        import subprocess
        prefix = 'cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix/'
        for name in ['selected_claim_inputs.py', 'selected_source.py', 'retained_source.py', 'runtime_controls.py']:
            current = (root / (prefix + name)).read_bytes()
            original = subprocess.check_output(
                ['git', 'show', '66bc7663398a6cfe74dcbe3454dfd6561166f9f0:' + prefix + name], cwd=root)
            if name == 'runtime_controls.py':
                # Invert only the bounded JSON optimization. All original
                # reader, authority and deadline bytes remain exact originals.
                escape = b'_JSON_ESCAPES = re.compile(r\'[\\x00-\\x1f"\\\\<>&\\u2028\\u2029]\')\n'
                self.assertEqual(current.count(escape), 1)
                current = current.replace(escape, b'', 1)
                start, end = b'def strict_json(raw):', b'def _digest(domain, raw):'
                optimized = current[current.index(start):current.index(end)]
                self.assertEqual(__import__('hashlib').sha256(optimized).hexdigest(),
                    '778071bd5f138d4f096c99d2f100985751da09404287b23c290b71b069551169')
                prior = original[original.index(start):original.index(end)]
                current = current.replace(optimized, prior, 1)
            self.assertEqual(current, original)
