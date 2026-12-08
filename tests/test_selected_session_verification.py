"""Untrusted intent construction never replaces fresh package/binding checks."""
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from cf_workflows import admission, component_controls, dk_pr_fix, installed_selected_state as state
from cf_workflows import validator_binding
from selected_session_verification_inverse import restore


class SessionVerification(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='selected-session-')
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.root = self.base / 'installed-sessions' / 'original'
        self.scope = {'original_digest': 'a' * 64, 'host_digest': 'b' * 64,
            'skill': 'dk-pr-fix', 'request_digest': 'c' * 64, 'workspace': str(self.base / 'repo')}
        self.inputs = {'prompt': 'Resolve the exact proposal.'}
        self.key = admission.digest({'source': self.scope['original_digest'],
            'host': self.scope['host_digest'], 'skill': 'dk-pr-fix', 'target': validator_binding.CLARIFICATION})
        self.package = self.root / 'packages' / self.key
        self.package.mkdir(parents=True)
        self.source = self.package / 'source.txt'
        self.source.write_bytes(b'original')
        (self.package / 'closure.json').write_bytes(admission.canonical({
            'workflow': dk_pr_fix.WORKFLOW, 'entry': dk_pr_fix.ENTRY,
            'files': {'source.txt': hashlib.sha256(b'original').hexdigest()}}))
        self.receipt = self.root / 'packages' / (self.key + '.json')
        state.publish(self.root, 'packages/' + self.key + '.json', {'schema_version': 1,
            'key': self.key, 'identity': {'workflow': validator_binding.CLARIFICATION,
                'skill': 'dk-pr-fix', 'host_digest': self.scope['host_digest'], 'digest': 'd' * 64}})
        self.binding = {'boundary': {'coordinate': 'workflows/assess-clarify.yml/jobs/clarify/steps/1'}}

    def template(self):
        return state._session_template(self.root, self.scope, self.inputs, 'original', 'clarification')[0]

    def bind(self, value, target=None):
        report = {'identity': 'e' * 64, 'inputs_digest': component_controls.digest(self.inputs, 'dispatcher-pure-v1'),
            'config_sha256': 'f' * 64, 'selected_role': 'configuration-validator'}
        return state.pure_binding(self.root, self.scope, target or {}, 'f' * 64, value, report)

    def test_template_is_unverified_and_binding_verifies_once(self):
        with patch.object(dk_pr_fix, 'verify_installation', wraps=dk_pr_fix.verify_installation) as verify:
            value = self.template()
            verify.assert_not_called()
            with patch.object(state.scoped_admission, 'question_binding', return_value=self.binding):
                self.assertEqual(self.bind(value), self.binding)
            verify.assert_called_once_with(self.package)
        self.assertEqual(value, state.session(self.root, self.scope, self.inputs, 'original', 'clarification')[0])

    def test_validator_template_also_requires_fresh_package_and_definition(self):
        key = admission.digest({'source': self.scope['original_digest'],
            'host': self.scope['host_digest'], 'skill': 'dk-pr-fix', 'target': validator_binding.VALIDATION})
        package = self.root / 'packages' / key
        shutil.copytree(self.package, package)
        state.publish(self.root, 'packages/' + key + '.json', {'schema_version': 1,
            'key': key, 'identity': {'workflow': validator_binding.VALIDATION,
                'skill': 'dk-pr-fix', 'host_digest': self.scope['host_digest'], 'digest': 'd' * 64}})
        definition = self.base / 'selected' / validator_binding.DEFINITION
        definition.parent.mkdir(parents=True); definition.write_bytes(b'original definition')
        target = {'root': str(self.base / 'selected'), 'manifest': {'source_files': {
            validator_binding.DEFINITION: {'sha256': hashlib.sha256(definition.read_bytes()).hexdigest()}}}}
        value = state._session_template(self.root, self.scope, self.inputs, 'original', 'validation')[0]
        checked = {'occurrence': {'coordinate': 'workflows/assess-validate.yml/jobs/validate/steps/1',
            'effective_controls': {'turn_ceiling': 8}}}
        with patch.object(dk_pr_fix, 'verify_installation', wraps=dk_pr_fix.verify_installation) as verify, \
             patch.object(state.scoped_admission, 'binding', return_value=checked):
            self.assertEqual(self.bind(value, target), checked)
            verify.assert_called_once_with(package)
        definition.write_bytes(b'changed definition')
        with patch.object(state.scoped_admission, 'binding') as binding:
            with self.assertRaises(admission.AdmissionError): self.bind(value, target)
            binding.assert_not_called()
        (package / 'source.txt').write_bytes(b'changed source')
        with self.assertRaises(dk_pr_fix.InstallationError): self.bind(value, target)

    def test_template_for_missing_package_never_conveys_binding(self):
        shutil.rmtree(self.package)
        value = self.template()
        with patch.object(state.scoped_admission, 'question_binding') as binding:
            with self.assertRaises(dk_pr_fix.InstallationError): self.bind(value)
            binding.assert_not_called()

    def test_source_changes_after_template_refuse_before_binding(self):
        value = self.template()
        self.source.write_bytes(b'injured!')
        with patch.object(state.scoped_admission, 'question_binding') as binding:
            with self.assertRaises(dk_pr_fix.InstallationError): self.bind(value)
            binding.assert_not_called()

    def test_replaced_source_and_added_or_missing_files_refuse(self):
        for injury in ('replace', 'add', 'remove', 'symlink'):
            with self.subTest(injury=injury):
                value = self.template()
                if injury == 'replace':
                    new = self.package / 'replacement'; new.write_bytes(b'injured!'); new.replace(self.source)
                elif injury == 'add': (self.package / 'extra').write_bytes(b'new')
                elif injury == 'remove': self.source.unlink()
                else:
                    self.source.unlink(); self.source.symlink_to(self.base / 'outside')
                with patch.object(state.scoped_admission, 'question_binding') as binding:
                    with self.assertRaises(dk_pr_fix.InstallationError): self.bind(value)
                    binding.assert_not_called()
                self.source.unlink(missing_ok=True); self.source.write_bytes(b'original')
                (self.package / 'extra').unlink(missing_ok=True)

    def test_replaced_package_receipt_cannot_rebind_old_template(self):
        value = self.template()
        receipt = json.loads(self.receipt.read_bytes()); receipt['identity']['digest'] = '0' * 64
        self.receipt.unlink(); state.publish(self.root, 'packages/' + self.key + '.json', receipt)
        with patch.object(state.scoped_admission, 'question_binding') as binding:
            with self.assertRaises(admission.AdmissionError): self.bind(value)
            binding.assert_not_called()

    def test_standalone_session_still_verifies_each_call(self):
        state.session(self.root, self.scope, self.inputs, 'original', 'clarification')
        self.source.write_bytes(b'injured!')
        with self.assertRaises(dk_pr_fix.InstallationError):
            state.session(self.root, self.scope, self.inputs, 'original', 'clarification')

    def test_whole_source_inverse_rejects_unrelated_changes(self):
        raw = (Path(__file__).parents[1] / 'cf_workflows/installed_selected_state.py').read_bytes()
        self.assertEqual(hashlib.sha256(restore(raw)).hexdigest(),
            'b857b34f9e0ad15b81b3cb12d4c8a7a8fcd414d209471ee36de138c7ca317af4')
        for changed in (raw.replace(b'dk_pr_fix.verify_installation(package_root)', b'pass'),
                        raw.replace(b'unsupported purpose', b'changed purpose')):
            with self.assertRaises(AssertionError): restore(changed)
