#!/usr/bin/env python3
"""Measure unit-runner resources and compare worker counts on one Linux host."""
import argparse
import collections
import json
import math
import os
from pathlib import Path
import resource
import statistics
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
_clock = time.monotonic


def context():
    return {
        'commit': subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip(),
        'python': sys.version,
        'ci_run': os.environ.get('GITHUB_RUN_ID'),
        'ci_attempt': os.environ.get('GITHUB_RUN_ATTEMPT'),
    }


def pressure(path):
    try:
        return {parts[0]: int(next(field[6:] for field in parts if field.startswith('total=')))
                for parts in (line.split() for line in path.read_text().splitlines())}
    except (OSError, ValueError, StopIteration, IndexError):
        return None


def process_tree_rss(root, proc=Path('/proc')):
    """Sum live process RSS; shared pages count once for each mapping process."""
    children = collections.defaultdict(list)
    resident = {}
    page_size = os.sysconf('SC_PAGE_SIZE')
    for path in proc.iterdir():
        if not path.name.isdecimal():
            continue
        try:
            fields = (path / 'stat').read_text().rsplit(') ', 1)[1].split()
            pid = int(path.name)
            children[int(fields[1])].append(pid)
            resident[pid] = int(fields[21]) * page_size
        except (OSError, ValueError, IndexError):
            continue  # A process may exit between the directory and stat reads.
    pending, seen, total = [root], set(), 0
    while pending:
        pid = pending.pop()
        if pid not in seen:
            seen.add(pid)
            total += resident.get(pid, 0)
            pending.extend(children[pid])
    return total


class Measurement:
    """CPU accounting includes the coordinator and its waited-for descendants.

    A sampler runs only when the tests themselves run in separate processes.
    Serial tests can monkeypatch process globals, so serial mode deliberately
    reports no sampled process-tree RSS. Resource accounting still works there.
    """
    def __init__(self, path, *, workers, cpu_limit, memory_available, pressure_paths=()):
        self.path = Path(path)
        self.workers, self.cpu_limit = workers, cpu_limit
        self.memory_available = memory_available
        self.pressure_paths = [*pressure_paths, Path('/proc/pressure/io')]
        self.exit_code = None
        self.peak_rss = None
        self.samples = 0
        self.stop = threading.Event()

    def sample(self):
        try:
            value = process_tree_rss(os.getpid())
        except OSError:
            return
        self.peak_rss = max(self.peak_rss or 0, value)
        self.samples += 1

    def monitor(self):
        while not self.stop.wait(1):
            self.sample()

    def __enter__(self):
        self.metadata = context()
        self.io_path, self.io_before = None, None
        for path in self.pressure_paths:
            value = pressure(path)
            if value is not None:
                self.io_path, self.io_before = path, value
                break
        self.before = [resource.getrusage(who) for who in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)]
        self.started = _clock()
        self.thread = None
        if self.workers > 1:
            self.sample()
            self.thread = threading.Thread(target=self.monitor, daemon=True)
            self.thread.start()
        return self

    def __exit__(self, kind, error, traceback):
        self.stop.set()
        if self.thread is not None:
            self.thread.join()
            self.sample()
        elapsed = _clock() - self.started
        after = [resource.getrusage(who) for who in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)]
        def delta(name):
            return sum(getattr(end, name) - getattr(start, name) for start, end in zip(self.before, after))
        user, system = delta('ru_utime'), delta('ru_stime')
        io_after = pressure(self.io_path) if self.io_path is not None else None
        stalls = {name: ((io_after[name] - value) / 1_000_000
                          if io_after is not None and name in io_after and io_after[name] >= value else None)
                  for name, value in (self.io_before or {}).items()}
        value = {
            'format': 'cf-unit-capacity-v1', **self.metadata,
            'workers': self.workers, 'cpu_limit_cores': self.cpu_limit,
            'memory_available_bytes_at_start': self.memory_available,
            'exit_code': self.exit_code, 'measurement_completed': kind is None,
            'wall_seconds': elapsed, 'cpu_user_seconds': user, 'cpu_system_seconds': system,
            'average_cpu_cores': (user + system) / elapsed,
            'cpu_capacity_percent': 100 * (user + system) / elapsed / self.cpu_limit,
            'block_input_operations': delta('ru_inblock'), 'block_output_operations': delta('ru_oublock'),
            'major_page_faults': delta('ru_majflt'),
            'voluntary_context_switches': delta('ru_nvcsw'),
            'involuntary_context_switches': delta('ru_nivcsw'),
            # Linux ru_maxrss is KiB and the largest process, not the tree sum.
            'process_lifetime_peak_rss_bytes': max(row.ru_maxrss for row in after) * 1024,
            'sampled_peak_process_tree_rss_bytes': self.peak_rss, 'rss_samples': self.samples,
            'io_pressure_scope': ('host' if self.io_path == Path('/proc/pressure/io') else
                                  'cgroup' if self.io_path is not None else None),
            'io_pressure_stall_seconds': stalls,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(value, indent=2) + '\n')


def verify_run(outcomes, metrics, expected, identity):
    if (outcomes.get('format') != 'cf-test-suite-v1' or outcomes.get('outcome') != 'passed'
            or set(outcomes.get('tests', {})) != expected
            or any(row.get('outcome') != 'passed' for row in outcomes['tests'].values())
            or metrics.get('format') != 'cf-unit-capacity-v1'
            or type(metrics.get('exit_code')) is not int or metrics['exit_code'] != 0
            or metrics.get('measurement_completed') is not True
            or any(value.get(key) != item for key, item in identity.items()
                   for value in (outcomes, metrics))):
        raise ValueError('capacity comparison requires complete passing tests in the same context')
    for name in ('wall_seconds', 'cpu_limit_cores', 'cpu_user_seconds', 'cpu_system_seconds'):
        value = metrics.get(name)
        if (type(value) not in (int, float) or not math.isfinite(value)
                or value < 0 or name in ('wall_seconds', 'cpu_limit_cores') and value == 0):
            raise ValueError('capacity measurements require finite CPU and wall accounting')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--workers', nargs='+', type=int, default=[4, 8, 4])
    parser.add_argument('--test', action='append', help='optional identical subset for a smoke comparison')
    args = parser.parse_args(argv)
    if sys.platform != 'linux':
        parser.error('capacity measurement requires Linux resource and /proc accounting')
    if any(not 1 <= count <= 8 for count in args.workers) or len(args.workers) < 2:
        parser.error('compare at least two worker counts between 1 and 8')
    if args.output.exists():
        parser.error('output must be a new directory, so earlier results cannot be reused')
    args.output.mkdir(parents=True)
    from scripts import run_unit_tests
    identity = context()
    selection = [part for name in args.test or () for part in ('--test', name)]
    runner = [sys.executable, '-B', str(ROOT / 'scripts/run_unit_tests.py')]
    expected = set(subprocess.check_output([*runner, '--list', *selection], text=True).splitlines())
    if not expected:
        parser.error('comparison requires a nonempty suite')
    rows = []
    successful = True
    try:
        for number, workers in enumerate(args.workers):
            memory = run_unit_tests.available_memory()
            if memory is None or memory < (run_unit_tests.COORDINATOR_MEMORY + workers * run_unit_tests.WORKER_MEMORY):
                raise ValueError('candidate exceeds the unit runner memory budget')
            directory = args.output / f'{number + 1}-workers-{workers}'
            directory.mkdir()
            report, metrics = directory / 'unit.json', directory / 'capacity.json'
            print(f'Capacity run {number + 1}/{len(args.workers)}: {workers} workers', flush=True)
            result = subprocess.run([*runner, '--workers', str(workers), '--report', str(report),
                                     '--metrics', str(metrics), *selection])
            if result.returncode:
                raise ValueError('capacity test run failed; performance results are not comparable')
            outcomes, measurement = json.loads(report.read_text()), json.loads(metrics.read_text())
            verify_run(outcomes, measurement, expected, identity)
            if measurement['workers'] != workers:
                raise ValueError('capacity worker count differs')
            if rows and measurement['cpu_limit_cores'] != rows[0]['cpu_limit_cores']:
                raise ValueError('capacity comparison CPU allocation changed between runs')
            rows.append({'run': number + 1, **measurement})
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        successful = False
        print(str(error), file=sys.stderr)
    summary = {'format': 'cf-unit-capacity-comparison-v1', **identity,
        'outcome': 'passed' if successful else 'failed', 'test_ids': sorted(expected),
        'scope': 'selected_tests' if args.test else 'complete_unit_suite', 'runs': rows,
        'median_wall_seconds_by_workers': {
            str(count): statistics.median(row['wall_seconds'] for row in rows if row['workers'] == count)
            for count in sorted({row['workers'] for row in rows})}}
    (args.output / 'comparison.json').write_text(json.dumps(summary, indent=2) + '\n')
    return 0 if successful else 1


if __name__ == '__main__':
    sys.exit(main())
