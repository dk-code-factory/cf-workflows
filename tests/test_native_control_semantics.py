"""F08 semantic precursor contracts; SCRIPTED validator ports, no native execution.

Real public preflights, semantic checks, Q/F reconciliation and temporary Ledger
are used. A transparent test caller supplies the already-existing Ledger kwarg
at the public reviewer wrapper's original dk_pr_fix boundary; no result is faked.
"""
import copy
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from cf_workflows import acceptance, admission, dk_pr_fix, dk_pr_review, reviewers, semantic
from test_dk_pr_fix import FakeTransport, PreflightFixture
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

    def test_empty_agent_and_absence_preserve_independence_and_default_shape(self):
        default, plain = self.direct(['review'])
        self.assertEqual((default['preflight'], default['semantic']), ('admitted', None))
        self.assertEqual(set(default['snapshot']['custom']), {'prompts','policy_text','instructions','adapters','skills'})
        self.assertNotIn('native_controls', default['admission_input']['custom'])
        self.assertTrue(all('agent' not in t for t in default['snapshot']['plan']['tasks']))
        self.assertEqual(plain.calls['validator_session'], 0)
        empty, calls = self.direct([{'task':'review','agent':{}}], verdict('accepted'))
        self.held(empty)
        self.assertEqual(empty['snapshot']['plan']['tasks'][0]['id'], default['snapshot']['plan']['tasks'][0]['id'])
        self.assertEqual(empty['admission_input']['custom']['native_controls'][0]['requested'], {})
        self.assertEqual(len(acceptance.units(empty)), 1)
        self.assertEqual(calls.calls['validator_session'], 1)
        again, transport = self.direct(['review'])
        self.assertEqual(again, default)
        self.assertEqual(transport.calls, plain.calls)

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

    def test_current_tuple_role_request_and_siblings_are_independently_bound(self):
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
        altered = copy.deepcopy(changed)
        altered['admission_input']['custom']['native_controls'][0]['definition_sha256'] = '0'*64
        self.assertNotEqual(acceptance.units(altered)[0]['key'], new[0]['key'])
        self.request['instructions'] += ' New independent requirement.'
        moved, _ = self.direct(selection, verdict('accepted'))
        self.held(moved)
        self.assertTrue(all(x['key'] != y['key'] for x,y in zip(acceptance.units(moved), new)))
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

    def test_model_control_characters_refuse_before_assessment_without_changing_valid_defaults(self):
        # DEL/C1 first: OLD admits these literals and reaches semantic acceptance.
        for code in [127, *range(128, 160), *range(32)]:
            with self.subTest(code=code):
                result, calls = self.direct([{'task':'review','agent':{'model':'m'+chr(code)+'x'}}],
                                            verdict('accepted'))
                self.assertEqual(result['preflight'], 'rejected', result)
                self.assertEqual(result['error']['path'], 'options.reviewers[0].agent.model')
                self.assertEqual(calls.calls['validator_session'], 0)
                self.assertEqual(calls.calls['input_gates'], 0)
        valid, calls = self.direct([{'task':'review','agent':{'model':'valid-model_1.2'}}], verdict('accepted'))
        self.held(valid)
        self.assertEqual(valid['admission_input']['custom']['native_controls'][0]['requested'],
                         {'model':'valid-model_1.2'})
        self.assertEqual(calls.calls['validator_session'], 1)
        empty, _ = self.direct([{'task':'review','agent':{}}], verdict('accepted'))
        self.held(empty)
        self.assertEqual(empty['admission_input']['custom']['native_controls'][0]['requested'], {})
        default, calls = self.direct(['review'])
        self.assertEqual((default['preflight'], default['semantic']), ('admitted', None))
        self.assertNotIn('native_controls', default['admission_input']['custom'])
        self.assertEqual(calls.calls['validator_session'], 0)

    def test_closed_shapes_other_custom_inputs_and_nonreview_refuse_before_session(self):
        for agent in [None, [], {'provider':'claude'}, {'model':''}, {'model':'${{ inputs.model }}'},
                      {'reasoning_effort':'invented'}, {'model':'ok','temperature':0}]:
            with self.subTest(agent=agent):
                result, calls = self.direct([{'task':'review','agent':agent}])
                self.assertEqual(result['preflight'], 'rejected')
                self.assertEqual(calls.calls['validator_session'], 0)
        for invocation in [
            {'prompts':[{'id':'extra','slot':'additional','text':'Unrelated custom text.'}]},
            {'options':{'requirements':['Additional free-text policy.']}}]:
            with self.subTest(invocation=invocation):
                result, calls = self.direct([{'task':'review','agent':{}}], invocation=invocation)
                self.assertEqual((result['preflight'],result['error']['path']), ('rejected','custom'))
                self.assertEqual(calls.calls['input_gates'], 0)
                self.assertEqual(calls.calls['validator_session'], 0)
        for call in [{'task':'address-feedback','agent':{}}, {'stage':'reviews','agent':{}},
                     {'task':'review','native_controls':[]}]:
            with self.subTest(call=call):
                result, calls = self.direct([call])
                self.assertEqual(result['preflight'], 'rejected')
                self.assertEqual(calls.calls['validator_session'], 0)

    def test_nested_qf_replace_or_authority_edits_cannot_change_requested_controls(self):
        selected = [{'task':'review','agent':{'model':'one'}}]
        path = 'invocation.options.reviewers[0].agent'
        uncertain = [{'id':'u','paths':[path],'question':'Remove only?'}]
        first, _ = self.direct(selected, verdict('needs_clarification', uncertainties=uncertain))
        [gate] = self.engine.gates
        self.engine.answer(gate['gate_id'], 'bad-replacement',
                           {'action':'replace','path':path+'.model','text':'another'})
        second, calls = self.direct(selected)
        self.assertEqual(second['preflight'], 'waiting')
        self.assertIn('not a supported change', second['error']['message'])
        self.assertEqual(second['snapshot']['plan']['tasks'][0]['agent'], {'model':'one'})
        self.assertEqual(calls.calls['validator_session'], 0)
        self.assertEqual(len(self.engine.gates), 2)


if __name__ == '__main__':
    unittest.main()
