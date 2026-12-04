"""Acceptance CI wiring and a tiny Git-bound producer/consumer pipeline."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]


class AcceptanceCI(unittest.TestCase):
    def setUp(self):
        self.ci = yaml.safe_load((ROOT / '.github/workflows/ci.yml').read_text())
        self.job = self.ci['jobs']['acceptance']
        self.steps = {step.get('name'): step for step in self.job['steps']}

    def test_static_validation_precedes_exact_catalog_planning(self):
        names = [step.get('name') for step in self.job['steps']]
        self.assertLess(names.index('Acceptance matrix'), names.index('Plan acceptance pieces'))
        self.assertLess(names.index('Plan acceptance pieces'),
                        names.index('Run acceptance pieces and verify each row'))
        self.assertEqual(self.steps['Acceptance matrix']['run'],
                         'python3 -B scripts/check_acceptance.py')
        self.assertEqual(self.steps['Plan acceptance pieces']['run'],
                         'python3 -B scripts/plan_acceptance_pieces.py > '
                         '"$RUNNER_TEMP/acceptance-pieces.json"')
        python = [step['with']['python-version'] for step in self.job['steps']
                  if step.get('uses') == 'actions/setup-python@v7']
        self.assertEqual(python, ['3.12'])

    def test_production_and_consumption_share_one_explicit_shell_environment(self):
        step = self.steps['Run acceptance pieces and verify each row']
        self.assertEqual(step['shell'], 'bash')
        self.assertEqual(step['env'], {
            'CF_ACCEPTANCE_RUN_ID': 'acceptance-${{ github.run_id }}-${{ github.run_attempt }}',
            'CF_ACCEPTANCE_JOBS': '4'})
        producer, consumer = step['run'].strip().splitlines()
        self.assertEqual(producer,
                         'python3 -B scripts/run_test_pieces.py --plan '
                         '"$RUNNER_TEMP/acceptance-pieces.json" --jobs "$CF_ACCEPTANCE_JOBS" '
                         '--run-id "$CF_ACCEPTANCE_RUN_ID" --report '
                         '"$RUNNER_TEMP/acceptance-piece-report.json"')
        self.assertEqual(consumer,
                         'python3 -B scripts/check_acceptance.py --run --receipts '
                         '"$RUNNER_TEMP/acceptance-piece-report.json" --receipt-plan '
                         '"$RUNNER_TEMP/acceptance-pieces.json" --run-id "$CF_ACCEPTANCE_RUN_ID" '
                         '--jobs "$CF_ACCEPTANCE_JOBS"')
        self.assertNotIn('continue-on-error', step)
        commands = '\n'.join(item.get('run', '') for item in self.job['steps'])
        self.assertEqual(commands.count('scripts/run_test_pieces.py'), 1)
        self.assertEqual(commands.count('scripts/check_acceptance.py --run'), 1)
        for forbidden in ('--missing-plan', '--engine', '--allow-components', 'CF_AGENT_WORKFLOW'):
            self.assertNotIn(forbidden, commands)

    def test_only_whitelisted_outcomes_are_uploaded_even_after_failure(self):
        prepare = self.steps['Prepare public acceptance receipts']
        retain = self.steps['Retain acceptance outcomes']
        self.assertEqual(prepare['if'], '${{ always() }}')
        self.assertEqual(retain['if'], '${{ always() }}')
        self.assertEqual(prepare['run'].strip(),
                         'python3 -B scripts/test_piece_summary.py --report '
                         '"$RUNNER_TEMP/acceptance-piece-report.json" --output '
                         '"$RUNNER_TEMP/acceptance-piece-receipts.json"')
        self.assertEqual(retain['uses'], 'actions/upload-artifact@v6')
        self.assertEqual(retain['with'], {
            'name': 'acceptance-piece-receipts-py-3.12',
            'path': '${{ runner.temp }}/acceptance-piece-receipts.json',
            'if-no-files-found': 'error'})
        self.assertEqual([step for step in self.job['steps']
                          if step.get('uses', '').startswith('actions/upload-artifact@')], [retain])

    def test_git_fixture_pipeline_reuses_each_actual_pass_without_reexecution(self):
        with tempfile.TemporaryDirectory(prefix='acceptance-ci-') as temporary:
            area = Path(temporary)
            root, receipts = area / 'repo', area / 'receipts'
            (root / 'tests').mkdir(parents=True)
            (root / 'scripts').mkdir()
            receipts.mkdir()
            marker = area / 'executions'
            secret = 'fixture-private-diagnostic'
            (root / 'tests/test_fixture.py').write_text(
                'from pathlib import Path\nimport unittest\n'
                'class Cases(unittest.TestCase):\n'
                ' def test_first(self):\n'
                f'  print({secret!r})\n'
                f'  with Path({str(marker)!r}).open("a") as stream: stream.write("first\\n")\n'
                ' def test_second(self):\n'
                f'  with Path({str(marker)!r}).open("a") as stream: stream.write("second\\n")\n')
            refs = ['test_fixture.Cases.test_first', 'test_fixture.Cases.test_second']
            (root / 'tests/pieces.json').write_text(json.dumps({'schema_version': 1, 'pieces': [{
                'id': 'fixture', 'tier': 'unit', 'selectors': ['test_fixture.Cases'],
                'timeout_seconds': 5, 'requires_engine': False}]}))
            matrix = {'rows': [{'skill': 'alpha', 'direct': refs[:1],
                                'composed': refs[1:], 'recovery': refs[:1]}],
                      'defects': [], 'configuration_admission': []}
            (root / 'matrix.json').write_text(json.dumps(matrix))
            shutil.copyfile(ROOT / 'scripts/run_test_pieces.py', root / 'scripts/run_test_pieces.py')
            # The fixture omits the production 29-row package. This command adapter
            # calls the real consumer API; static validation is checked separately.
            (root / 'scripts/check_acceptance.py').write_text(
                'import argparse,json,sys\nfrom pathlib import Path\n'
                f'sys.path.insert(0, {str(ROOT)!r})\n'
                'from scripts import check_acceptance as checker\n'
                'p=argparse.ArgumentParser()\n'
                'p.add_argument("--run", action="store_true", required=True)\n'
                'for flag in ("--receipts", "--receipt-plan", "--run-id", "--jobs"):\n'
                ' p.add_argument(flag, required=True)\n'
                'a=p.parse_args()\nchecker.ROOT=Path.cwd()\n'
                'refs=checker.qualification.references(json.loads(Path("matrix.json").read_text()))\n'
                'outcomes,reused=checker.run_with_receipt(refs, '
                'json.loads(Path(a.receipts).read_text()), checker.load_piece_plan(Path(a.receipt_plan)), '
                'run_id=a.run_id, jobs=int(a.jobs))\n'
                'print(json.dumps({"outcomes":outcomes,"reused":reused}))\n')
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', RUNNER_TEMP=str(receipts),
                       CF_ACCEPTANCE_RUN_ID='acceptance-fixture', CF_ACCEPTANCE_JOBS='4')

            def command(args, **kwargs):
                result = subprocess.run(args, cwd=root, env=env, capture_output=True,
                                        text=True, timeout=15, **kwargs)
                self.assertEqual(result.returncode, 0, result.stderr)
                return result

            command(['git', 'init', '-q'])
            command(['git', 'add', '.'])
            command(['git', '-c', 'user.name=Fixture', '-c', 'user.email=fixture@localhost',
                     '-c', 'commit.gpgsign=false', 'commit', '-qm', 'Fixture'])
            plan = command([sys.executable, '-B', str(ROOT / 'scripts/plan_acceptance_pieces.py'),
                            '--root', str(root), '--matrix', str(root / 'matrix.json')])
            (receipts / 'acceptance-pieces.json').write_text(plan.stdout)
            shell = self.steps['Run acceptance pieces and verify each row']['run']
            # Actions invokes a script file. Bash -c can exec its last command
            # with a different SHLVL, which would correctly invalidate reuse.
            shell_file = area / 'acceptance-step.sh'
            shell_file.write_text(shell)
            consumed = command(['bash', '--noprofile', '--norc', '-e', '-o', 'pipefail', str(shell_file)])
            result = json.loads(consumed.stdout)
            self.assertEqual(result, {'outcomes': dict.fromkeys(refs, 'passed'), 'reused': refs})
            self.assertCountEqual(marker.read_text().splitlines(), ['first', 'second'])
            report = json.loads((receipts / 'acceptance-piece-report.json').read_text())
            self.assertTrue(report['context_unchanged'])
            self.assertIsNotNone(report['source']['commit'])
            self.assertEqual(report['configuration']['jobs'], 4)
            public = receipts / 'acceptance-piece-receipts.json'
            command([sys.executable, '-B', str(ROOT / 'scripts/test_piece_summary.py'),
                     '--report', str(receipts / 'acceptance-piece-report.json'), '--output', str(public)])
            self.assertNotIn(secret, public.read_text())
            self.assertEqual([t['id'] for t in json.loads(public.read_text())['pieces'][0]['tests']], refs)


if __name__ == '__main__':
    unittest.main()
