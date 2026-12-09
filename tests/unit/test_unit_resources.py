"""Worker budgets follow CPU affinity, memory headroom and cgroup ancestors."""
from pathlib import Path
import unittest
from unittest.mock import patch

from scripts import run_unit_tests as runner


class WorkerResources(unittest.TestCase):
    def resources(self, values):
        self.enterContext(patch.object(runner, 'read_resource',
            side_effect=lambda path: values.get(str(path), '')))

    def test_default_budget_obeys_cpu_memory_reserve_and_eight_worker_cap(self):
        gib = 1 << 30
        for cpus, memory, expected in ((32, 32*gib, 8), (2, 32*gib, 2),
                (16, 4*gib, 3), (16, 3*gib + gib//2, 3),
                (16, 3*gib + gib//2 - 1, 2), (1, 32*gib, 1),
                (16, gib, 1), (16, 0, 1), (16, None, 1)):
            with self.subTest(cpus=cpus, memory=memory), \
                    patch.object(runner, 'available_cpus', return_value=cpus), \
                    patch.object(runner, 'available_memory', return_value=memory):
                self.assertEqual(runner.default_workers(), expected)

    def test_affinity_and_ancestor_cpu_quotas_restrict_host_cpu_count(self):
        self.resources({'/proc/self/cgroup': '0::/parent/child',
            '/sys/fs/cgroup/parent/child/cpu.max': 'max 100000',
            '/sys/fs/cgroup/parent/cpu.max': '250000 100000',
            '/sys/fs/cgroup/cpu.max': '800000 100000'})
        self.assertEqual(runner.cgroup_directories(), [Path('/sys/fs/cgroup/parent/child'),
            Path('/sys/fs/cgroup/parent'), Path('/sys/fs/cgroup')])
        with patch.object(runner.os, 'cpu_count', return_value=32), \
                patch.object(runner.os, 'sched_getaffinity', return_value=set(range(6))):
            self.assertEqual(runner.available_cpus(), 2)
        with patch.object(runner.os, 'cpu_count', return_value=32), \
                patch.object(runner.os, 'sched_getaffinity', return_value={0}):
            self.assertEqual(runner.available_cpus(), 1)

    def test_fractional_cpu_unknown_count_and_unavailable_affinity_keep_one_worker(self):
        self.resources({'/proc/self/cgroup': '0::/',
                        '/sys/fs/cgroup/cpu.max': '50000 100000'})
        with patch.object(runner.os, 'cpu_count', return_value=16), \
                patch.object(runner.os, 'sched_getaffinity', side_effect=OSError):
            self.assertEqual(runner.available_cpus(), 1)
        with patch.object(runner.os, 'cpu_count', return_value=None), \
                patch.object(runner.os, 'sched_getaffinity', side_effect=AttributeError):
            self.assertEqual(runner.available_cpus(), 1)

    def test_memory_uses_host_availability_and_remaining_ancestor_limit(self):
        gib = 1 << 30
        self.resources({'/proc/meminfo': 'MemTotal: 999999999 kB\nMemAvailable: 8388608 kB',
            '/proc/self/cgroup': '0::/parent/child',
            '/sys/fs/cgroup/parent/child/memory.max': 'max',
            '/sys/fs/cgroup/parent/memory.max': str(4*gib),
            '/sys/fs/cgroup/parent/memory.current': str(gib),
            '/sys/fs/cgroup/memory.max': str(16*gib),
            '/sys/fs/cgroup/memory.current': str(gib)})
        self.assertEqual(runner.available_memory(), 3*gib)

    def test_exhausted_cgroup_memory_is_clamped_to_zero(self):
        self.resources({'/proc/meminfo': 'MemAvailable: 8388608 kB',
            '/proc/self/cgroup': '0::/', '/sys/fs/cgroup/memory.max': '1024',
            '/sys/fs/cgroup/memory.current': '2048'})
        self.assertEqual(runner.available_memory(), 0)

    def test_unknown_resources_use_sysconf_then_conservative_fallback(self):
        self.resources({'/proc/self/cgroup': '1:memory:/legacy'})
        with patch.object(runner.os, 'sysconf', side_effect=[1024, 4096]):
            self.assertEqual(runner.available_memory(), 1024*4096)
        with patch.object(runner.os, 'sysconf', side_effect=ValueError):
            self.assertIsNone(runner.available_memory())
        self.assertEqual(runner.cgroup_directories(), [])

    def test_missing_resource_files_do_not_block_running_tests(self):
        with patch.object(Path, 'read_text', side_effect=OSError):
            self.assertEqual(runner.read_resource('/unavailable'), '')
