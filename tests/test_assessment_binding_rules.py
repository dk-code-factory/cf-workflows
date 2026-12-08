"""Original assessment binding with literal inputs and retained-read ports.

Real task construction, source-byte validation, marker parsing and typed input
comparison run here. Canonical planning publication and engine/SQL anchoring
remain integration checks.
"""
import copy
from pathlib import Path
import unittest
from unittest.mock import patch

from cf_workflows import acceptance, admission, validator_binding
from cf_workflows import selected_semantic_ledger as proof
from cf_workflows.validator_binding import BindingError
from tests.test_original_claim_rules import original_pair
from tests.test_selected_semantic_rules import memory_reader, transport_values


def binding_values():
    port, _, slot, _ = original_pair()
    port.context = transport_values().context
    port.enclosing_root = Path('/unit/retained')
    port.request_key = 'original-request'
    port._selected_original_ledger = object()
    task = slot['session']['intent']['inputs']['input']['assignment']
    legacy = validator_binding.validate_inputs(task, port.roots, _reader=port._selected_readable)
    # Location depends only on already-acquired enclosing request fields.
    with patch.object(Path, 'exists', return_value=False), patch.object(Path, 'is_symlink', return_value=False):
        stem, _, proposal, key = proof._location(port)
    plan = {'version': 2, 'kind': 'selected-original-assessment-split-v2',
        'scope': copy.deepcopy(port.context['scope']), 'raw_request': copy.deepcopy(port.context['request']),
        'proposal_key': key, 'proposal': proposal, 'prepared_digest': 'e' * 64,
        'ledger': '/unit/original-ledger.sqlite', 'correlation': 'original-validation',
        'application_request': task['request_id'], 'split': acceptance.plan(port._selected_structural, None),
        'assignment': task}
    plan['key'] = admission.digest(plan)
    port._selected_assessment = proof._CapturedAssessment(plan, _seal=proof._SEAL)
    inputs = {'prompt': legacy['prompt'], 'input': {**copy.deepcopy(legacy['input']), 'original_assessment': {
        'version': 2, 'kind': 'selected-original-assessment-input-v2', 'planning_key': plan['key']}}}
    return port, task, legacy, inputs, plan, stem


class AssessmentBindingRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('assessment binding rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        # No prior enclosing session exists in the supplied metadata port.
        # The original scope/path guard still runs before the planning read.
        for method in ('exists', 'is_symlink'):
            guard = patch.object(Path, method, return_value=False)
            guard.start(); self.addCleanup(guard.stop)
        self.port, self.task, self.legacy, self.inputs, self.plan, self.stem = binding_values()
        self.records = {self.stem + '.json': self.plan, self.stem + '.reserved': {'key': self.plan['key']}}
        reader = patch.object(proof.state, 'read', side_effect=memory_reader(self.port, self.records))
        self.reader = reader.start(); self.addCleanup(reader.stop)

    def check(self, inputs):
        return self.port._check_original_task(self.task, inputs)

    def test_replaced_assignment_refuses_unchanged_v2_marker(self):
        self.check(self.inputs)
        changed = copy.deepcopy(self.inputs)
        changed['input']['assignment']['publication'] = True
        with self.assertRaisesRegex(BindingError, 'typed assessment inputs differ'):
            self.check(changed)

    def test_replaced_readable_text_refuses_unchanged_v2_marker(self):
        self.check(self.inputs)
        changed = copy.deepcopy(self.inputs)
        key = next(iter(changed['input']['files']))
        changed['input']['files'][key] += '\nchanged'
        with self.assertRaisesRegex(BindingError, 'typed assessment inputs differ'):
            self.check(changed)
        # Independent source bytes also remain checked against admission.
        self.port._selected_readable.return_value += b' changed after admission'
        with self.assertRaisesRegex(BindingError, 'readable file changed since admission'):
            self.check(self.inputs)

    def test_old_unanchored_plan_refuses_without_upgrade(self):
        self.check(self.inputs)
        self.plan.update(version=1, kind='selected-original-assessment-split-v1')
        self.plan['key'] = admission.digest({key: value for key, value in self.plan.items() if key != 'key'})
        self.records[self.stem + '.reserved'] = {'key': self.plan['key']}
        before = copy.deepcopy(self.records)
        with self.assertRaisesRegex(BindingError, 'planning identity differs'):
            self.check(self.inputs)
        self.assertEqual(self.records, before)

    def test_private_input_call_needs_original_capture_and_closed_seal(self):
        with patch.object(proof, '_ledger', return_value=(object(), Path(self.plan['ledger']), (1, 2))):
            self.assertEqual(proof.assessment_inputs(self.port, self.task, self.legacy), self.inputs)
        self.port._selected_assessment = None
        self.reader.reset_mock()
        with self.assertRaisesRegex(BindingError, 'original captured split'):
            proof.assessment_inputs(self.port, self.task, self.legacy)
        self.reader.assert_not_called()
        with self.assertRaisesRegex(BindingError, 'original planning boundary'):
            proof._CapturedAssessment({'accepted': True})

    def test_changed_plan_cannot_replace_original_captured_bytes(self):
        with patch.object(proof, '_ledger', return_value=(object(), Path(self.plan['ledger']), (1, 2))):
            self.assertEqual(proof.assessment_inputs(self.port, self.task, self.legacy), self.inputs)
            self.plan['split']['invalidated'] = {'prompt:local': ['content']}
            self.plan['key'] = admission.digest({key: value for key, value in self.plan.items() if key != 'key'})
            self.records[self.stem + '.reserved'] = {'key': self.plan['key']}
            with self.assertRaisesRegex(BindingError, 'captured assessment bytes changed'):
                proof.assessment_inputs(self.port, self.task, self.legacy)

    def test_v2_marker_identity_and_closed_schemas_are_required(self):
        self.check(self.inputs)
        for field, value in (('version', True), ('version', 1), ('kind', 'foreign'),
                             ('planning_key', 'f' * 64), ('planning_key', None), ('extra', True)):
            with self.subTest(field=field, value=value):
                changed = copy.deepcopy(self.inputs)
                changed['input']['original_assessment'][field] = value
                with self.assertRaises((BindingError, admission.AdmissionError)):
                    self.check(changed)
        for changed in ({**self.inputs, 'authority': 'accepted'},
                        {'prompt': self.inputs['prompt'], 'input': copy.deepcopy(self.legacy['input'])}):
            with self.assertRaises(admission.AdmissionError): self.check(changed)

    def test_typed_input_mailbox_limit_includes_original_marker(self):
        limit = validator_binding.MAILBOX - validator_binding.MAILBOX_RESERVE
        legacy = copy.deepcopy(self.legacy)
        legacy['prompt'] = ''
        overhead = len(admission.canonical(proof._typed_inputs(self.task, legacy, self.plan)))
        legacy['prompt'] = 'x' * (limit - overhead)
        result = proof._typed_inputs(self.task, legacy, self.plan)
        self.assertEqual(len(admission.canonical(result)), limit)
        self.assertEqual(result['input']['original_assessment']['planning_key'], self.plan['key'])
        legacy['prompt'] += 'x'
        with self.assertRaisesRegex(BindingError, 'engine task mailbox'):
            proof._typed_inputs(self.task, legacy, self.plan)

    def test_no_ledger_legacy_inputs_remain_the_original_object(self):
        self.port._selected_original_ledger = None
        self.reader.reset_mock()
        self.assertIs(proof.assessment_inputs(self.port, self.task, self.legacy), self.legacy)
        self.reader.assert_not_called()
