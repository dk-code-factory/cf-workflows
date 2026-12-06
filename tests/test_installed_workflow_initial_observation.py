"""Actual public admission with scripted typed ports; no runtime qualification."""
import copy
import os
import time
from concurrent.futures import CancelledError
from unittest.mock import patch

from tests import test_installed_workflows as fixture
from test_admission import Fixture
from cf_workflows import admission, derived_package, installed_issue_alternatives, installed_workflows, runtime_package


def _pending(case, status='running'):
    case.engine.status, case.engine.ready = status, False


class FirstObservation(Fixture):
    def setUp(self):
        super().setUp()
        self.install = runtime_package.stage(self.base / 'installed')
        self.state, self.retained = self.base / 'state', self.base / 'retained'
        environment = patch.dict(os.environ, {'XDG_STATE_HOME': str(self.state)})
        environment.start(); self.addCleanup(environment.stop)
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
        self.context['caller_deadline'] = {'version': 1, 'clock': 'linux-clock-monotonic-v1',
            'end_ns': time.clock_gettime_ns(time.CLOCK_MONOTONIC) + 30_000_000_000,
            'scope': copy.deepcopy(self.context['scope'])}

    def dispatch(self):
        return fixture.FeedbackRead.dispatch(self)
    def test_new_root_and_discarded_response_lookup_return_pending_for_same_original(self):
        _pending(self)
        with patch.object(self.engine, 'wait_workflow_status', side_effect=AssertionError('new admission cannot wait'),
                          create=True):
            first = self.dispatch()
        self.assertEqual(first['status'], 'waiting', first)
        self.assertEqual(first['run_id'], '5' * 32)
        self.assertEqual(self.engine.calls['result'], 1)
        self.assertEqual(self.engine.calls['gates'], 1)
        original = copy.deepcopy(self.engine.started[0])
        with patch.object(self.engine, 'wait_workflow_status', side_effect=AssertionError('public lookup cannot wait'),
                          create=True):
            second = self.dispatch()
        self.assertEqual(second['status'], 'waiting', second)
        self.assertEqual(second['run_id'], first['run_id'])
        self.assertEqual(self.engine.calls['result'], 2)
        self.assertEqual(self.engine.calls['gates'], 2)
        self.engine.status, self.engine.ready = 'succeeded', True
        with patch.object(self.engine, 'wait_workflow_status', side_effect=AssertionError('terminal lookup cannot wait'),
                          create=True):
            terminal = self.dispatch()
        self.assertEqual(terminal['status'], 'complete', terminal)
        self.assertEqual(self.engine.started, [original])
        self.assertEqual(self.engine.calls['start'], 1)

    def test_terminal_once_observation_still_reads_independent_result(self):
        self.engine.mutate = lambda value: value.update(plan_identity='9' * 64)
        with patch.object(self.engine, 'wait_workflow_status', side_effect=AssertionError('no initial wait'),
                          create=True):
            result = self.dispatch()
        self.assertIn(result['status'], ('blocked', 'rejected'), result)
        self.assertEqual(self.engine.calls['result'], 1)
        self.assertEqual(self.engine.calls['start'], 1)

    def test_first_status_or_final_gate_identity_refusal_never_becomes_pending(self):
        _pending(self)
        # The result authenticates the lifecycle projection before outputs or gates.
        original = self.engine.read_workflow_result
        def foreign(**kw):
            value = original(**kw); value['workflow']['run_id'] = '9' * 32
            return value
        with patch.object(self.engine, 'read_workflow_result', side_effect=foreign):
            result = self.dispatch()
        self.assertIn(result['status'], ('blocked', 'rejected'), result)
        self.assertEqual(self.engine.calls['result'], 1)
        self.assertEqual(self.engine.calls['start'], 1)

    def test_once_final_gate_identity_refuses_after_independent_result(self):
        _pending(self)
        original = self.engine.read_workflow_gates
        def foreign(**kw):
            value = original(**kw); value['plan_identity'] = '9' * 64
            return value
        with patch.object(self.engine, 'read_workflow_gates', side_effect=foreign):
            result = self.dispatch()
        self.assertIn(result['status'], ('blocked', 'rejected'), result)
        self.assertEqual(self.engine.calls['result'], 1)
        self.assertEqual(self.engine.calls['start'], 1)

    def test_lost_admission_ack_preserves_attempted_original_and_lookup_never_starts(self):
        self.engine.raise_start = True
        first = self.dispatch()
        self.assertEqual(first['status'], 'waiting', first)
        self.assertTrue(first['uncertain'])
        self.assertEqual(self.engine.calls['status'], 0)
        self.assertEqual(self.engine.calls['result'], 0)
        self.engine.raise_start = False
        _pending(self)
        with patch.object(self.engine, 'wait_workflow_status', side_effect=AssertionError('uncertain original cannot wait'),
                          create=True):
            second = self.dispatch()
        self.assertEqual(second['status'], 'waiting', second)
        self.assertEqual(second['run_id'], '5' * 32)
        self.assertEqual(self.engine.calls['result'], 1)
        self.assertEqual(self.engine.calls['gates'], 1)
        self.assertEqual(self.engine.calls['start'], 1)
        saved, = (self.retained / 'workflows').glob('*.json')
        self.assertTrue(derived_package.read(saved)['attempted'])

    def test_once_cancellation_propagates_and_leaves_one_original_attempt(self):
        def canceled(**kw):
            self.engine.calls['result'] += 1
            raise CancelledError('original cancelled')
        with patch.object(self.engine, 'read_workflow_result', side_effect=canceled):
            with self.assertRaises(CancelledError): self.dispatch()
        self.assertEqual(self.engine.calls['result'], 1)
        self.assertEqual(self.engine.calls['start'], 1)
        self.assertEqual(self.dispatch()['status'], 'complete')
        self.assertEqual(self.engine.calls['start'], 1)

    def test_reconciled_pending_lookup_rejects_foreign_status_result_and_gate(self):
        _pending(self); self.assertEqual(self.dispatch()['status'], 'waiting')
        for method, mutate in (
            ('read_workflow_result', lambda value:value['workflow'].update(run_id='9'*32)),
            ('read_workflow_result', lambda value:value.update(plan_identity='9'*64)),
            ('read_workflow_gates', lambda value:value.update(plan_identity='9'*64))):
            with self.subTest(method=method):
                original=getattr(self.engine, method)
                def foreign(**kw):
                    value=original(**kw); mutate(value); return value
                with patch.object(self.engine,method,side_effect=foreign):
                    result=self.dispatch()
                self.assertIn(result['status'], ('blocked','rejected'),result)
        self.assertEqual(self.engine.calls['start'],1)

    def test_reconciliation_cancellation_and_expired_end_never_become_pending(self):
        _pending(self); self.assertEqual(self.dispatch()['status'], 'waiting')
        with patch.object(self.engine,'read_workflow_result',side_effect=CancelledError('original canceled')):
            with self.assertRaises(CancelledError): self.dispatch()
        self.context['caller_deadline']['end_ns']=1
        result=self.dispatch()
        self.assertIn(result['status'],('blocked','rejected'),result)
        self.assertEqual(self.engine.calls['start'],1)

    def test_absent_reconciliation_stays_uncertain_without_second_start_or_status(self):
        _pending(self); self.assertEqual(self.dispatch()['status'], 'waiting')
        self.engine.found=False
        before=dict(self.engine.calls)
        result=self.dispatch()
        self.assertEqual(result,dict(status='waiting',phase='reconciliation',uncertain=True))
        for key in ('status','result','gates','start'):self.assertEqual(self.engine.calls[key],before[key])

    def test_both_observation_overrides_preserve_once_checks_and_refusals(self):
        workflow, run = {'original': True}, {'original': 'run'}
        # These actual override methods must forward the internal choice while
        # retaining their distinct output proof/disposal responsibilities.
        draft = installed_workflows.RepositoryDraftingTransport.__new__(installed_workflows.RepositoryDraftingTransport)
        issue = installed_issue_alternatives.IssueAlternativesTransport.__new__(
            installed_issue_alternatives.IssueAlternativesTransport)
        calls = []
        def checked(port, got_workflow, got_run, *, _once=False):
            calls.append((port, got_workflow, got_run, _once))
            return {'status': 'waiting'}
        with patch.object(installed_workflows._PublicWorkflowTransport, 'observe', checked):
            self.assertEqual(draft.observe(workflow, run, _once=True), {'status': 'waiting'})
            self.assertIs(draft._repository_workflow, workflow)
            self.assertEqual(issue.observe(workflow, run, _once=True)['disposal']['status'], 'held')
        self.assertTrue(all(call[3] for call in calls))
        for port in (draft, issue):
            with patch.object(installed_workflows._PublicWorkflowTransport, 'observe',
                              side_effect=ValueError('original source refused')):
                with self.assertRaisesRegex(ValueError, 'original source refused'):
                    port.observe(workflow, run, _once=True)
