"""Selected semantic rules with in-memory state and narrow result/read ports.

Workflow creation, disk publication and reopened-ledger checks live in the
integration fixtures. These tests exercise the production guards directly.
"""
import copy
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission, semantic, validator_binding
from cf_workflows import installed_selected_state as state
from cf_workflows import selected_claim_inputs as selected
from cf_workflows import selected_semantic_ledger as ledger_proof
from cf_workflows import selected_semantic_revised as revised
from cf_workflows.installed_semantics import SemanticTransport
from cf_workflows.validator_binding import BindingError


def transport_values():
    # Bypass the I/O-owning constructor; retain the real transport type and
    # caller-deadline implementation required by the association guards.
    transport = object.__new__(selected.SelectedClaimTransport)
    scope = dict(version=1, request_id='original-request', request_digest='a' * 64,
                 skill='dk-pr-fix', workspace='/unit/workspace', original_root='/unit/install',
                 original_digest='b' * 64, host_digest='c' * 64)
    transport.context = dict(scope=scope, skill=scope['skill'],
                            package_digest=scope['original_digest'], host_digest=scope['host_digest'],
                            request={'inputs': {'configuration': {}, 'invocation': {}}})
    transport.inspect_only = False
    transport.retained_root = Path('/unit/retained')
    transport._caller_deadline = dict(version=1, clock='linux-clock-monotonic-v1',
                                     end_ns=2_000_000_000, scope=copy.deepcopy(scope))
    transport._selected_proposal = {'configuration': {}, 'invocation': {}}
    transport._selected_prepared = {'profiles': {'read-only'}}
    transport._selected_structural = {'request_id': 'structural-request'}
    transport._selected_target = {'identity': 'd' * 64}
    transport._selected_proof = {'prepared_digest': 'e' * 64}
    transport._selected_record = {'key': 'f' * 64, 'prepared_digest': 'e' * 64}
    return transport


def planning_values(transport):
    stem, fixed = revised._location(transport)
    plan = dict(version=1, kind='selected-revised-assessment-split-v1',
                scope=copy.deepcopy(transport.context['scope']),
                raw_request=copy.deepcopy(transport.context['request']),
                q1_receipt_key='1' * 64, q1_original_proposal_key=fixed['previous_proposal_key'],
                proposal_key=transport._selected_record['key'],
                proposal=copy.deepcopy(transport._selected_proposal), revision={}, prepared_digest='e' * 64,
                ledger='/unit/ledger.sqlite', application_request='application-request',
                structural_request='structural-request', correlation='correlation', clarifications=[],
                split={'subjects': [], 'units': [], 'reused': [], 'invalidated': {}},
                assignment={'clarifications': []})
    plan['key'] = admission.digest(plan)
    return plan, {stem + '.json': plan, stem + '.reserved': {**fixed, 'key': plan['key']}}


def memory_reader(transport, records):
    def read(root, relative):
        if root != transport.retained_root:
            raise AssertionError('unexpected retained root')
        return copy.deepcopy(records[relative])
    return read


class ProjectionAssociationRules(unittest.TestCase):
    def setUp(self):
        self.transport = transport_values()
        self.outcome = {'assessment': {'request_id': 'application-request', 'summary': 'Accepted.'}}
        self.clock = patch('cf_workflows.installed_sessions.time.clock_gettime_ns', return_value=1_000_000_000)
        self.now = self.clock.start(); self.addCleanup(self.clock.stop)
        self.association = revised._ProjectionAssociation(
            self.transport, self.outcome, 'application-request', 2_000_000_000, _seal=revised._SEAL)

    def consume(self, transport=None, outcome=None):
        return revised._consume_projection_association(
            self.transport if transport is None else transport,
            self.outcome if outcome is None else outcome, self.association)

    def test_genuine_set_values_are_copied_without_serialization_or_aliasing(self):
        current = self.transport._selected_prepared['profiles']
        saved = self.association.content['prepared']['profiles']
        self.assertIsInstance(saved, set)
        self.assertEqual(saved, current)
        self.assertIsNot(saved, current)
        current.add('changed-after-observation')
        with self.assertRaisesRegex(BindingError, 'changed after'):
            self.consume()
        self.assertEqual(saved, {'read-only'})
        self.assertFalse(self.association.used)

    def test_foreign_actual_transport_refuses_stack_association(self):
        with self.assertRaisesRegex(BindingError, 'foreign'):
            self.consume(transport=copy.copy(self.transport))
        self.assertFalse(self.association.used)

    def test_changed_actual_outcome_refuses_stack_association(self):
        changed = copy.deepcopy(self.outcome)
        changed['assessment']['summary'] = 'Changed.'
        with self.assertRaisesRegex(BindingError, 'changed after'):
            self.consume(outcome=changed)
        self.assertFalse(self.association.used)

    def test_changed_actual_current_record_refuses_stack_association(self):
        self.transport._selected_record['prepared_digest'] = '0' * 64
        with self.assertRaisesRegex(BindingError, 'changed after'):
            self.consume()
        self.assertFalse(self.association.used)

    def test_every_snapshot_field_remains_bound(self):
        for attribute in ('context', '_selected_proposal', '_selected_prepared',
                          '_selected_structural', '_selected_target', '_selected_proof'):
            with self.subTest(attribute=attribute):
                original = getattr(self.transport, attribute)
                setattr(self.transport, attribute, {**original, 'changed': True})
                try:
                    with self.assertRaisesRegex(BindingError, 'changed after'):
                        self.consume()
                    self.assertFalse(self.association.used)
                finally:
                    setattr(self.transport, attribute, original)

    def test_original_end_expired_before_projection_refuses_without_consuming(self):
        self.now.return_value = self.association.end_ns
        with self.assertRaisesRegex(admission.AdmissionError, 'elapsed'):
            self.consume()
        self.assertFalse(self.association.used)

    def test_actual_consumed_stack_association_cannot_be_reused(self):
        self.assertEqual(self.consume(), 'application-request')
        self.assertTrue(self.association.used)
        with self.assertRaisesRegex(BindingError, 'already consumed'):
            self.consume()

    def test_handwritten_association_has_no_original_seal(self):
        with self.assertRaisesRegex(BindingError, 'requires the actual Q2 observation'):
            revised._ProjectionAssociation(self.transport, self.outcome, 'invented', 2_000_000_000)


class RevisedInputRules(unittest.TestCase):
    def setUp(self):
        self.transport = transport_values()
        self.plan, records = planning_values(self.transport)
        self.reader = patch.object(state, 'read', side_effect=memory_reader(self.transport, records))
        self.reader.start(); self.addCleanup(self.reader.stop)
        self.task = self.plan['assignment']
        self.legacy = {'prompt': 'Validate this proposal.', 'input': {'assignment': self.task, 'files': []}}
        self.inputs = revised._typed_inputs(self.task, self.legacy, self.plan)

    def check(self, inputs):
        # Marker validation must reject before source loading or compilation.
        with patch.object(validator_binding, 'validate_inputs', side_effect=AssertionError('unexpected source loading')):
            revised.check_inputs(self.transport, self.task, inputs)

    def test_typed_input_preserves_legacy_values_without_aliasing(self):
        self.assertEqual(set(self.inputs), {'prompt', 'input'})
        self.assertEqual(self.inputs['input']['original_revision_assessment'], {
            'version': 1, 'kind': 'selected-revised-assessment-input-v1',
            'planning_key': self.plan['key'], 'q1_preparation_key': self.plan['q1_receipt_key']})
        del self.inputs['input']['original_revision_assessment']
        self.assertEqual(self.inputs, self.legacy)
        self.inputs['input']['files'].append({'path': 'changed'})
        self.assertEqual(self.legacy['input']['files'], [])

    def test_boolean_marker_version_is_not_integer_version(self):
        self.inputs['input']['original_revision_assessment']['version'] = True
        with self.assertRaisesRegex(BindingError, 'revised typed input binding differs'):
            self.check(self.inputs)

    def test_extra_marker_field_refuses(self):
        self.inputs['input']['original_revision_assessment']['authority'] = 'accepted'
        with self.assertRaisesRegex(admission.AdmissionError, 'revised marker'):
            self.check(self.inputs)

    def test_marker_identity_fields_refuse(self):
        for field, value in (('version', 0), ('kind', 'foreign-kind'),
                             ('planning_key', '0' * 64), ('q1_preparation_key', '0' * 64)):
            with self.subTest(field=field):
                inputs = copy.deepcopy(self.inputs)
                inputs['input']['original_revision_assessment'][field] = value
                with self.assertRaisesRegex(BindingError, 'revised typed input binding differs'):
                    self.check(inputs)

    def test_old_u0_parser_never_accepts_revised_typed_input(self):
        # This parser has a different upstream plan reader. Supply its read
        # result and exercise its real, closed input schema.
        with patch.object(ledger_proof, '_planning', return_value={}), \
                self.assertRaisesRegex(admission.AdmissionError, 'original assessment input'):
            ledger_proof.check_inputs(self.transport, self.task, self.inputs)


class RevisedPlanningRules(unittest.TestCase):
    def test_valid_plan_and_reservation_are_read_from_the_expected_keys(self):
        transport = transport_values()
        plan, records = planning_values(transport)
        with patch.object(state, 'read', side_effect=memory_reader(transport, records)) as reader:
            self.assertEqual(revised._planning(transport), plan)
        self.assertEqual([call.args[1] for call in reader.call_args_list], list(records))

    def test_rehashed_foreign_identity_or_reservation_refuses(self):
        for field in ('scope', 'raw_request', 'q1_original_proposal_key', 'reservation'):
            with self.subTest(field=field):
                transport = transport_values()
                plan, records = planning_values(transport)
                _, reservation = records
                if field == 'reservation':
                    records[reservation]['key'] = '0' * 64
                else:
                    plan[field] = 'foreign' if field == 'q1_original_proposal_key' else {'foreign': True}
                    plan['key'] = admission.digest({k: v for k, v in plan.items() if k != 'key'})
                    records[reservation]['key'] = plan['key']
                with patch.object(state, 'read', side_effect=memory_reader(transport, records)), \
                        self.assertRaisesRegex(BindingError, 'revised planning identity differs'):
                    revised._planning(transport)


class OriginalInputRules(unittest.TestCase):
    def setUp(self):
        self.transport = transport_values()
        self.transport._selected_original_ledger = object()
        self.task = {'publication': False}
        self.plan = {'key': 'a' * 64, 'assignment': self.task}
        self.legacy = {'prompt': 'Validate this proposal.',
                       'input': {'assignment': self.task, 'files': {'SKILL.md': 'Read only.'}}}
        self.inputs = ledger_proof._typed_inputs(self.task, self.legacy, self.plan)

    def marker_injury(self, change, error, message):
        change(self.inputs)
        with patch.object(ledger_proof, '_planning', return_value=self.plan), \
                patch.object(validator_binding, 'validate_inputs', side_effect=AssertionError('unexpected source loading')):
            with self.assertRaisesRegex(error, message):
                self.transport._check_original_task(self.task, self.inputs)

    def test_missing_marker_cannot_silently_use_old_v1_parser(self):
        self.marker_injury(lambda v: v['input'].pop('original_assessment'),
                           admission.AdmissionError, 'original assessment input')

    def test_extra_marker_field_refuses(self):
        self.marker_injury(lambda v: v['input']['original_assessment'].update(permission=True),
                           admission.AdmissionError, 'original assessment binding')

    def test_boolean_marker_version_refuses(self):
        self.marker_injury(lambda v: v['input']['original_assessment'].update(version=True),
                           BindingError, 'input binding differs')

    def test_string_marker_version_refuses(self):
        self.marker_injury(lambda v: v['input']['original_assessment'].update(version='2'),
                           BindingError, 'input binding differs')

    def test_old_marker_version_refuses(self):
        self.marker_injury(lambda v: v['input']['original_assessment'].update(version=1),
                           BindingError, 'input binding differs')

    def test_foreign_marker_kind_refuses(self):
        self.marker_injury(lambda v: v['input']['original_assessment'].update(kind='caller-declared'),
                           BindingError, 'input binding differs')

    def test_foreign_marker_key_refuses(self):
        self.marker_injury(lambda v: v['input']['original_assessment'].update(planning_key='0' * 64),
                           BindingError, 'input binding differs')

    def test_extra_native_input_field_refuses(self):
        self.marker_injury(lambda v: v['input'].update(permission=True),
                           admission.AdmissionError, 'original assessment input')

    def test_typed_input_preserves_legacy_values_without_aliasing(self):
        self.assertEqual(self.inputs['input'].pop('original_assessment'), {
            'version': 2, 'kind': 'selected-original-assessment-input-v2', 'planning_key': self.plan['key']})
        self.assertEqual(self.inputs, self.legacy)
        self.inputs['input']['files']['SKILL.md'] = 'Changed.'
        self.assertEqual(self.legacy['input']['files']['SKILL.md'], 'Read only.')

    def test_input_mailbox_limit_applies_to_complete_v2_marker(self):
        limit = validator_binding.MAILBOX - validator_binding.MAILBOX_RESERVE
        self.legacy['input']['files']['SKILL.md'] += 'Z' * (limit - len(admission.canonical(self.legacy)) - 1)
        self.assertEqual(len(admission.canonical(self.legacy)), limit - 1)
        with self.assertRaisesRegex(BindingError, 'mailbox'):
            ledger_proof._typed_inputs(self.task, self.legacy, self.plan)


class ValidatorResultRules(unittest.TestCase):
    def setUp(self):
        self.transport = object.__new__(SemanticTransport)
        self.task = {'provider': admission.CLAUDE_PROVIDER, 'agent': 'validator'}
        self.session = {'expected_identity': 'a' * 64}
        self.report = {'occurrences': [{'definition_sha256': 'b' * 64,
                                       'effective_controls': {'model': 'admitted-model'}}]}
        self.run = {'run_id': 'run-1'}
        self.result = dict(version=1, ready=True, plan_identity='a' * 64,
                           session={'run_id': 'run-1', 'status': 'completed'},
                           definition_sha256='b' * 64, model='admitted-model', agent='worker-1',
                           task_attempt_id='attempt-1', invocation_id='invocation-1',
                           structured={'verdict': 'accepted'}, policy={
                               'grant': {'mode': 'read-only', 'provider': admission.CLAUDE_PROVIDER,
                                         'profile': semantic.VALIDATOR_POLICY_PROFILE, 'native_tools': []},
                               'agent': 'worker-1', 'invocation_id': 'invocation-1', 'task_attempt_id': 'attempt-1',
                               'session_fingerprint': 'c' * 64, 'formatting_tool': True})
        self.transport._session_result = Mock(return_value=self.result)
        self.transport._result_reference = Mock(return_value='result-original')

    def observe(self):
        return self.transport._validator_result(self.task, self.session, self.report, self.run)

    def test_valid_result_keeps_controller_policy_and_original_reference(self):
        observed = self.observe()
        self.assertEqual(observed['result_ref'], 'result-original')
        self.assertEqual(observed['output'], self.result['structured'])
        self.assertEqual(observed['observation']['tool_policy'], self.result['policy'])
        self.assertEqual(observed['observation']['skills_loaded'], [])
        self.transport._session_result.assert_called_once_with(self.session, 'run-1')
        self.transport._result_reference.assert_called_once_with(self.session, self.result)

    def test_revised_result_model_injury_refuses(self):
        self.result['model'] = 'foreign-model'
        with self.assertRaisesRegex(BindingError, 'definition or model differs'):
            self.observe()
        self.transport._result_reference.assert_not_called()

    def test_revised_result_policy_injury_refuses(self):
        self.result['policy']['grant']['native_tools'] = ['Read']
        with self.assertRaisesRegex(admission.AdmissionError, 'no native tools'):
            self.observe()
        self.transport._result_reference.assert_not_called()

    def test_foreign_session_definition_and_attempt_identities_refuse(self):
        for field, value, message in (
                ('plan_identity', 'foreign', 'another original session'),
                ('session', {'run_id': 'foreign'}, 'another original session'),
                ('definition_sha256', '0' * 64, 'definition or model differs'),
                ('task_attempt_id', 'foreign', 'attempt identities differ'),
                ('invocation_id', 'foreign', 'attempt identities differ')):
            with self.subTest(field=field), patch.dict(self.result, {field: value}):
                with self.assertRaisesRegex(BindingError, message):
                    self.observe()
                self.transport._result_reference.assert_not_called()


class RevisedProofRules(unittest.TestCase):
    def test_unsealed_constructors_refuse_handwritten_acceptance(self):
        with self.assertRaisesRegex(BindingError, 'original committed assessment'):
            revised.SelectedRevisedInputs({'accepted': True})
        with self.assertRaisesRegex(BindingError, 'original planning boundary'):
            revised._CapturedRevisedAssessment({'accepted': True}, 2_000_000_000)
