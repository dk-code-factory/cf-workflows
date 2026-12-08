"""Check CI tier selection without starting Actions, an engine or a workflow."""
from pathlib import Path
import shlex
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]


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
            'ci-${{ github.workflow }}-${{ github.ref }}-${{ github.event_name }}-${{ inputs.run_e2e == true }}')
        self.assertEqual(concurrency['cancel-in-progress'],
            "${{ github.event_name == 'pull_request' || "
            "(github.event_name == 'push' && github.ref == 'refs/heads/main' && inputs.run_e2e != true) }}")
        self.assertIs(workflow('release.yml')['concurrency']['cancel-in-progress'], False)

    def test_opt_in_waits_for_all_ordinary_checks(self):
        self.assertCountEqual(self.jobs['engine']['needs'], ('unit_311', 'unit_313', 'integration_311', 'integration_313', 'acceptance', 'baselines'))
        for job in ('acceptance', 'baselines'):
            with self.subTest(job=job):
                self.assertNotIn('if', self.jobs[job])
        for job in ('unit_311', 'unit_313', 'integration_311', 'integration_313'):
            self.assertEqual(self.jobs[job]['if'], '${{ always() }}')
        unit_steps = self.jobs['unit_shards_311']['steps']
        commands = {step.get('name'): step.get('run') for step in unit_steps}
        self.assertIn('scripts/unit_ci_shards.py plan', commands['Unit tests'])
        self.assertIn('scripts/run_test_pieces.py', commands['Unit tests'])
        acceptance_steps = self.jobs['acceptance']['steps']
        acceptance_commands = {step.get('name'): step.get('run') for step in acceptance_steps}
        self.assertIn('python3 -B scripts/check_acceptance.py --run',
                      acceptance_commands['Verify each acceptance row from original unit and integration results'])
        self.assertEqual(self.jobs['acceptance']['needs'], ['unit_313', 'integration_313'])

    def test_fast_fixture_contracts_precede_each_integration_shard(self):
        for suffix in ('311', '313'):
            with self.subTest(python=suffix):
                steps = self.jobs['integration_shards_' + suffix]['steps']
                names = [step.get('name') for step in steps]
                self.assertEqual(names.count('Fast fixture contracts'), 1)
                position = names.index('Fast fixture contracts')
                self.assertLess(names.index('Install test dependencies'), position)
                self.assertLess(names.index('Git identity for disposable test repositories'), position)
                self.assertLess(position, names.index('Integration tests'))
                step = steps[position]
                self.assertEqual(step['timeout-minutes'], 1)
                self.assertNotIn('if', step)
                self.assertNotIn('continue-on-error', step)
                self.assertEqual(shlex.split(step['run']), ['python3', '-B', '-m', 'unittest',
                    'tests.test_main_fixture_reports.NativeReports',
                    'tests.test_repository_drafting_current_source.CurrentRepositorySource'])

    def test_only_test_execution_jobs_install_test_dependencies(self):
        for name in ('unit_311', 'unit_313', 'integration_311', 'integration_313', 'baselines', 'acceptance'):
            with self.subTest(job=name):
                steps = self.jobs[name]['steps']
                setup = next(step for step in steps if step.get('uses', '').startswith('actions/setup-python@'))
                self.assertEqual(set(setup['with']), {'python-version'})
                self.assertFalse(any('pip install' in step.get('run', '') for step in steps))
        for name in ('unit_shards_311', 'unit_shards_313', 'integration_shards_311', 'integration_shards_313', 'engine'):
            with self.subTest(job=name):
                steps = self.jobs[name]['steps']
                self.assertTrue(any('pip install -r requirements-test.txt' in step.get('run', '')
                                    for step in steps))

    def test_long_gate_retains_its_complete_commands_and_budget(self):
        engine = self.jobs['engine']
        self.assertEqual(engine['timeout-minutes'], 90)
        steps = {step.get('name'): step for step in engine['steps']}
        self.assertEqual(steps['Reproducible package build']['run'],
                         'python3 -B scripts/check_package_build.py --agent-workflow '
                         '"$CF_AGENT_WORKFLOW" --output "$RUNNER_TEMP/plugin-packages"')
        self.assertEqual(steps['Tests against the pinned engine source']['run'].strip(),
                         'python3 -B -m unittest -v tests.test_package tests.test_validator_binding '
                         'tests.test_recovery tests.test_dk_pr_fix')
        for name in ('Reproducible package build', 'Tests against the pinned engine source'):
            self.assertEqual(steps[name]['env']['GOTOOLCHAIN'], 'local')
        self.assertIn('git -C "$RUNNER_TEMP/agent-workflow" archive "$commit"',
                      steps['Clone Agent Workflow and export the pinned toolchain commit']['run'])
        artifact = steps['Retain verified packages for release']
        self.assertEqual(artifact['with']['name'], 'plugin-packages')
        self.assertEqual(artifact['with']['if-no-files-found'], 'error')

    def test_release_explicitly_requires_the_verified_package_gate(self):
        release = workflow('release.yml')['jobs']
        self.assertEqual(release['ci']['uses'], './.github/workflows/ci.yml')
        self.assertIs(release['ci']['with']['run_e2e'], True)
        self.assertEqual(release['release']['needs'], 'ci')
        downloads = [step for step in release['release']['steps']
                     if step.get('name') == 'Download verified packages']
        self.assertEqual(len(downloads), 1)
        self.assertEqual(downloads[0]['with']['name'], 'plugin-packages')


if __name__ == '__main__':
    unittest.main()
