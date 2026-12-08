"""Single public observations and overrides use literal workflow result ports."""
import copy
import unittest
from unittest.mock import patch

from cf_workflows import admission, installed_issue_alternatives, installed_workflows, installed_workflow_state
from tests.test_installed_workflow_rules import projection
from tests.test_workflow_wait_rules import RUN_ID, WORKFLOW, waiting_port


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('initial observation rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        clock = patch('cf_workflows.installed_sessions.time.clock_gettime_ns', return_value=0)
        clock.start()
        self.addCleanup(clock.stop)


class OnceRules(IsolatedRules):
    def test_pending_and_terminal_observations_read_result_once_without_waiting(self):
        for state, ready, expected in (('running', False, 'waiting'), ('waiting', False, 'waiting'),
                                       ('succeeded', True, 'complete')):
            port = waiting_port(['succeeded'], final=state, ready=ready)
            with self.subTest(state=state):
                response = port.observe(copy.deepcopy(WORKFLOW), projection(port, state), _once=True)
                self.assertEqual(response['status'], expected)
                self.assertEqual(response['run_id'], RUN_ID)
                port.engine.wait_workflow_status.assert_not_called()
                port.engine.read_workflow_result.assert_called_once_with(workflow=WORKFLOW, run_id=RUN_ID)
                self.assertEqual(port.engine.read_workflow_gates.call_count, 0 if ready else 1)

    def test_independent_result_and_final_gate_bindings_must_match_original_run_and_plan(self):
        for injury in ('terminal-plan', 'pending-run', 'pending-plan', 'gate-plan', 'gate-run'):
            terminal = injury == 'terminal-plan'
            port = waiting_port(['succeeded'], final='succeeded' if terminal else 'running', ready=terminal)
            if injury in ('terminal-plan', 'pending-plan'):
                port.engine.read_workflow_result.return_value['plan_identity'] = '8' * 64
            elif injury == 'pending-run':
                port.engine.read_workflow_result.return_value['workflow']['run_id'] = '8' * 32
            elif injury == 'gate-plan':
                port.engine.read_workflow_gates.return_value['plan_identity'] = '8' * 64
            else:
                port.engine.read_workflow_gates.return_value['session']['run_id'] = '8' * 32
            with self.subTest(injury=injury), self.assertRaises(admission.AdmissionError):
                port.observe(copy.deepcopy(WORKFLOW), projection(port), _once=True)
            port.engine.wait_workflow_status.assert_not_called()
            self.assertEqual(port.engine.read_workflow_result.call_count, 1)
            self.assertEqual(port.engine.read_workflow_gates.call_count, int(injury.startswith('gate-')))


class OverrideRules(IsolatedRules):
    def test_actual_overrides_forward_once_and_keep_repository_binding_or_disposal_hold(self):
        for kind, entry in ((installed_workflows.RepositoryDraftingTransport, 'dk-commit-message'),
                            (installed_issue_alternatives.IssueAlternativesTransport, 'dk-issue-alternatives')):
            base = waiting_port(['succeeded'], final='running', ready=False)
            port = object.__new__(kind)
            port.__dict__.update(base.__dict__)
            port.context['skill'] = port.context['scope']['skill'] = entry
            port._caller_deadline['scope'] = copy.deepcopy(port.context['scope'])
            port.contract = (installed_workflow_state._issue_contract(entry) if entry == 'dk-issue-alternatives'
                             else installed_workflow_state.contract(entry))
            port.identity.update(skill=entry, workflow=port.contract.workflow)
            run = projection(port, 'running')
            for value in (run, port.engine.read_workflow_result.return_value['workflow'],
                          port.engine.read_workflow_gates.return_value['session']):
                value['package'] = copy.deepcopy(port.identity)
                value['provenance']['skill'] = entry
            workflow = copy.deepcopy(WORKFLOW)
            with self.subTest(entry=entry):
                response = port.observe(workflow, run, _once=True)
                self.assertEqual(response['status'], 'waiting')
                if entry == 'dk-commit-message':
                    self.assertIs(port._repository_workflow, workflow)
                else:
                    self.assertEqual(response['disposal']['status'], 'held')
                port.engine.wait_workflow_status.assert_not_called()
                port.engine.read_workflow_result.return_value['plan_identity'] = '8' * 64
                with self.assertRaises(admission.AdmissionError):
                    port.observe(workflow, run, _once=True)
