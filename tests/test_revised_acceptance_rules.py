"""Revised assessment comparisons on explicit in-memory compiler/session values."""
import copy
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from cf_workflows import acceptance, admission, semantic, dk_pr_fix
from cf_workflows import installed_selected_state as state
from cf_workflows import selected_semantic_revised as revised
from cf_workflows import selected_semantic_revision as revision
from cf_workflows import selected_semantic_ledger as original
from cf_workflows.installed_semantics import SemanticTransport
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
                      admission={'request_id': 'structural-request', 'capability_digest': 'b' * 64, 'evidence_refs': []})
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


@contextmanager
def observation_ports(structural, association, record, plan, result=None, q1=None):
    """Supply validated predecessor/compiler/storage values to the actual observer.

    Each dependency owns a different validation boundary. The comparisons under
    test and the real semantic unit/assignment/result checks remain in observe.
    """
    transport = transport_values()
    transport._selected_record = record
    transport._selected_structural = structural
    transport._selected_prepared = {'prepared': {'tasks': [], 'stages': [], 'skills': {}}}
    transport._selected_revised_inputs = None
    task = plan['assignment']
    slot = dict(attempted=True, run_id='run-3', application_request='application-request',
                session={'intent': {'inputs': {'input': {'assignment': task}}}})
    slots = [{}, {}, slot]
    transport._selected_slots = Mock(return_value=slots)
    receipt = {'proposal_key': record['key'], 'pure_report': {'validated': 'pure-report'}}
    transport._receipt = Mock(return_value=receipt)
    q1 = {'key': 'f' * 64} if q1 is None else q1
    if result is None:
        result = assessment_values()[-1]
    rows = {'acceptances': [{'validated': 'acceptance'}], 'assessments': [{'validated': 'assessment'}]}
    projection = {'validated': 'projection'}
    plan.setdefault('ledger', '/unit/ledger.sqlite3')
    with ExitStack() as stack:
        stack.enter_context(patch('cf_workflows.installed_sessions.time.clock_gettime_ns', return_value=1_000_000_000))
        planning = stack.enter_context(patch.object(revised, '_planning', return_value=plan))
        predecessor = stack.enter_context(patch.object(revised, 'observe_revised_predecessor', return_value=(q1, association)))
        requests = stack.enter_context(patch.object(revised, '_request_ids', return_value=('application-request', 'structural-request')))
        ledger = stack.enter_context(patch.object(original, '_ledger', return_value=(object(), Path('/unit/ledger.sqlite3'), (1, 2))))
        inputs = stack.enter_context(patch.object(revised, 'check_inputs'))
        observed = stack.enter_context(patch.object(SemanticTransport, '_validator_result', return_value=result))
        committed = stack.enter_context(patch.object(revised, '_committed', return_value=rows))
        workflow = stack.enter_context(patch.object(dk_pr_fix, 'prepared_projection', return_value={'inputs': {'validated': 'workflow-inputs'}}))
        project = stack.enter_context(patch.object(revised, '_selected_revised_projection', return_value=projection))
        yield SimpleNamespace(transport=transport, slot=slot, slots=slots, receipt=receipt, rows=rows,
            projection=projection, planning=planning, predecessor=predecessor, requests=requests,
            ledger=ledger, inputs=inputs, observed=observed, committed=committed, workflow=workflow, project=project)


class RevisedPlanRules(unittest.TestCase):
    def setUp(self):
        self.structural, self.association, self.record, self.plan, _ = assessment_values()
        self.q1 = {'key': self.plan['q1_receipt_key']}

    def check_assignment(self):
        with observation_ports(self.structural, self.association, self.record, self.plan, q1=self.q1) as ports:
            return revised.observe(ports.transport)

    def test_real_compiler_units_and_assignment_match_original_plan(self):
        with observation_ports(self.structural, self.association, self.record, self.plan, q1=self.q1) as ports:
            proof = revised.observe(ports.transport).document()
            self.assertEqual(proof['planning'], self.plan)
            self.assertEqual(proof['projection'], ports.projection)
            ports.requests.assert_called_once_with(ports.transport, self.association)
            ports.inputs.assert_called_once_with(ports.transport, self.plan['assignment'], ports.slot['session']['intent']['inputs'])
            ports.observed.assert_called_once_with(ports.transport, self.plan['assignment'], ports.slot['session'],
                ports.receipt['pure_report'], {'run_id': 'run-3'})
            self.assertEqual(ports.predecessor.call_count, 2)
            self.assertEqual(ports.committed.call_count, 2)
            self.assertEqual(ports.project.call_args.args[:2], (ports.transport, proof['original_outcome']))
            self.assertIs(type(ports.project.call_args.args[2]), revised._ProjectionAssociation)
            self.assertEqual(ports.project.call_args.kwargs, {'inputs': {'validated': 'workflow-inputs'},
                                                             'entry': 'workflows/main.yml'})
        self.assertTrue(self.plan['split']['subjects'])
        self.assertNotEqual(self.plan['application_request'], self.plan['structural_request'])

    def test_each_original_compiler_and_q1_identity_is_bound(self):
        for field in ('q1_receipt_key', 'proposal_key', 'proposal', 'revision', 'prepared_digest'):
            with self.subTest(field=field):
                plan = copy.deepcopy(self.plan)
                plan[field] = {'foreign': True} if isinstance(plan[field], dict) else 'foreign'
                with self.assertRaisesRegex(BindingError, 'Q1 compiler/source'):
                    with observation_ports(self.structural, self.association, self.record, plan, q1=self.q1) as ports:
                        revised.observe(ports.transport)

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
                    with observation_ports(structural, association, self.record, plan) as ports:
                        revised.observe(ports.transport)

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
                    with observation_ports(structural, association, self.record, plan) as ports:
                        revised.observe(ports.transport)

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
                with self.assertRaisesRegex(BindingError, 'correlation differs|Q1 compiler/source'):
                    with observation_ports(self.structural, self.association, self.record, plan) as ports:
                        revised.observe(ports.transport)


class OriginalRequestRules(unittest.TestCase):
    def setUp(self):
        _, association, _, _, _ = assessment_values()
        self.gate = association['answered_gate']['value']
        self.validator = dict(application_request='application-request', session={
            'intent': {'inputs': {'input': {'assignment': {'request_id': 'application-request'}}}}})
        self.question = {'application_request': 'application-request'}

    def check(self):
        transport = transport_values()
        transport._selected_structural = {'admission': {'request_id': 'structural-request'}}
        transport._selected_prepared = {'prepared': {'validated': 'retained-compiler'}}
        association = {'previous_semantic': {'slots': [self.validator, self.question]},
                       'answered_gate': {'value': self.gate}}
        source = ({'validated': 'previous'}, {'validated': 'prepared'}, {'validated': 'target'}, {'facts': {}}, {})
        with patch.object(revision, '_previous', return_value=source) as previous, \
                patch.object(state, 'structure', return_value=(None, None, {'admission': {'request_id': 'application-request'}})) as structure, \
                patch.object(revision, '_profile', return_value=('binding', 'skill', 'old')) as profile:
            result = revised._request_ids(transport, association)
        previous.assert_called_once_with(transport, association)
        structure.assert_called_once_with(transport.retained_root, *source[:4])
        profile.assert_called_once_with(transport, transport._selected_prepared['prepared'])
        return result

    def test_original_compiler_validator_and_question_request_agree(self):
        self.assertEqual(self.check(), ('application-request', 'structural-request'))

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
        _, self.association, _, self.plan, _ = assessment_values()
        self.q1 = {name: None for name in revision._FIELDS}
        self.q1.update(key=self.plan['q1_receipt_key'], proposal={}, proposal_key='q1-proposal')
        self.slot = dict(attempted=True, run_id='run-3', application_request=self.plan['application_request'],
                         session={'purpose': 'validation', 'correlation_key': self.plan['correlation'],
                                  'intent': {'inputs': {'validated': 'typed-inputs'}}})

    def check(self, slot, q1):
        transport = transport_values()
        transport._answered_gates = {}
        pair = [{'validated': 'validator-slot'}, {'validated': 'question-slot'}]
        self.association['previous_semantic'] = {'slots': pair}
        transport._selected_slots = Mock(return_value=pair + [slot])
        stem, fixed = revision._location(transport)
        records = {stem + '.reserved': fixed, stem + '.json': q1}
        with ExitStack() as stack:
            stack.enter_context(patch('cf_workflows.installed_sessions.time.clock_gettime_ns', return_value=1_000_000_000))
            stack.enter_context(patch('cf_workflows.selected_semantic_revision.os.path.lexists', return_value=True))
            stack.enter_context(patch.object(state, 'read', side_effect=memory_reader(transport, records)))
            observed = stack.enter_context(patch.object(revision, '_observe_pair', return_value=self.association))
            restore = stack.enter_context(patch.object(revision, 'restore', return_value={'validated': 'compiled'}))
            document = stack.enter_context(patch.object(revision, '_document', return_value=q1))
            stack.enter_context(patch.object(revised, '_planning', return_value=self.plan))
            checked = stack.enter_context(patch.object(revised, 'check_inputs'))
            stack.enter_context(patch.object(revision, '_previous', return_value=({'validated': 'previous'}, None, None, None, None)))
            current = stack.enter_context(patch.object(revision, '_current'))
            result = revised.observe_revised_predecessor(transport)
        observed.assert_called_once_with(transport, q1['proposal'], 2_000_000_000)
        restore.assert_called_once_with(transport, q1['proposal_key'])
        document.assert_called_once_with(transport, self.association)
        checked.assert_called_once_with(transport, self.plan['assignment'], slot['session']['intent']['inputs'])
        current.assert_called_once_with(transport, {'validated': 'previous'}, 2_000_000_000)
        return result

    def test_original_third_validator_slot_matches_plan(self):
        self.assertEqual(self.check(self.slot, self.q1), (self.q1, self.association))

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
                    self.check(slot, q1)


class RevisedResultRules(unittest.TestCase):
    def setUp(self):
        self.structural, self.association, self.record, self.plan, self.result = assessment_values()

    def check(self):
        with observation_ports(self.structural, self.association, self.record, self.plan, result=self.result) as ports:
            return revised.observe(ports.transport).document()

    def test_actual_session_identity_and_original_answer_accept(self):
        proof = self.check()
        observed = proof['semantic']['observed_result']
        self.assertEqual((observed['result_ref'], observed['observation']['session_id']),
                         ('result-original', 'validator-session'))
        self.assertEqual(observed['output'], self.result['output'])
        self.assertIsNot(observed['output'], self.result['output'])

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
                structural, association, record, plan, result = assessment_values()
                result['observation'][field] = value
                with self.assertRaises(admission.AdmissionError):
                    with observation_ports(structural, association, record, plan, result=result) as ports:
                        revised.observe(ports.transport)


class RowDatabase:
    """Readonly query port; real original._rows owns transaction/query ordering."""
    def __init__(self, rows):
        self.rows = rows
        self.in_transaction = False
        self.calls = []
        self.closed = False

    def execute(self, query, parameters=()):
        self.calls.append((query, parameters))
        if query == 'PRAGMA user_version':
            return SimpleNamespace(fetchone=lambda: (acceptance.SCHEMA_VERSION,))
        if query == 'SELECT key,value FROM meta':
            return SimpleNamespace(fetchall=lambda: [('suite', admission.SUITE), ('kind', acceptance.KIND)])
        if query.startswith('SELECT * FROM acceptances'):
            return copy.deepcopy(self.rows['acceptances'])
        if query.startswith('SELECT * FROM assessments'):
            return copy.deepcopy(self.rows['assessments'])
        if query == 'BEGIN': self.in_transaction = True
        elif query == 'ROLLBACK': self.in_transaction = False
        else: raise AssertionError('unexpected query: ' + query)

    def close(self):
        self.closed = True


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
        transport = transport_values()
        old, current = RowDatabase(self.rows), RowDatabase(self.rows)
        path = Path('/unit/ledger.sqlite3')
        with patch.object(original, '_ledger', return_value=(SimpleNamespace(db=old), path, (1, 2))) as ledger, \
                patch.object(revised.sqlite3, 'connect', return_value=current) as connect:
            result = revised._committed(transport, self.plan, self.validator)
        connect.assert_called_once_with(path.as_uri() + '?mode=ro', uri=True)
        self.assertEqual(ledger.call_count, 2)
        self.assertFalse(old.in_transaction)
        self.assertFalse(current.in_transaction)
        self.assertTrue(current.closed)
        task = self.plan['assignment']
        self.assertEqual(old.calls[1][1], (task['evidence_id'], task['request_id'], self.validator['result_ref']))
        self.assertEqual(old.calls[2][1], (task['evidence_id'], self.validator['result_ref']))
        self.assertEqual(old.calls[-1][0], 'ROLLBACK')
        self.assertEqual(current.calls[-1][0], 'ROLLBACK')
        return result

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
