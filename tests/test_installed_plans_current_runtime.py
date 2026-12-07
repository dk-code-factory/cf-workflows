"""SCRIPTED report controls for the current engine epoch, not engine observations."""
import copy
import hashlib
from pathlib import Path
import unittest

from cf_workflows import admission, installed_plans
from test_installed_plans import report, validate


class CurrentRuntime(unittest.TestCase):
    def test_literal_current_runtime_keeps_pending_evidence_and_copy_contract(self):
        original = report(selected_runtime='codex-app-server@0.173.0')
        before = copy.deepcopy(original)
        result = validate(original)
        self.assertEqual(result, before)
        self.assertIsNot(result, original)
        self.assertTrue(result['pending'])
        self.assertFalse(result['admitted'])
        self.assertEqual(result['execution_authority'], 'none')
        result['boundaries'][0]['identity'] = 'f' * 64
        result['occurrences'][0]['reason'] = 'changed returned copy'
        self.assertEqual(original, before)

    def test_literal_historical_and_other_runtimes_refuse_strictly(self):
        for runtime in ('codex-app-server@0.172.0', 'codex-app-server@0.174.0',
                        'codex-app-server@0.173.0 ', '', None):
            with self.subTest(runtime=runtime):
                original = report(selected_runtime=runtime)
                before = copy.deepcopy(original)
                with self.assertRaisesRegex(admission.AdmissionError,
                        'actual selected pinned Codex runtime'):
                    validate(original)
                self.assertEqual(original, before)

    def test_current_runtime_does_not_bypass_scope_or_authority_guards(self):
        for key, value in (('original_package_digest', 'f' * 64), ('config_sha256', 'f' * 64),
                           ('inputs_digest', 'f' * 64), ('selected_role', 'foreign'),
                           ('execution_authority', 'execute'), ('admitted', True)):
            with self.subTest(key=key):
                original = report(selected_runtime='codex-app-server@0.173.0')
                original[key] = value
                before = copy.deepcopy(original)
                with self.assertRaises(admission.AdmissionError):
                    validate(original)
                self.assertEqual(original, before)

    def test_original_product_bytes_differ_only_in_current_epoch_literal(self):
        raw = Path(installed_plans.__file__).read_bytes()
        old = b"CODEX_RUNTIME = 'codex-app-server@0.172.0'"
        new = b"CODEX_RUNTIME = 'codex-app-server@0.173.0'"
        self.assertEqual(raw.count(new), 1)
        self.assertEqual(hashlib.sha256(raw.replace(new, old)).hexdigest(),
            '3678e15f45cc2e05db1c8ea28b01930947ee7e6eb56dc281e33043f9f1fa65f8')
