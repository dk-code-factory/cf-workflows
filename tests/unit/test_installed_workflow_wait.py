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
