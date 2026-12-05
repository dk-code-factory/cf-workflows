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

from test_ci_skills import Entries, CIGitHub, HEAD, OTHER_HEAD, PR, WORKFLOW
from test_dk_pr_fix import PreflightFixture, FakeTransport
from cf_workflows import admission, dk_ci, dk_pr_fix, runtime_package
from prfix import ci


def policy():
    return {'classifications': [{'check_id': '9', 'run_id': '3', 'job_id': '4', 'attempt': 1,
        'kind': 'exception', 'workflow': WORKFLOW, 'job': 'Test', 'rule': 'allowed',
        'test': 'TestFlaky', 'signature': 'intermittent gateway timeout'}],
        'exceptions': [{'id': 'allowed', 'kind': 'test', 'workflow': WORKFLOW, 'job': 'Test',
            'reason': 'Exact configured exception.', 'test': 'TestFlaky',
            'signature': 'intermittent gateway timeout'}]}


class PublicPolicy(PreflightFixture):
    configuration = Entries.configuration
    observe = Entries.observe

    def test_real_public_policy_and_composed_projection_preserve_exact_controls(self):
        for wrapped in (False, True):
            selected = policy()
            if wrapped:
                selected['exceptions'] = {'entries': selected['exceptions']}
            original = self.configuration({'ci': {**selected, 'timeout_seconds': 600},
                                           'limits': {'ci_reruns_per_head': 1}})
            saved = copy.deepcopy(original)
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
            self.assertEqual(original, saved)
            denied = self.observe(options=selected)
            self.assertEqual(denied['preflight'], 'rejected')
            self.assertEqual(self.transport.calls, Counter())

    def test_projection_retains_independent_policy_copy_and_absent_default_bytes(self):
        baseline = self.observe()
        self.assertEqual(baseline['preflight'], 'admitted', baseline.get('error'))
        snapshot = copy.deepcopy(baseline['snapshot'])
        before = dk_pr_fix.workflow_projection(snapshot)
        # Independent expected original timing map, including exact baseline defaults.
        self.assertEqual(before['inputs']['ci'], {'timeout_seconds': 1800, 'poll_interval_seconds': 30,
            'classification_timeout_seconds': 60, 'no_checks_grace_seconds': 60,
            'pending_extension_seconds': 1800, 'max_pending_extensions': 1})
        selected = policy()
        snapshot['options']['ci']['value'].update(copy.deepcopy(selected))
        original = copy.deepcopy(snapshot)
        expected = copy.deepcopy(before)
        expected['inputs']['ci'].update(selected)
        actual = dk_pr_fix.workflow_projection(snapshot)
        self.assertEqual(actual, expected)
        actual['inputs']['ci']['classifications'][0]['attempt'] = 8
        actual['inputs']['ci']['exceptions'][0]['reason'] = 'changed'
        self.assertEqual(snapshot, original)
        snapshot['options']['ci']['value'] = {**baseline['snapshot']['options']['ci']['value'],
                                              'classifications': [], 'exceptions': {'entries': []}}
        empty = dk_pr_fix.workflow_projection(snapshot)['inputs']['ci']
        self.assertEqual(empty['classifications'], [])
        self.assertEqual(empty['exceptions'], {'entries': []})
        self.assertEqual(dk_pr_fix.workflow_projection(baseline['snapshot']), before)

    def test_malformed_policies_reject_public_and_helper_before_any_effect(self):
        malformed = [('classifications', {}), ('exceptions', {'entries': [], 'other': []}),
                     ('exceptions', None)]
        candidate = policy()['classifications'][0]
        for change in ({'attempt': True}, {'run_id': True}, {'job_id': '0'}, {'kind': 'unknown'},
                       {'extra': 'unknown'}, {'issue': 'https://github.com/owner/repo/issues/1'}):
            malformed.append(('classifications', [{**candidate, **change}]))
        for missing in ('check_id', 'workflow', 'job', 'run_id', 'job_id', 'attempt', 'rule'):
            malformed.append(('classifications', [{k: v for k, v in candidate.items() if k != missing}]))
        flake = {k: v for k, v in candidate.items() if k != 'rule'}
        flake.update(kind='flake', issue='https://github.com/owner/repo/issues/1')
        for change in ({'issue': 'http://github.com/owner/repo/issues/1'}, {'rule': 'forbidden'},
                       {'signature': ''}, {'test': None}):
            malformed.append(('classifications', [{**flake, **change}]))
        for missing in ('test', 'signature', 'issue'):
            malformed.append(('classifications', [{k: v for k, v in flake.items() if k != missing}]))
        rule = policy()['exceptions'][0]
        malformed.extend([('exceptions', [rule, rule]), ('exceptions', [{**rule, 'extra': True}]),
            ('exceptions', [{k: v for k, v in rule.items() if k != 'test'}]),
            ('exceptions', [{**rule, 'kind': 'pipeline'}])])
        for key, value in malformed:
            with self.subTest(key=key, value=value):
                result = self.observe(configuration=self.configuration({'ci': {key: value}}))
                self.assertEqual(result['preflight'], 'rejected', result)
                self.assertTrue(result['error']['path'].endswith('.ci.' + key), result)
                self.assertEqual(self.transport.calls, Counter())
                with self.assertRaises(ValueError):
                    ci.configuration({'ci': {key: value}})

    def test_projected_policy_reaches_existing_exact_attempt_evidence_validator(self):
        result = self.observe(configuration=self.configuration({'ci': policy()}))
        self.assertEqual(result['preflight'], 'admitted', result.get('error'))
        github = CIGitHub()
        github.failed(9, 3, 4)
        observation = github.observe_ci(PR, HEAD)
        plan = {'pr': PR, 'options': {'ci': result['inputs']['ci']}}
        success = ci.classify_current(github, plan, observation)
        self.assertEqual((success['status'], success['outcome']), ('success', 'accepted_exceptions'), success)
        self.assertEqual(success['classifications'][0]['attempt'], 1)
        for variant in ('head', 'attempt', 'test', 'logs'):
            with self.subTest(variant=variant):
                changed = copy.deepcopy(observation)
                changed_plan = copy.deepcopy(plan)
                github.unavailable.clear()
                if variant == 'head':
                    changed['head'] = OTHER_HEAD
                elif variant == 'attempt':
                    changed['checks'][0]['attempt'] = 2
                elif variant == 'test':
                    changed_plan['options']['ci']['classifications'][0]['test'] = 'OtherTest'
                else:
                    github.unavailable.add('logs')
                refused = ci.classify_current(github, changed_plan, changed)
                self.assertEqual(refused['status'], 'failed')
                self.assertTrue(refused['rejected'])
        self.assertEqual(set(github.calls) - {'observe_ci', 'request', 'actions/runs', 'actions/jobs', 'logs'}, set())
        self.assertFalse(self.home.exists())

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
        self.assertFalse(self.home.exists())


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
