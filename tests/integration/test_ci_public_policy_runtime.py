"""Tests that require the real agent-workflow engine."""
from test_ci_public_policy import *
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
from test_dk_pr_fix_runtime import PreflightFixture, FakeTransport
from cf_workflows import admission, dk_ci, dk_pr_fix, runtime_package
from prfix import ci
from tests.test_ci_policy_rules import policy
import test_ci_public_policy as _offline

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
