"""Retained workflow epoch decoding uses literal evidence and no journal setup."""
import copy
import unittest
from unittest.mock import patch

from cf_workflows import admission, installed_plans
from tests.test_installed_plan_rules import report, validate


class RetainedEvidence(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('epoch rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)

    def test_retained_decoder_keeps_original172_or173_values_and_detached_copy(self):
        for runtime in ('codex-app-server@0.172.0', 'codex-app-server@0.173.0'):
            value = report(selected_runtime=runtime); before = admission.canonical(value)
            result = installed_plans._retained_evidence(value,
                scope={key: '1' * 64 for key in installed_plans.scoped_admission.SCOPE_FIELDS},
                config_sha256='1' * 64, inputs_sha256='1' * 64,
                providers={'selected': admission.CODEX_PROVIDER}, workflow='workflows/main.yml')
            self.assertEqual(admission.canonical(result), before)
            self.assertIsNot(result, value)
            result['boundaries'][0]['identity'] = 'f' * 64
            self.assertEqual(admission.canonical(value), before)
            if runtime.endswith('172.0'):
                with self.assertRaises(admission.AdmissionError): validate(value)
            else:
                self.assertEqual(validate(value), value)

    def test_both_wrappers_keep_typed_missing_runtime_and_provider_refusals(self):
        kwargs = dict(scope={key: '1' * 64 for key in installed_plans.scoped_admission.SCOPE_FIELDS},
            config_sha256='1' * 64, inputs_sha256='1' * 64,
            providers={'selected': admission.CODEX_PROVIDER}, workflow='workflows/main.yml')
        for decoder in (installed_plans.evidence, installed_plans._retained_evidence):
            value = report(); del value['selected_runtime']
            before = copy.deepcopy(value)
            with self.assertRaises(admission.AdmissionError): decoder(value, **kwargs)
            self.assertEqual(value, before)
            value = report()
            with self.assertRaises(admission.AdmissionError):
                decoder(value, **{**kwargs, 'providers': {'selected': admission.CLAUDE_PROVIDER}})
