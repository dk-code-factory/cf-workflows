"""Check CI tier selection without starting Actions, an engine or a workflow."""
from pathlib import Path
import json
import re
import shlex
import os
import subprocess
import unittest
import tempfile
import sys

import yaml


ROOT = Path(__file__).resolve().parents[2]


def workflow(name):
    return yaml.safe_load((ROOT / '.github' / 'workflows' / name).read_text())


def events(document):
    # PyYAML's YAML 1.1 loader treats GitHub's `on` key as a boolean.
    return document.get('on', document.get(True))


class CITestTiers(unittest.TestCase):
    def setUp(self):
        self.ci = workflow('ci.yml')
        self.events = events(self.ci)
        self.jobs = self.ci['jobs']

    def test_dispatch_and_reusable_call_require_an_explicit_typed_opt_in(self):
        for event in ('workflow_dispatch', 'workflow_call'):
            with self.subTest(event=event):
                setting = self.events[event]['inputs']['run_e2e']
                self.assertEqual(setting['type'], 'boolean')
                self.assertIs(setting['required'], False)
                self.assertIs(setting['default'], False)
        # inputs exists only for manual/reusable invocations. Direct push/PR
        # events have no input declaration through which to select this job.
        self.assertEqual(self.events['push'], {'branches': ['main']})
        self.assertIsNone(self.events['pull_request'])
        self.assertEqual(self.jobs['engine']['if'], '${{ inputs.run_e2e == true }}')

    def test_superseded_main_pushes_and_prs_cancel_without_canceling_release_or_manual_runs(self):
        concurrency = self.ci['concurrency']
        self.assertEqual(concurrency['group'],
            'ci-${{ github.workflow }}-${{ github.ref }}-${{ github.event_name }}-${{ inputs.run_e2e == true }}-${{ inputs.pre_release == true }}-${{ inputs.benchmark_capacity == true }}-${{ inputs.unsharded == true }}-${{ inputs.benchmark_go_modules == true }}')
        self.assertEqual(concurrency['cancel-in-progress'],
            "${{ github.event_name == 'pull_request' || "
            "(github.event_name == 'push' && github.ref == 'refs/heads/main' && inputs.run_e2e != true) }}")
        self.assertIs(workflow('release.yml')['concurrency']['cancel-in-progress'], False)

    def test_opt_in_waits_for_all_ordinary_checks(self):
        self.assertCountEqual(self.jobs['engine']['needs'], ('unit', 'unit_summary', 'baselines'))
        self.assertNotIn('acceptance', self.jobs)
        commands = ' '.join(step.get('run', '') for step in self.jobs['unit']['steps'])
        self.assertIn('scripts/run_unit_tests.py', commands)
        self.assertNotIn('run_test_pieces', commands)
        self.assertNotIn('agent-workflow', commands)
        summary = self.jobs['unit_summary']
        self.assertEqual(summary['needs'], ['unit'])
        self.assertEqual(summary['if'], '${{ !cancelled() }}')
        acceptance = ' '.join(step.get('run', '') for step in summary['steps'])
        self.assertIn('check_acceptance.py --run', acceptance)
        self.assertIn('--suite-reports', acceptance)

    def test_fast_fixture_contracts_precede_each_integration_shard(self):
        # Directory discovery includes fixture contracts once. CI must not run the
        # same classes separately on every shard before running their suite again.
        for job in self.jobs.values():
            for step in job.get('steps', []):
                self.assertNotEqual(step.get('name'), 'Fast fixture contracts')
        self.assertEqual(set(self.jobs['unit']['strategy']['matrix']), {'python', 'shard'})

    def test_failed_or_missing_shards_cannot_leave_a_passing_summary(self):
        step = self.jobs['unit_summary']['steps'][0]
        self.assertEqual(step['env']['UNIT_RESULT'], '${{ needs.unit.result }}')
        for outcome in ('success', 'failure', 'cancelled', 'skipped', ''):
            with self.subTest(outcome=outcome):
                result = subprocess.run(['sh', '-c', step['run']],
                    env={**os.environ, 'UNIT_RESULT': outcome}, timeout=5)
                self.assertEqual(result.returncode == 0, outcome == 'success')

    def test_two_shards_are_default_and_one_runner_comparison_is_explicit(self):
        for event in ('workflow_dispatch', 'workflow_call'):
            setting = self.events[event]['inputs']['unsharded']
            self.assertEqual(setting['type'], 'boolean')
            self.assertIs(setting['default'], False)
        shards = self.jobs['unit']['strategy']['matrix']['shard']
        self.assertEqual(shards, "${{ fromJSON(inputs.unsharded == true && '[0]' || '[0, 1]') }}")
        steps = {step.get('name'): step for step in self.jobs['unit']['steps']}
        self.assertIn('--shard ${{ matrix.shard }} --shards ${{ inputs.unsharded == true && 1 || 2 }}',
                      steps['Unit tests']['run'])
        self.assertEqual(steps['Package check']['if'], "matrix.python == '3.11' && matrix.shard == 0")

    def test_only_prerelease_expands_to_oldest_and_newest_python(self):
        for event in ('workflow_dispatch', 'workflow_call'):
            option = self.events[event]['inputs']['pre_release']
            self.assertEqual(option['type'], 'boolean')
            self.assertIs(option['default'], False)
            self.assertIs(option['required'], False)
        matrix = self.jobs['unit']['strategy']['matrix']['python']
        branches = re.fullmatch(
            r"\$\{\{ fromJSON\(inputs.pre_release == true && '(.*?)' \|\| '(.*?)'\) \}\}", matrix)
        self.assertIsNotNone(branches)
        self.assertEqual(json.loads(branches[2]), ['3.11'])
        self.assertEqual(json.loads(branches[1]), ['3.11', '3.x'])
        self.assertEqual(self.jobs['unit_summary']['strategy']['matrix']['python'], matrix)
        for document in (self.ci, workflow('release.yml')):
            for name, job in document['jobs'].items():
                for step in job.get('steps', []):
                    if step.get('uses', '').startswith('actions/setup-python@'):
                        expected = '${{ matrix.python }}' if name in ('unit', 'unit_summary') else '3.11'
                        self.assertEqual(step['with']['python-version'], expected)
                        if name in ('unit', 'unit_summary'):
                            self.assertEqual(step['with']['check-latest'], "${{ matrix.python == '3.x' }}")

    def test_only_test_execution_jobs_install_test_dependencies(self):
        for name in ('unit', 'unit_summary', 'engine'):
            self.assertTrue(any('pip install -r requirements-test.txt' in step.get('run', '')
                                for step in self.jobs[name]['steps']))
        self.assertFalse(any('pip install' in step.get('run', '')
                             for step in self.jobs['baselines']['steps']))

    def test_long_gate_retains_its_complete_commands_and_budget(self):
        engine = self.jobs['engine']
        self.assertEqual(engine['timeout-minutes'], 90)
        steps = {step.get('name'): step for step in engine['steps']}
        self.assertEqual(steps['Reproducible package build']['run'],
            'python3 -B scripts/check_package_build.py --agent-workflow '
            '"$CF_AGENT_WORKFLOW" --output "$RUNNER_TEMP/plugin-packages"')
        self.assertIn('scripts/run_integration_tests.py', steps['External engine source compatibility']['run'])
        self.assertIn('--engine "$CF_INTEGRATION_CLI"', steps['External engine source compatibility']['run'])
        self.assertIn('--source "$CF_AGENT_WORKFLOW"', steps['External engine source compatibility']['run'])
        self.assertEqual(steps['Retain verified packages for release']['with']['name'], 'plugin-packages')

    def test_capacity_comparison_is_an_explicit_full_suite_diagnostic(self):
        for event in ('workflow_dispatch', 'workflow_call'):
            setting = self.events[event]['inputs']['benchmark_capacity']
            self.assertEqual(setting['type'], 'boolean')
            self.assertIs(setting['default'], False)
        capacity = self.jobs['capacity']
        self.assertEqual(capacity['if'], '${{ inputs.benchmark_capacity == true }}')
        self.assertEqual(capacity['timeout-minutes'], 90)
        command = next(step['run'] for step in capacity['steps'] if 'run' in step and 'unit_capacity.py' in step['run'])
        self.assertNotIn('--test', command)
        unit = self.jobs['unit']['steps']
        self.assertTrue(any('--metrics "$RUNNER_TEMP/unit-capacity.json"' in step.get('run', '') for step in unit))
        self.assertTrue(any(step.get('with', {}).get('name') == 'unit-capacity-py-${{ matrix.python }}-shard-${{ matrix.shard }}'
                            and step.get('if') == 'always()' for step in unit))

    def test_release_explicitly_requires_the_verified_package_gate(self):
        release = workflow('release.yml')['jobs']
        self.assertEqual(release['ci']['uses'], './.github/workflows/ci.yml')
        self.assertIs(release['ci']['with']['run_e2e'], True)
        self.assertIs(release['ci']['with']['pre_release'], True)
        self.assertEqual(release['release']['needs'], 'ci')
        downloads = [step for step in release['release']['steps']
                     if step.get('name') == 'Download verified packages']
        self.assertEqual(len(downloads), 1)
        self.assertEqual(downloads[0]['with']['name'], 'plugin-packages')


class GoModuleCache(unittest.TestCase):
    """Execute the real workflow commands against a disposable Go metadata port."""

    def setUp(self):
        self.steps = {step.get('name'): step for step in workflow('ci.yml')['jobs']['engine']['steps']}
        temporary = tempfile.TemporaryDirectory(prefix='go-module-ci-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / 'source outside checkout'
        self.source.mkdir()
        self.workspace = self.root / 'checkout'
        self.workspace.mkdir()
        self.module_cache = self.root / 'modules'
        self.compiler_cache = self.root / 'compiler'
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        (self.source / 'go.mod').write_text('module example.invalid/fixture\n\ngo 1.26.0\n')
        (self.source / 'go.sum').write_text('example.invalid/dependency v1.0.0 h1:fixture\n')
        self.settings = {'GOVERSION': 'go1.27.3', 'GOOS': 'linux', 'GOARCH': 'amd64',
                         'GOMODCACHE': str(self.module_cache), 'GOCACHE': str(self.compiler_cache)}
        go = self.bin / 'go'
        go.write_text('#!' + sys.executable + '\n' + """
import json, os, sys
from pathlib import Path
if sys.argv[1] == 'env':
    print(os.environ['GO_TEST_SETTINGS'])
else:
    with open(os.environ['GO_TEST_LOG'], 'a') as output:
        output.write(json.dumps([sys.argv[1:], os.environ['GOMODCACHE'], os.environ['GOTOOLCHAIN']]) + '\\n')
    if sys.argv[1:] == ['mod', 'download']:
        Path(os.environ['GOMODCACHE']).mkdir(parents=True, exist_ok=True)
        if os.environ.get('GO_TEST_MUTATE'):
            with open(os.environ['GO_TEST_MUTATE'], 'a') as output:
                output.write('drift')
    if sys.argv[1:] == ['mod', 'verify'] and os.environ.get('GO_TEST_VERIFY_FAIL'):
        sys.exit(12)
""")
        go.chmod(0o755)
        self.output = self.root / 'output'
        self.environment_file = self.root / 'environment'
        self.log = self.root / 'calls.jsonl'
        self.environment = {**os.environ, 'PATH': str(self.bin) + os.pathsep + os.environ.get('PATH', ''),
            'GITHUB_WORKSPACE': str(self.workspace), 'RUNNER_TEMP': str(self.root),
            'GITHUB_OUTPUT': str(self.output), 'GITHUB_ENV': str(self.environment_file),
            'RUNNER_OS': 'Linux', 'RUNNER_ARCH': 'X64', 'TOOLCHAIN_COMMIT': 'a' * 40,
            'GOTOOLCHAIN': 'local', 'GO_TEST_LOG': str(self.log)}

    def execute(self, name, **overrides):
        environment = {**self.environment, 'GO_TEST_SETTINGS': json.dumps(self.settings), **overrides}
        return subprocess.run(['bash', '-e', '-o', 'pipefail', '-c', self.steps[name]['run']],
            cwd=self.source, env=environment, capture_output=True, text=True, timeout=10)

    def identify(self, **overrides):
        self.output.write_text('')
        self.environment_file.write_text('')
        result = self.execute('Identify pinned Go module dependencies', **overrides)
        return result, dict(line.split('=', 1) for line in self.output.read_text().splitlines())

    def test_actual_key_uses_each_lock_source_toolchain_and_platform_outside_checkout(self):
        result, original = self.identify()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(original['path'], str(self.module_cache))
        self.assertEqual(self.environment_file.read_text(), 'GOMODCACHE=' + str(self.module_cache) + '\n')
        self.assertTrue(json.loads(result.stdout)['module_cache_empty_before_restore'])
        self.assertFalse(self.module_cache.exists())  # Metadata must not download modules before restore.
        for name in ('go.mod', 'go.sum'):
            path = self.source / name
            previous = path.read_bytes()
            path.write_bytes(previous + b'changed')
            changed, values = self.identify()
            self.assertEqual(changed.returncode, 0, changed.stderr)
            self.assertNotEqual(values['key'], original['key'], name)
            path.write_bytes(previous)
        for name, value in (('GOVERSION', 'go1.27.4'), ('GOOS', 'darwin'), ('GOARCH', 'arm64')):
            previous = self.settings[name]
            self.settings[name] = value
            changed, values = self.identify()
            self.assertEqual(changed.returncode, 0, changed.stderr)
            self.assertNotEqual(values['key'], original['key'], name)
            self.settings[name] = previous
        for name, value in (('TOOLCHAIN_COMMIT', 'b' * 40), ('RUNNER_OS', 'macOS'), ('RUNNER_ARCH', 'ARM64')):
            changed, values = self.identify(**{name: value})
            self.assertEqual(changed.returncode, 0, changed.stderr)
            self.assertNotEqual(values['key'], original['key'], name)

    def test_missing_empty_unsafe_or_checkout_inputs_cannot_emit_a_cache_key(self):
        for name in ('go.mod', 'go.sum'):
            path = self.source / name
            previous = path.read_bytes()
            for contents in (None, b''):
                if contents is None:
                    path.unlink()
                else:
                    path.write_bytes(contents)
                result, values = self.identify()
                self.assertNotEqual(result.returncode, 0, (name, contents))
                self.assertEqual(values, {})
            path.write_bytes(previous)
        path = self.source / 'go.sum'
        previous = path.read_bytes()
        path.unlink()
        os.mkfifo(path)  # Refuse a nonregular source before attempting a blocking read.
        result, values = self.identify()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(values, {})
        path.unlink()
        path.write_bytes(previous)
        for name, value in (('GOVERSION', ''), ('GOVERSION', 'unknown'),
                            ('GOARCH', 'amd64\nkey=injected'), ('GOMODCACHE', 'relative'),
                            ('GOMODCACHE', str(self.workspace / 'modules')),
                            ('GOMODCACHE', str(self.compiler_cache / 'modules'))):
            previous = self.settings[name]
            self.settings[name] = value
            result, values = self.identify()
            self.assertNotEqual(result.returncode, 0, (name, value))
            self.assertEqual(values, {})
            self.settings[name] = previous
        result, values = self.identify(TOOLCHAIN_COMMIT='main')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(values, {})
        result, values = self.identify(GITHUB_WORKSPACE=str(self.root))
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(values, {})

    def test_downloads_use_separate_paths_and_hits_still_verify_and_reject_drift(self):
        result, _ = self.identify()
        self.assertEqual(result.returncode, 0, result.stderr)
        baseline = self.root / 'go-module-baseline'
        result = self.execute('Measure uncached Go module download', GOMODCACHE=str(baseline))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.module_cache.exists())
        result = self.execute('Measure uncached Go module download', GOMODCACHE=str(baseline))
        self.assertNotEqual(result.returncode, 0)  # A warm baseline is refused.
        for extra in ({}, {'GO_TEST_MUTATE': 'go.sum'}, {'GO_TEST_VERIFY_FAIL': '1'}):
            result = self.execute('Download Go modules for the offline build',
                GOMODCACHE=str(self.module_cache), GO_MODULE_CACHE_HIT='true', **extra)
            self.assertEqual(result.returncode == 0, not extra, result.stderr)
            if extra:
                self.assertNotIn('go_modules_duration_ns=', result.stdout)
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual(calls[:2], [[['mod', command], str(baseline), 'local'] for command in ('download', 'verify')])
        self.assertEqual(calls[2:], [[['mod', command], str(self.module_cache), 'local']
                                     for _ in range(3) for command in ('download', 'verify')])

    def test_only_module_bytes_are_cached_and_baseline_is_explicit(self):
        ci = workflow('ci.yml')
        for event in ('workflow_dispatch', 'workflow_call'):
            setting = events(ci)[event]['inputs']['benchmark_go_modules']
            self.assertEqual(setting, {'description': setting['description'], 'type': 'boolean',
                                       'required': False, 'default': False})
        engine = ci['jobs']['engine']['steps']
        cache = self.steps['Cache pinned Go modules']
        self.assertEqual(cache['with'], {'path': '${{ steps.go-modules.outputs.path }}',
                                        'key': '${{ steps.go-modules.outputs.key }}'})
        self.assertEqual(self.steps['Measure uncached Go module download']['if'],
                         '${{ inputs.benchmark_go_modules == true }}')
        self.assertLess(engine.index(self.steps['Measure uncached Go module download']), engine.index(cache))
        self.assertNotIn('if', self.steps['Download Go modules for the offline build'])
        setup = next(step for step in engine if step.get('uses', '').startswith('actions/setup-go@'))
        self.assertIs(setup['with']['cache'], False)


if __name__ == '__main__':
    unittest.main()
