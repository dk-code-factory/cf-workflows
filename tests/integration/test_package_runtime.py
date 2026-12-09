"""Tests that require the real agent-workflow engine."""
from test_package import *
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import unicodedata
import unittest
from unittest.mock import patch
from cf_workflows import dk_pr_fix, package
import test_package as _offline






def copy_root(destination):
    shutil.copytree(package.ROOT, destination, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    return destination


def read_only(root):
    for directory, names, files in os.walk(root):
        for name in files:
            os.chmod(Path(directory) / name, 0o444)
        os.chmod(directory, 0o555)


def writable(root):
    for directory, names, files in os.walk(root):
        os.chmod(directory, 0o755)


def regenerate(root):
    dk_pr_fix.write_closure(root)


def policy_report_cases():
    """Authored controller/report fixture for testing the verifier, never native evidence."""
    cases = []
    grant = {'mode': 'read-only', 'provider': 'claude-sdk',
             'profile': build_check.FIXTURE_POLICY_PROFILE, 'native_tools': []}
    for name, mode in build_check.POLICY_CASES.items():
        call = {'uses': 'agent/run', 'phase': 'execute', 'call': 1, 'runtime': 'claude-sdk',
                'native-policy': copy.deepcopy(grant), 'worker': 'original-worker',
                'invocation': 'original-message', 'session': 'original-session'}
        policy = {'grant': copy.deepcopy(grant), 'agent': call['worker'], 'invocation_id': call['invocation'],
                  'task_attempt_id': 'original-attempt', 'session_fingerprint': hashlib.sha256(
                      call['session'].encode()).hexdigest(), 'formatting_tool': True}
        structured = {'explain': {'explanation': 'Fixture settings are transient.', 'citations': []},
                      'change': {'outcome': 'proposal', 'summary': 'Propose the exact setting.',
                                 'operations': [], 'questions': [], 'resolutions': []},
                      'onboard': {'sources': [], 'rules': [], 'facts': [], 'configuration': [],
                                  'conflicts': [], 'gaps': [], 'outcome': 'Fixture discovery report.'}}[mode]
        cases.append({'name': name, 'passed': True, 'state': 'succeeded', 'invocation-count': 1,
                      'invocations': [call], 'outputs': {mode: {'agent': call['worker'],
                      'tool_policy': policy, 'structured': structured, 'text': json.dumps(structured),
                      'schema_repair_count': 0}}})
    for name in build_check.POLICY_REJECTIONS:
        cases.append({'name': name, 'passed': True, 'state': 'needs_attention', 'invocation-count': 1,
                      'invocations': [{'native-policy': copy.deepcopy(grant)}]})
    return cases


class PackageBuild(_offline.PackageBuild):
    test_gate_input_clones_match_real_staging_and_do_not_share_mutations = None
    test_identical_builds_ship_exactly_the_closure_and_generated_assets = None
    test_build_tree_rejects_links_to_directories = None
    test_toolchain_check_and_fixture_failures_reject = None
    test_changed_package_closure_and_guidance_reject = None
    test_generated_package_descriptor_and_dispatchers_reject = None
    test_nondeterministic_builds_and_invalid_archives_reject = None
    test_unconfigured_toolchain_operations_fail = None
    test_existing_output_rejects_before_building = None
    test_required_skill_gate_must_pass_before_retaining_output_and_retry_uses_same_path = None
    test_required_skill_gate_timeout_prevents_retaining_output_and_retry_uses_same_path = None
    test_internal_assessment_gate_must_pass_before_output_is_retained = None
    test_internal_configuration_gate_must_pass_before_output_is_retained = None
    test_incoming_review_skill_gate_must_pass_before_output_is_retained = None
    test_native_plan_gate_must_pass_before_output_is_retained = None
    test_installed_pure_entry_gate_must_pass_before_output_is_retained = None
    test_installed_prospective_gate_requires_both_tests_without_skips_before_retaining_output = None
    test_installed_session_gate_must_pass_without_skips_before_retaining_output = None
    test_installed_session_cleanup_gate_must_pass_without_skips_before_retaining_output = None
    test_installed_semantic_acceptance_gate_is_required_and_independently_bounded = None
    test_installed_semantic_rejection_gate_is_required_and_independently_bounded = None
    test_installed_semantic_question_gate_is_required_and_independently_bounded = None
    @unittest.skipUnless(os.environ.get('CF_AGENT_WORKFLOW'),
                         'set CF_AGENT_WORKFLOW to a local agent-workflow clone with the pinned toolchain commit')
    def test_pinned_unreleased_toolchain_builds_identical_packages(self):
        summary = build_check.main(Path(os.environ['CF_AGENT_WORKFLOW']))
        self.assertEqual(summary['toolchain_commit'], build_check.TOOLCHAIN_COMMIT)
        self.assertEqual(summary['targets'], ['claude', 'codex'])
        self.assertEqual(summary['fixture_cases'], 41)
        self.assertEqual(summary['internal_assessment_fixture_cases'], 4)
        self.assertEqual(summary['internal_configuration_fixture_cases'], 4)
        self.assertEqual(summary['incoming_review_skill_fixture_cases'], 4)
        self.assertEqual(summary['native_plan_fixture_cases'], 11)
        self.assertEqual(summary['installed_dispatch_tests'], 4)
        self.assertEqual(summary['installed_dispatch_fixture_cases'], 18)
        self.assertEqual(summary['installed_prospective_tests'], 2)
        self.assertEqual(summary['installed_prospective_fixture_cases'], 42)
        self.assertEqual(summary['installed_session_tests'], 2)
        self.assertEqual(summary['installed_semantic_tests'], 3)
        self.assertEqual(summary['installed_configuration_tests'], 8)
        self.assertEqual(summary['installed_main_tests'], 2)
        self.assertEqual(summary['installed_main_report_tests'], 1)
        self.assertEqual(summary['installed_session_fixture_cases'], 3)
        self.assertEqual(summary['fixture_evidence'], 'fixture-control-flow')
        self.assertEqual(summary['fixture_project'], 'source-workflows')
        self.assertEqual([item['case'] for item in summary['fixture_policy']], list(build_check.POLICY_CASES))
        self.assertEqual(summary['fixture_helpers'], [
            {'case': 'approvers-override-helper-recovery', 'executions': 3,
             'operations': ['snapshot_request', 'approvers_collect', 'approvers_check'],
             'recovery': ['validate_checkpoint'] * 3},
            {'case': 'approvers-override-lost-response', 'executions': 3,
             'operations': ['snapshot_request', 'approvers_collect', 'approvers_check'],
             'recovery': ['reconcile', 'validate_checkpoint']},
        ])
        self.assertFalse(summary['released'])
