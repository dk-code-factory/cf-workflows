"""Caller-owned wait selection with scripted engine ports; no runtime credit."""
import copy
import os
import time
from concurrent.futures import CancelledError
from unittest.mock import patch

from test_admission import Fixture
import test_installed_workflows as fixture
from cf_workflows import admission, installed_workflows, runtime_package


class WorkflowWait(Fixture):
    def setUp(self):
        super().setUp()
        self.install = runtime_package.stage(self.base / 'installed')
        self.state, self.retained = self.base / 'state', self.base / 'retained'
        environment = patch.dict(os.environ, {'XDG_STATE_HOME': str(self.state)})
        environment.start()
        self.addCleanup(environment.stop)
        (self.repo / 'agents.yml').write_text('agent-runtime: selected\n')
        self.deployment['agents'] = {'selected': {'provider': admission.CODEX_PROVIDER, 'sandbox': 'read-only'}}
        self.engine = fixture.Engine(self)
        identity = self.engine.package_identity(root=self.install)
        self.context = {'version': 1, 'skill': installed_workflows.ENTRY, 'scope': {
            'version': 1, 'skill': installed_workflows.ENTRY, 'request_id': 'original',
            'workspace': str(self.repo), 'original_root': str(self.install),
            'original_digest': identity['digest'], 'host_digest': identity['host_digest'], 'request_digest': '6' * 64},
            'request': {'inputs': {'schema_version': 1, 'kind': 'cf-workflows-admission',
                'request': self.request, 'deployment': self.deployment, 'configuration': None, 'phase': 'run'}}}
        self.context.update(package_digest=identity['digest'], host_digest=identity['host_digest'])
        self.end = time.clock_gettime_ns(time.CLOCK_MONOTONIC) + 30_000_000_000
        self.context['caller_deadline'] = {'version': 1, 'clock': 'linux-clock-monotonic-v1',
            'end_ns': self.end, 'scope': copy.deepcopy(self.context['scope'])}
        # These controls explicitly exercise the private wait implementation.
        # Public admission/reconciliation separately qualify one-shot reads.
        self.assertEqual(self.dispatch()['status'], 'complete')
        self.engine.calls.clear()
        self.engine.calls['start'] = 1

    def dispatch(self):
        # Exercise the existing internal wait path through the real entry's
        # error/journal boundary; public requests themselves select _once=True.
        observe = installed_workflows._PublicWorkflowTransport.observe
        def explicit_internal_wait(port, workflow, run, *, _once=False):
            return observe(port, workflow, run)
        with patch.object(installed_workflows._PublicWorkflowTransport, 'observe', explicit_internal_wait):
            return fixture.FeedbackRead.dispatch(self)

    def test_wait_uses_only_the_original_workflow_and_run_then_reads_result(self):
        calls = []
        def wait(**kwargs):
            calls.append(copy.deepcopy(kwargs))
            return self.engine.workflow_status(**kwargs)
        with patch.object(self.engine, 'wait_workflow_status', wait, create=True):
            result = self.dispatch()
        self.assertEqual(result['status'], 'complete', result)
        self.assertEqual(calls, [{'workflow': self.engine.started[0], 'run_id': '5' * 32}])
        self.assertEqual(self.engine.calls['start'], 1)
        self.assertEqual(self.engine.calls['result'], 1)

    def test_historical_bridge_without_wait_preserves_status_observation(self):
        self.assertFalse(hasattr(self.engine, 'wait_workflow_status'))
        result = self.dispatch()
        self.assertEqual(result['status'], 'complete', result)
        self.assertEqual(self.engine.calls['status'], 1)  # scripted result builder; no separate status RPC
        self.assertEqual(self.engine.calls['start'], 1)

    def test_failed_wait_preserves_original_attempt_for_lookup_without_new_start(self):
        def expired(**kwargs):
            raise TimeoutError('original caller expired while waiting')
        with patch.object(self.engine, 'wait_workflow_status', expired, create=True):
            first = self.dispatch()
        self.assertIn(first['status'], ('blocked', 'rejected'), first)
        self.assertEqual(self.engine.calls['start'], 1)
        self.assertEqual(self.engine.calls['result'], 0)
        self.assertEqual(self.dispatch()['status'], 'complete')
        self.assertEqual(self.engine.calls['start'], 1)
        self.assertGreaterEqual(self.engine.calls['lookup'], 1)

    def test_wait_observation_cannot_replace_the_original_identity_or_run(self):
        for field in ('run', 'identity'):
            with self.subTest(field=field):
                def changed(**kwargs):
                    value = self.engine.workflow_status(**kwargs)
                    if field == 'run':
                        value['workflow']['run_id'] = '9' * 32
                    else:
                        value['plan_identity'] = '9' * 64
                    return value
                with patch.object(self.engine, 'wait_workflow_status', changed, create=True):
                    result = self.dispatch()
                self.assertIn(result['status'], ('blocked', 'rejected'), result)
                self.assertEqual(self.engine.calls['start'], 1)
                self.assertEqual(self.engine.calls['result'], 0)

    def test_intermediate_changes_wait_until_terminal_then_read_result_independently(self):
        calls = []
        def wait(**kwargs):
            calls.append(copy.deepcopy(kwargs))
            self.engine.status = 'running' if len(calls) < 3 else 'succeeded'
            self.assertEqual(self.engine.calls['result'], 0)
            self.assertEqual(self.context['caller_deadline']['end_ns'], self.end)
            return self.engine.workflow_status(**kwargs)
        with patch.object(self.engine, 'wait_workflow_status', wait, create=True):
            result = self.dispatch()
        self.assertEqual(result['status'], 'complete', result)
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(call == calls[0] for call in calls))
        self.assertEqual(self.engine.calls['gates'], 2)
        self.assertEqual(self.engine.calls['result'], 1)
        self.assertEqual(self.engine.calls['start'], 1)

    def test_pending_input_returns_promptly_and_keeps_final_result_and_gate_checks(self):
        self.engine.status, self.engine.ready = 'running', False
        original = self.engine.read_workflow_gates
        calls = []
        def wait(**kwargs):
            calls.append(kwargs)
            return self.engine.workflow_status(**kwargs)
        def gates(**kwargs):
            result = original(**kwargs)
            result['gates'] = [{'state': 'pending', 'id': 'original-gate'}]
            return result
        with patch.object(self.engine, 'wait_workflow_status', wait, create=True), \
                patch.object(self.engine, 'read_workflow_gates', gates):
            result = self.dispatch()
        self.assertEqual(result['status'], 'waiting', result)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.engine.calls['gates'], 2)
        self.assertEqual(self.engine.calls['result'], 1)
        self.assertEqual(result['gates']['gates'][0]['id'], 'original-gate')

    def test_quiescent_root_does_not_wait_for_another_change(self):
        for state in ('waiting', 'interrupted', 'needs_attention'):
            with self.subTest(state=state):
                self.engine.status, self.engine.ready = state, False
                with patch.object(self.engine, 'wait_workflow_status',
                                  side_effect=self.engine.workflow_status, create=True) as wait:
                    result = self.dispatch()
                self.assertEqual(result['status'], 'waiting', result)
                self.assertEqual(wait.call_count, 1)
        self.assertEqual(self.engine.calls['start'], 1)

    def test_unchanged_wait_expires_at_same_original_end_without_result_or_restart(self):
        calls = []
        now = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
        self.context['caller_deadline']['end_ns'] = now + 100
        def wait(**kwargs):
            calls.append(kwargs)
            self.engine.status, self.engine.ready = 'running', False
            return self.engine.workflow_status(**kwargs)
        with patch.object(self.engine, 'wait_workflow_status', wait, create=True), \
                patch('cf_workflows.installed_sessions.time.clock_gettime_ns', side_effect=[now, now, now + 101]):
            result = self.dispatch()
        self.assertIn(result['status'], ('blocked', 'rejected'), result)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.engine.calls['result'], 0)
        self.assertEqual(self.engine.calls['start'], 1)
        self.engine.status, self.engine.ready = 'succeeded', True
        self.context['caller_deadline']['end_ns'] = self.end
        self.assertEqual(self.dispatch()['status'], 'complete')
        self.assertEqual(self.engine.calls['start'], 1)

    def test_later_foreign_status_or_gate_refuses_before_result(self):
        for injury in ('status', 'gate'):
            with self.subTest(injury=injury):
                self.engine.status, self.engine.ready = 'running', False
                count = [0]
                def wait(**kwargs):
                    count[0] += 1
                    value = self.engine.workflow_status(**kwargs)
                    if injury == 'status' and count[0] == 2:
                        value['workflow']['run_id'] = '9' * 32
                    return value
                original = self.engine.read_workflow_gates
                def gates(**kwargs):
                    value = original(**kwargs)
                    if injury == 'gate': value['plan_identity'] = '9' * 64
                    return value
                with patch.object(self.engine, 'wait_workflow_status', wait, create=True), \
                        patch.object(self.engine, 'read_workflow_gates', gates):
                    result = self.dispatch()
                self.assertIn(result['status'], ('blocked', 'rejected'), result)
                self.assertEqual(self.engine.calls['result'], 0)
        self.assertEqual(self.engine.calls['start'], 1)

    def test_changed_end_or_cancellation_does_not_receive_another_wait(self):
        calls = []
        def wait(**kwargs):
            calls.append(kwargs)
            self.engine.status, self.engine.ready = 'running', False
            return self.engine.workflow_status(**kwargs)
        with patch.object(self.engine, 'wait_workflow_status', wait, create=True), \
                patch.object(installed_workflows._PublicWorkflowTransport, 'caller_end_ns',
                             side_effect=[self.end, self.end, self.end + 1]):
            result = self.dispatch()
        self.assertIn(result['status'], ('blocked', 'rejected'), result)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.engine.calls['result'], 0)
        self.assertEqual(self.engine.calls['start'], 1)

    def test_cancelled_changed_wait_preserves_original_for_later_lookup(self):
        count = [0]
        def wait(**kwargs):
            count[0] += 1
            if count[0] == 2:
                raise CancelledError('same original caller cancelled')
            self.engine.status, self.engine.ready = 'running', False
            return self.engine.workflow_status(**kwargs)
        with patch.object(self.engine, 'wait_workflow_status', wait, create=True):
            with self.assertRaises(CancelledError):
                self.dispatch()
        self.assertEqual(count[0], 2)
        self.assertEqual(self.engine.calls['result'], 0)
        self.engine.status, self.engine.ready = 'succeeded', True
        self.assertEqual(self.dispatch()['status'], 'complete')
        self.assertEqual(self.engine.calls['start'], 1)

    def test_terminal_wait_does_not_replace_independent_result_validation(self):
        self.engine.mutate = lambda value: value.update(plan_identity='9' * 64)
        with patch.object(self.engine, 'wait_workflow_status',
                          side_effect=self.engine.workflow_status, create=True):
            result = self.dispatch()
        self.assertIn(result['status'], ('blocked', 'rejected'), result)
        self.assertEqual(self.engine.calls['result'], 1)
        self.assertEqual(self.engine.calls['start'], 1)

    def test_consumed_gate_history_does_not_end_active_wait(self):
        original = self.engine.read_workflow_gates
        count = [0]
        def wait(**kwargs):
            count[0] += 1
            self.engine.status = 'running' if count[0] == 1 else 'succeeded'
            return self.engine.workflow_status(**kwargs)
        def gates(**kwargs):
            value = original(**kwargs)
            value['gates'] = [{'state': 'consumed'}]
            return value
        with patch.object(self.engine, 'wait_workflow_status', wait, create=True), \
                patch.object(self.engine, 'read_workflow_gates', gates):
            result = self.dispatch()
        self.assertEqual(result['status'], 'complete', result)
        self.assertEqual(count[0], 2)
        self.assertEqual(self.engine.calls['result'], 1)
