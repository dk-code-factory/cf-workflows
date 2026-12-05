"""Check CI tier selection without starting Actions, an engine or a workflow."""
from pathlib import Path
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

    def test_opt_in_waits_for_all_ordinary_checks(self):
        self.assertCountEqual(self.jobs['engine']['needs'], ('unit_311', 'unit_313', 'acceptance', 'baselines'))
        for job in ('acceptance', 'baselines'):
            with self.subTest(job=job):
                self.assertNotIn('if', self.jobs[job])
        for job in ('unit_311', 'unit_313'):
            self.assertEqual(self.jobs[job]['if'], '${{ always() }}')
        unit_steps = self.jobs['unit_shards_311']['steps']
        commands = {step.get('name'): step.get('run') for step in unit_steps}
        self.assertIn('scripts/test_piece_catalog.py --check', commands['Plan unit pieces'])
        self.assertIn('scripts/run_test_pieces.py', commands['Unit tests'])
        acceptance_steps = self.jobs['acceptance']['steps']
        acceptance_commands = {step.get('name'): step.get('run') for step in acceptance_steps}
        self.assertIn('python3 -B scripts/check_acceptance.py --run --receipts',
                      acceptance_commands['Run acceptance pieces and verify each row'])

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
