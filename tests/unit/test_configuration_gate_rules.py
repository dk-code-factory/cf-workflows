"""Configuration build-gate rules use literal subprocess receipts and no engine."""
import subprocess
import unittest
from unittest.mock import patch

from scripts import check_package_build as build


class ConfigurationGate(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('configuration gate rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

    def test_all_host_target_and_scenario_cases_are_fresh_and_independently_bounded(self):
        expected = {'test_' + target + host + '_host_' + scenario
            for target in ('', 'repository_only_') for host in ('codex_generated', 'claude_generated')
            for scenario in ('saved_change_reentry_and_restart', 'question_reentry_and_answer')}
        # Repository-only method names do not repeat "generated".
        expected = {name.replace('repository_only_codex_generated', 'repository_only_codex')
                    .replace('repository_only_claude_generated', 'repository_only_claude') for name in expected}
        self.assertEqual(set(build.CONFIGURATION_METHODS), expected)
        calls = []
        environment = {'CF_PLAN_ENGINE': '/recorded/cli'}
        def run(argv, **kwargs):
            self.assertEqual(kwargs, {'cwd': build.ROOT, 'env': environment, 'capture_output': True, 'timeout': 480})
            self.assertNotIn(argv, calls)
            calls.append(argv)
            return subprocess.CompletedProcess(argv, 0, b'', b'Ran 1 test in 0.01s\n\nOK\n')
        with patch.object(build.subprocess, 'run', side_effect=run):
            result = build.installed_configuration_gate(environment)
        self.assertEqual(result['installed_configuration_tests'], 8)
        self.assertEqual(result['installed_configuration_cases'], list(build.CONFIGURATION_METHODS))
        self.assertEqual(len(calls), 8)

    def test_any_failure_timeout_skip_or_missing_case_stops_the_gate(self):
        for index in range(8):
            for fault in ('failure', 'timeout', 'skipped', 'missing'):
                with self.subTest(index=index, fault=fault):
                    calls = []
                    def run(argv, **kwargs):
                        calls.append(argv)
                        if len(calls) - 1 == index:
                            if fault == 'timeout':
                                raise subprocess.TimeoutExpired(argv, kwargs['timeout'])
                            output = {'failure': b'fixture failed', 'skipped': b'Ran 1 test in 0.01s\n\nOK (skipped=1)\n',
                                      'missing': b'Ran 0 tests in 0.01s\n\nOK\n'}[fault]
                            return subprocess.CompletedProcess(argv, int(fault == 'failure'), b'', output)
                        return subprocess.CompletedProcess(argv, 0, b'', b'Ran 1 test in 0.01s\n\nOK\n')
                    with patch.object(build.subprocess, 'run', side_effect=run), self.assertRaises(
                            subprocess.TimeoutExpired if fault == 'timeout' else build.BuildCheckError):
                        build.installed_configuration_gate({'CF_PLAN_ENGINE': '/recorded/cli'})
                    self.assertEqual(len(calls), index + 1)
