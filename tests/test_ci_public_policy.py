"""Public CI policy plumbing; pure fake ports and separate source generation only."""
from collections import Counter
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import test_ci_skills as ci_skills
from test_ci_skills import CIGitHub, HEAD, OTHER_HEAD, PR, WORKFLOW
from test_dk_pr_fix import PreflightFixture, FakeTransport
from cf_workflows import admission, dk_ci, dk_pr_fix, runtime_package
from prfix import ci
from tests.test_ci_policy_rules import policy  # shared literal policy constructor

class PublicPolicy(PreflightFixture):
    configuration = ci_skills.Entries.configuration
    observe = ci_skills.Entries.observe

    def test_real_public_policy_and_composed_projection_preserve_exact_controls(self):
        selected = policy()
        original = self.configuration({'ci': {**selected, 'timeout_seconds': 600},
                                       'limits': {'ci_reruns_per_head': 1}})
        result = self.observe(configuration=original, options={'timeout_seconds': 900})
        self.assertEqual(result['preflight'], 'admitted', result.get('error'))
        self.assertEqual({k: result['inputs']['ci'][k] for k in selected}, selected)
        self.assertEqual(result['inputs']['ci']['timeout_seconds'], 900)
        self.assertEqual(result['inputs']['limits']['ci_repairs_per_cycle'], 0)
        self.assertFalse(any(result['inputs']['permissions'].values()))
        self.assertEqual(self.transport.calls, Counter(capabilities=1))
        composed = self.preflight(configuration=original)
        self.assertEqual(composed['preflight'], 'admitted', composed.get('error'))
        self.assertEqual({k: composed['inputs']['ci'][k] for k in selected}, selected)
        denied = self.observe(configuration=self.configuration({'ci': {'classifications': {}}}))
        self.assertEqual(denied['preflight'], 'rejected')
        self.assertEqual(self.transport.calls, Counter())

class SourceContracts(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='ci schema source ')
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)

    def test_canonical_schema_loader_is_fixed_cached_and_has_no_import_side_effects(self):
        original_path = list(sys.path)
        module = admission._ci_policy()
        self.assertIs(module, admission._ci_policy())
        schema = dk_pr_fix.INSTALL / 'workflows/helpers/prfix/ci_policy.py'
        self.assertEqual(Path(module.__file__), schema)
        self.assertEqual(Path(ci._configured_rule.__code__.co_filename), schema)
        with patch.object(admission, '__file__', str(self.base / 'foreign/admission.py')):
            with self.assertRaises(admission.AdmissionError):
                admission.check_option('ci', {'exceptions': []}, 'options.ci', {})
        with patch.object(admission, '__file__', str(self.base / 'host/cf_workflows/admission.py')):
            with self.assertRaises(admission.AdmissionError):
                admission.check_option('ci', {'exceptions': []}, 'options.ci', {})
        self.assertEqual(sys.path, original_path)
        self.assertFalse(list(self.base.rglob('*.pyc')))


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE'), 'set CF_PLAN_ENGINE for source generation only')
class GeneratedPolicy(unittest.TestCase):
    def check_host(self, host):
        cli = Path(os.environ['CF_PLAN_ENGINE']).resolve()
        self.assertEqual(hashlib.sha256(cli.read_bytes()).hexdigest(),
                         'edfec0879ac8bf108de0c9757e642ef0db8283ba0da3b0156e1549f956f303a7')
        with tempfile.TemporaryDirectory(prefix='ci policy source ') as temporary:
            base = Path(temporary)
            staged = runtime_package.stage(base / 'staged')
            completed = subprocess.run([str(cli), 'plugin', 'build', '--target', host, '--output',
                str(base / 'built'), str(staged)], capture_output=True, text=True, timeout=12)
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            generated = base / 'built/cf-workflows/plugins/cf-workflows'
            module_path = generated / 'host/cf_workflows/admission.py'
            # Genuine toolchain output supplies the fixed installed source layout.
            import types
            module = types.ModuleType('generated_policy_admission')
            module.__file__ = str(module_path)
            exec(compile(module_path.read_bytes(), str(module_path), 'exec'), module.__dict__)
            before = list(sys.path)
            module.check_option('ci', policy(), 'options.ci', {})
            source = generated / 'workflows/helpers/prfix/ci_policy.py'
            self.assertEqual(Path(module._ci_policy().__file__), source)
            self.assertEqual(source.read_bytes(),
                             (dk_pr_fix.INSTALL / 'workflows/helpers/prfix/ci_policy.py').read_bytes())
            self.assertEqual(sys.path, before)
            source.write_text('invalid syntax !!')
            # A new module cannot load corrupt canonical source; an alternate path never substitutes.
            module._CI_POLICY_CACHE.clear()
            with self.assertRaises(module.AdmissionError):
                module.check_option('ci', {'exceptions': []}, 'options.ci', {})
            source.unlink()
            with self.assertRaises(module.AdmissionError):
                module.check_option('ci', {'exceptions': []}, 'options.ci', {})
            self.assertFalse(list(base.rglob('*.pyc')))

    def test_codex_generated_source_loads_only_canonical_policy(self):
        self.check_host('codex')

    def test_claude_generated_source_loads_only_canonical_policy(self):
        self.check_host('claude')
