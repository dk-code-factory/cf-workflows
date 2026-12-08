"""Original ledger rules on literal compiler values and retained read ports."""
import copy
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from cf_workflows import acceptance, admission, semantic
from cf_workflows import installed_selected_state as state
from cf_workflows import selected_semantic_ledger as ledger_proof
from cf_workflows.installed_semantics import DeferredLedger, SemanticTransport
from cf_workflows.validator_binding import BindingError
from tests.test_original_claim_rules import original_pair
from tests.test_selected_semantic_rules import memory_reader, transport_values


def original_values():
    port, outcome, slot, receipt = original_pair()
    structural = port._selected_structural
    task = slot['session']['intent']['inputs']['input']['assignment']
    units = acceptance.units(structural)
    split = dict(units=units, subjects=copy.deepcopy(units), reused=[],
                 invalidated={unit['identity']: ['new'] for unit in units})
    plan = dict(application_request=task['request_id'], assignment=task, split=split,
                proposal_key=receipt['proposal_key'], prepared_digest='e' * 64)
    plan['correlation'] = 'cfg-validation-' + admission.digest({'claim': task['claim'], 'answers': []})[:40]
    slot['session']['correlation_key'] = plan['correlation']
    record = dict(revision=None, prepared_digest=plan['prepared_digest'])
    return port, structural, plan, record, slot, receipt


class UnitRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.write_bytes',
                       'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('original ledger unit crossed I/O boundary: ' + target))
            guard.start(); self.addCleanup(guard.stop)


class OriginalPlanRules(UnitRules):
    def setUp(self):
        super().setUp()
        self.port, self.structural, self.plan, self.record, self.slot, self.receipt = original_values()

    def test_real_unit_projection_and_whole_assignment_match_original_plan(self):
        ledger_proof._check_plan_source(self.plan, self.record, self.structural)
        ledger_proof._check_correlation(self.plan, self.plan['assignment'])
        self.assertTrue(self.plan['split']['subjects'])
        self.assertEqual(self.plan['split']['reused'], [])

    def test_original_source_revision_prepared_digest_and_fresh_split_are_bound(self):
        for field in ('revision', 'prepared_digest', 'units', 'subjects', 'reused', 'invalidated'):
            with self.subTest(field=field):
                _, structural, plan, record, _, _ = original_values()
                if field in record:
                    record[field] = 'foreign'
                elif field == 'invalidated':
                    plan['split'][field] = {}
                else:
                    plan['split'][field] = [{'foreign': True}] if field == 'reused' else []
                with self.assertRaisesRegex(BindingError, 'canonical source'):
                    ledger_proof._check_plan_source(plan, record, structural)

    def test_whole_task_is_recomputed_from_independent_structural_input(self):
        for field, value in (('request_id', 'foreign'), ('tools', 'write'), ('skills', ['foreign']),
                             ('publication', True), ('subjects', []), ('clarifications', [{'foreign': True}])):
            with self.subTest(field=field):
                plan = copy.deepcopy(self.plan)
                plan['assignment'][field] = value
                with self.assertRaisesRegex(BindingError, 'canonical source'):
                    ledger_proof._check_plan_source(plan, self.record, self.structural)

    def test_physical_correlation_binds_original_request_and_claim(self):
        for field in ('application_request', 'correlation', 'claim'):
            with self.subTest(field=field):
                plan = copy.deepcopy(self.plan)
                if field == 'claim':
                    plan['assignment']['claim'] = 'foreign'
                else:
                    plan[field] = 'foreign'
                with self.assertRaisesRegex(BindingError, 'physical correlation'):
                    ledger_proof._check_correlation(plan, plan['assignment'])

    def test_noncanonical_split_hook_cannot_create_a_capture_or_proof(self):
        self.port._selected_original_ledger = None
        self.port._selected_assessment = None
        ledger_proof._capture_assessment_split(self.port, object(), self.structural, {},
            self.plan['application_request'], [], self.plan['split'])
        self.assertIsNone(self.port._selected_assessment)

    def test_reused_empty_or_clarified_split_stays_unqualified_before_ledger_reads(self):
        for field in ('reused', 'subjects', 'clarifications'):
            with self.subTest(field=field):
                _, structural, plan, _, _, _ = original_values()
                bound = object()
                self.port._selected_original_ledger = bound
                self.port._selected_assessment = None
                clarifications = [{'answer_id': 'answer-1'}] if field == 'clarifications' else []
                if field == 'reused':
                    plan['split']['reused'] = [{'foreign': True}]
                elif field == 'subjects':
                    plan['split']['subjects'] = []
                ledger_proof._capture_assessment_split(self.port, bound, structural, {},
                    plan['application_request'], clarifications, plan['split'])
                self.assertIsNone(self.port._selected_assessment)


class OriginalSlotAndResultRules(UnitRules):
    def setUp(self):
        super().setUp()
        self.port, _, self.plan, _, self.slot, self.receipt = original_values()
        self.task = self.plan['assignment']

    def observed(self):
        return SemanticTransport._validator_result(self.port, self.task, self.slot['session'],
            self.receipt['pure_report'], {'run_id': self.slot['run_id']})

    def test_genuine_original_run_proposal_assignment_and_result_accept(self):
        ledger_proof._check_slot_run(self.slot, self.plan)
        ledger_proof._check_slot_proposal(self.slot, self.receipt, self.plan['proposal_key'], self.task)
        reference, session, verdict = ledger_proof._accepted_result(self.observed(), self.task)
        self.assertTrue(reference)
        self.assertEqual(session, 'worker-1')
        self.assertEqual(verdict['verdict'], 'accepted')

    def test_slot_attempt_application_and_nonempty_string_run_are_required(self):
        for field, value in (('attempted', False), ('application_request', 'foreign'),
                             ('run_id', ''), ('run_id', None), ('run_id', True), ('run_id', 3)):
            with self.subTest(field=field, value=value):
                slot = copy.deepcopy(self.slot)
                slot[field] = value
                with self.assertRaisesRegex(BindingError, 'no retained run'):
                    ledger_proof._check_slot_run(slot, self.plan)

    def test_slot_receipt_and_assignment_belong_to_the_original_proposal(self):
        receipt = copy.deepcopy(self.receipt)
        receipt['proposal_key'] = 'foreign'
        with self.assertRaisesRegex(BindingError, 'another canonical proposal'):
            ledger_proof._check_slot_proposal(self.slot, receipt, self.plan['proposal_key'], self.task)
        slot = copy.deepcopy(self.slot)
        slot['session']['intent']['inputs']['input']['assignment']['request_id'] = 'foreign'
        with self.assertRaisesRegex(BindingError, 'another canonical proposal'):
            ledger_proof._check_slot_proposal(slot, self.receipt, self.plan['proposal_key'], self.task)

    def test_changed_current_validator_policy_refuses_original_ledger_proof(self):
        raw = self.port.engine.session_result.return_value
        raw['policy']['grant']['native_tools'] = ['Read']
        with self.assertRaisesRegex(admission.AdmissionError, 'no native tools'):
            self.observed()

    def test_changed_current_accepted_verdict_refuses_original_ledger_proof(self):
        raw = self.port.engine.session_result.return_value
        raw['structured'].update(verdict='rejected', conflicts=[{'id': 'conflict',
            'paths': ['invocation.prompts[0]'], 'detail': 'Exact original conflict.'}])
        with self.assertRaisesRegex(BindingError, 'did not accept'):
            ledger_proof._accepted_result(self.observed(), self.task)

    def test_blocked_or_clarification_verdict_cannot_be_accepted_proof(self):
        for verdict in ('blocked', 'needs_clarification'):
            with self.subTest(verdict=verdict):
                result = self.observed()
                result['output'].update(verdict=verdict, uncertainties=[] if verdict == 'blocked' else [{
                    'id': 'u1', 'paths': ['invocation.prompts[0]'], 'question': 'What is intended?'}])
                with self.assertRaisesRegex(BindingError, 'did not accept'):
                    ledger_proof._accepted_result(result, self.task)


class OriginalCommittedRowRules(UnitRules):
    def setUp(self):
        super().setUp()
        _, _, self.plan, _, _, _ = original_values()
        task = self.plan['assignment']
        self.validator = dict(session_id='worker-1', result_ref='original-result')
        units = self.plan['split']['subjects']
        self.rows = dict(acceptances=[dict(seq=1, unit=unit['key'], identity=unit['identity'],
                        components=acceptance.dumps(unit['components']), requires='[]', answers='[]',
                        session_id=self.validator['session_id'], result_ref=self.validator['result_ref'],
                        evidence_id=task['evidence_id'], request_id=task['request_id']) for unit in units],
                        assessments=[dict(seq=1, evidence_id=task['evidence_id'],
                        result_ref=self.validator['result_ref'], units=acceptance.dumps(sorted(unit['key'] for unit in units)),
                        requires='[]')])

    def check(self):
        ledger_proof._check_committed_rows(self.rows, self.plan, self.validator)

    def test_exact_rows_preserve_original_tokens_and_input_values(self):
        saved = copy.deepcopy(self.rows)
        self.check()
        self.assertEqual(self.rows, saved)

    def test_missing_assessment_row_refuses_without_repair(self):
        self.rows['assessments'] = []
        with self.assertRaisesRegex(BindingError, 'missing or duplicated'):
            self.check()

    def test_changed_committed_acceptance_raw_tokens_refuse(self):
        self.rows['acceptances'][0]['requires'] = '[ ]'
        with self.assertRaisesRegex(BindingError, 'actual assessment'):
            self.check()

    def test_changed_committed_session_id_refuses_original_result_association(self):
        self.rows['acceptances'][0]['session_id'] = 'foreign'
        with self.assertRaisesRegex(BindingError, 'actual assessment'):
            self.check()

    def test_changed_committed_assessment_membership_refuses(self):
        self.rows['assessments'][0]['units'] = '[]'
        with self.assertRaisesRegex(BindingError, 'judged units'):
            self.check()

    def test_unit_identity_components_answers_and_exact_row_schema_are_bound(self):
        for field in ('unit', 'identity', 'components', 'answers', 'extra'):
            with self.subTest(field=field):
                saved = copy.deepcopy(self.rows)
                self.rows['acceptances'][0][field] = 'foreign'
                with self.assertRaises((BindingError, admission.AdmissionError)):
                    self.check()
                self.rows = saved

    def test_duplicate_rows_and_assessment_requires_refuse(self):
        for collection in ('acceptances', 'assessments'):
            saved = copy.deepcopy(self.rows)
            self.rows[collection] *= 2
            with self.assertRaisesRegex(BindingError, 'missing or duplicated'):
                self.check()
            self.rows = saved
        self.rows['assessments'][0]['requires'] = '[ ]'
        with self.assertRaisesRegex(BindingError, 'judged units'):
            self.check()


class OriginalBindingAndProofRules(UnitRules):
    def setUp(self):
        super().setUp()
        self.port = transport_values()

    def test_canonical_deferred_ledger_binding_is_lazy_and_clears_old_proofs(self):
        deferred = self.port.deferred_ledger()
        self.assertIsNone(deferred.ledger)
        self.port._selected_assessment = object()
        self.port._selected_ledger_inputs = object()
        self.port._selected_claim_inputs = object()
        ledger_proof.bind(self.port, deferred)
        self.assertIs(self.port._selected_original_ledger, deferred)
        for attr in ('_selected_assessment', '_selected_ledger_inputs', '_selected_claim_inputs'):
            self.assertIsNone(getattr(self.port, attr))
        self.assertIsNone(deferred.ledger)

    def test_arbitrary_ledger_opener_refuses_before_validator(self):
        opener = Mock(return_value=object())
        foreign = DeferredLedger(opener)
        self.port._selected_original_ledger = object()
        with self.assertRaisesRegex(BindingError, 'opener differs'):
            ledger_proof.bind(self.port, foreign)
        opener.assert_not_called()
        self.assertIsNone(self.port._selected_original_ledger)

    def test_other_transport_ledger_and_foreign_bound_opener_types_refuse(self):
        with self.assertRaisesRegex(BindingError, 'foreign original ledger transport'):
            ledger_proof.bind(object(), None)
        with self.assertRaisesRegex(BindingError, 'type differs'):
            ledger_proof.bind(self.port, object())
        other = transport_values()
        with self.assertRaisesRegex(BindingError, 'opener differs'):
            ledger_proof.bind(self.port, other.deferred_ledger())

    def test_handwritten_accepted_proof_and_capture_refuse_every_foreign_seal(self):
        for seal in (None, object(), True, {'accepted': True}):
            with self.subTest(seal=type(seal).__name__):
                with self.assertRaisesRegex(BindingError, 'canonical producer'):
                    ledger_proof.OriginalLedgerInputs({'accepted': True}, _seal=seal)
                with self.assertRaisesRegex(BindingError, 'original planning boundary'):
                    ledger_proof._CapturedAssessment({'accepted': True}, _seal=seal)

    def test_internal_sealed_values_are_canonical_copies_with_detached_documents(self):
        value = {'kind': 'explicit-unit-value', 'nested': {'text': 'original'}}
        proof = ledger_proof.OriginalLedgerInputs(value, _seal=ledger_proof._SEAL)
        capture = ledger_proof._CapturedAssessment(value, _seal=ledger_proof._SEAL)
        canonical = admission.canonical(value)
        value['nested']['text'] = 'changed'
        proof.document()['nested']['text'] = 'changed again'
        self.assertEqual(proof.content, canonical)
        self.assertEqual(capture.content, canonical)
        self.assertEqual(proof.document()['nested']['text'], 'original')


class OriginalPlanningRecordRules(UnitRules):
    def setUp(self):
        super().setUp()
        self.port = transport_values()
        self.port.enclosing_root = Path('/unit/retained')
        self.port.request_key = 'request-key'
        self.port._selected_ledger_inputs = None
        # No enclosing records exist in this port. The real scope guard still
        # checks path safety; only filesystem metadata/read ports are replaced.
        for name in ('exists', 'is_symlink'):
            guard = patch.object(Path, name, return_value=False)
            guard.start(); self.addCleanup(guard.stop)
        self.stem, _, proposal, key = ledger_proof._location(self.port)
        self.plan = dict(version=2, kind='selected-original-assessment-split-v2',
            scope=copy.deepcopy(self.port.context['scope']), raw_request=copy.deepcopy(self.port.context['request']),
            proposal_key=key, proposal=proposal, prepared_digest='e' * 64, ledger='/unit/ledger.sqlite3',
            correlation='correlation', application_request='application-request',
            split={'units': [], 'subjects': [], 'reused': [], 'invalidated': {}}, assignment={})
        self.plan['key'] = admission.digest(self.plan)
        self.records = {self.stem + '.json': self.plan, self.stem + '.reserved': {'key': self.plan['key']}}
        reader = patch.object(state, 'read', side_effect=memory_reader(self.port, self.records))
        self.reader = reader.start(); self.addCleanup(reader.stop)

    def test_original_plan_and_reservation_use_exact_request_keys(self):
        self.assertEqual(ledger_proof._planning(self.port), self.plan)
        self.assertEqual([call.args[1] for call in self.reader.call_args_list], list(self.records))

    def test_rehashed_foreign_scope_raw_request_proposal_and_reservation_refuse(self):
        for field in ('scope', 'raw_request', 'proposal_key', 'proposal', 'reservation'):
            with self.subTest(field=field):
                saved = copy.deepcopy(self.plan)
                reservation = self.stem + '.reserved'
                if field == 'reservation':
                    self.records[reservation]['key'] = '0' * 64
                else:
                    self.plan[field] = {'foreign': True} if isinstance(self.plan[field], dict) else 'foreign'
                    self.plan['key'] = admission.digest({k: v for k, v in self.plan.items() if k != 'key'})
                    self.records[reservation]['key'] = self.plan['key']
                with self.assertRaisesRegex(BindingError, 'planning identity differs'):
                    ledger_proof._planning(self.port)
                self.plan.clear(); self.plan.update(saved)
                self.records[reservation]['key'] = self.plan['key']

    def test_plan_version_kind_hash_and_schema_refuse(self):
        for field, value in (('version', True), ('version', 1), ('kind', 'foreign'),
                             ('key', '0' * 64), ('extra', True)):
            with self.subTest(field=field, value=value):
                saved = copy.deepcopy(self.plan)
                self.plan[field] = value
                with self.assertRaises((BindingError, admission.AdmissionError)):
                    ledger_proof._planning(self.port)
                self.plan.clear(); self.plan.update(saved)

    def test_changed_original_request_values_refuse_and_clear_old_seal(self):
        self.assertEqual(ledger_proof._planning(self.port), self.plan)
        self.port._selected_ledger_inputs = object()
        self.port.context['request']['inputs']['request'] = {'instructions': 'foreign'}
        with self.assertRaises(KeyError):
            self.port._original_ledger_inputs()
        self.assertIsNone(self.port._selected_ledger_inputs)

    def test_handwritten_observer_without_original_journal_refuses(self):
        self.records.clear()
        with self.assertRaises(KeyError):
            ledger_proof.observe(self.port)

    def test_structural_only_cannot_mint_an_original_ledger_proof(self):
        self.records.clear()
        self.port._selected_structural = {'preflight': 'semantic_required'}
        self.port._selected_ledger_inputs = object()
        with self.assertRaises(KeyError):
            self.port._original_ledger_inputs()
        self.assertIsNone(self.port._selected_ledger_inputs)

    def test_typed_input_whole_task_and_detached_files_are_bound(self):
        task = {'role': 'fixed-validator'}
        legacy = {'prompt': 'Validate.', 'input': {'assignment': task, 'files': {'SKILL.md': 'Read only.'}}}
        plan = {'assignment': task, 'key': 'a' * 64}
        result = ledger_proof._typed_inputs(task, legacy, plan)
        self.assertEqual(result['input'].pop('original_assessment'), {
            'version': 2, 'kind': 'selected-original-assessment-input-v2', 'planning_key': plan['key']})
        result['input']['files']['SKILL.md'] = 'changed'
        self.assertEqual(legacy['input']['files']['SKILL.md'], 'Read only.')
        with self.assertRaisesRegex(BindingError, 'task differs'):
            ledger_proof._typed_inputs({'role': 'foreign'}, legacy, plan)
