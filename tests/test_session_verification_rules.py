"""Selected session intent and fresh binding rules with memory read ports."""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import patch

from cf_workflows import admission, component_controls, dk_pr_fix, installed_selected_state as state
from cf_workflows import scoped_admission, validator_binding

ROOT = Path('/unit/installed-sessions/original')
DEFINITION = b'original definition'


class PackagePath:
    """Only root kind and closure bytes; package validation stays real."""
    def __init__(self, value, manifest): self.value, self.manifest = Path(str(value)), manifest
    def __str__(self): return str(self.value)
    def __truediv__(self, relative): return PackagePath(self.value / relative, self.manifest)
    def is_symlink(self): return False
    def is_dir(self): return True
    def read_bytes(self):
        assert self.value.name == dk_pr_fix.CLOSURE
        return admission.canonical(self.manifest)


def session_values(purpose='clarification'):
    scope = {'original_digest': 'a' * 64, 'host_digest': 'b' * 64, 'skill': 'dk-pr-fix',
        'request_digest': 'c' * 64, 'workspace': '/unit/repo'}
    inputs = {'prompt': 'Resolve the exact proposal.'}
    workflow = validator_binding.CLARIFICATION if purpose == 'clarification' else validator_binding.VALIDATION
    key = admission.digest({'source': scope['original_digest'], 'host': scope['host_digest'],
        'skill': scope['skill'], 'target': workflow})
    receipt = {'schema_version': 1, 'key': key, 'identity': {'workflow': workflow,
        'skill': 'dk-pr-fix', 'host_digest': scope['host_digest'], 'digest': 'd' * 64}}
    report_scope = {'original_package_digest': scope['original_digest'], 'derived_package_digest': 'd' * 64,
        'host_digest': scope['host_digest'], 'request_digest': scope['request_digest'],
        'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest()}
    report = {'version': 1, 'kind': 'dispatcher-plan-pure-v1', 'selection_binding': 'captured-config-only',
        'execution_authority': 'none', 'local_runtime': 'not_checked', 'live_conformance': 'not_checked',
        'bound': True, 'pending': True, 'admitted': False, 'selected_role': 'configuration-validator',
        'selected_runtime': scoped_admission.RUNTIME, 'policy_revision': scoped_admission.POLICY_REVISION,
        'identity': 'e' * 64, 'config_sha256': 'f' * 64, 'sources_digest': '1' * 64,
        'inputs_digest': component_controls.digest(inputs, 'dispatcher-pure-v1'), **report_scope,
        'boundaries': [{'coordinate': 'workflows/assess-clarify.yml/jobs/clarify/steps/1',
            'kind': 'external-input', 'identity': '2' * 64, 'status': 'pending_execution_admission'}]}
    return scope, inputs, key, receipt, report_scope, report


class SessionVerificationRules(unittest.TestCase):
    def setUp(self):
        self.scope, self.inputs, self.key, self.receipt, self.report_scope, self.report = session_values()
        self.manifest = {'workflow': dk_pr_fix.WORKFLOW, 'entry': dk_pr_fix.ENTRY,
            'files': {'source.txt': hashlib.sha256(b'original').hexdigest()}}
        def read(root, relative):
            self.assertEqual((root, relative), (ROOT, 'packages/' + self.key + '.json'))
            return copy.deepcopy(self.receipt)
        reader = patch.object(state, 'read', side_effect=read)
        self.receipts = reader.start(); self.addCleanup(reader.stop)
        paths = patch.object(dk_pr_fix, 'Path', side_effect=lambda value: PackagePath(value, self.manifest))
        paths.start(); self.addCleanup(paths.stop)
        def inventory(root):
            self.assertEqual(str(root), str(ROOT / 'packages' / self.key))
            return {**self.manifest['files'], dk_pr_fix.CLOSURE: hashlib.sha256(admission.canonical(self.manifest)).hexdigest()}
        inventory_port = patch.object(dk_pr_fix, '_files', side_effect=inventory)
        self.inventory = inventory_port.start(); self.addCleanup(inventory_port.stop)

    def template(self, purpose='clarification'):
        return state._session_template(ROOT, self.scope, self.inputs, 'original', purpose)[0]

    def bind(self, value):
        return state.pure_binding(ROOT, self.scope, {}, 'f' * 64, value, self.report)

    def test_literal_template_has_no_verification_and_binding_runs_real_package_and_question_rules(self):
        value = self.template()
        self.inventory.assert_not_called()
        expected = {'intent': {'scope': self.scope, 'derived_root': str(ROOT / 'packages' / self.key),
            'derived_digest': 'd' * 64, 'inputs': self.inputs}, 'correlation_key': 'original',
            'purpose': 'clarification', 'result_workflow': validator_binding.CLARIFICATION,
            'result_job': 'clarify', 'result_step': 'question', 'native_role': 'configuration-validator'}
        self.assertEqual(value, expected)
        result = self.bind(value)
        self.assertEqual(result['boundary'], self.report['boundaries'][0])
        self.inventory.assert_called_once()
        value['intent']['inputs']['prompt'] = 'mutated'
        self.assertEqual(self.inputs, {'prompt': 'Resolve the exact proposal.'})

    def test_replaced_package_receipt_cannot_rebind_old_template(self):
        value = self.template(); self.bind(value); self.inventory.reset_mock()
        self.receipt['identity']['digest'] = '0' * 64
        with self.assertRaisesRegex(admission.AdmissionError, 'original pure input differs'): self.bind(value)
        self.inventory.assert_called_once()

    def test_original_pure_input_and_report_identities_must_agree_after_fresh_verification(self):
        original = self.template(); self.bind(original)
        for injury in ('digest', 'role', 'result-step', 'inputs', 'expected', 'report-input', 'config', 'selected-role'):
            value = copy.deepcopy(original); report = copy.deepcopy(self.report)
            if injury == 'digest': value['intent']['derived_digest'] = '0' * 64
            elif injury == 'role': value['native_role'] = 'foreign'
            elif injury == 'result-step': value['result_step'] = 'foreign'
            elif injury == 'inputs': value['intent']['inputs']['prompt'] = 'foreign'
            elif injury == 'expected': value['expected_pure_identity'] = '0' * 64
            elif injury == 'report-input': report['inputs_digest'] = '0' * 64
            elif injury == 'config': report['config_sha256'] = '0' * 64
            else: report['selected_role'] = 'foreign'
            with self.subTest(injury=injury), self.assertRaises(admission.AdmissionError):
                state.pure_binding(ROOT, self.scope, {}, 'f' * 64, value, report)

    def test_session_package_purpose_and_receipt_association_are_exact(self):
        self.template()
        for field, bad in (('schema_version', True), ('key', '0' * 64)):
            original = copy.deepcopy(self.receipt); self.receipt[field] = bad
            with self.subTest(field=field), self.assertRaises(admission.AdmissionError): self.template()
            self.receipt = original
        for field, bad in (('workflow', validator_binding.VALIDATION), ('skill', 'foreign'), ('host_digest', '0' * 64)):
            original = copy.deepcopy(self.receipt); self.receipt['identity'][field] = bad
            with self.subTest(field=field), self.assertRaises(admission.AdmissionError): self.template()
            self.receipt = original
        self.receipts.reset_mock()
        with self.assertRaisesRegex(admission.AdmissionError, 'unsupported purpose'): self.template('foreign')
        self.receipts.assert_not_called()

    def test_binding_coordinates_keep_validator_turn_cap_and_exact_question_declaration(self):
        question = {'boundary': {'coordinate': 'workflows/assess-clarify.yml/jobs/clarify/steps/1'}}
        self.assertIs(state._binding_coordinate({'purpose': 'clarification'}, question), question)
        validation = {'occurrence': {'coordinate': 'workflows/assess-validate.yml/jobs/validate/steps/1',
            'effective_controls': {'turn_ceiling': 8}}}
        self.assertIs(state._binding_coordinate({'purpose': 'validation'}, validation), validation)
        for purpose, binding in (('clarification', {'boundary': {'coordinate': 'foreign'}}),
                ('validation', {'occurrence': {'coordinate': 'foreign', 'effective_controls': {'turn_ceiling': 8}}}),
                ('validation', {'occurrence': {**validation['occurrence'], 'effective_controls': {'turn_ceiling': 9}}})):
            with self.subTest(purpose=purpose, binding=binding), self.assertRaises(admission.AdmissionError):
                state._binding_coordinate({'purpose': purpose}, binding)

    def test_validator_geometry_reads_original_definition_and_refuses_changed_bytes(self):
        self.scope, self.inputs, self.key, self.receipt, self.report_scope, self.report = session_values('validation')
        value = self.template('validation')
        expected_sha = hashlib.sha256(DEFINITION).hexdigest()
        target = {'root': '/unit/selected', 'manifest': {'source_files': {validator_binding.DEFINITION: {'sha256': expected_sha}}}}
        def read(root, relative, label):
            self.assertEqual((root, relative, label), (Path('/unit/selected'), validator_binding.DEFINITION, 'selected.validator'))
            return DEFINITION
        with patch.object(admission, 'read_file', side_effect=read) as definition:
            self.assertEqual(state._pure_geometry(ROOT, self.scope, target, 'f' * 64, value, self.report),
                (self.report_scope, {'configuration-validator': admission.CLAUDE_PROVIDER}, expected_sha))
            definition.assert_called_once()
        with patch.object(admission, 'read_file', return_value=b'changed definition'):
            with self.assertRaisesRegex(admission.AdmissionError, 'definition differs'):
                state._pure_geometry(ROOT, self.scope, target, 'f' * 64, value, self.report)
