"""Revised assessment comparisons on explicit in-memory compiler/session values."""
import copy
import unittest
from unittest.mock import patch

from cf_workflows import acceptance, admission, semantic
from cf_workflows import installed_selected_state as state
from cf_workflows import selected_semantic_revised as revised
from cf_workflows.validator_binding import BindingError
from tests.test_selected_semantic_rules import memory_reader, planning_values, transport_values


def assessment_values():
    prompt = dict(id='local', source='invocation:invocation', slot='additional', target=None,
                  text='Review only.', path='invocation.prompts[0]', resources=[])
    data = dict(request={'instructions': 'Review only.', 'authorizations': {}}, requirements=[],
                prohibitions=[], permissions={}, custom=dict(prompts=[prompt], instructions=[], adapters={}, skills={}))
    snapshot = dict(admission_input_digest='a' * 64,
                    resources=dict(configured={}, roles={}, guidance={'files': {}}),
                    plan={'tasks': []}, adapters={}, prompts=[{**prompt, 'resource': None}], preferences=[],
                    capabilities={'bindings': {'validator': {'provider': admission.CLAUDE_PROVIDER}}})
    structural = dict(snapshot=snapshot, admission_input=data,
                      admission={'request_id': 'structural-request', 'capability_digest': 'b' * 64})
    gate = dict(gate_id='gate-1', evidence_id='original-evidence', request_id='application-request',
                answer={'answer_id': 'answer-1', 'value': {'action': 'supplement', 'text': 'Review only.'}},
                request={'request_id': 'application-request', 'payload': {'verdict': {
                    'conflicts': [], 'uncertainties': [{'id': 'u1', 'paths': [prompt['path']],
                                                       'question': 'Is this prompt intended?'}]}}})
    association = {'answered_gate': {'value': gate}}
    clarifications = revised._clarifications(association)
    units = acceptance.units(structural)
    split = dict(units=units, subjects=copy.deepcopy(units), reused=[],
                 invalidated={unit['identity']: ['new input'] for unit in units})
    task = semantic.assignment(structural, 'application-request', clarifications, split)
    record = dict(key='c' * 64, proposal={'configuration': {}, 'invocation': {'prompts': [prompt]}},
                  revision={'previous': 'd' * 64, 'answer': 'answer-1'}, prepared_digest='e' * 64)
    plan = dict(q1_receipt_key='f' * 64, proposal_key=record['key'], proposal=copy.deepcopy(record['proposal']),
                revision=copy.deepcopy(record['revision']), prepared_digest=record['prepared_digest'],
                application_request='application-request', structural_request='structural-request',
                clarifications=clarifications, split=split, assignment=task)
    lifecycle = [{name: answer[name] for name in ('gate_id', 'evidence_id', 'answer_id', 'value')}
                 for answer in clarifications]
    plan['correlation'] = 'cfg-validation-' + admission.digest({'claim': task['claim'], 'answers': lifecycle})[:40]
    result = dict(result_ref='result-original', output=dict(verdict='accepted', summary='Coherent.', conflicts=[],
                  uncertainties=[], resolved=[dict(id='resolved-u1', paths=[prompt['path']], detail='User answered.',
                                                   answers=['answer-1'])]),
                  observation=dict(session_id='validator-session', agent=task['agent'], role=task['role'],
                                   definition_sha256=task['definition_sha256'], skills_loaded=[], operations=[]))
    return structural, association, record, plan, result


class RevisedPlanRules(unittest.TestCase):
    def setUp(self):
        self.structural, self.association, self.record, self.plan, _ = assessment_values()
        self.q1 = {'key': self.plan['q1_receipt_key']}

    def check_assignment(self):
        revised._check_plan_assignment(self.plan, self.structural, 'application-request',
                                       'structural-request', self.association)

    def test_real_compiler_units_and_assignment_match_original_plan(self):
        revised._check_plan_record(self.plan, self.q1, self.record)
        self.check_assignment()
        revised._check_correlation(self.plan, self.plan['assignment'])
        self.assertTrue(self.plan['split']['subjects'])
        self.assertNotEqual(self.plan['application_request'], self.plan['structural_request'])

    def test_each_original_compiler_and_q1_identity_is_bound(self):
        for field in ('q1_receipt_key', 'proposal_key', 'proposal', 'revision', 'prepared_digest'):
            with self.subTest(field=field):
                plan = copy.deepcopy(self.plan)
                plan[field] = {'foreign': True} if isinstance(plan[field], dict) else 'foreign'
                with self.assertRaisesRegex(BindingError, 'Q1 compiler/source'):
                    revised._check_plan_record(plan, self.q1, self.record)

    def test_application_request_cannot_be_rebound_with_assignment(self):
        self.plan['application_request'] = 'foreign-initial-request'
        self.plan['assignment']['request_id'] = 'foreign-initial-request'
        with self.assertRaisesRegex(BindingError, 'Q1 compiler/source'):
            self.check_assignment()

    def test_structural_request_cannot_be_replaced_with_application_request(self):
        self.plan['structural_request'] = self.plan['application_request']
        with self.assertRaisesRegex(BindingError, 'Q1 compiler/source'):
            self.check_assignment()

    def test_changed_answer_gate_or_evidence_cannot_replace_original_clarification(self):
        for field in ('gate_id', 'evidence_id', 'answer_id', 'value', 'conflicts', 'uncertainties'):
            with self.subTest(field=field):
                structural, association, _, plan, _ = assessment_values()
                plan['clarifications'][0][field] = {'foreign': True} if field == 'value' else 'foreign'
                with self.assertRaisesRegex(BindingError, 'Q1 compiler/source'):
                    revised._check_plan_assignment(plan, structural, 'application-request',
                                                   'structural-request', association)

    def test_units_subjects_reuse_and_invalidated_identities_are_exact(self):
        mutations = (
            lambda split: split.update(units=[]),
            lambda split: split['units'][0].update(components={'foreign': 'digest'}),
            lambda split: split.update(subjects=[]),
            lambda split: split.update(reused=[{'foreign': True}]),
            lambda split: split.update(invalidated={}),
            lambda split: split['invalidated'].update({'foreign-unit': ['reason']}),
        )
        for mutate in mutations:
            with self.subTest(mutation=mutations.index(mutate)):
                structural, association, _, plan, _ = assessment_values()
                mutate(plan['split'])
                with self.assertRaisesRegex(BindingError, 'Q1 compiler/source'):
                    revised._check_plan_assignment(plan, structural, 'application-request',
                                                   'structural-request', association)

    def test_whole_assignment_is_compared_with_real_semantic_assignment(self):
        for field, value in (('request_id', 'foreign'), ('tools', 'write'), ('publication', True),
                             ('subjects', []), ('clarifications', []), ('skills', ['foreign'])):
            with self.subTest(field=field):
                original = copy.deepcopy(self.plan['assignment'])
                self.plan['assignment'][field] = value
                with self.assertRaisesRegex(BindingError, 'Q1 compiler/source'):
                    self.check_assignment()
                self.plan['assignment'] = original

    def test_correlation_binds_original_request_claim_and_answer_lifecycle(self):
        for change in ('request', 'claim', 'gate_id', 'evidence_id', 'answer_id', 'value', 'correlation'):
            with self.subTest(change=change):
                _, _, _, plan, _ = assessment_values()
                task = plan['assignment']
                if change == 'request':
                    task['request_id'] = 'foreign'
                elif change == 'claim':
                    task['claim'] = 'foreign'
                elif change == 'correlation':
                    plan['correlation'] = 'foreign'
                else:
                    plan['clarifications'][0][change] = 'foreign'
                with self.assertRaisesRegex(BindingError, 'correlation differs'):
                    revised._check_correlation(plan, task)


class OriginalRequestRules(unittest.TestCase):
    def setUp(self):
        _, association, _, _, _ = assessment_values()
        self.gate = association['answered_gate']['value']
        self.validator = dict(application_request='application-request', session={
            'intent': {'inputs': {'input': {'assignment': {'request_id': 'application-request'}}}}})
        self.question = {'application_request': 'application-request'}

    def check(self):
        revised._check_original_request('application-request', self.validator, self.question, self.gate)

    def test_original_compiler_validator_and_question_request_agree(self):
        self.check()

    def test_foreign_original_question_request_refuses(self):
        for target in (self.question, self.gate, self.gate['request']):
            with self.subTest(target=list(target)):
                field = 'application_request' if target is self.question else 'request_id'
                original = target[field]
                target[field] = 'foreign'
                with self.assertRaisesRegex(BindingError, 'original semantic request differs'):
                    self.check()
                target[field] = original

    def test_foreign_original_slot_application_request_refuses(self):
        self.validator['application_request'] = 'foreign'
        with self.assertRaisesRegex(BindingError, 'original semantic request differs'):
            self.check()

    def test_foreign_original_validator_assignment_request_refuses(self):
        self.validator['session']['intent']['inputs']['input']['assignment']['request_id'] = 'foreign'
        with self.assertRaisesRegex(BindingError, 'original semantic request differs'):
            self.check()


class ThirdSlotRules(unittest.TestCase):
    def setUp(self):
        _, _, _, self.plan, _ = assessment_values()
        self.q1 = {'key': self.plan['q1_receipt_key']}
        self.slot = dict(attempted=True, run_id='run-3', application_request=self.plan['application_request'],
                         session={'purpose': 'validation', 'correlation_key': self.plan['correlation']})

    def test_original_third_validator_slot_matches_plan(self):
        revised._check_third_slot(self.slot, self.plan, self.q1)

    def test_attempt_run_request_purpose_correlation_and_q1_are_bound(self):
        for field in ('attempted', 'run_id', 'application_request', 'purpose', 'correlation_key', 'q1'):
            with self.subTest(field=field):
                slot, q1 = copy.deepcopy(self.slot), copy.deepcopy(self.q1)
                if field == 'q1':
                    q1['key'] = 'foreign'
                elif field in ('purpose', 'correlation_key'):
                    slot['session'][field] = 'foreign'
                else:
                    slot[field] = False if field == 'attempted' else '' if field == 'run_id' else 'foreign'
                with self.assertRaisesRegex(BindingError, 'third slot'):
                    revised._check_third_slot(slot, self.plan, q1)


class RevisedResultRules(unittest.TestCase):
    def setUp(self):
        _, _, _, self.plan, self.result = assessment_values()

    def check(self):
        return revised._check_revised_result(self.result, self.plan['assignment'], {'answer-1'})

    def test_actual_session_identity_and_original_answer_accept(self):
        reference, session, verdict = self.check()
        self.assertEqual((reference, session), ('result-original', 'validator-session'))
        self.assertEqual(verdict, self.result['output'])
        self.assertIsNot(verdict, self.result['output'])

    def test_revised_rejected_result_cannot_create_accepted_proof(self):
        self.result['output'].update(verdict='rejected', resolved=[], conflicts=[{
            'id': 'c1', 'paths': ['invocation.prompts[0]'], 'detail': 'Incompatible.'}])
        with self.assertRaisesRegex(BindingError, 'did not accept'):
            self.check()

    def test_revised_blocked_result_cannot_create_accepted_proof(self):
        self.result['output'].update(verdict='blocked', resolved=[])
        with self.assertRaisesRegex(BindingError, 'did not accept'):
            self.check()

    def test_revised_unrecorded_answer_citation_cannot_create_accepted_proof(self):
        self.result['output']['resolved'][0]['answers'] = ['not-the-original-answer']
        with self.assertRaisesRegex(admission.AdmissionError, 'recorded clarification answers'):
            self.check()

    def test_session_identity_and_operation_rules_are_enforced(self):
        for field, value in (('agent', 'foreign'), ('role', 'foreign'), ('definition_sha256', '0' * 64),
                             ('skills_loaded', ['foreign']), ('operations', [{'kind': 'write', 'target': 'x'}])):
            with self.subTest(field=field):
                _, _, _, plan, result = assessment_values()
                result['observation'][field] = value
                with self.assertRaises(admission.AdmissionError):
                    revised._check_revised_result(result, plan['assignment'], {'answer-1'})


class CommittedRowRules(unittest.TestCase):
    def setUp(self):
        _, _, _, self.plan, result = assessment_values()
        task = self.plan['assignment']
        self.validator = dict(session_id=result['observation']['session_id'], result_ref=result['result_ref'])
        units = self.plan['split']['subjects']
        requires = acceptance.dumps(sorted(unit['key'] for unit in units))
        answers = acceptance.dumps([{name: answer[name] for name in ('gate_id', 'answer_id', 'value')}
                                    for answer in self.plan['clarifications']])
        self.rows = dict(acceptances=[dict(seq=1, unit=unit['key'], identity=unit['identity'],
                          components=acceptance.dumps(unit['components']), requires=requires,
                          evidence_id=task['evidence_id'], request_id=task['request_id'],
                          result_ref=result['result_ref'], session_id=self.validator['session_id'], answers=answers)
                          for unit in units], assessments=[dict(seq=1, evidence_id=task['evidence_id'],
                          result_ref=result['result_ref'], units=requires, requires=requires)])

    def check(self):
        revised._check_committed_rows(self.rows, self.plan, self.validator)

    def test_exact_original_rows_accept_without_mutating_input(self):
        original = copy.deepcopy(self.rows)
        self.check()
        self.assertEqual(self.rows, original)

    def test_missing_or_duplicate_acceptances_and_assessments_refuse(self):
        for collection in ('acceptances', 'assessments'):
            for count in (0, 2):
                with self.subTest(collection=collection, count=count):
                    original = copy.deepcopy(self.rows[collection])
                    self.rows[collection] *= count
                    with self.assertRaisesRegex(BindingError, 'missing or duplicated'):
                        self.check()
                    self.rows[collection] = original

    def test_changed_acceptance_answers_refuse_original_rows(self):
        self.rows['acceptances'][0]['answers'] = '[]'
        with self.assertRaisesRegex(BindingError, 'actual clarified assessment'):
            self.check()

    def test_changed_acceptance_requires_refuse_original_rows(self):
        self.rows['acceptances'][0]['requires'] = '[]'
        with self.assertRaisesRegex(BindingError, 'actual clarified assessment'):
            self.check()

    def test_unit_components_identity_session_and_row_schema_are_bound(self):
        for field in ('unit', 'identity', 'components', 'session_id', 'extra'):
            with self.subTest(field=field):
                original = copy.deepcopy(self.rows)
                self.rows['acceptances'][0][field] = 'foreign'
                with self.assertRaises((BindingError, admission.AdmissionError)):
                    self.check()
                self.rows = original

    def test_assessment_judged_units_requires_and_schema_are_bound(self):
        for field in ('units', 'requires', 'extra'):
            with self.subTest(field=field):
                original = copy.deepcopy(self.rows)
                self.rows['assessments'][0][field] = '[]'
                with self.assertRaises((BindingError, admission.AdmissionError)):
                    self.check()
                self.rows = original


class PlanningOwnerAndProofRules(unittest.TestCase):
    def test_changed_original_full_request_values_refuse(self):
        transport = transport_values()
        transport.context['request']['inputs']['request'] = {'instructions': 'Review only.'}
        plan, records = planning_values(transport)
        with patch.object(state, 'read', side_effect=memory_reader(transport, records)) as reader:
            self.assertEqual(revised._planning(transport), plan)
            transport.context['request']['inputs']['request']['instructions'] += ' changed'
            with self.assertRaises(KeyError):
                revised._planning(transport)
        self.assertNotEqual(reader.call_args_list[0], reader.call_args_list[-1])

    def test_foreign_owner_refuses(self):
        transport = transport_values()
        plan, records = planning_values(transport)
        with patch.object(state, 'read', side_effect=memory_reader(transport, records)) as reader:
            self.assertEqual(revised._planning(transport), plan)
            transport.context['scope']['request_id'] = 'foreign'
            with self.assertRaises(KeyError):
                revised._planning(transport)
        self.assertNotEqual(reader.call_args_list[0], reader.call_args_list[-1])

    def test_expired_original_end_refuses_and_clears_cached_proof_before_reading_records(self):
        transport = transport_values()
        transport._selected_revised_inputs = object()
        with patch('cf_workflows.installed_sessions.time.clock_gettime_ns', return_value=2_000_000_000), \
                patch.object(state, 'read', side_effect=AssertionError('expired caller read retained records')), \
                self.assertRaisesRegex(admission.AdmissionError, 'elapsed'):
            revised.observe(transport)
        self.assertIsNone(transport._selected_revised_inputs)
        self.assertEqual(transport._caller_deadline['end_ns'], 2_000_000_000)

    def test_q1_preparation_is_not_an_accepted_proof(self):
        transport = transport_values()
        stem, _ = revised._location(transport)
        transport._selected_revised_inputs = object()
        records = {'selected-supplements/original.json': {'prepared': True}}
        with patch('cf_workflows.installed_sessions.time.clock_gettime_ns', return_value=1_000_000_000), \
                patch.object(state, 'read', side_effect=memory_reader(transport, records)) as reader, \
                self.assertRaises(KeyError):
            revised.observe(transport)
        reader.assert_called_once_with(transport.retained_root, stem + '.json')
        self.assertIsNone(transport._selected_revised_inputs)

    def test_internal_sealed_proof_keeps_canonical_detached_content(self):
        value = {'kind': 'explicit-unit-value', 'nested': {'answer': 'original'}}
        proof = revised.SelectedRevisedInputs(value, _seal=revised._SEAL)
        captured = revised._CapturedRevisedAssessment(value, 2_000_000_000, _seal=revised._SEAL)
        expected = admission.canonical(value)
        value['nested']['answer'] = 'changed'
        proof.document()['nested']['answer'] = 'changed again'
        self.assertEqual(proof.content, expected)
        self.assertEqual(proof.document()['nested']['answer'], 'original')
        self.assertEqual(captured.content, expected)
        self.assertEqual(captured.end_ns, 2_000_000_000)

    def test_foreign_seal_cannot_construct_a_revised_proof_or_capture(self):
        for seal in (None, object(), True, {'accepted': True}):
            with self.subTest(seal=type(seal).__name__):
                with self.assertRaisesRegex(BindingError, 'original committed assessment'):
                    revised.SelectedRevisedInputs({'accepted': True}, _seal=seal)
                with self.assertRaisesRegex(BindingError, 'original planning boundary'):
                    revised._CapturedRevisedAssessment({'accepted': True}, 2_000_000_000, _seal=seal)
