"""Individual shipped fixture cases with scripted ports, not live provider proof.

Only four public skills have positive helper/native cases. The other 25 have
admission-only cases; the internal assessment leaf does not fill those gaps.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cf_workflows import dk_pr_fix
from scripts.check_package_build import TOOLCHAIN_COMMIT
from test_plan_admission_engine import SOURCE_FINGERPRINT

FIXTURE = 'fixtures/smoke.yaml'


def select_case(descriptor, fixtures, name):
    """Refuse unknown/ambiguous IDs and bindings before creating a scratch copy."""
    cases = [case for case in fixtures['cases'] if case['name'] == name]
    if len(cases) != 1:
        raise ValueError('expected exactly one shipped case: ' + name)
    case = cases[0]
    bindings = [skill for skill in descriptor['skills'] if skill['name'] == case['skill']]
    if len(bindings) != 1:
        raise ValueError('expected exactly one public binding: ' + case['skill'])
    return bindings[0], case


def stage_case(root, name, source=dk_pr_fix.INSTALL):
    descriptor = yaml.safe_load((source / 'plugin.yaml').read_text())
    fixtures = yaml.safe_load((source / FIXTURE).read_text())
    binding, case = select_case(descriptor, fixtures, name)
    shutil.copytree(source, root, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    shutil.rmtree(root / 'fixtures')
    (root / 'fixtures').mkdir()
    descriptor['skills'] = [binding]
    fixtures['cases'] = [case]
    (root / 'plugin.yaml').write_text(yaml.safe_dump(descriptor, sort_keys=False))
    (root / FIXTURE).write_text(yaml.safe_dump(fixtures, sort_keys=False))
    # Pruning changes descriptor and fixture hashes; this is a new scratch closure.
    dk_pr_fix.write_closure(root)
    dk_pr_fix.verify_installation(root)
    return case


class ShippedSelection(unittest.TestCase):
    def test_every_selection_keeps_exact_case_binding_resources_and_source(self):
        source = dk_pr_fix.INSTALL
        original = dk_pr_fix.closure_digests(source)
        descriptor = yaml.safe_load((source / 'plugin.yaml').read_text())
        fixtures = yaml.safe_load((source / FIXTURE).read_text())
        self.assertEqual((len(fixtures['cases']), len(descriptor['skills'])), (41, 29))
        self.assertEqual(set(unittest.defaultTestLoader.getTestCaseNames(ShippedCases)),
                         {'test_' + case['name'].replace('-', '_') for case in fixtures['cases']})
        self.assertEqual([case['expect']['invocation-count'] for case in fixtures['cases']].count(0), 32)
        self.assertEqual(sum(case['expect'].get('state') == 'needs_attention'
                             for case in fixtures['cases']), 3)
        positives = [case for case in fixtures['cases'] if case['expect'].get('state') == 'succeeded']
        self.assertEqual({case['skill'] for case in positives},
                         {'dk-pr-approvers', 'dk-config', 'dk-preferences', 'dk-repo-onboard'})
        self.assertEqual([case['expect']['invocation-count'] for case in positives], [3, 3, 1, 1, 1, 1])
        closure_before = (source / dk_pr_fix.CLOSURE).read_bytes()
        with tempfile.TemporaryDirectory(prefix='cf-shipped-selection-') as temporary:
            for number, original_case in enumerate(fixtures['cases']):
                with self.subTest(case=original_case['name']):
                    root = Path(temporary) / str(number)
                    selected = stage_case(root, original_case['name'])
                    self.assertEqual(selected, original_case)
                    scratch = yaml.safe_load((root / 'plugin.yaml').read_text())
                    binding, _ = select_case(descriptor, fixtures, original_case['name'])
                    self.assertEqual(scratch, {**descriptor, 'skills': [binding]})
                    self.assertEqual(yaml.safe_load((root / FIXTURE).read_text()),
                                     {**fixtures, 'cases': [original_case]})
                    self.assertEqual(sorted(path.relative_to(root).as_posix()
                                            for path in (root / 'fixtures').rglob('*')), [FIXTURE])
                    # Everything except these two deliberate edits retains original bytes.
                    observed = dk_pr_fix.closure_digests(root)
                    self.assertEqual(set(observed), set(original))
                    self.assertEqual({key: value for key, value in observed.items()
                                      if key not in ('plugin.yaml', FIXTURE)},
                                     {key: value for key, value in original.items()
                                      if key not in ('plugin.yaml', FIXTURE)})
                    self.assertNotEqual((root / dk_pr_fix.CLOSURE).read_bytes(), closure_before)
                    self.assertEqual(json.loads((root / dk_pr_fix.CLOSURE).read_text())['files'], observed)
        self.assertEqual(dk_pr_fix.closure_digests(source), original)
        self.assertEqual((source / dk_pr_fix.CLOSURE).read_bytes(), closure_before)

    def test_unknown_or_ambiguous_case_and_binding_are_refused(self):
        descriptor = yaml.safe_load((dk_pr_fix.INSTALL / 'plugin.yaml').read_text())
        fixtures = yaml.safe_load((dk_pr_fix.INSTALL / FIXTURE).read_text())
        case = fixtures['cases'][0]
        with self.assertRaisesRegex(ValueError, 'exactly one shipped case'):
            select_case(descriptor, fixtures, 'absent-case')
        duplicate = copy.deepcopy(fixtures)
        duplicate['cases'].append(case)
        with self.assertRaisesRegex(ValueError, 'exactly one shipped case'):
            select_case(descriptor, duplicate, case['name'])
        for skills in ([], descriptor['skills'] + [descriptor['skills'][0]]):
            with self.subTest(skills=len(skills)), self.assertRaisesRegex(ValueError, 'exactly one public binding'):
                select_case({**descriptor, 'skills': skills}, fixtures, case['name'])
        with tempfile.TemporaryDirectory(prefix='cf-shipped-unknown-') as temporary:
            root = Path(temporary) / 'must-not-exist'
            with self.assertRaises(ValueError):
                stage_case(root, 'absent-case')
            self.assertFalse(root.exists())


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE'),
                     'set CF_PLAN_ENGINE to the recorded pinned component CLI')
class ShippedCases(unittest.TestCase):
    def check_case(self, name, invocation_count):
        cli = str(Path(os.environ['CF_PLAN_ENGINE']).resolve())
        with tempfile.TemporaryDirectory(prefix='cf-shipped-case-') as temporary:
            base = Path(temporary)
            environment = {'PATH': os.environ.get('PATH', ''), 'HOME': str(base / 'home'),
                           'XDG_STATE_HOME': str(base / 'state'), 'TMPDIR': str(base)}
            identity = subprocess.run([cli, 'version'], capture_output=True, text=True,
                                      timeout=5, cwd=base, env=environment)
            self.assertEqual(identity.returncode, 0, identity.stdout + identity.stderr)
            build = json.loads(identity.stdout)
            version = yaml.safe_load((dk_pr_fix.INSTALL / 'plugin.yaml').read_text())['engine-version']
            self.assertEqual({key: build[key] for key in ('commit', 'version', 'dirty', 'source_fingerprint')},
                             {'commit': TOOLCHAIN_COMMIT, 'version': version, 'dirty': 'false',
                              'source_fingerprint': SOURCE_FINGERPRINT})
            root = base / 'selected public fixture'
            selected = stage_case(root, name)
            expected = selected['expect']
            self.assertEqual(expected['invocation-count'], invocation_count)
            result = subprocess.run([cli, 'plugin', 'test', '--json', str(root)],
                                    capture_output=True, text=True, timeout=30,
                                    cwd=base, env=environment)
            # Keep the actual native report in the piece runner's bounded raw log.
            print(result.stdout, end='')
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual((report['passed'], report['diagnostics'], report['evidence']),
                             (True, [], 'fixture-control-flow'))
            [case] = report['cases']
            self.assertEqual((case['file'], case['name'], case['passed']), (FIXTURE, name, True))
            # passed includes the engine's comparison with the original expected error,
            # sessions, outputs and every original recovery control; errors aren't echoed.
            if 'state' in expected:
                self.assertEqual(case['state'], expected['state'])
            if 'outputs' in expected:
                self.assertEqual(case['outputs'], expected['outputs'])
            self.assertEqual(case['invocation-count'], invocation_count)
            calls = [call for call in case['invocations'] if call['phase'] == 'execute']
            self.assertEqual(len(calls), invocation_count)
            if invocation_count == 0:
                self.assertEqual(case['invocations'], [])
            else:
                self.assertEqual({call['uses'] for call in calls},
                                 {'action-v1'} if invocation_count == 3 else {'agent/run'})
            if expected.get('sessions') == 1:
                self.assertEqual(len({call['session'] for call in calls}), 1)
                self.assertEqual({call['runtime'] for call in calls}, {'claude-sdk'})
            if expected.get('state') == 'succeeded' and invocation_count == 1:
                [call] = calls
                active = case['outputs'][selected['inputs']['mode']]
                self.assertEqual(active['structured'], json.loads(selected['operations'][0]['result']['text']))
                receipt = active['tool_policy']
                self.assertEqual((receipt['agent'], receipt['invocation_id']),
                                 (call['worker'], call['invocation']))
                self.assertTrue(receipt['task_attempt_id'])
                self.assertEqual(receipt['session_fingerprint'],
                                 hashlib.sha256(call['session'].encode()).hexdigest())
                self.assertEqual(receipt['grant'], {'mode': 'read-only', 'provider': 'claude-sdk',
                    'profile': 'fixture-local-claude-read-only-v1', 'native_tools': []})
                self.assertIs(receipt['formatting_tool'], True)

    def test_dk_pr_fix_required_inputs(self):
        self.check_case('dk-pr-fix-required-inputs', 0)

    def test_dk_pr_review_required_inputs(self):
        self.check_case('dk-pr-review-required-inputs', 0)

    def test_dk_pr_iter_required_inputs(self):
        self.check_case('dk-pr-iter-required-inputs', 0)

    def test_dk_pr_feedback_read_required_inputs(self):
        self.check_case('dk-pr-feedback-read-required-inputs', 0)

    def test_dk_pr_feedback_address_required_inputs(self):
        self.check_case('dk-pr-feedback-address-required-inputs', 0)

    def test_dk_pr_feedback_reply_required_inputs(self):
        self.check_case('dk-pr-feedback-reply-required-inputs', 0)

    def test_dk_pr_publish_required_inputs(self):
        self.check_case('dk-pr-publish-required-inputs', 0)

    def test_dk_pr_review_post_required_inputs(self):
        self.check_case('dk-pr-review-post-required-inputs', 0)

    def test_dk_plain_english_required_inputs(self):
        self.check_case('dk-plain-english-required-inputs', 0)

    def test_dk_asd_ste100_required_inputs(self):
        self.check_case('dk-asd-ste100-required-inputs', 0)

    def test_dk_pr_decisions_required_inputs(self):
        self.check_case('dk-pr-decisions-required-inputs', 0)

    def test_dk_pr_reviewers_run_required_inputs(self):
        self.check_case('dk-pr-reviewers-run-required-inputs', 0)

    def test_dk_code_simplify_required_inputs(self):
        self.check_case('dk-code-simplify-required-inputs', 0)

    def test_dk_pr_approvers_required_inputs(self):
        self.check_case('dk-pr-approvers-required-inputs', 0)

    def test_dk_pr_description_required_inputs(self):
        self.check_case('dk-pr-description-required-inputs', 0)

    def test_dk_commit_message_required_inputs(self):
        self.check_case('dk-commit-message-required-inputs', 0)

    def test_dk_issue_required_inputs(self):
        self.check_case('dk-issue-required-inputs', 0)

    def test_dk_commit_split_required_inputs(self):
        self.check_case('dk-commit-split-required-inputs', 0)

    def test_dk_pr_split_required_inputs(self):
        self.check_case('dk-pr-split-required-inputs', 0)

    def test_dk_repo_onboard_policy_admission(self):
        self.check_case('dk-repo-onboard-policy-admission', 0)

    def test_dk_config_policy_admission(self):
        self.check_case('dk-config-policy-admission', 0)

    def test_dk_preferences_policy_admission(self):
        self.check_case('dk-preferences-policy-admission', 0)

    def test_dk_ci_required_inputs(self):
        self.check_case('dk-ci-required-inputs', 0)

    def test_dk_ci_approve_required_inputs(self):
        self.check_case('dk-ci-approve-required-inputs', 0)

    def test_dk_ci_flakes_required_inputs(self):
        self.check_case('dk-ci-flakes-required-inputs', 0)

    def test_dk_issue_alternatives_required_inputs(self):
        self.check_case('dk-issue-alternatives-required-inputs', 0)

    def test_dk_pr_alternatives_required_inputs(self):
        self.check_case('dk-pr-alternatives-required-inputs', 0)

    def test_dk_alternatives_review_required_inputs(self):
        self.check_case('dk-alternatives-review-required-inputs', 0)

    def test_dk_pr_review_alternatives_required_inputs(self):
        self.check_case('dk-pr-review-alternatives-required-inputs', 0)

    def test_fix_required_secret(self):
        self.check_case('fix-required-secret', 0)

    def test_config_explain_codex_policy_rejected(self):
        self.check_case('config-explain-codex-policy-rejected', 0)

    def test_config_explain_claude_policy_fixture_unavailable(self):
        self.check_case('config-explain-claude-policy-fixture-unavailable', 0)

    def test_approvers_override_helper_recovery(self):
        self.check_case('approvers-override-helper-recovery', 3)

    def test_approvers_override_lost_response(self):
        self.check_case('approvers-override-lost-response', 3)

    def test_config_explain_policy_recovery(self):
        self.check_case('config-explain-policy-recovery', 1)

    def test_config_change_policy_recovery(self):
        self.check_case('config-change-policy-recovery', 1)

    def test_preferences_change_policy_recovery(self):
        self.check_case('preferences-change-policy-recovery', 1)

    def test_onboard_policy_recovery(self):
        self.check_case('onboard-policy-recovery', 1)

    def test_config_policy_missing_receipt(self):
        self.check_case('config-policy-missing-receipt', 1)

    def test_config_policy_broader_grant(self):
        self.check_case('config-policy-broader-grant', 1)

    def test_config_policy_foreign_session(self):
        self.check_case('config-policy-foreign-session', 1)
