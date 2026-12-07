"""Pure real filesystem/lifecycle witness contracts; no engine or image execution."""
from contextlib import contextmanager
import gc
import importlib.util
import io
import os
from pathlib import Path
import shutil
import signal
import sys
import tempfile
import time
import unittest
import weakref
from unittest.mock import patch

import dk_pr_fix  # checked-in helper import path only
from prfix.core import Ledger, state_directory
from cf_workflows import admission, recovery
from tests.ci_grant_witness import WitnessBoundary, OwnedDirectory, FIXTURE, sha
from tests.installed_feedback_component import FeedbackBoundary
from tests.installed_session_component import Leaf

COMMAND = ('api', '--hostname', 'github.com', '--method', 'GET', 'user')
spec = importlib.util.spec_from_file_location('witness_fixture_stub', FIXTURE / 'fake_gh.py')
stub = importlib.util.module_from_spec(spec); spec.loader.exec_module(stub)


def full_failure_commands():
    """Literal frozen five-cycle graph, independently ordered before any recording."""
    def get(route): return ('api', '--hostname', 'github.com', '--method', 'GET', route)
    pr = 'repos/fixture/one-leaf/pulls/17'
    capture = (get(pr), get('user'), get('repos/fixture/one-leaf/issues/17/comments?per_page=100&page=1'),
        get(pr + '/reviews?per_page=100&page=1'), get(pr + '/comments?per_page=100&page=1'),
        ('api', '--hostname', 'github.com', '--method', 'POST', 'graphql', '--include', '--input', '-'), get(pr))
    head = 'repos/fixture/one-leaf/commits/a22d2a7aa9bf18290c4acb61f601eee6c950c355'
    observe = (get(head + '/check-runs?filter=latest&per_page=100&page=1'),
        get(head + '/statuses?per_page=100&page=1'), get('repos/fixture/one-leaf/actions/jobs/802'), get(pr))
    learn = (get('repos/fixture/one-leaf/actions/runs/702'), get('repos/fixture/one-leaf/actions/jobs/802'),
        ('run', 'view', '702', '--job', '802', '--attempt', '1', '--log-failed',
         '--repo', 'github.com/fixture/one-leaf'),
        get('search/issues?q=repo%3Afixture%2Fone-leaf+is%3Aissue+is%3Aopen+%22TestFixture%22&per_page=100&page=1'))
    # prepare, alignment_gate; five alignment/ci/publication_list/coverage cycles; completion.
    cycle = capture + (capture + observe + learn) + capture + capture
    return capture + capture + cycle * 5 + capture + observe + learn + capture


class Fixture(unittest.TestCase):
    def setUp(self):
        self.saved_handler, self.saved_timer = signal.getsignal(signal.SIGALRM), signal.getitimer(signal.ITIMER_REAL)
        self.entered = time.monotonic()
        tempfile.gettempdir()  # Preserve the caller's default before the scoped per-test TMPDIR.
        self.storage = tempfile.TemporaryDirectory(prefix='witness-', dir=Path(__file__).resolve().parents[2])
        self.addCleanup(self.restore)
        self.components = []
        self.environment = patch.dict(os.environ, {'CF_PLAN_ENGINE': sys.executable,
            'CF_F03F_RECEIPTS': self.storage.name, 'TMPDIR': self.storage.name})
        self.environment.start(); self.addCleanup(self.environment.stop)

    def restore(self):
        signal.setitimer(signal.ITIMER_REAL, 0); signal.signal(signal.SIGALRM, self.saved_handler)
        for component in self.components:
            if getattr(component, 'short_tmp_fd', None) is not None:
                os.close(component.short_tmp_fd); component.short_tmp_fd = None
            for path in (component.base, getattr(component, 'short_tmp', component.base)):
                if path.exists(): shutil.rmtree(path)
        self.storage.cleanup()
        if self.saved_timer[0]:
            signal.setitimer(signal.ITIMER_REAL, max(.001, self.saved_timer[0] - (time.monotonic() - self.entered)), self.saved_timer[1])

    def make(self, case=None):
        case = case or unittest.TestCase()
        component = WitnessBoundary(case); self.components.append(component)
        component.completed = True
        component.namespace.mkdir(parents=True, mode=0o700)
        with patch.dict(os.environ, {'CF_WORKFLOWS_STATE': str(component.namespace)}):
            state_directory(component.workspace, create=True)
        descriptor = component.workspace / '.fixture-observations/scenario.json'
        descriptor.parent.mkdir(mode=0o700)
        descriptor.write_bytes((FIXTURE / 'ci-success-v1.descriptor.json').read_bytes()); descriptor.chmod(0o444)
        component.reserve_fixture_witness('ci-success-v1', (COMMAND,))
        self.emit(component)
        return component

    def emit(self, component):
        return stub.execute(list(COMMAND), b'', descriptor=component.reservation['descriptor'],
                            manifests=FIXTURE, log=component.reservation['log'])

    def stopped(self, component, seconds=2):
        component.cleanup_end = min(component.started + 60, time.monotonic() + 15)
        component.stopped_end = time.monotonic() + seconds

    @contextmanager
    def no_runtime(self, stable=None):
        with patch.object(Leaf, 'leftovers', return_value=[]), \
                patch.object(FeedbackBoundary, 'capture_stable', side_effect=stable or (lambda *_: {})):
            yield


class Lifecycle(Fixture):
    def test_unsafe_finish_preserves_original_base_log_and_primary_failure(self):
        parent = self
        class FailingCase(unittest.TestCase):
            def runTest(inner):
                c = parent.make(inner); c.work_failed = True
                (c.reservation['log'].parent / 'unknown').write_bytes(b'original unknown')
                inner.fail('original work sentinel')
        result = unittest.TestResult()
        with self.no_runtime(), patch('sys.stdout', new=io.StringIO()): FailingCase().run(result)
        c = self.components[-1]
        self.assertEqual(result.errors, [])
        self.assertEqual(len(result.failures), 1); self.assertIn('original work sentinel', result.failures[0][1])
        self.assertTrue(c.base.exists(), 'original base deleted after witness refusal')
        self.assertTrue(c.reservation['log'].is_file(), 'original witness deleted after refusal')
        self.assertEqual((c.reservation['log'].parent / 'unknown').read_bytes(), b'original unknown')
        self.assertIsInstance(c.temp, OwnedDirectory); self.assertFalse(c.temp.allowed)

    def test_abandoned_setup_survives_real_automatic_finalization(self):
        # Real Leaf constructor and actual object collection: no finish or cleanup monkeypatch.
        case = unittest.TestCase(); component = WitnessBoundary(case)
        base, scratch, scratch_fd = component.base, component.short_tmp, component.short_tmp_fd
        token = base / 'setup-sentinel'; token.write_bytes(b'original setup bytes')
        reference = weakref.ref(component.temp)
        os.close(scratch_fd); component.short_tmp_fd = None
        handler, timer = component.previous_handler, component.previous_alarm
        del component, case
        gc.collect()
        signal.setitimer(signal.ITIMER_REAL, 0); signal.signal(signal.SIGALRM, handler)
        if timer[0]: signal.setitimer(signal.ITIMER_REAL, timer[0], timer[1])
        try:
            self.assertIsNone(reference(), 'allocation still referenced; finalizer not exercised')
            self.assertTrue(token.exists(), 'actual automatic finalizer deleted original setup evidence')
            self.assertEqual(token.read_bytes(), b'original setup bytes')
        finally:
            if base.exists(): shutil.rmtree(base)
            shutil.rmtree(scratch)

    def test_success_disposes_only_after_full_parent_receipt_and_final_copy(self):
        c = self.make(); source = c.reservation['log']; raw = source.read_bytes()
        with self.no_runtime(), patch('sys.stdout', new=io.StringIO()): c.finish()
        self.assertFalse(c.base.exists()); self.assertEqual(c.receipt['base_disposal'], 'removed')
        self.assertTrue((c.evidence / 'receipt.json').is_file())
        self.assertTrue((c.evidence / 'fixture-gh-deletion-decision.json').is_file())
        self.assertTrue(any(Path(r['path']).read_bytes() == raw for r in c.witnesses if r['status'] == 'captured'))

    def test_holder_denies_direct_cleanup_and_legacy_factory_retains_default(self):
        c = self.make(); self.assertFalse(c.temp.cleanup()); self.assertTrue(c.base.exists())
        legacy = Leaf.__new__(Leaf); legacy.temp = legacy._temporary_directory('legacy-witness-contract-')
        legacy.base = Path(legacy.temp.name)
        self.assertIsInstance(legacy.temp, tempfile.TemporaryDirectory)
        legacy._dispose_base(); self.assertFalse(legacy.base.exists())

    def test_post_parent_decision_fsync_is_interruptible_with_zero_previous_alarm(self):
        class PrimaryCase(unittest.TestCase):
            def runTest(inner): inner.fail('post-parent original work sentinel')
        inner = PrimaryCase(); c = self.make(inner); c.work_failed = True
        # This unit probes only the post-parent write. Seed its real receipt
        # before sampling the existing stopped/cleanup ends; the parent port is
        # SCRIPTED below. The success test covers the full genuine lifecycle.
        with patch('sys.stdout', new=io.StringIO()):
            FeedbackBoundary._write_receipt(c)
        receipt = c.evidence / 'receipt.json'
        parent_raw = c.public_fixture().canonical(c.receipt) + b'\n'
        self.assertEqual(receipt.read_bytes(), parent_raw)
        self.assertFalse((c.evidence / 'fixture-gh-deletion-decision.json').exists())
        self.stopped(c)
        self.assertEqual(c.previous_alarm[0], 0)
        original_ends = (c.cleanup_end, c.stopped_end)
        real = c.immutable; visited = []
        def decision(name, raw):
            if name == 'fixture-gh-deletion-decision.json':
                visited.append(name)
                with patch('tests.ci_grant_witness.os.fsync', side_effect=lambda *_: signal.pause()):
                    return real(name, raw)
            return real(name, raw)
        started = time.monotonic()
        result = unittest.TestResult()
        with patch.object(FeedbackBoundary, 'finish') as parent, \
                patch.object(c, 'eligible', True), \
                patch.object(c, 'immutable', side_effect=decision), patch('sys.stdout', new=io.StringIO()):
            inner.run(result)
        parent.assert_called_once_with()
        self.assertEqual((c.cleanup_end, c.stopped_end), original_ends)
        self.assertEqual(result.errors, []); self.assertEqual(len(result.failures), 1)
        self.assertIn('post-parent original work sentinel', result.failures[0][1])
        self.assertEqual(visited, ['fixture-gh-deletion-decision.json'])
        self.assertLess(time.monotonic() - started, 1.5)
        self.assertTrue(c.base.exists()); self.assertFalse(c.temp.allowed)
        self.assertEqual(receipt.read_bytes(), parent_raw)
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL)[0], 0)

    def test_parent_receipt_timeout_and_stop_failure_keep_primary_and_base(self):
        for injury in ('receipt', 'stop'):
            class PrimaryCase(unittest.TestCase):
                def runTest(inner): inner.fail('parent original work sentinel')
            inner = PrimaryCase(); c = self.make(inner); c.work_failed = True
            if injury == 'receipt':
                context = patch.object(FeedbackBoundary, '_write_receipt', side_effect=lambda *_: signal.pause())
            else:
                context = patch.object(Leaf, 'leftovers', side_effect=AssertionError('original stopped proof failed'))
            result = unittest.TestResult()
            started = time.monotonic()
            with self.no_runtime(), context as injured, patch('sys.stdout', new=io.StringIO()): inner.run(result)
            self.assertTrue(injured.called, injury); self.assertLess(time.monotonic() - started, 1.5)
            if injury == 'receipt':
                self.assertEqual(injured.call_count, 1); self.assertIs(c.receipt['short_tmp']['removed'], True)
            self.assertEqual(result.errors, []); self.assertEqual(len(result.failures), 1)
            self.assertIn('parent original work sentinel', result.failures[0][1])
            self.assertTrue(c.base.exists()); self.assertFalse(c.temp.allowed)
            self.assertIsNotNone(c.preserve_reason)


class Capture(Fixture):
    def test_capture_precedes_material_assertion_and_keeps_partial_diagnostic(self):
        c = self.make(); raw = b'{"partial":'; c.reservation['log'].write_bytes(raw)
        def assert_first(_label):
            self.assertEqual(Path(c.witnesses[-1]['path']).read_bytes(), raw)
            raise AssertionError('original material failure')
        with patch.object(FeedbackBoundary, 'capture_materials', side_effect=assert_first):
            with self.assertRaisesRegex(AssertionError, 'original material failure'): c.capture_materials('first')
        self.assertTrue(c.base.exists())
        first = Path(c.witnesses[-1]['path']); self.assertEqual(first.stat().st_mode & 0o777, 0o400)
        with self.assertRaises(ValueError): c.verdict(c.witnesses[-1])

    def test_failure_and_stable_copies_precede_original_failing_hooks(self):
        class PrimaryCase(unittest.TestCase):
            def runTest(inner): inner.fail('capture original work sentinel')
        inner = PrimaryCase(); c = self.make(inner); c.completed = False; c.work_failed = True
        raw = b'{"trailing":'; c.reservation['log'].write_bytes(raw); visited = []
        def failing_hook(phase):
            visited.append(phase)
            self.assertEqual(c.witnesses[-1]['phase'], phase)
            self.assertEqual(Path(c.witnesses[-1]['path']).read_bytes(), raw)
            raise AssertionError('original ' + phase + ' hook failure')
        result = unittest.TestResult()
        with self.no_runtime(stable=lambda *_: failing_hook('stopped')), \
                patch.object(FeedbackBoundary, 'capture_failure_evidence', side_effect=lambda: failing_hook('failure')), \
                patch('sys.stdout', new=io.StringIO()): inner.run(result)
        self.assertEqual(visited, ['failure', 'stopped'])
        self.assertEqual(result.errors, []); self.assertEqual(len(result.failures), 1)
        self.assertIn('capture original work sentinel', result.failures[0][1])
        self.assertEqual(c.witnesses[-1]['phase'], 'stopped')
        self.assertTrue(c.base.exists()); self.assertEqual(c.reservation['log'].read_bytes(), raw)

    def test_manifest_self_consistency_does_not_replace_reviewed_source_identity(self):
        c = self.make(); c.reservation['log'].unlink(); c.reservation['log'].parent.rmdir()
        c.reservation = None
        copied = Path(self.storage.name) / 'changed-fixture'; shutil.copytree(FIXTURE, copied)
        manifest = copied / 'manifest.json'; manifest.write_bytes(manifest.read_bytes() + b'\n')
        with patch('tests.ci_grant_witness.FIXTURE', copied):
            with self.assertRaisesRegex(ValueError, 'reviewed fixture manifest differs'):
                c.reserve_fixture_witness('ci-success-v1', (COMMAND,))
        self.assertIsNone(c.reservation); self.assertFalse((c.namespace / 'fixture-observations').exists())

    def test_live_snapshots_are_exclusive_immutable_and_descriptor_bound(self):
        c = self.make(); a = c.snapshot_witness('live'); b = c.snapshot_witness('live')
        self.assertNotEqual(a['path'], b['path']); self.assertEqual(Path(a['path']).read_bytes(), Path(b['path']).read_bytes())
        d = c.reservation['descriptor']; d.chmod(0o600); d.write_bytes(d.read_bytes()); d.chmod(0o444)
        self.assertEqual(c.snapshot_witness('live')['status'], 'error'); self.assertIsNotNone(c.preserve_reason)

    def test_link_mode_missing_fifo_oversize_and_foreign_descriptor_refuse(self):
        for injury in ('mode', 'link', 'fifo', 'missing', 'oversize', 'descriptor'):
            c = self.make(); source = c.reservation['log']; raw = source.read_bytes()
            if injury == 'mode': source.chmod(0o666)
            elif injury == 'link': os.link(source, c.base / 'other-link')
            elif injury == 'fifo': source.unlink(); os.mkfifo(source)
            elif injury == 'missing': source.unlink()
            elif injury == 'oversize': source.write_bytes(b'x' * 131073)
            else:
                d = c.reservation['descriptor']; d.chmod(0o600)
                d.write_bytes((FIXTURE / 'ci-failure-v1.descriptor.json').read_bytes()); d.chmod(0o444)
            record = c.snapshot_witness('live')
            self.assertEqual(record['status'], 'error', injury); self.assertIsNotNone(c.preserve_reason)
            if injury == 'oversize': self.assertEqual(Path(record['path']).stat().st_size, 131072)
            if injury == 'link': self.assertEqual((c.base / 'other-link').read_bytes(), raw)

    def test_full_five_cycle_literal_failure_transcript_has_exact_D2_verdict(self):
        c = self.make(); descriptor = c.reservation['descriptor']
        c.reservation['log'].unlink(); c.reservation['log'].parent.rmdir(); c.reservation = None
        descriptor.chmod(0o600)
        descriptor.write_bytes((FIXTURE / 'ci-failure-v1.descriptor.json').read_bytes()); descriptor.chmod(0o444)
        expected = full_failure_commands(); self.assertEqual(len(expected), 216)
        c.reserve_fixture_witness('ci-failure-v1', expected)
        manifest = stub.load(descriptor, FIXTURE)[1]
        for command in expected:
            data = admission.canonical(manifest['graphql']['input']) if command[5:6] == ('graphql',) else b''
            stub.execute(list(command), data, descriptor=descriptor, manifests=FIXTURE, log=c.reservation['log'])
        raw = c.reservation['log'].read_bytes()
        self.assertEqual(len(raw.splitlines()), 216); self.assertEqual(len(raw), 69798)
        record = c.snapshot_witness('live')
        self.assertEqual(record['status'], 'captured'); self.assertEqual(c.verdict(record), raw)
        # The stopped verdict must match the entire frozen sequence, not any count tolerance.
        lines = raw.splitlines(keepends=True)
        for injury in ('reordered', 'extra', 'refused', 'foreign'):
            changed = list(lines)
            if injury == 'reordered': changed[0], changed[1] = changed[1], changed[0]
            elif injury == 'extra': changed.append(changed[-1])
            elif injury == 'refused': changed[0] = changed[0].replace(b'"accepted":true', b'"accepted":false')
            else: changed[0] = changed[0].replace(b'ci-failure-v1', b'ci-success-v1')
            c.reservation['log'].write_bytes(b''.join(changed)); record = c.snapshot_witness('live')
            with self.subTest(injury=injury), self.assertRaisesRegex(ValueError, '^closed witness transcript differs$'):
                c.verdict(record)

    def test_256_real_rows_pass_but_257_and_oversized_rows_refuse(self):
        c = self.make()
        c.reservation['log'].unlink(); c.reservation['log'].parent.rmdir(); c.reservation = None
        c.reserve_fixture_witness('ci-success-v1', (COMMAND,) * 256)
        for _ in range(256): self.emit(c)
        raw = c.reservation['log'].read_bytes(); self.assertEqual(len(raw.splitlines()), 256)
        record = c.snapshot_witness('live'); self.assertEqual(c.verdict(record), raw)
        lines = raw.splitlines(keepends=True)
        for injury in ('257-rows', '1025-byte-row'):
            # Deliberate refusal-only injuries, never synthetic accepted proof.
            changed = raw + lines[0] if injury == '257-rows' else \
                lines[0][:-1] + b' ' * (1024 - len(lines[0]) + 1) + b'\n' + b''.join(lines[1:])
            self.assertLess(len(changed), 131072)
            c.reservation['log'].write_bytes(changed); record = c.snapshot_witness('live')
            with self.subTest(injury=injury), self.assertRaisesRegex(ValueError, '^finite witness rows required$'):
                c.verdict(record)

    def test_after_super_leftovers_fsync_timeout_preserves_log_and_never_retries(self):
        class PrimaryCase(unittest.TestCase):
            def runTest(inner): inner.fail('stopped original work sentinel')
        inner = PrimaryCase(); c = self.make(inner); c.work_failed = True; self.stopped(c)
        entered, handed_off, armed = [], [], []
        immutable, finalize = c.immutable, c.finalize_witness
        def block(name, raw):
            if name == 'fixture-gh-stopped-03.jsonl':
                entered.append(name)
                with patch('tests.ci_grant_witness.os.fsync', side_effect=lambda *_: signal.pause()):
                    return immutable(name, raw)
            return immutable(name, raw)
        def after_parent():
            handed_off.append(signal.getitimer(signal.ITIMER_REAL)[0])
            # Parent setup/two real copies keep the existing 2s fixture end.
            # Arm the short fault only at its target; starting .08s before
            # setup can refuse before the intended third-copy fsync is reached.
            # This only shortens the retained end, never renews its allowance.
            armed.append((time.monotonic(), c.stopped_end))
            c.stopped_end = min(armed[0][1], armed[0][0] + .08)
            return finalize()
        result = unittest.TestResult()
        with self.no_runtime(), patch.object(c, 'immutable', side_effect=block), \
                patch.object(c, 'finalize_witness', side_effect=after_parent), \
                patch('sys.stdout', new=io.StringIO()): inner.run(result)
        self.assertEqual(handed_off, [0])
        self.assertEqual(entered, ['fixture-gh-stopped-03.jsonl'])
        self.assertEqual(len(armed), 1)
        self.assertLess(time.monotonic() - armed[0][0], .5)
        self.assertLessEqual(c.stopped_end, armed[0][1])
        self.assertEqual(result.errors, []); self.assertEqual(len(result.failures), 1)
        self.assertIn('stopped original work sentinel', result.failures[0][1])
        self.assertTrue(c.reservation['log'].exists()); self.assertFalse(c.temp.allowed)
        count = len(c.witnesses)
        with self.no_runtime(): c.leftovers()
        self.assertEqual(len(c.witnesses), count)

    def test_after_super_fsync_fault_is_reached_after_scheduled_earlier_copy(self):
        original = WitnessBoundary.immutable; delayed = []
        def earlier_copy(component, name, raw):
            if name == 'fixture-gh-stopped-01.jsonl':
                before = time.monotonic(); time.sleep(.105)
                delayed.append(time.monotonic() - before)
            return original(component, name, raw)
        # Run the exact primary/cleanup test, including its .08 target alarm
        # and .5 target-window assertion, with one real earlier copy delayed.
        original_case = type(self)('test_after_super_leftovers_fsync_timeout_preserves_log_and_never_retries')
        result = unittest.TestResult()
        with patch.object(WitnessBoundary, 'immutable', earlier_copy):
            original_case.run(result)
        self.assertEqual(result.errors, [], '\n'.join(error for _, error in result.errors))
        self.assertEqual(result.failures, [], '\n'.join(error for _, error in result.failures))
        self.assertEqual(len(delayed), 1)
        self.assertGreaterEqual(delayed[0], .105)

    def test_target_fsync_bound_excludes_two_genuine_earlier_copy_delays(self):
        original = WitnessBoundary.immutable; copies = []
        names = ('fixture-gh-stopped-01.jsonl', 'fixture-gh-stopped-02.jsonl')
        def earlier_copy(component, name, raw):
            if name not in names:
                return original(component, name, raw)
            entered, end = time.monotonic(), component.stopped_end
            phase_end = entered + signal.getitimer(signal.ITIMER_REAL)[0]
            time.sleep(.22)  # Each remains inside its unchanged .25s copy phase.
            after_delay = time.monotonic()
            result = original(component, name, raw)
            copies.append((name, entered, after_delay, time.monotonic(),
                           phase_end, end, component.stopped_end))
            return result
        original_case = type(self)('test_after_super_leftovers_fsync_timeout_preserves_log_and_never_retries')
        result = unittest.TestResult()
        with patch.object(WitnessBoundary, 'immutable', earlier_copy):
            original_case.run(result)
        self.assertEqual(result.errors, [], '\n'.join(error for _, error in result.errors))
        self.assertEqual(result.failures, [], '\n'.join(error for _, error in result.failures))
        self.assertEqual([row[0] for row in copies], list(names))
        for _, entered, after_delay, finished, phase_end, before_end, after_end in copies:
            self.assertGreaterEqual(after_delay - entered, .22)
            self.assertLessEqual(finished, phase_end)
            self.assertLessEqual(phase_end, before_end)
            self.assertEqual(after_end, before_end)
        self.assertGreater(time.monotonic() - copies[0][1], .5)
        [component] = original_case.components
        self.assertEqual([row['status'] for row in component.witnesses[:2]], ['captured', 'captured'])
        self.assertEqual(component.witnesses[2]['status'], 'error')
        self.assertEqual(component.witnesses[2]['error_type'], 'TimeoutError')

    def test_expired_retained_end_never_delegates_original_evidence_io(self):
        class PrimaryCase(unittest.TestCase):
            def runTest(inner): inner.fail('expired delegation original sentinel')
        inner = PrimaryCase(); c = self.make(inner); c.completed = False; c.work_failed = True
        c.cleanup_end = time.monotonic() - .01
        delegated = []
        def original_io(phase):
            delegated.append((phase, signal.getitimer(signal.ITIMER_REAL)[0]))
        result = unittest.TestResult()
        with patch.object(Leaf, 'leftovers', return_value=[]), \
                patch.object(FeedbackBoundary, 'capture_failure_evidence', side_effect=lambda: original_io('failure')), \
                patch.object(FeedbackBoundary, 'capture_stable', side_effect=lambda *_: original_io('stable')), \
                patch('sys.stdout', new=io.StringIO()): inner.run(result)
        self.assertEqual(result.errors, []); self.assertEqual(len(result.failures), 1)
        self.assertIn('expired delegation original sentinel', result.failures[0][1])
        self.assertEqual(delegated, [], 'original evidence I/O ran after its retained absolute end')
        self.assertTrue(c.base.exists()); self.assertTrue(c.reservation['log'].is_file())
        self.assertFalse(c.temp.allowed); self.assertEqual(signal.getitimer(signal.ITIMER_REAL)[0], 0)

    def test_delegated_blocking_io_obeys_earlier_end_and_restores_original_alarm(self):
        for phase in ('failure', 'stable'):
            with self.subTest(phase=phase):
                previous = lambda *_: None
                signal.signal(signal.SIGALRM, previous); signal.setitimer(signal.ITIMER_REAL, 1, .7)
                class PrimaryCase(unittest.TestCase):
                    def runTest(inner): inner.fail('bounded delegation original sentinel')
                inner = PrimaryCase(); c = self.make(inner); c.completed = phase != 'failure'; c.work_failed = True
                self.stopped(c)
                snapshot, delegated_ends = c.snapshot_witness, []
                setup_end = c.cleanup_end
                def prepared_snapshot(phase):
                    captured = snapshot(phase)
                    if not delegated_ends:
                        # Genuine prerequisite evidence precedes the delegated-I/O probe.
                        # Choose .08s once, shortening existing owner and parent ends.
                        end = min(c.cleanup_end, c.stopped_end, time.monotonic() + .08)
                        delegated_ends.append(end)
                        c.cleanup_end = c.stopped_end = end
                    return captured
                entered, parent_timers, delegated_times = [], [], []
                bounded = c.bounded
                @contextmanager
                def observe_parent(end, **options):
                    parent_timers.append(signal.getitimer(signal.ITIMER_REAL)[0])
                    with bounded(end, **options): yield
                def original_io(kind):
                    if phase == kind:
                        entered.append((kind, signal.getitimer(signal.ITIMER_REAL)[0]))
                        before = time.monotonic()
                        try:
                            signal.pause()
                        finally:
                            delegated_times.append(time.monotonic() - before)
                result = unittest.TestResult()
                with patch.object(Leaf, 'leftovers', return_value=[]), \
                        patch.object(FeedbackBoundary, 'capture_failure_evidence', side_effect=lambda: original_io('failure')), \
                        patch.object(FeedbackBoundary, 'capture_stable', side_effect=lambda *_: original_io('stable')), \
                        patch.object(c, 'bounded', side_effect=observe_parent), \
                        patch.object(c, 'snapshot_witness', side_effect=prepared_snapshot), patch('sys.stdout', new=io.StringIO()):
                    inner.run(result)
                self.assertEqual(len(delegated_ends), 1)
                self.assertLessEqual(delegated_ends[0], setup_end)
                self.assertEqual(result.errors, []); self.assertEqual(len(result.failures), 1)
                self.assertIn('bounded delegation original sentinel', result.failures[0][1])
                self.assertEqual([item[0] for item in entered], [phase])
                self.assertTrue(any(remaining > 1 for remaining in parent_timers), parent_timers)
                self.assertEqual(len(delegated_times), 1)
                self.assertLess(delegated_times[0], .5, 'original delegation outlived retained cleanup end')
                self.assertTrue(c.base.exists()); self.assertTrue(c.reservation['log'].is_file())
                self.assertFalse(c.temp.allowed)
                remaining, interval = signal.getitimer(signal.ITIMER_REAL)
                self.assertIs(signal.getsignal(signal.SIGALRM), previous)
                self.assertGreater(remaining, .2); self.assertLessEqual(remaining, c.previous_alarm[0])
                self.assertEqual(interval, .7)
                signal.setitimer(signal.ITIMER_REAL, 0)

    def test_actual_failure_capture_cannot_swallow_deadline_and_continue_io(self):
        class PrimaryCase(unittest.TestCase):
            def runTest(inner): inner.fail('actual failure capture original sentinel')
        inner = PrimaryCase(); c = self.make(inner); c.completed = False; c.work_failed = True
        self.stopped(c)
        snapshot, delegated_ends = c.snapshot_witness, []
        setup_end = c.cleanup_end
        def prepared_snapshot(phase):
            captured = snapshot(phase)
            if not delegated_ends:
                # Genuine prerequisite evidence precedes the delegated-I/O probe.
                # Choose .08s once, shortening existing owner and parent ends.
                end = min(c.cleanup_end, c.stopped_end, time.monotonic() + .08)
                delegated_ends.append(end)
                c.cleanup_end = c.stopped_end = end
            return captured
        controller_log = c.base / 'controller.log'; controller_log.write_bytes(b'original controller bytes')
        material_calls, later_io = [], []
        def material(_label):
            material_calls.append(signal.getitimer(signal.ITIMER_REAL)[0]); signal.pause()
        def runtime(_label): later_io.append(('runtime_snapshot', time.monotonic()))
        opened = Path.open
        def observed_open(path, *args, **kwargs):
            if path == controller_log: later_io.append(('controller.log', time.monotonic()))
            return opened(path, *args, **kwargs)
        result = unittest.TestResult(); before = time.monotonic()
        with self.no_runtime(), patch.object(c, 'capture_materials', side_effect=material), \
                patch.object(c, 'runtime_snapshot', side_effect=runtime), patch.object(Path, 'open', observed_open), \
                patch.object(c, 'snapshot_witness', side_effect=prepared_snapshot), \
                patch('sys.stdout', new=io.StringIO()): inner.run(result)
        self.assertEqual(len(delegated_ends), 1)
        self.assertLessEqual(delegated_ends[0], setup_end)
        self.assertEqual(result.errors, []); self.assertEqual(len(result.failures), 1)
        self.assertIn('actual failure capture original sentinel', result.failures[0][1])
        self.assertEqual(len(material_calls), 1); self.assertLess(material_calls[0], .2)
        self.assertLess(time.monotonic() - before, .5)
        self.assertEqual(later_io, [], 'actual parent continued evidence I/O after its retained deadline')
        self.assertTrue(c.base.exists()); self.assertTrue(c.reservation['log'].is_file())
        self.assertEqual(controller_log.read_bytes(), b'original controller bytes')
        self.assertFalse(c.temp.allowed); self.assertIsNotNone(c.preserve_reason)
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL)[0], 0)

    def test_nested_live_snapshot_cannot_downgrade_delegated_deadline(self):
        previous = lambda *_: None
        signal.signal(signal.SIGALRM, previous); signal.setitimer(signal.ITIMER_REAL, 1, .7)
        class PrimaryCase(unittest.TestCase):
            def runTest(inner): inner.fail('nested live snapshot original sentinel')
        inner = PrimaryCase(); c = self.make(inner); c.completed = False; c.work_failed = True
        self.stopped(c)
        snapshot, delegated_ends = c.snapshot_witness, []
        setup_end = c.cleanup_end
        def prepared_snapshot(phase):
            if not delegated_ends:
                # A slow prerequisite must not consume the later .08s probe.
                time.sleep(.12)
            captured = snapshot(phase)
            if not delegated_ends:
                # Complete the genuine prerequisite before starting the nested
                # blocking-I/O probe; shorten the existing ends exactly once.
                self.assertEqual(captured['status'], 'captured')
                end = min(c.cleanup_end, c.stopped_end, time.monotonic() + .08)
                delegated_ends.append(end)
                c.cleanup_end = c.stopped_end = end
            return captured
        controller_log = c.base / 'controller.log'; controller_log.write_bytes(b'original controller bytes')
        nested_reads, later_io = [], []
        read = c.read
        def nested_read(*args, **kwargs):
            if c.witnesses[-1]['phase'] == 'live':
                nested_reads.append(signal.getitimer(signal.ITIMER_REAL)[0]); signal.pause()
            return read(*args, **kwargs)
        def original_material(_label): later_io.append('original material')
        def runtime(_label): later_io.append('runtime_snapshot')
        opened = Path.open
        def observed_open(path, *args, **kwargs):
            if path == controller_log: later_io.append('controller.log')
            return opened(path, *args, **kwargs)
        result = unittest.TestResult(); before = time.monotonic()
        # Keep both the actual parent collector and WitnessBoundary's live wrapper.
        # Only its nested raw read blocks; later original I/O is independently guarded.
        with self.no_runtime(), patch.object(c, 'read', side_effect=nested_read), \
                patch.object(FeedbackBoundary, 'capture_materials', side_effect=original_material), \
                patch.object(c, 'runtime_snapshot', side_effect=runtime), patch.object(Path, 'open', observed_open), \
                patch.object(c, 'snapshot_witness', side_effect=prepared_snapshot), \
                patch('sys.stdout', new=io.StringIO()): inner.run(result)
        self.assertEqual(len(delegated_ends), 1)
        self.assertLessEqual(delegated_ends[0], setup_end)
        self.assertEqual(result.errors, []); self.assertEqual(len(result.failures), 1)
        self.assertIn('nested live snapshot original sentinel', result.failures[0][1])
        self.assertEqual(len(nested_reads), 1); self.assertLess(nested_reads[0], .2)
        self.assertLess(time.monotonic() - before, .5)
        self.assertEqual(later_io, [], 'nested snapshot swallowed abort and continued original evidence I/O')
        self.assertTrue(c.base.exists()); self.assertTrue(c.reservation['log'].is_file())
        self.assertEqual(controller_log.read_bytes(), b'original controller bytes')
        self.assertFalse(c.temp.allowed); self.assertIsNotNone(c.preserve_reason)
        remaining, interval = signal.getitimer(signal.ITIMER_REAL)
        self.assertIs(signal.getsignal(signal.SIGALRM), previous)
        self.assertGreater(remaining, .2); self.assertLessEqual(remaining, c.previous_alarm[0])
        self.assertEqual(interval, .7)
        signal.setitimer(signal.ITIMER_REAL, 0)

    def test_alarm_restoration_and_expired_allowance_do_not_allocate_new_time(self):
        c = self.make(); handler = lambda *_: None
        signal.signal(signal.SIGALRM, handler); signal.setitimer(signal.ITIMER_REAL, 1, .7)
        before = signal.getitimer(signal.ITIMER_REAL)[0]
        with c.bounded(time.monotonic() + .1): pass
        after, interval = signal.getitimer(signal.ITIMER_REAL)
        self.assertIs(signal.getsignal(signal.SIGALRM), handler); self.assertGreater(after, .5)
        self.assertLessEqual(after, before); self.assertEqual(interval, .7)
        signal.setitimer(signal.ITIMER_REAL, 0)
        self.stopped(c, -1)
        with patch.object(c, 'immutable') as write:
            self.assertEqual(c.snapshot_witness('stopped')['status'], 'error'); write.assert_not_called()
        self.assertTrue(c.base.exists())


class Disposition(Fixture):
    def test_exact_disposition_precedes_real_recovery_and_preserves_original_ledger(self):
        c = self.make(); self.stopped(c)
        with patch.dict(os.environ, {'CF_WORKFLOWS_STATE': str(c.namespace)}):
            with Ledger(c.workspace, 'witness-clock', 'https://github.com/fixture/one-leaf/pull/17') as ledger:
                ledger.deadline('original-clock', 60)
        original_files = {p.relative_to(c.namespace).as_posix(): p.read_bytes() for p in c.namespace.rglob('*')
                          if p.is_file() and p != c.reservation['log']}
        prefix = 'mounted/' + 'a' * 64 + '/'
        with self.assertRaisesRegex(recovery.RecoveryError, 'not retained'): recovery.audit(c.namespace, prefix=prefix)
        c.finalize_witness(); self.assertTrue(c.eligible, c.preserve_reason)
        recovery.audit(c.namespace, prefix=prefix)
        self.assertEqual(original_files, {p.relative_to(c.namespace).as_posix(): p.read_bytes()
                          for p in c.namespace.rglob('*') if p.is_file()})
        self.assertTrue(c.base.exists())  # disposition is not deletion or backup.

    def test_refused_foreign_duplicate_nonfinite_and_wrong_transcript_keep_original(self):
        for injury in ('refused', 'foreign', 'duplicate', 'nonfinite', 'sequence'):
            c = self.make(); self.stopped(c); path = c.reservation['log']; raw = path.read_bytes()
            if injury == 'refused': raw = raw.replace(b'"accepted":true', b'"accepted":false')
            elif injury == 'foreign': raw = raw.replace(b'ci-success-v1', b'ci-failure-v1')
            elif injury == 'duplicate': raw = raw.replace(b'{', b'{"accepted":true,', 1)
            elif injury == 'nonfinite': raw = raw.replace(b'"accepted":true', b'"accepted":NaN')
            else: raw += raw
            path.write_bytes(raw); c.finalize_witness()
            self.assertFalse(c.eligible, injury); self.assertEqual(path.read_bytes(), raw)

    def test_unknown_entry_and_post_unlink_failure_never_remove_application_state(self):
        for injury in ('unknown', 'rmdir', 'write'):
            c = self.make(); self.stopped(c); path = c.reservation['log']; original = path.read_bytes()
            marker = c.namespace / '.owned-by-cf-workflows-dk-pr-fix'; before = marker.read_bytes()
            if injury == 'unknown': (path.parent / 'unknown').write_bytes(b'keep me')
            context = patch('tests.ci_grant_witness.os.rmdir', side_effect=OSError('refused')) if injury == 'rmdir' else \
                      patch.object(c, 'immutable', side_effect=OSError('refused')) if injury == 'write' else patch.dict(os.environ, {})
            with context: c.finalize_witness()
            self.assertFalse(c.eligible); self.assertEqual(marker.read_bytes(), before); self.assertTrue(c.base.exists())
            if injury == 'rmdir':
                self.assertFalse(path.exists())
                self.assertTrue(any(Path(r['path']).read_bytes() == original for r in c.witnesses if r['status'] == 'captured'))
            else: self.assertTrue(path.exists())
