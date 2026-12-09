"""Check real CPU accounting, descendant memory and capacity result integrity."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import run_unit_tests, unit_capacity


class CapacityAccounting(unittest.TestCase):
    def measure(self, code, *, workers=1):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='unit-capacity-')))
        path = root / 'capacity.json'
        with unit_capacity.Measurement(path, workers=workers, cpu_limit=2.5,
                                       memory_available=10 << 30):
            subprocess.run([sys.executable, '-B', '-c', code], check=True, timeout=10)
        return json.loads(path.read_text())

    def test_waited_grandchild_cpu_is_accounted_and_sleep_is_not_cpu(self):
        burn = 'import time; end=time.process_time()+.15\nwhile time.process_time()<end: pass'
        busy = self.measure('import subprocess,sys;subprocess.run([sys.executable,"-c",' + repr(burn) + '],check=True)')
        sleepy = self.measure('import time;time.sleep(.2)')
        self.assertGreater(busy['cpu_user_seconds'] + busy['cpu_system_seconds'], .14)
        self.assertLess(sleepy['cpu_user_seconds'] + sleepy['cpu_system_seconds'], .15)
        for row in (busy, sleepy):
            self.assertGreater(row['wall_seconds'], 0)
            self.assertAlmostEqual(row['cpu_capacity_percent'], 100 * row['average_cpu_cores'] / 2.5)
            self.assertIsNone(row['sampled_peak_process_tree_rss_bytes'])
            self.assertEqual(row['rss_samples'], 0)
            self.assertGreater(row['process_lifetime_peak_rss_bytes'], 1 << 20)
            self.assertGreaterEqual(row['block_input_operations'], 0)

    def test_parallel_measurement_samples_the_live_descendant_tree(self):
        import gc
        gc.collect()
        before = unit_capacity.process_tree_rss(os.getpid())
        root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='capacity-memory-')))
        path, ready, release = root / 'metrics.json', root / 'ready', root / 'release'
        code = ('import pathlib,time;data=bytearray(b"x"*(32*1024*1024));'
                'pathlib.Path(' + repr(str(ready)) + ').touch();'
                '\nwhile not pathlib.Path(' + repr(str(release)) + ').exists(): time.sleep(.01)')
        with unit_capacity.Measurement(path, workers=2, cpu_limit=4, memory_available=10 << 30) as measured:
            child = subprocess.Popen([sys.executable, '-B', '-c', code])
            try:
                import time
                end = time.monotonic() + 5
                while not ready.exists():
                    self.assertLess(time.monotonic(), end)
                    time.sleep(.01)
                measured.sample()
                measured.exit_code = 0
            finally:
                release.touch()
                child.wait(timeout=5)
        report = json.loads(path.read_text())
        self.assertGreaterEqual(report['rss_samples'], 3)
        self.assertGreater(report['sampled_peak_process_tree_rss_bytes'], before + (24 << 20))
        self.assertEqual(report['exit_code'], 0)

    def test_fractional_cpu_limit_is_distinct_from_the_floored_worker_budget(self):
        values = {'/sys/fs/cgroup/cpu.max': '250000 100000'}
        with patch.object(run_unit_tests, 'cgroup_directories', return_value=[Path('/sys/fs/cgroup')]), \
                patch.object(run_unit_tests, 'read_resource', side_effect=lambda path: values.get(str(path), '')), \
                patch.object(os, 'cpu_count', return_value=8), \
                patch.object(os, 'sched_getaffinity', return_value=set(range(8))):
            self.assertEqual(run_unit_tests.cpu_capacity(), 2.5)
            self.assertEqual(run_unit_tests.available_cpus(), 2)


class CapacityIntegrity(unittest.TestCase):
    def test_context_failures_incomplete_tests_and_invalid_cpu_values_refuse_comparison(self):
        identity = {'commit': 'a' * 40, 'python': 'fixture', 'ci_run': '123', 'ci_attempt': '1'}
        outcomes = {'format': 'cf-test-suite-v1', **identity, 'outcome': 'passed',
                    'tests': {'test_a.Case.test_one': {'outcome': 'passed'}}}
        metrics = {'format': 'cf-unit-capacity-v1', **identity, 'exit_code': 0,
                   'measurement_completed': True, 'wall_seconds': 2, 'cpu_limit_cores': 4,
                   'cpu_user_seconds': 4, 'cpu_system_seconds': 1}
        expected = set(outcomes['tests'])
        unit_capacity.verify_run(outcomes, metrics, expected, identity)
        for injury in ('commit', 'python', 'ci_run', 'ci_attempt', 'missing', 'skipped', 'failed', 'incomplete', 'exit'):
            changed, usage = copy.deepcopy(outcomes), copy.deepcopy(metrics)
            if injury in identity: usage[injury] = 'foreign'
            elif injury == 'missing': changed['tests'] = {}
            elif injury == 'skipped': changed['tests']['test_a.Case.test_one']['outcome'] = 'skipped'
            elif injury == 'failed': changed['outcome'] = 'failed'
            elif injury == 'incomplete': usage['measurement_completed'] = False
            else: usage['exit_code'] = False
            with self.subTest(injury=injury), self.assertRaises(ValueError):
                unit_capacity.verify_run(changed, usage, expected, identity)
        for field in ('wall_seconds', 'cpu_limit_cores', 'cpu_user_seconds', 'cpu_system_seconds'):
            for bad in (True, -1, float('nan'), float('inf')):
                with self.subTest(field=field, bad=bad), self.assertRaises(ValueError):
                    unit_capacity.verify_run(outcomes, {**metrics, field: bad}, expected, identity)
