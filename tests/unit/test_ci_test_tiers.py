"""Check CI tier selection without starting Actions, an engine or a workflow."""
from pathlib import Path
import ast
import json
import re
import shlex
import os
import subprocess
import unittest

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
            'ci-${{ github.workflow }}-${{ github.ref }}-${{ github.event_name }}-${{ inputs.run_e2e == true }}-${{ inputs.pre_release == true }}-${{ inputs.benchmark_capacity == true }}-${{ inputs.unsharded == true }}')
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
        wrapper = shlex.split(steps['Reproducible package build']['run'])
        self.assertEqual(wrapper[:3], ['python3', '-B', '-c'])
        self.assertEqual(len(wrapper), 4)
        tree = ast.parse(wrapper[3])
        argv = next(node.value for node in tree.body if isinstance(node, ast.Assign)
                    and any(isinstance(target, ast.Name) and target.id == 'argv' for target in node.targets))
        environment = {'CF_AGENT_WORKFLOW': '/source with spaces', 'RUNNER_TEMP': '/owned output'}
        observed = eval(compile(ast.Expression(argv), '<package argv>', 'eval'),
                        {'os': type('Environment', (), {'environ': environment}), 'Path': Path})
        self.assertEqual(observed, ['python3', '-B', 'scripts/check_package_build.py',
            '--agent-workflow', '/source with spaces', '--output', '/owned output/plugin-packages'])
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name)
                 and node.func.value.id == 'subprocess']
        self.assertEqual(len(calls), 1)
        self.assertEqual(ast.dump(calls[0]), ast.dump(ast.parse('subprocess.call(argv)', mode='eval').body))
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


if __name__ == '__main__':
    unittest.main()
