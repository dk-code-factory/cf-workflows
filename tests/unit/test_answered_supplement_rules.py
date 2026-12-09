"""Answered supplement decisions on literal journals and retained/engine ports."""
import copy
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission, semantic
from cf_workflows import installed_selected_state as state
from cf_workflows import selected_claim_inputs as selected
from cf_workflows import selected_semantic_revision as revision
from cf_workflows.installed_semantics import SemanticTransport
from cf_workflows.validator_binding import BindingError
from tests.test_selected_semantic_rules import transport_values


class RetainedReadReached(BaseException):
    """The strict pair shape passed and reached the original retained reader."""


def question_values():
    inputs = dict(prompt='Resolve the original uncertainty.', evidence_id='original-evidence',
                  payload={'request_id': 'application-request', 'assessment': {'verdict': 'needs_clarification'}})
    session = dict(expected_identity='a' * 64, intent={'inputs': inputs})
    slot = dict(session=session, attempted=True, run_id='question-run', application_request='application-request')
    gate = dict(gate_id='original-gate', origin_run_id='question-run', job_id='clarify', step_id='question',
                evidence_id=inputs['evidence_id'], prompt=inputs['prompt'], payload=copy.deepcopy(inputs['payload']),
                state='accepted', answer={'answer_id': 'answer-2', 'evidence_id': inputs['evidence_id'],
                                          'value': {'action': 'supplement', 'text': 'Review only.'}})
    result = dict(version=1, plan_identity=session['expected_identity'],
                  session={'run_id': 'question-run', 'status': 'completed'}, gates=[gate])
    port = object.__new__(selected.SelectedClaimTransport)
    port.engine = Mock(spec=['lookup_session', 'read_gates'])
    port.engine.lookup_session.return_value = {'found': True, 'retained': {'run_id': 'question-run'}}
    port.engine.read_gates.return_value = result
    return port, slot, result


class UnitRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.write_bytes',
                       'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('supplement unit crossed I/O boundary: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        guard = patch('cf_workflows.installed_sessions.time.clock_gettime_ns', return_value=1_000_000_000)
        self.now = guard.start(); self.addCleanup(guard.stop)


class QuestionAnswerRules(UnitRules):
    def setUp(self):
        super().setUp()
        self.port, self.slot, self.result = question_values()

    def read(self):
        return SemanticTransport._read_slot(self.port, self.slot)

    def test_original_question_run_and_evidence_map_to_one_answer(self):
        mapped, raw = self.read()
        self.assertEqual(raw, self.result['gates'])
        [gate] = semantic.check_gates(mapped, 'application-request')
        self.assertEqual(gate['status'], 'answered')
        self.assertEqual(gate['answer'], {'answer_id': 'answer-2',
                                          'value': {'action': 'supplement', 'text': 'Review only.'}})
        self.port.engine.lookup_session.assert_called_once_with(session=self.slot['session'])
        self.port.engine.read_gates.assert_called_once_with(session=self.slot['session'], run_id='question-run')

    def test_foreign_actual_question_run_refuses(self):
        self.slot['run_id'] = 'foreign-question-run'
        with self.assertRaisesRegex(BindingError, 'another retained run'):
            self.read()
        self.port.engine.read_gates.assert_not_called()

    def test_wrong_actual_answer_evidence_refuses_before_revision_compilation(self):
        self.result['gates'][0]['answer']['evidence_id'] = 'foreign-evidence'
        with self.assertRaisesRegex(BindingError, 'pinned to its gate evidence'):
            self.read()

    def test_gate_origin_job_step_evidence_prompt_and_payload_remain_original(self):
        for field in ('origin_run_id', 'job_id', 'step_id', 'evidence_id', 'prompt', 'payload'):
            with self.subTest(field=field):
                port, slot, result = question_values()
                result['gates'][0][field] = 'foreign'
                with self.assertRaisesRegex(BindingError, 'immutable request'):
                    SemanticTransport._read_slot(port, slot)

    def test_foreign_result_plan_or_run_identity_and_gate_type_refuse(self):
        for field, value in (('version', 2), ('plan_identity', 'foreign'),
                             ('session', {'run_id': 'foreign'}), ('gates', {})):
            with self.subTest(field=field):
                port, slot, result = question_values()
                result[field] = value
                with self.assertRaisesRegex(BindingError, 'another original session'):
                    SemanticTransport._read_slot(port, slot)

    def test_unresolved_question_lookup_stays_pending_without_reading_answer(self):
        self.port.engine.lookup_session.return_value = {'found': False}
        with self.assertRaises(semantic.SessionPending) as pending:
            self.read()
        self.assertEqual(pending.exception.status, 'waiting')
        self.port.engine.read_gates.assert_not_called()

    def test_unanswered_gate_cannot_be_relabelled_as_answered(self):
        self.result['gates'][0].update(state='pending', answer=None)
        mapped, _ = self.read()
        [gate] = semantic.check_gates(mapped, 'application-request')
        self.assertEqual((gate['status'], gate['answer']), ('waiting', None))


class StrictOriginalPairRules(UnitRules):
    def setUp(self):
        super().setUp()
        self.port = transport_values()
        self.slots = [dict(attempted=True, run_id='validator-run', session={'purpose': 'validation'}),
                      dict(attempted=True, run_id='question-run', session={'purpose': 'clarification'})]
        self.port._selected_slots = Mock(return_value=self.slots)

    def test_valid_original_pair_reaches_the_real_original_retained_reader(self):
        _, fixed = revision._location(self.port)
        with patch.object(state, 'load', side_effect=RetainedReadReached) as reader, \
                self.assertRaises(RetainedReadReached):
            revision._observe_original(self.port, {}, 2_000_000_000)
        reader.assert_called_once_with(self.port.retained_root, fixed['previous_proposal_key'],
                                       self.port.context['scope'], state.raw_inputs(self.port.context))

    def test_missing_extra_unattempted_runless_or_reordered_slots_refuse_before_read(self):
        candidates = ([], self.slots[:1], self.slots + [copy.deepcopy(self.slots[0])],
                      list(reversed(self.slots)),
                      [{**self.slots[0], 'attempted': False}, self.slots[1]],
                      [self.slots[0], {**self.slots[1], 'run_id': ''}])
        for slots in candidates:
            with self.subTest(slots=slots):
                self.port._selected_slots.return_value = slots
                with patch.object(state, 'load', side_effect=AssertionError('invalid pair read retained source')), \
                        self.assertRaisesRegex(BindingError, 'exactly the original validator and question'):
                    revision._observe_original(self.port, {}, 2_000_000_000)


class PreparationOwnershipRules(UnitRules):
    def setUp(self):
        super().setUp()
        self.port = transport_values()
        self.port._selected_supplement = None
        self.port._selected_supplement_preparation = None
        self.stem, self.fixed = revision._location(self.port)
        self.records = {self.port.retained_root / (self.stem + '.reserved'): self.fixed,
                        self.port.retained_root / (self.stem + '.json'): {'prepared': True}}
        guard = patch('cf_workflows.selected_semantic_revision.os.path.lexists',
                      side_effect=lambda path: path in self.records)
        self.exists = guard.start(); self.addCleanup(guard.stop)

    def test_original_location_binds_owner_raw_values_previous_proposal_and_first_ordinal(self):
        self.assertTrue(revision._present(self.port, self.stem))
        self.assertEqual(self.fixed['scope'], self.port.context['scope'])
        self.assertEqual(self.fixed['raw_request_value_sha256'], admission.digest(self.port.context['request']))
        raw = state.raw_inputs(self.port.context)
        self.assertEqual(self.fixed['previous_proposal_key'], state.proposal_key(self.port.context['scope'], raw,
                         {name: raw[name] for name in ('configuration', 'invocation')}, None))
        self.assertEqual(self.fixed['supplement_ordinal'], 1)

    def test_missing_reservation_never_recreates_witness(self):
        del self.records[self.port.retained_root / (self.stem + '.reserved')]
        with self.assertRaisesRegex(BindingError, 'partial supplement publication'):
            revision._present(self.port, self.stem)
        self.assertEqual(len(self.records), 1)

    def test_missing_receipt_is_partial_and_fully_absent_publication_is_not_complete(self):
        del self.records[self.port.retained_root / (self.stem + '.json')]
        with self.assertRaisesRegex(BindingError, 'partial supplement publication'):
            revision._present(self.port, self.stem)
        self.records.clear()
        self.assertFalse(revision._present(self.port, self.stem))

    def test_changed_raw_original_request_values_refuse(self):
        self.port._selected_supplement_preparation = object()
        self.port.context['request']['inputs']['request'] = {'instructions': 'changed'}
        with self.assertRaisesRegex(BindingError, 'preparation is missing'):
            revision.observe(self.port)
        self.assertIsNone(self.port._selected_supplement_preparation)
        self.assertEqual(len(self.records), 2)

    def test_wrong_owner_scope_refuses(self):
        self.port._selected_supplement_preparation = object()
        self.port.context['scope']['request_id'] = 'foreign-owner'
        with self.assertRaisesRegex(admission.AdmissionError, 'another invocation'):
            revision.observe(self.port)
        self.assertIsNone(self.port._selected_supplement_preparation)
        self.assertEqual(len(self.records), 2)

    def test_expired_original_carrier_refuses_without_new_end_or_retained_read(self):
        self.now.return_value = 2_000_000_000
        self.port._selected_supplement_preparation = object()
        with self.assertRaisesRegex(admission.AdmissionError, 'elapsed'):
            revision.observe(self.port)
        self.exists.assert_not_called()
        self.assertEqual(self.port._caller_deadline['end_ns'], 2_000_000_000)
        self.assertIsNone(self.port._selected_supplement_preparation)

    def test_unanswered_original_has_no_preparation_authority(self):
        self.records.clear()
        with self.assertRaisesRegex(BindingError, 'preparation is missing'):
            revision.observe(self.port)
        self.assertIsNone(self.port._selected_supplement_preparation)

    def test_unsealed_subclass_cannot_enter_answered_supplement_path(self):
        class Foreign(selected.SelectedClaimTransport):
            pass
        foreign = object.__new__(Foreign)
        foreign.inspect_only = False
        with self.assertRaisesRegex(BindingError, 'exact canonical transport'):
            revision.observe(foreign)
        self.exists.assert_not_called()

    def test_inspection_only_transport_cannot_observe_a_supplement(self):
        self.port.inspect_only = True
        with self.assertRaisesRegex(BindingError, 'exact canonical transport'):
            revision.observe(self.port)
        self.exists.assert_not_called()


class SupplementSealRules(UnitRules):
    def test_handwritten_constructors_and_foreign_seals_cannot_create_preparation(self):
        for seal in (None, object(), True, {'answered': True}):
            with self.subTest(seal=type(seal).__name__):
                with self.assertRaisesRegex(BindingError, 'original compiler'):
                    revision.SelectedSupplementPreparation({'accepted': True}, _seal=seal)
                with self.assertRaisesRegex(BindingError, 'original journal'):
                    revision._AnsweredSupplement({'answer': True}, 2_000_000_000, _seal=seal)

    def test_internal_sealed_values_are_canonical_and_documents_are_detached(self):
        value = {'kind': 'explicit-unit-value', 'nested': {'answer': 'original'}}
        prepared = revision.SelectedSupplementPreparation(value, _seal=revision._SEAL)
        answer = revision._AnsweredSupplement(value, 2_000_000_000, _seal=revision._SEAL)
        expected = admission.canonical(value)
        value['nested']['answer'] = 'changed'
        prepared.document()['nested']['answer'] = 'changed again'
        self.assertEqual(prepared.content, expected)
        self.assertEqual(answer.content, expected)
        self.assertEqual(prepared.document()['nested']['answer'], 'original')
        self.assertEqual(answer.end_ns, 2_000_000_000)

    def test_real_seal_reader_requires_exact_association_and_original_caller_end(self):
        port = transport_values()
        value = {'previous': 'a' * 64, 'proposal': {'configuration': None, 'invocation': {}}}
        port._selected_supplement = revision._AnsweredSupplement(value, 2_000_000_000, _seal=revision._SEAL)
        seal, document = revision._seal(port)
        self.assertIs(seal, port._selected_supplement)
        self.assertEqual(document, value)
        document['proposal']['invocation']['changed'] = True
        self.assertEqual(revision._seal(port)[1], value)
        port._caller_deadline['end_ns'] += 1
        with self.assertRaisesRegex(BindingError, 'caller end changed'):
            revision._seal(port)

    def test_missing_or_handwritten_association_cannot_be_read_as_sealed(self):
        port = transport_values()
        for seal in (None, {'answered': True}, object()):
            with self.subTest(seal=type(seal).__name__):
                port._selected_supplement = seal
                with self.assertRaisesRegex(BindingError, 'sealed original association'):
                    revision._seal(port)
