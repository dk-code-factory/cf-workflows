"""Current stock SDK pair admission; reports are SCRIPTED pure evidence."""
import copy
import unittest
from unittest.mock import patch

from cf_workflows import admission, scoped_admission, semantic
from tests.test_scoped_admission import report


class OnboardSDK334Admission(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('SDK admission rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

    def current(self):
        evidence = report()
        evidence['selected_runtime'] = 'claude-sdk@0.3.334'
        evidence['occurrences'][0]['runtime_policy']['profile'] = (
            'claude-sdk@0.3.334/native-task-read-only-v1')
        return evidence

    def bind(self, evidence):
        return scoped_admission.binding(evidence,
            scope={key: evidence[key] for key in scoped_admission.SCOPE_FIELDS},
            definition_sha256='d' * 64, model='reader-model',
            providers={'reader': admission.CLAUDE_PROVIDER})

    def test_current_334_pair_is_admitted_without_mutating_report(self):
        evidence = self.current()
        before = copy.deepcopy(evidence)
        selected = self.bind(evidence)
        self.assertEqual(scoped_admission.RUNTIME, 'claude-sdk@0.3.334')
        self.assertEqual(semantic.VALIDATOR_POLICY_PROFILE,
                         'claude-sdk@0.3.334/native-task-read-only-v1')
        self.assertEqual(selected['selected_runtime'], evidence['selected_runtime'])
        self.assertEqual(selected['occurrence']['runtime_policy'],
                         evidence['occurrences'][0]['runtime_policy'])
        self.assertEqual(evidence, before)
        selected['occurrence']['runtime_policy']['profile'] = 'foreign'
        self.assertEqual(evidence, before)

    def test_old_332_runtime_is_refused_even_with_current_policy(self):
        evidence = self.current()
        evidence['selected_runtime'] = 'claude-sdk@0.3.332'
        with self.assertRaisesRegex(ValueError, 'scoped_evidence.selected_runtime'):
            self.bind(evidence)

    def test_old_332_policy_is_refused_even_with_current_runtime(self):
        evidence = self.current()
        evidence['occurrences'][0]['runtime_policy']['profile'] = (
            'claude-sdk@0.3.332/native-task-read-only-v1')
        with self.assertRaisesRegex(ValueError, 'scoped_evidence.runtime_policy'):
            self.bind(evidence)

    def test_old_332_pair_and_foreign_policy_fields_remain_refused(self):
        old = self.current()
        old['selected_runtime'] = 'claude-sdk@0.3.332'
        old['occurrences'][0]['runtime_policy']['profile'] = (
            'claude-sdk@0.3.332/native-task-read-only-v1')
        with self.assertRaisesRegex(ValueError, 'scoped_evidence.selected_runtime'):
            self.bind(old)
        for key, value in (('mode', 'read-write'), ('provider', 'codex-app-server'),
                           ('native_tools', ['shell'])):
            evidence = self.current()
            evidence['occurrences'][0]['runtime_policy'][key] = value
            with self.subTest(key=key), self.assertRaisesRegex(ValueError,
                    'scoped_evidence.runtime_policy'):
                self.bind(evidence)
