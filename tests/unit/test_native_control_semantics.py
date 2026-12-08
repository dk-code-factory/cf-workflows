"""F08 semantic precursor contracts; SCRIPTED validator ports, no native execution.

Real public preflights, semantic checks, Q/F reconciliation and temporary Ledger
are used. A transparent test caller supplies the already-existing Ledger kwarg
at the public reviewer wrapper's original dk_pr_fix boundary; no result is faked.
"""
import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cf_workflows import acceptance, admission, dk_pr_fix, dk_pr_review, reviewers, semantic
from test_dk_pr_fix_runtime import FakeTransport, PreflightFixture
from test_semantic import Engine, verdict


class Controls(PreflightFixture):
    def setUp(self):
        super().setUp()
        self.engine = Engine()
        self.ledger = acceptance.Ledger(self.base / 'assessment.sqlite3')
        self.addCleanup(self.ledger.close)
        self.assignments = []

    def direct(self, selected, *sessions, invocation=None, configuration=None):
        transport = FakeTransport()
        script = list(sessions)
        def respond(task):
            self.assignments.append(copy.deepcopy(task))
            if not script:
                raise AssertionError('unscripted validator session')
            return script.pop(0)(task)
        transport.configured.update(validator_session=respond, open_input_gate=self.engine.open,
            input_gates=lambda request_id: copy.deepcopy([g for g in self.engine.gates
                                                          if g['request_id'] == request_id]))
        original = dk_pr_fix.preflight
        def with_original_ledger(**arguments):
            self.assertIs(arguments['custom'], False)
            return original(**arguments, ledger=self.ledger)
        with patch.object(dk_pr_fix, 'preflight', with_original_ledger):
            result = reviewers.preflight('dk-pr-reviewers-run', request=self.request,
                deployment=self.deployment, repository=self.repo, home=self.home, install=self.clean,
                options={'reviewers': copy.deepcopy(selected)}, invocation=copy.deepcopy(invocation),
                configuration=copy.deepcopy(configuration), transport=transport)
        self.assertLessEqual(set(transport.calls),
            {'capabilities', 'input_gates', 'validator_session', 'open_input_gate'})
        self.assertFalse(self.home.exists(), 'no request staging or dispatch state')
        self.assertNotIn('inputs', result) if result['preflight'] != 'admitted' else None
        return result, transport

    def held(self, result):
        self.assertEqual((result['preflight'], result['semantic']), ('blocked', 'accepted'), result.get('error'))
        self.assertEqual(result['error']['path'], 'custom.native_controls')
        self.assertNotIn('inputs', result)
        self.assertNotIn('state', result)

    def test_original_agent_request_reaches_real_direct_assessment_but_never_execution(self):
        requested = {'model': 'requested-review-model', 'reasoning_effort': 'high'}
        result, transport = self.direct([{'task': 'review', 'agent': requested}], verdict('accepted'))
        self.held(result)  # OLD intended failure: the original public agent refusal.
        self.assertEqual(transport.calls['validator_session'], 1)
        [assignment] = self.assignments
        [control] = assignment['input']['custom']['native_controls']
        [task] = result['snapshot']['plan']['tasks']
        self.assertEqual(control, {'task': task['id'], 'adapter': 'review',
            'path': 'invocation.options.reviewers[0].agent', 'definition': 'reviewer',
            'definition_sha256': task['definition_sha256'], 'requested': requested, 'selected_skill': None})
        self.assertEqual(task['agent'], requested)
        self.assertEqual(assignment['subjects'], [control['path']])
        self.assertEqual(assignment['skills'], [])
        self.assertFalse(assignment['publication'])
        self.assertEqual(result['admission']['semantic'], 'accepted')


    def test_reused_acceptance_keeps_original_evidence_and_execution_hold(self):
        selected = [{'task':'review','agent':{'model':'same-model'}}]
        first, _ = self.direct(selected, verdict('accepted'))
        self.held(first)
        self.ledger.close()
        self.ledger = acceptance.Ledger(self.base / 'assessment.sqlite3')
        self.addCleanup(self.ledger.close)
        self.engine = Engine()  # no stored engine gates/session to replay
        second, transport = self.direct(selected)
        self.held(second)
        self.assertEqual(transport.calls['validator_session'], 0)
        self.assertEqual(transport.calls['input_gates'], 0)
        self.assertEqual(second['admission']['evidence_refs'], first['admission']['evidence_refs'])
        self.assertEqual(second['reuse']['subjects'], [])
        self.assertIsNone(second['assessment']['validator'])

    def test_qf_removes_only_whole_override_and_returns_original_default(self):
        path = 'invocation.options.reviewers[0].agent'
        selected = [{'task':'review','agent':{}}]
        uncertain = [{'id':'control-question','paths':[path],'question':'Remove this exact override?'}]
        first, _ = self.direct(selected, verdict('needs_clarification', uncertainties=uncertain))
        self.assertEqual(first['preflight'], 'waiting')
        [gate] = self.engine.gates
        self.assertEqual(gate['request']['payload']['editable'], {path:['remove']})
        self.engine.answer(gate['gate_id'], 'remove-control', {'action':'remove','paths':[path]})
        final, transport = self.direct(selected)
        self.assertEqual((final['preflight'], final['semantic']), ('admitted', None))
        self.assertEqual(final['proposal']['invocation']['options']['reviewers'], [{'task':'review'}])
        self.assertNotIn('native_controls', final['admission_input']['custom'])
        self.assertEqual(transport.calls['validator_session'], 0)
        self.assertEqual(len(final['clarifications']), 1)

    def test_qf_partial_removal_and_answered_reassessment_still_hold(self):
        paths = ['invocation.options.reviewers[0].agent', 'invocation.options.reviewers[1].agent']
        selected = [{'task':'review','agent':{'model':'one'}}, {'task':'review','agent':{'model':'two'}}]
        uncertain = [{'id':'u','paths':[paths[0]],'question':'Remove first?'}]
        first, _ = self.direct(selected, verdict('needs_clarification', uncertainties=uncertain))
        self.assertEqual(first['preflight'], 'waiting')
        self.engine.answer(first['gate']['gate_id'], 'remove-first', {'action':'remove','paths':[paths[0]]})
        final, transport = self.direct(selected, verdict('accepted'))
        self.held(final)
        self.assertEqual([x['path'] for x in final['admission_input']['custom']['native_controls']], [paths[1]])
        self.assertEqual(transport.calls['validator_session'], 1)
        self.assertEqual(len(final['clarifications']), 1)
        self.assertEqual([t['id'] for t in final['snapshot']['plan']['tasks']], ['task_1', 'task_2'])

    def test_changed_control_reassesses_only_current_ledger_subjects(self):
        selection = [[{'task':'review','agent':{'model':'one'}}, {'task':'review','agent':{'model':'two'}}]]
        first, _ = self.direct(selection, verdict('accepted'))
        self.held(first)
        original = acceptance.units(first)
        self.assertEqual(len(original), 2)
        selection[0][0]['agent']['model'] = 'changed'
        changed, transport = self.direct(selection, verdict('accepted'))
        self.held(changed)
        new = acceptance.units(changed)
        self.assertNotEqual(original[0]['key'], new[0]['key'])
        self.assertEqual(original[1]['key'], new[1]['key'])
        self.assertEqual(len(changed['reuse']['reused']), 1)
        self.assertEqual([t['id'] for t in first['snapshot']['plan']['tasks']],
                         [t['id'] for t in changed['snapshot']['plan']['tasks']])
        self.assertEqual(transport.calls['validator_session'], 1)

    def test_composed_original_review_uses_same_closed_units_and_hold(self):
        selected = [{'task':'review','agent':{'model':'composed-request','reasoning_effort':'medium'}}]
        transport = FakeTransport()
        observations = []
        def respond(task):
            observations.append(copy.deepcopy(task))
            return verdict('accepted')(task)
        transport.configured.update(validator_session=respond, open_input_gate=self.engine.open,
            input_gates=lambda request_id: [])
        result = dk_pr_review.preflight(request=self.request, configuration=None,
            invocation={'options':{'reviewers':selected}}, deployment=self.deployment,
            repository=self.repo, home=self.home, install=self.clean, transport=transport,
            ledger=self.ledger)
        self.held(result)
        [control] = result['admission_input']['custom']['native_controls']
        self.assertEqual(control['requested'], selected[0]['agent'])
        self.assertEqual(control['path'], 'invocation.options.reviewers[0].agent')
        self.assertEqual(observations[0]['input'], result['admission_input'])
        self.assertEqual(transport.calls['validator_session'], 1)
        self.assertLessEqual(set(transport.calls), {'capabilities','input_gates','validator_session'})
        self.assertFalse(self.home.exists())


if __name__ == '__main__':
    unittest.main()
