"""Exercise parallel offline execution through the real CLI and reports."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import test_suite


class ParallelUnits(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory(prefix='parallel-units-'))
        self.root = Path(self.directory) / 'repo'
        (self.root / 'scripts').mkdir(parents=True)
        (self.root / 'tests/unit').mkdir(parents=True)
        for name in ('run_unit_tests.py', 'test_suite.py', 'unit_capacity.py'):
            shutil.copyfile(test_suite.ROOT / 'scripts' / name, self.root / 'scripts' / name)
        shutil.copyfile(test_suite.ROOT / 'tests/__init__.py', self.root / 'tests/__init__.py')
        self.environment = {key: value for key, value in os.environ.items()
                            if not key.startswith('GIT_')}
        for args in (('init', '-q'), ('-c', 'user.name=Fixture', '-c', 'user.email=fixture@localhost',
                     '-c', 'commit.gpgSign=false', 'commit', '--allow-empty', '-qm', 'Fixture')):
            subprocess.run(['git', '-C', str(self.root), *args], check=True,
                           env=self.environment, capture_output=True, timeout=5)

    def source(self, name, body):
        (self.root / 'tests/unit' / (name + '.py')).write_text(body)

    def invoke(self, *args):
        report = self.root / 'report.json'
        report.unlink(missing_ok=True)
        result = subprocess.run([sys.executable, '-B', 'scripts/run_unit_tests.py',
                                 '--report', str(report), *args], cwd=self.root,
                                env=self.environment, capture_output=True, text=True, timeout=30)
        return result, json.loads(report.read_text()) if report.exists() else None

    def test_parallel_union_matches_serial_with_selectors_and_shared_fixtures(self):
        for name in ('test_first', 'test_second', 'test_third'):
            self.source(name, '''import unittest
def setUpModule():
    global initialized
    initialized = True
class Parent(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.ready = initialized
    def test_one(self): self.assertTrue(self.ready)
class Child(Parent):
    def test_two(self): self.assertTrue(self.ready)
''')
        serial, before = self.invoke('--workers', '1')
        parallel, after = self.invoke('--workers', '2')
        self.assertEqual(serial.returncode, 0, serial.stderr)
        self.assertEqual(parallel.returncode, 0, parallel.stderr)
        self.assertEqual(len(after['tests']), 9)
        self.assertEqual(before.keys(), after.keys())
        for field in ('commit', 'python', 'ci_run', 'ci_attempt', 'outcome'):
            self.assertEqual(before[field], after[field])
        self.assertEqual(before['tests'].keys(), after['tests'].keys())
        selected, report = self.invoke('--workers', '8', '--test', 'test_first.Child')
        self.assertEqual(selected.returncode, 0, selected.stderr)
        self.assertEqual(set(report['tests']), {'test_first.Child.test_one', 'test_first.Child.test_two'})

    def test_workers_overlap_and_have_distinct_homes_without_engine_optins(self):
        for name, other in (('test_first', 'test_second'), ('test_second', 'test_first')):
            self.source(name, f'''import os, time, unittest
from pathlib import Path
class Case(unittest.TestCase):
    def test_overlap(self):
        Path({str(self.root / name)!r}).write_text(os.environ['HOME'])
        until = time.monotonic() + 10
        while not Path({str(self.root / other)!r}).exists() and time.monotonic() < until:
            time.sleep(.01)
        self.assertTrue(Path({str(self.root / other)!r}).exists())
        self.assertNotEqual(os.environ['HOME'], Path({str(self.root / other)!r}).read_text())
        self.assertFalse(any(key == 'CF_AGENT_WORKFLOW' or key.startswith('CF_') and key.endswith('_ENGINE') for key in os.environ))
''')
        self.environment.update(CF_AGENT_WORKFLOW='/unused', CF_PLAN_ENGINE='/unused')
        result, report = self.invoke('--workers', '2')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(report['outcome'], 'passed')
        for name in ('test_first', 'test_second'):
            self.assertFalse(Path((self.root / name).read_text()).exists())

    def test_nonpassing_outcomes_fail_without_private_report_text(self):
        self.source('test_outcomes', '''import unittest
class Case(unittest.TestCase):
    def test_failure(self): self.fail('private assertion')
    def test_skip(self): self.skipTest('private skip')
    def test_subtest(self):
        with self.subTest(value='private subtest'): self.fail('private subtest')
    @unittest.expectedFailure
    def test_expected(self): self.fail('private expected failure')
''')
        result, report = self.invoke('--workers', '2')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(report['outcome'], 'failed')
        self.assertEqual(len(report['tests']), 4)
        self.assertEqual({row['outcome'] for row in report['tests'].values()},
                         {'failed', 'skipped', 'expected_failure'})
        self.assertNotIn('private', json.dumps(report))

    def test_setup_error_and_worker_exit_fail_with_incomplete_reports(self):
        marker = self.root / 'worker-home'
        for body in ('import unittest\ndef setUpModule(): raise RuntimeError("private setup")\n',
                     'import unittest\ndef setUpModule(): raise SystemExit(0)\n',
                     'import unittest, os\ndef setUpModule(): os._exit(0)\n'):
            with self.subTest(body=body):
                setup = body.replace('def setUpModule():',
                    f'def setUpModule(): Path({str(marker)!r}).write_text(os.environ["HOME"]);')
                self.source('test_broken', 'import os\nfrom pathlib import Path\n' + setup
                            + 'class Case(unittest.TestCase):\n def test_one(self): pass\n')
                result, report = self.invoke('--workers', '2')
                self.assertEqual(result.returncode, 1)
                self.assertEqual(report['outcome'], 'failed')
                self.assertNotIn('test_broken.Case.test_one', report['tests'])
                self.assertNotIn('private', json.dumps(report))
                self.assertFalse(Path(marker.read_text()).exists())

    def test_failfast_stops_pending_modules_and_keeps_failed_report(self):
        for number in range(10):
            self.source('test_failure_' + str(number), 'import unittest\nclass Case(unittest.TestCase):\n'
                        ' def test_one(self): self.fail("private assertion")\n')
        result, report = self.invoke('--workers', '2', '--failfast')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(report['outcome'], 'failed')
        self.assertLessEqual(len(report['tests']), 2)

    def test_invalid_worker_count_is_rejected(self):
        for count in ('0', '9'):
            result, report = self.invoke('--workers', count)
            self.assertEqual(result.returncode, 2)
            self.assertIsNone(report)

    def test_resource_measurement_preserves_serial_parallel_and_failed_outcomes(self):
        self.source('test_sample', 'import unittest\nclass Case(unittest.TestCase):\n def test_one(self): pass\n')
        metrics = self.root / 'metrics.json'
        for workers in ('1', '2'):
            result, report = self.invoke('--workers', workers, '--metrics', str(metrics))
            self.assertEqual(result.returncode, 0, result.stderr)
            usage = json.loads(metrics.read_text())
            self.assertEqual(usage['workers'], int(workers))
            self.assertEqual(usage['exit_code'], 0)
            self.assertEqual(usage['commit'], report['commit'])
            self.assertGreater(usage['wall_seconds'], 0)
            self.assertNotIn('metrics', report)
        self.source('test_sample', 'import unittest\nclass Case(unittest.TestCase):\n def test_one(self): self.fail("private")\n')
        result, report = self.invoke('--workers', '2', '--metrics', str(metrics))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(report['outcome'], 'failed')
        self.assertEqual(json.loads(metrics.read_text())['exit_code'], 1)
        self.assertNotIn('private', metrics.read_text())

    def test_capacity_comparison_runs_identical_ids_in_fresh_serial_and_parallel_runners(self):
        from contextlib import redirect_stdout, redirect_stderr
        import io
        from types import SimpleNamespace
        from scripts import run_unit_tests, unit_capacity
        def quiet_run(command, **options):
            return subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **options)
        processes = SimpleNamespace(run=quiet_run, check_output=subprocess.check_output,
                                    SubprocessError=subprocess.SubprocessError)
        self.source('test_sample', 'import unittest\nclass Case(unittest.TestCase):\n def test_one(self): pass\n')
        output = self.root / 'capacity'
        with patch.object(unit_capacity, 'ROOT', self.root), \
                patch.object(unit_capacity, 'subprocess', processes), \
                patch.object(run_unit_tests, 'available_memory', return_value=16 << 30), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(unit_capacity.main(['--output', str(output), '--workers', '1', '2', '1']), 0)
            with self.assertRaises(SystemExit):
                unit_capacity.main(['--output', str(output), '--workers', '1', '2'])
        result = json.loads((output / 'comparison.json').read_text())
        self.assertEqual(result['outcome'], 'passed')
        self.assertEqual(result['scope'], 'complete_unit_suite')
        self.assertEqual(result['test_ids'], ['test_sample.Case.test_one'])
        self.assertEqual([row['workers'] for row in result['runs']], [1, 2, 1])
        self.assertEqual(len(list(output.glob('*/unit.json'))), 3)
        self.source('test_sample', 'import unittest\nclass Case(unittest.TestCase):\n def test_one(self): self.fail("private")\n')
        failed = self.root / 'failed-capacity'
        with patch.object(unit_capacity, 'ROOT', self.root), \
                patch.object(unit_capacity, 'subprocess', processes), \
                patch.object(run_unit_tests, 'available_memory', return_value=16 << 30), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(unit_capacity.main(['--output', str(failed), '--workers', '1', '2', '1']), 1)
        summary = json.loads((failed / 'comparison.json').read_text())
        self.assertEqual(summary['outcome'], 'failed')
        self.assertEqual(summary['runs'], [])
        self.assertEqual(len(list(failed.glob('*/unit.json'))), 1)
        self.assertNotIn('private', json.dumps(summary))
