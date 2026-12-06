"""Closed scripted wire controls; no engine, runtime, provider or Git execution."""
import copy
from concurrent.futures import CancelledError
import hashlib
import unittest
from unittest.mock import Mock

from cf_workflows import admission, installed_workflow_state, installed_workflows


COMMON = ('version', 'workflow', 'plan_identity', 'terminal', 'succeeded')


class Wire:
    def __init__(self, port, workflow):
        self.port, self.workflow = port, workflow
        self.calls = []
        self.state, self.ready, self.found = 'succeeded', True, True
        self.mutate = self.mutate_gate = None
        self.error = None

    def common(self):
        scope = self.port.context['scope']
        return {'version': 1, 'workflow': {'version': 1, 'run_id': '5' * 32,
            'status': self.state, 'package': copy.deepcopy(self.port.identity),
            'provenance': {'version': 1, 'request_id': scope['request_id'],
                'request_digest': scope['request_digest'],
                'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
                'source_digest': scope['original_digest'], 'host_digest': scope['host_digest'],
                'skill': scope['skill'], 'purpose': 'workflow'}},
            'plan_identity': self.workflow['expected_identity'],
            'terminal': self.state in ('succeeded', 'failed', 'canceled', 'skipped'),
            'succeeded': self.state == 'succeeded'}

    def lookup_workflow(self, *, workflow):
        self.calls.append(('lookup', copy.deepcopy(workflow)))
        return {'found': True, 'retained': self.common()['workflow']} if self.found else {'found': False}

    def workflow_status(self, **kwargs):
        self.calls.append(('status', copy.deepcopy(kwargs)))
        raise AssertionError('a separate immediate status RPC duplicates the authenticated result')

    def read_workflow_result(self, *, workflow, run_id):
        self.calls.append(('result', {'workflow': copy.deepcopy(workflow), 'run_id': run_id}))
        if self.error is not None:
            raise self.error
        value = {**self.common(), 'ready': self.ready}
        if self.ready:
            value['outputs'] = {'complete': True, 'provisional': False}
        if self.mutate:
            self.mutate(value)
        return value

    def read_workflow_gates(self, *, workflow, run_id):
        self.calls.append(('gates', {'workflow': copy.deepcopy(workflow), 'run_id': run_id}))
        value = {'version': 1, 'session': self.common()['workflow'],
                 'plan_identity': workflow['expected_identity'], 'gates': []}
        if self.mutate_gate:
            self.mutate_gate(value)
        return value


class ResultObservation(unittest.TestCase):
    def port(self):
        port = object.__new__(installed_workflows.FeedbackReadTransport)
        port.contract = installed_workflow_state.contract(installed_workflows.ENTRY)
        port.context = {'scope': {'skill': installed_workflows.ENTRY, 'request_id': 'original',
            'request_digest': '1' * 64, 'workspace': '/original/workspace',
            'original_digest': '2' * 64, 'host_digest': '3' * 64}}
        port.identity = {'name': 'cf-workflows', 'version': 'test', 'engine_version': 'test',
            'skill': installed_workflows.ENTRY, 'workflow': installed_workflows.WORKFLOW,
            'digest': '4' * 64, 'host_digest': '3' * 64}
        port._caller_deadline = None
        workflow = {'expected_identity': '6' * 64}
        wire = Wire(port, workflow)
        port.engine = wire
        return port, wire, workflow

    def test_immediate_result_supplies_same_checked_status_without_extra_rpc(self):
        port, wire, workflow = self.port()
        result = port.observe(workflow, wire.common()['workflow'], _once=True)
        self.assertEqual([name for name, _ in wire.calls], ['result'])
        self.assertEqual(result['status'], 'complete')
        self.assertEqual(result['engine_status'], {key: result['workflow_result'][key] for key in COMMON})
        self.assertEqual(wire.calls[0][1], {'workflow': workflow, 'run_id': '5' * 32})

    def test_lookup_is_original_lookup_then_one_result_and_unknown_never_observes(self):
        port, wire, workflow = self.port()
        self.assertEqual(port.lookup(workflow)['status'], 'complete')
        self.assertEqual([name for name, _ in wire.calls], ['lookup', 'result'])
        wire.calls.clear(); wire.found = False
        self.assertEqual(port.lookup(workflow), {'status': 'waiting', 'phase': 'reconciliation', 'uncertain': True})
        self.assertEqual([name for name, _ in wire.calls], ['lookup'])

    def test_immediate_nonterminal_and_unreadable_terminal_states_keep_fresh_gates(self):
        for state in ('queued', 'running', 'waiting', 'interrupted', 'needs_attention',
                      'succeeded', 'failed', 'canceled', 'skipped'):
            with self.subTest(state=state):
                port, wire, workflow = self.port(); wire.state, wire.ready = state, False
                result = port.observe(workflow, wire.common()['workflow'], _once=True)
                terminal = state in ('succeeded', 'failed', 'canceled', 'skipped')
                self.assertEqual(result['status'], 'blocked' if terminal else 'waiting')
                self.assertEqual([name for name, _ in wire.calls], ['result'] if terminal else ['result', 'gates'])
                self.assertEqual(result['engine_status'], {key: result['workflow_result'][key] for key in COMMON})
                self.assertNotIn('outputs', result['workflow_result'])

    def test_common_result_field_injuries_refuse_before_application_or_gate_reads(self):
        mutations = {
            'version': lambda v: v.update(version=True),
            'missing': lambda v: v.pop('terminal'),
            'extra': lambda v: v.update(extra='untrusted'),
            'plan': lambda v: v.update(plan_identity='9' * 64),
            'run': lambda v: v['workflow'].update(run_id='9' * 32),
            'package': lambda v: v['workflow']['package'].update(digest='9' * 64),
            'provenance': lambda v: v['workflow']['provenance'].update(request_id='foreign'),
            'projection_version': lambda v: v['workflow'].update(version=True),
            'terminal': lambda v: v.update(terminal=False),
            'succeeded': lambda v: v.update(succeeded=False),
            'ready_type': lambda v: v.update(ready=1),
            'unreadable_outputs': lambda v: v.update(ready=False),
        }
        for name, mutate in mutations.items():
            with self.subTest(injury=name):
                port, wire, workflow = self.port(); wire.mutate = mutate
                port._outputs = Mock(side_effect=AssertionError('invalid wire reached application output'))
                with self.assertRaises(admission.AdmissionError):
                    port.observe(workflow, wire.common()['workflow'], _once=True)
                self.assertEqual([event for event, _ in wire.calls], ['result'])
                port._outputs.assert_not_called()

    def test_result_errors_cancellation_and_timeout_have_no_fallback_or_partial_response(self):
        for error in (OSError('read failed'), TimeoutError('same caller expired'), CancelledError('canceled')):
            with self.subTest(error=type(error).__name__):
                port, wire, workflow = self.port(); wire.error = error
                with self.assertRaises(type(error)) as caught:
                    port.observe(workflow, wire.common()['workflow'], _once=True)
                self.assertIs(caught.exception, error)
                self.assertEqual([event for event, _ in wire.calls], ['result'])

    def test_existing_once_end_precedes_result_and_no_end_mints_nothing(self):
        port, wire, workflow = self.port()
        port._caller_deadline = object()
        port.caller_end_ns = Mock(side_effect=TimeoutError('original end expired'))
        with self.assertRaises(TimeoutError):
            port.observe(workflow, wire.common()['workflow'], _once=True)
        self.assertEqual(wire.calls, [])
        port._caller_deadline = None
        self.assertEqual(port.observe(workflow, wire.common()['workflow'], _once=True)['status'], 'complete')
        port.caller_end_ns.assert_called_once_with()

    def test_status_projection_is_detached_and_does_not_expose_result_only_fields(self):
        port, wire, workflow = self.port()
        result = port.observe(workflow, wire.common()['workflow'], _once=True)
        status = copy.deepcopy(result['engine_status'])
        self.assertEqual(set(status), set(COMMON))
        result['workflow_result']['workflow']['package']['digest'] = 'mutated'
        self.assertEqual(result['engine_status'], status)

    def test_callable_wait_retains_wait_then_independent_result_and_original_end(self):
        port, wire, workflow = self.port(); port.caller_end_ns = Mock(return_value=123)
        def wait(**kwargs):
            wire.calls.append(('wait', copy.deepcopy(kwargs)))
            return wire.common()
        wire.wait_workflow_status = wait
        result = port.observe(workflow, wire.common()['workflow'])
        self.assertEqual(result['status'], 'complete')
        self.assertEqual([name for name, _ in wire.calls], ['wait', 'result'])
        self.assertEqual(port.caller_end_ns.call_count, 2)
        wire.calls.clear()
        self.assertEqual(port.observe(workflow, wire.common()['workflow'], _once=True)['status'], 'complete')
        self.assertEqual([name for name, _ in wire.calls], ['result'])

    def test_wait_errors_or_foreign_observations_still_precede_result(self):
        for kind in ('error', 'foreign'):
            with self.subTest(kind=kind):
                port, wire, workflow = self.port(); port.caller_end_ns = Mock(return_value=123)
                def wait(**kwargs):
                    wire.calls.append(('wait', kwargs))
                    if kind == 'error': raise TimeoutError('same original end')
                    value = wire.common(); value['workflow']['run_id'] = '9' * 32
                    return value
                wire.wait_workflow_status = wait
                with self.assertRaises(TimeoutError if kind == 'error' else admission.AdmissionError):
                    port.observe(workflow, wire.common()['workflow'])
                self.assertEqual([name for name, _ in wire.calls], ['wait'])

    def test_gate_and_application_output_checks_are_not_replaced_by_status_projection(self):
        port, wire, workflow = self.port(); wire.ready = False; wire.state = 'running'
        wire.mutate_gate = lambda v: v.update(plan_identity='9' * 64)
        with self.assertRaises(admission.AdmissionError):
            port.observe(workflow, wire.common()['workflow'], _once=True)
        self.assertEqual([name for name, _ in wire.calls], ['result', 'gates'])
        port, wire, workflow = self.port()
        wire.mutate = lambda v: v['outputs'].update(complete=True, provisional=True)
        with self.assertRaises(admission.AdmissionError):
            port.observe(workflow, wire.common()['workflow'], _once=True)
        self.assertEqual([name for name, _ in wire.calls], ['result'])
