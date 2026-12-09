"""Prerequisite guidance decisions over deployment values and explicit host/read ports."""
from collections import Counter
import copy
from pathlib import Path
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cf_workflows import prerequisites

IMAGE = 'registry.example.com/tools@sha256:' + 'a' * 64
DEPLOYMENT = {'controller': {'run-timeout': '2h'},
              'execution': {'mode': 'container', 'image': IMAGE, 'runtime': 'docker'},
              'agents': {'codex': {'provider': 'codex-app-server'}}}
ALL_TOOLS = 'python ok\ngit ok\ngh ok\nsleep ok\n'
REPOSITORY = '/virtual/target repo/check out'


class Host:
    """Explicit PATH, repository-local identity and container command result ports."""
    def __init__(self, found=('git', 'docker'), image=True, tools=ALL_TOOLS, tool_code=0, identity=None):
        self.found, self.image, self.tools, self.tool_code = set(found), image, tools, tool_code
        self.identity = {'user.name': 'Fixture Author', 'user.email': 'fixture@example.com'} if identity is None else identity
        self.calls, self.argv = Counter(), []

    def which(self, name):
        self.calls['which'] += 1
        return '/usr/bin/' + name if name in self.found else None

    def run(self, argv):
        self.argv.append(list(argv))
        if argv[:6] == ['git', '-C', REPOSITORY, 'config', '--local', '--get']:
            self.calls['git config'] += 1
            return (0, self.identity[argv[-1]]) if argv[-1] in self.identity else (1, '')
        if argv == ['docker', 'image', 'inspect', '--format', '{{.Id}}', IMAGE]:
            self.calls['image inspect'] += 1
            return (0, 'sha256:' + 'a' * 64) if self.image else (1, '')
        if argv == ['docker', 'run', '--rm', '--pull=never', '--network', 'none', '--entrypoint',
                    'sh', IMAGE, '-c', prerequisites.TOOLS]:
            self.calls['image tools'] += 1
            return self.tool_code, self.tools
        raise AssertionError('unconfigured host operation: ' + repr(argv))


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('prerequisite rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

    def deployment(self, host=None, value=None, ci=1800):
        return {item['name']: item for item in prerequisites._deployment(
            copy.deepcopy(DEPLOYMENT) if value is None else value, host or Host(), ci)}


class DeploymentRules(RuleCase):
    def test_present_image_uses_only_local_inspection_and_network_disabled_tool_listing(self):
        host = Host()
        checks = self.deployment(host)
        self.assertTrue(all(item['status'] == 'ok' for item in checks.values()))
        self.assertTrue(all(item['guidance'] == '' for item in checks.values()))
        self.assertEqual(host.calls, Counter({'which': 1, 'image inspect': 1, 'image tools': 1}))
        self.assertEqual(host.argv[1], ['docker', 'run', '--rm', '--pull=never', '--network', 'none',
                                       '--entrypoint', 'sh', IMAGE, '-c', prerequisites.TOOLS])

    def test_absent_runtime_withholds_image_checks_and_reports_guidance(self):
        host = Host(found=('git',))
        checks = self.deployment(host)
        self.assertEqual({key for key, item in checks.items() if item['status'] == 'missing'},
                         {'container_runtime', 'helper_image'})
        self.assertEqual(host.argv, [])
        self.assertTrue(checks['container_runtime']['guidance'])

    def test_absent_local_image_never_attempts_to_pull_or_list_tools(self):
        host = Host(image=False)
        checks = self.deployment(host)
        self.assertEqual(checks['helper_image']['status'], 'missing')
        self.assertIn('never builds or pulls', checks['helper_image']['guidance'])
        self.assertEqual(host.calls['image inspect'], 1)
        self.assertEqual(host.calls['image tools'], 0)

    def test_missing_image_tools_are_reported_by_exact_output_lines(self):
        checks = self.deployment(Host(tools='python missing\ngit ok\ngh missing\nsleep ok\n'))
        self.assertEqual(checks['helper_image']['detail'], 'image lacks python, gh')
        checks = self.deployment(Host(tools='prefix python ok\ngit ok\ngh ok\nsleep ok\n'))
        self.assertEqual(checks['helper_image']['detail'], 'image lacks python')
        checks = self.deployment(Host(tool_code=2))
        self.assertEqual((checks['helper_image']['status'], checks['helper_image']['detail']),
                         ('missing', 'image tool listing failed'))

    def test_invalid_deployment_and_placeholder_digest_skip_image_operations(self):
        invalid = [None, [], {}, {'execution': None},
                   {**DEPLOYMENT, 'execution': {**DEPLOYMENT['execution'],
                                               'image': 'registry.example.com/x@sha256:' + '0' * 64}}]
        for value in invalid:
            with self.subTest(value=value):
                host = Host()
                checks = {item['name']: item for item in prerequisites._deployment(value, host, 1800)}
                self.assertEqual(checks['deployment']['status'], 'missing')
                self.assertEqual(checks['helper_image']['status'], 'missing')
                self.assertTrue(checks['deployment']['guidance'])
                self.assertEqual(host.argv, [])

    def test_timeout_requires_the_minimum_window_even_without_an_explicit_controller(self):
        for controller in (None, {}, {'run-timeout': '90m'}, {'run-timeout': 'bad'}):
            value = copy.deepcopy(DEPLOYMENT)
            value['controller'] = controller
            check = self.deployment(value=value)['run_timeout']
            self.assertEqual(check['status'], 'missing')
            self.assertIn('at least 2h', check['guidance'])
        self.assertEqual(self.deployment()['run_timeout']['status'], 'ok')

    def test_run_timeout_must_cover_the_ci_window(self):
        check = self.deployment(ci=3 * 3600)['run_timeout']
        self.assertEqual(check['status'], 'missing')
        self.assertIn('at least 3h', check['guidance'])
        check = self.deployment(ci=7201)['run_timeout']
        self.assertIn('at least 7201s', check['guidance'])
        value = copy.deepcopy(DEPLOYMENT)
        value['controller']['run-timeout'] = '3h'
        self.assertEqual(self.deployment(value=value, ci=10800)['run_timeout']['status'], 'ok')

    def test_unconfigured_host_operation_fails_without_fallback(self):
        value = copy.deepcopy(DEPLOYMENT)
        value['execution']['runtime'] = 'podman'
        with self.assertRaisesRegex(AssertionError, 'unconfigured host operation'):
            self.deployment(Host(found=('git', 'podman')), value)

    def test_duration_values_require_positive_integral_supported_units(self):
        for value, expected in (('1s', 1), ('30m', 1800), ('2h', 7200)):
            self.assertEqual(prerequisites.seconds(value), expected)
        for value in (None, 3, '', '0s', '-1h', '1.5h', '02h', '2H', ' 2h', '2h\n', '1d'):
            self.assertIsNone(prerequisites.seconds(value))


class HostChecks(RuleCase):
    def check(self, host, *, writes=True, layout=True):
        # File metadata is an explicit read port; the production layout rule still runs.
        directories = {Path(REPOSITORY), Path(REPOSITORY) / '.git'} if layout else set()
        with patch.object(Path, 'is_dir', lambda path: path in directories), \
             patch.object(Path, 'is_symlink', lambda path: False), \
             patch.object(Path, 'exists', lambda path: False):
            result = prerequisites.check(repository=REPOSITORY, deployment=DEPLOYMENT, host=host, writes=writes)
        return result, {item['name']: item for item in result['checks']}

    def test_missing_git_or_invalid_clone_prevents_local_identity_reads(self):
        for host, layout in ((Host(found=('docker',)), True), (Host(), False)):
            with self.subTest(layout=layout, found=host.found):
                result, checks = self.check(host, layout=layout)
                self.assertEqual(checks['commit_identity']['status'], 'missing')
                self.assertEqual(host.calls['git config'], 0)
                self.assertFalse(result['ready'])
                self.assertTrue(checks['commit_identity']['guidance'])

    def test_commit_identity_checks_only_repository_local_values_for_writers(self):
        host = Host(identity={'user.name': 'Fixture Author'})
        _, checks = self.check(host)
        self.assertEqual((checks['commit_identity']['status'], checks['commit_identity']['detail']),
                         ('missing', 'missing repository-local user.email'))
        self.assertEqual(host.argv[:2], [['git', '-C', REPOSITORY, 'config', '--local', '--get', 'user.name'],
                                        ['git', '-C', REPOSITORY, 'config', '--local', '--get', 'user.email']])
        host = Host(identity={})
        _, checks = self.check(host, writes=False)
        self.assertEqual(checks['commit_identity']['status'], 'ok')
        self.assertEqual(host.calls['git config'], 0)

    def test_complete_host_reports_the_engine_blocker_and_state_mount(self):
        result, checks = self.check(Host())
        self.assertEqual((result['schema_version'], result['kind'], result['ready']), (1, 'prerequisites', False))
        self.assertEqual({name for name, item in checks.items() if item['status'] != 'ok'}, {'engine'})
        self.assertEqual(checks['engine']['status'], 'blocked')
        self.assertIn('#130', checks['engine']['guidance'])
        self.assertIn('/cf-workflows-state', checks['state_mount']['detail'])


class SystemHostPorts(RuleCase):
    def test_system_command_uses_bounded_argv_and_replaces_undecodable_output(self):
        with patch.object(prerequisites.subprocess, 'run', return_value=SimpleNamespace(returncode=4, stdout=b'bad\xff')) as run:
            self.assertEqual(prerequisites.SystemHost().run(['git', '--version']), (4, 'bad\ufffd'))
        run.assert_called_once_with(['git', '--version'], stdin=subprocess.DEVNULL, capture_output=True, timeout=60)

    def test_command_os_and_timeout_failures_return_guidance_inputs(self):
        for failure in (OSError('unavailable'), subprocess.TimeoutExpired(['git'], 60)):
            with patch.object(prerequisites.subprocess, 'run', side_effect=failure):
                code, message = prerequisites.SystemHost().run(['git'])
            self.assertEqual(code, 127)
            self.assertEqual(message, str(failure))


if __name__ == '__main__':
    unittest.main()
