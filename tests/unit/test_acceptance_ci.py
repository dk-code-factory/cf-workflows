"""Acceptance consumes exact unit and integration evidence without executing tests again."""
import json
import hashlib
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[2]


class AcceptanceCI(unittest.TestCase):
    def setUp(self):
        self.ci = yaml.safe_load((ROOT / '.github/workflows/ci.yml').read_text())
        self.job = self.ci['jobs']['unit_summary']
        self.steps = {step.get('name'): step for step in self.job['steps']}

    def test_static_validation_precedes_exact_catalog_planning(self):
        self.assertNotIn('acceptance', self.ci['jobs'])
        names = [step.get('name') for step in self.job['steps']]
        self.assertEqual(self.job['needs'], ['unit'])
        self.assertLess(names.index('Verify complete unit coverage'), names.index('Verify acceptance from the complete unit suite'))
        self.assertEqual(self.steps['Verify acceptance from the complete unit suite']['if'], "matrix.python == '3.11'")
        # Discovery and the union verifier run for every release Python.
        self.assertNotIn('if', self.steps['Verify complete unit coverage'])
        download = self.steps['Download original unit shard outcomes']
        self.assertEqual(download['with']['pattern'], 'unit-py-${{ matrix.python }}-shard-*')
        self.assertNotIn('merge-multiple', download['with'])
        self.assertIn('scripts/check_unit_reports.py', self.steps['Verify complete unit coverage']['run'])

    def test_production_and_consumption_share_one_explicit_shell_environment(self):
        step = self.steps['Verify acceptance from the complete unit suite']
        for required in ('scripts/check_acceptance.py --run', '--suite-reports',
                         '--ci-run ${{ github.run_id }}', '--ci-attempt ${{ github.run_attempt }}'):
            self.assertIn(required, step['run'])
        self.assertNotIn('continue-on-error', step)
        for forbidden in ('run_test_pieces.py', '--missing-plan', '--engine', 'CF_AGENT_WORKFLOW'):
            self.assertNotIn(forbidden, step['run'])

    def test_only_whitelisted_outcomes_are_uploaded_even_after_failure(self):
        retain = self.steps['Retain acceptance outcomes']
        self.assertEqual(retain['if'],
            "${{ always() && matrix.python == '3.11' && steps.acceptance.outcome != 'skipped' }}")
        self.assertEqual(retain['uses'], 'actions/upload-artifact@v6')
        self.assertEqual(retain['with'], {'name': 'acceptance-test-results-py-3.11',
            'path': '${{ runner.temp }}/acceptance-results.json', 'if-no-files-found': 'error'})

    def test_git_fixture_pipeline_reuses_each_actual_pass_without_reexecution(self):
        from scripts import check_acceptance as checker, test_suite
        import copy
        import uuid
        with tempfile.TemporaryDirectory(prefix='acceptance-directory-') as directory:
            root = Path(directory) / 'repo'; reports = Path(directory) / 'reports'; reports.mkdir()
            (root / 'scripts').mkdir(parents=True); (root / 'tests/unit').mkdir(parents=True)
            import shutil
            for name in ('run_unit_tests.py', 'test_suite.py', 'check_unit_reports.py'):
                shutil.copyfile(ROOT / 'scripts' / name, root / 'scripts' / name)
            shutil.copyfile(ROOT / 'tests/__init__.py', root / 'tests/__init__.py')
            marker = Path(directory) / 'executions'
            prefix = 'test_acceptance_' + uuid.uuid4().hex
            modules = []
            for number in range(4):
                name = prefix + '_' + str(number)
                while int.from_bytes(hashlib.sha256(name.encode()).digest(), 'big') % 2 != number % 2:
                    name += '_x'
                modules.append(name)
                (root / 'tests/unit' / (name + '.py')).write_text(
                    'import unittest\nfrom pathlib import Path\nclass Case(unittest.TestCase):\n'
                    + ''.join(' def test_' + str(n) + '(self):\n  with Path(' + repr(str(marker))
                        + ').open("a") as stream: stream.write(' + repr(name + ':' + str(n) + '\n') + ')\n'
                        for n in range(2)))
                self.addCleanup(sys.modules.pop, name, None)
            environment = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
            environment.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1',
                GITHUB_RUN_ID='123', GITHUB_RUN_ATTEMPT='1', PYTHONDONTWRITEBYTECODE='1', PYTHONPATH=str(root))
            for args in [('init', '-q'), ('add', '.'), ('-c', 'commit.gpgSign=false',
                '-c', 'user.name=Fixture', '-c', 'user.email=fixture@localhost', 'commit', '-q', '-m', 'Fixture')]:
                subprocess.run(['git', '-C', str(root), *args], env=environment,
                    check=True, capture_output=True, timeout=5)
            for shard in range(2):
                result = subprocess.run([sys.executable, '-B', 'scripts/run_unit_tests.py',
                    '--shard', str(shard), '--shards', '2',
                    '--report', str(reports / ('unit-' + str(shard) + '.json'))],
                    cwd=root, env=environment, capture_output=True, timeout=15)
                self.assertEqual(result.returncode, 0, result.stderr.decode())
            verified = subprocess.run([sys.executable, '-B', 'scripts/check_unit_reports.py',
                '--suite-reports', str(reports), '--ci-run', '123', '--ci-attempt', '1'],
                cwd=root, env=environment, capture_output=True, timeout=15)
            self.assertEqual(verified.returncode, 0, verified.stderr.decode())
            self.assertEqual(json.loads(verified.stdout)['test_count'], 8)
            self.assertEqual(json.loads(verified.stdout)['report_count'], 2)
            ids = {name + '.Case.test_' + str(n) for name in modules for n in range(2)}
            paths = [str(root / 'tests/unit'), *sys.path]
            with patch.object(checker, 'ROOT', root), patch.object(sys, 'path', paths):
                outcomes, reused = checker.suite_report_outcomes(ids, reports, run='123', attempt='1')
                self.assertEqual(outcomes, dict.fromkeys(ids, 'passed'))
                self.assertEqual(set(reused), ids)
                self.assertEqual(len(marker.read_text().splitlines()), 8)
                added_name = prefix + '_new'
                self.addCleanup(sys.modules.pop, added_name, None)
                added = root / 'tests/unit' / (added_name + '.py')
                added.write_text('import unittest\nclass Added(unittest.TestCase):\n def test_new(self): pass\n')
                with self.assertRaises(ValueError):
                    checker.suite_report_outcomes(ids, reports, run='123', attempt='1')
                added.unlink()
                path = reports / 'unit-0.json'; original = json.loads(path.read_text())
                for field, bad in [('commit', 'foreign'), ('python', 'foreign'),
                                   ('ci_run', '124'), ('ci_attempt', '2'), ('outcome', 'failed')]:
                    changed = copy.deepcopy(original); changed[field] = bad; path.write_text(json.dumps(changed))
                    with self.subTest(field=field), self.assertRaises(ValueError):
                        checker.suite_report_outcomes(ids, reports, run='123', attempt='1')
                for injury in ('missing-test', 'unknown-test', 'skipped', 'failed'):
                    changed = copy.deepcopy(original)
                    name = next(iter(changed['tests']))
                    if injury == 'missing-test':
                        changed['tests'].pop(name)
                    elif injury == 'unknown-test':
                        changed['tests']['unknown.Case.test_foreign'] = {'outcome': 'passed'}
                    else:
                        changed['tests'][name]['outcome'] = injury
                    path.write_text(json.dumps(changed))
                    with self.subTest(injury=injury), self.assertRaises(ValueError):
                        checker.suite_report_outcomes(ids, reports, run='123', attempt='1')
                path.write_text(json.dumps(original))
                moved = reports / 'missing'; path.rename(moved)
                with self.assertRaises(ValueError): checker.suite_report_outcomes(ids, reports, run='123', attempt='1')
                missing = subprocess.run([sys.executable, '-B', 'scripts/check_unit_reports.py',
                    '--suite-reports', str(reports), '--ci-run', '123', '--ci-attempt', '1'],
                    cwd=root, env=environment, capture_output=True, timeout=15)
                self.assertNotEqual(missing.returncode, 0)
                self.assertIn(b'incomplete unit suite reports', missing.stderr)
                moved.rename(path)
                self.assertEqual(len(marker.read_text().splitlines()), 8)
                (reports / 'duplicate.json').write_text(json.dumps(original))
                with self.assertRaises(ValueError): checker.suite_report_outcomes(ids, reports, run='123', attempt='1')
            self.assertEqual(len(marker.read_text().splitlines()), 8)


if __name__ == '__main__':
    unittest.main()
