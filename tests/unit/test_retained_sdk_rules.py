"""Closed retained SDK epoch pairs over acquired pure plans and result records."""
import copy
import unittest
from unittest.mock import patch

from cf_workflows import admission, scoped_admission, semantic
from cf_workflows.installed_semantics import SemanticTransport
from tests.test_installed_semantic_rules import plan_report, result_value


class Results:
    def __init__(self): self.value, self.calls = result_value(), []
    def session_result(self, *, session, run_id):
        self.calls.append((copy.deepcopy(session), run_id))
        return copy.deepcopy(self.value)


class RetainedSDKRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('retained SDK rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)

    def value(self, epoch='334'):
        value = plan_report(); value['selected_runtime'] = 'claude-sdk@0.3.' + epoch
        value['occurrences'][0]['runtime_policy']['profile'] = 'claude-sdk@0.3.' + epoch + '/native-task-read-only-v1'
        return value

    def args(self, value):
        return {'scope':{key:value[key] for key in scoped_admission.SCOPE_FIELDS},
                'definition_sha256':'d' * 64, 'providers':{'reader':admission.CLAUDE_PROVIDER}}

    def test_both_exact_pairs_detach_original_values_and_fresh_admission_stays334(self):
        for epoch in ('332','334'):
            value = self.value(epoch); before = copy.deepcopy(value)
            decoded = scoped_admission._retained_binding(value, **self.args(value))
            self.assertEqual(decoded['selected_runtime'], before['selected_runtime'])
            decoded['occurrence']['runtime_policy']['profile'] = 'injured'; self.assertEqual(value, before)
            if epoch == '332':
                with self.assertRaises(admission.AdmissionError):scoped_admission.binding(value, **self.args(value))
            else:self.assertEqual(scoped_admission.binding(value, **self.args(value))['selected_runtime'], value['selected_runtime'])


    def test_unsupported_or_mixed_runtime_policy_and_controls_refuse(self):
        for epoch in ('331','333','335'):
            value = self.value(epoch)
            with self.assertRaises(admission.AdmissionError):scoped_admission._retained_binding(value, **self.args(value))
        value = self.value('332'); value['occurrences'][0]['runtime_policy']['profile'] = semantic.VALIDATOR_POLICY_PROFILE
        with self.assertRaises(admission.AdmissionError):scoped_admission._retained_binding(value, **self.args(value))
        for key, changed in (('native_tools',['Read']), ('formatting_tool',False), ('broker_grants',['foreign'])):
            value = self.value('332'); value['occurrences'][0]['effective_controls'][key] = changed
            with self.assertRaises(admission.AdmissionError):scoped_admission._retained_binding(value, **self.args(value))


    def test_missing_runtime_wrong_scope_provider_and_definition_keep_typed_refusals(self):
        for change in ('runtime','scope','provider','definition'):
            value = self.value('332'); args = self.args(value)
            if change == 'runtime':del value['selected_runtime']
            elif change == 'scope':args['scope']['request_digest'] = 'f' * 64
            elif change == 'provider':args['providers']['reader'] = admission.CODEX_PROVIDER
            else:args['definition_sha256'] = 'f' * 64
            with self.assertRaises(admission.AdmissionError):scoped_admission._retained_binding(value, **args)


    def test_original332_audit_does_not_widen_live_structure_or_result_policy(self):
        port = object.__new__(SemanticTransport)
        port.engine = Results()
        task = {'provider': admission.CLAUDE_PROVIDER, 'agent': 'reader'}
        session = {'expected_identity': 'a' * 64, 'purpose': 'validation', 'correlation_key': 'original'}
        run = {'run_id': 'original-run'}
        accepted = port._validator_result(task, session, plan_report(), run)
        self.assertEqual(accepted['output']['verdict'], 'accepted')
        self.assertTrue(accepted['result_ref'].startswith('agent-run:'))
        port.engine.value['policy']['grant']['profile'] = 'claude-sdk@0.3.332/native-task-read-only-v1'
        with self.assertRaises(admission.AdmissionError):
            port._validator_result(task, session, self.value('332'), run)
        self.assertEqual(port.engine.calls, [(session, 'original-run')] * 2)
        self.assertEqual(scoped_admission.RUNTIME, 'claude-sdk@0.3.334')
        self.assertEqual(semantic.VALIDATOR_POLICY_PROFILE, 'claude-sdk@0.3.334/native-task-read-only-v1')
