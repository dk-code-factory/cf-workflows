"""Original preparation entry deadlines with controlled clocks and read ports."""
import copy
import math
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import tests.dk_pr_fix  # Import path only; no installed workflow fixture.
from prfix import capture, ordinary_inputs, runtime_controls as rc

ROOT = Path('/unit/preparation-deadline')


def envelope():
    context = {'run_id': 'a' * 32, 'job_id': 'action', 'step_id': 'action',
        'iteration': 0, 'attempt_id': 'original-attempt', 'attempt': 1,
        'generation': 1, 'operation_key': 'original-prepare',
        'execution_fingerprint': 'b' * 64}
    owner = {'run_id': 'c' * 32, 'generation': 2}
    return {'protocol': 'action-v1', 'phase': 'execute', 'context': context,
        'runtime_owner': owner, 'input': {'operation': 'prepare', 'payload': {}},
        'task_state': {'socket': '/engine-task-state/rpc.sock', 'token': 'd' * 64},
        'caller_deadline': {'version': 1, 'clock': 'linux-clock-monotonic-v1',
            'end_ns': 100_800_000_000, 'scope': {'phase': 'execute',
                'context': {key: value for key, value in context.items()
                    if key != 'execution_fingerprint'}, 'runtime_owner': copy.deepcopy(owner)}}}


class RuntimeReadBoundary(BaseException):
    """A valid entry has reached its first external read."""


class PreparationDeadlineRules(unittest.TestCase):
    def setUp(self):
        self.clock = SimpleNamespace(monotonic=Mock(return_value=100),
            monotonic_ns=Mock(return_value=100_000_000_000))
        clock = patch.object(rc, 'time', self.clock)
        clock.start(); self.addCleanup(clock.stop)
        self.port = rc.RuntimeComponentPort.from_engine_envelope(envelope())
        query = patch.object(rc, '_rpc', side_effect=RuntimeReadBoundary)
        self.query = query.start(); self.addCleanup(query.stop)
        mounted = patch.object(ordinary_inputs.native_controls, '_files')
        self.mounted = mounted.start(); self.addCleanup(mounted.stop)

    def enter(self, *, port=None, timeout=2):
        return ordinary_inputs.preparation_original_main(self.port if port is None else port,
            {'instructions': 'original instructions'}, {'deadline': 999999},
            _actions_root=ROOT, _timeout=timeout)

    def test_expired_prepare_entry_refuses_before_runtime_or_mount_reads(self):
        # The carrier was valid when admitted; it can expire before entry.
        for now_ns in (100_800_000_000, 100_800_000_001):
            self.clock.monotonic.return_value = now_ns / 1_000_000_000
            self.clock.monotonic_ns.return_value = now_ns
            with self.subTest(now_ns=now_ns), self.assertRaises(rc.RuntimeUnavailable):
                self.enter()
        self.query.assert_not_called(); self.mounted.assert_not_called()
        self.assertIsNone(capture._READ_END.get())

    def test_prepare_first_read_keeps_original_end_when_clock_advances_or_scope_narrows(self):
        original_end = math.nextafter(100.8, -math.inf)
        for now, timeout, active_end, expected in (
                (100, 2, None, original_end),
                (100.5, 2, None, original_end),
                (100.5, .1, None, 100.6),
                (100.5, 2, 100.7, 100.7)):
            self.clock.monotonic.return_value = now
            self.clock.monotonic_ns.return_value = int(now * 1_000_000_000)
            token = capture._READ_END.set(active_end)
            try:
                with self.subTest(now=now, timeout=timeout, active_end=active_end), \
                        self.assertRaises(RuntimeReadBoundary):
                    self.enter(timeout=timeout)
                self.query.assert_called_with(self.port._descriptor,
                    {'operation': 'get_current_run'}, expected)
            finally:
                capture._READ_END.reset(token)
        self.mounted.assert_not_called()
        self.assertIsNone(capture._READ_END.get())

    def test_missing_original_end_and_invalid_local_timeout_refuse_before_first_read(self):
        value = envelope(); del value['caller_deadline']
        unbounded = rc.RuntimeComponentPort.from_engine_envelope(value)
        with self.assertRaises(rc.RuntimeUnavailable): self.enter(port=unbounded)
        for timeout in (0, -1, 6, True, float('nan')):
            with self.subTest(timeout=timeout), self.assertRaises(rc.RuntimeUnavailable):
                self.enter(timeout=timeout)
        self.query.assert_not_called(); self.mounted.assert_not_called()
