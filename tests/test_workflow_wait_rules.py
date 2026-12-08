"""Workflow wait decisions use real observers and literal engine result ports."""
import copy
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission
from tests.test_installed_workflow_rules import projection, result, transport

WORKFLOW = {'expected_identity': '9' * 64}
RUN_ID = 'b' * 32


def status(port, state):
    value = result(port, state, ready=False)
    value.pop('ready')
    return value


def waiting_port(states, *, gate_states=(), final='succeeded', ready=True, wait=True):
    port = transport()
    port.context.update(package_digest=port.context['scope']['original_digest'],
                        host_digest=port.context['scope']['host_digest'])
    port._caller_deadline = {'version': 1, 'clock': 'linux-clock-monotonic-v1', 'end_ns': 1000,
                            'scope': copy.deepcopy(port.context['scope'])}
    methods = ['read_workflow_result', 'read_workflow_gates'] + (['wait_workflow_status'] if wait else [])
    port.engine = Mock(spec=methods)
    if wait:
        port.engine.wait_workflow_status.side_effect = [status(port, state) for state in states]
    port.engine.read_workflow_result.return_value = result(port, final, ready=ready)
    port.engine.read_workflow_gates.return_value = {'version': 1, 'session': projection(port, 'running'),
        'plan_identity': WORKFLOW['expected_identity'], 'gates': [{'state': state} for state in gate_states]}
    return port


def observe(port):
    return port.observe(copy.deepcopy(WORKFLOW), projection(port, 'running'))


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('workflow wait rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        clock = patch('cf_workflows.installed_sessions.time.clock_gettime_ns', return_value=0)
        clock.start()
        self.addCleanup(clock.stop)


class BridgeRules(IsolatedRules):
    def test_bridge_without_wait_uses_the_independent_result_as_status(self):
        port = waiting_port([], wait=False)
        response = observe(port)
        self.assertEqual(response['status'], 'complete')
        self.assertEqual(response['engine_status'], status(port, 'succeeded'))
        port.engine.read_workflow_result.assert_called_once_with(workflow=WORKFLOW, run_id=RUN_ID)
        port.engine.read_workflow_gates.assert_not_called()

    def test_intermediate_changes_and_consumed_history_keep_waiting_for_original_terminal(self):
        for gates in ([], ['consumed'], ['accepted', 'canceled', 'replaced']):
            port = waiting_port(['running', 'running', 'succeeded'], gate_states=gates)
            def read_result(**kwargs):
                self.assertEqual(port.engine.wait_workflow_status.call_count, 3)
                return result(port)
            port.engine.read_workflow_result.side_effect = read_result
            with self.subTest(gates=gates):
                self.assertEqual(observe(port)['status'], 'complete')
                self.assertEqual(port.engine.wait_workflow_status.call_count, 3)
                self.assertEqual(port.engine.read_workflow_gates.call_count, 2)
                self.assertTrue(all(call.kwargs == {'workflow': WORKFLOW, 'run_id': RUN_ID}
                                    for call in port.engine.wait_workflow_status.call_args_list))
                port.engine.read_workflow_result.assert_called_once_with(workflow=WORKFLOW, run_id=RUN_ID)
                self.assertEqual(port._caller_deadline['end_ns'], 1000)

    def test_pending_input_and_quiescent_roots_return_after_one_observation(self):
        for state, gates, gate_calls in (('running', ['pending'], 2), ('waiting', [], 1),
                                        ('interrupted', [], 1), ('needs_attention', [], 1)):
            port = waiting_port([state], gate_states=gates, final=state, ready=False)
            with self.subTest(state=state):
                response = observe(port)
                self.assertEqual(response['status'], 'waiting')
                self.assertEqual(response['gates']['gates'], [{'state': value} for value in gates])
                self.assertEqual(port.engine.wait_workflow_status.call_count, 1)
                self.assertEqual(port.engine.read_workflow_gates.call_count, gate_calls)
                port.engine.read_workflow_result.assert_called_once_with(workflow=WORKFLOW, run_id=RUN_ID)


class BindingRules(IsolatedRules):
    def test_foreign_first_or_later_status_and_gate_binding_refuse_before_result(self):
        for injury in ('first-run', 'first-plan', 'later-run', 'gate-plan', 'gate-run', 'gate-state'):
            port = waiting_port(['running', 'succeeded'])
            observations = [status(port, 'running'), status(port, 'succeeded')]
            if injury in ('first-run', 'later-run'):
                position = 1 if injury == 'later-run' else 0
                observations[position]['workflow']['run_id'] = '8' * 32
            elif injury == 'first-plan':
                observations[0]['plan_identity'] = '8' * 64
            elif injury == 'gate-plan':
                port.engine.read_workflow_gates.return_value['plan_identity'] = '8' * 64
            elif injury == 'gate-run':
                port.engine.read_workflow_gates.return_value['session']['run_id'] = '8' * 32
            else:
                port.engine.read_workflow_gates.return_value['gates'] = [{'state': 'foreign'}]
            port.engine.wait_workflow_status.side_effect = observations
            with self.subTest(injury=injury), self.assertRaises(admission.AdmissionError):
                observe(port)
            port.engine.read_workflow_result.assert_not_called()

    def test_terminal_wait_does_not_replace_independent_result_validation(self):
        port = waiting_port(['succeeded'])
        port.engine.read_workflow_result.return_value['plan_identity'] = '8' * 64
        with self.assertRaises(admission.AdmissionError):
            observe(port)
        self.assertEqual(port.engine.wait_workflow_status.call_count, 1)
        self.assertEqual(port.engine.read_workflow_result.call_count, 1)


class DeadlineRules(IsolatedRules):
    def test_original_end_cannot_change_or_expire_before_another_wait(self):
        for injury in ('changed-end', 'elapsed'):
            port = waiting_port(['running'])
            def wait(**kwargs):
                if injury == 'changed-end':
                    port._caller_deadline['end_ns'] += 1
                return status(port, 'running')
            port.engine.wait_workflow_status.side_effect = wait
            times = [0, 0, 1001] if injury == 'elapsed' else [0, 0, 0]
            with self.subTest(injury=injury), \
                    patch('cf_workflows.installed_sessions.time.clock_gettime_ns', side_effect=times), \
                    self.assertRaises(admission.AdmissionError) as raised:
                observe(port)
            self.assertEqual(raised.exception.path, 'caller_deadline')
            self.assertEqual(port.engine.wait_workflow_status.call_count, 1)
            port.engine.read_workflow_result.assert_not_called()
