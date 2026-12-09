#!/usr/bin/env python3
"""Run tests/unit without an agent-workflow installation or service."""
import argparse
import asyncio
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from contextlib import contextmanager, redirect_stderr, redirect_stdout
import io
import multiprocessing
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import test_suite

MAX_WORKERS = 8
WORKER_MEMORY = 1 << 30
COORDINATOR_MEMORY = 512 << 20


def read_resource(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ''


def cgroup_directories():
    """Include ancestor limits, which can be tighter than the process scope."""
    root = Path('/sys/fs/cgroup')
    for line in read_resource('/proc/self/cgroup').splitlines():
        if line.startswith('0::/'):
            current = root / line[4:]
            if '..' not in current.parts:
                return [current, *[parent for parent in current.parents
                                   if parent == root or root in parent.parents]]
    return []


def cpu_capacity():
    count = os.cpu_count() or 1
    try:
        count = min(count, len(os.sched_getaffinity(0)))
    except (AttributeError, OSError):
        pass
    for directory in cgroup_directories():
        values = read_resource(directory / 'cpu.max').split()
        try:
            quota, period = map(int, values)
            if quota > 0 and period > 0:
                count = min(count, quota / period)
        except ValueError:
            pass  # Unrestricted ("max") or unavailable cgroup quota.
    return count


def available_cpus():
    return max(1, int(cpu_capacity()))


def available_memory():
    values = []
    for line in read_resource('/proc/meminfo').splitlines():
        fields = line.split()
        if len(fields) == 3 and fields[0] == 'MemAvailable:' and fields[2] == 'kB':
            try:
                values.append(max(0, int(fields[1]) * 1024))
            except ValueError:
                pass
    if not values:
        try:
            pages, size = os.sysconf('SC_AVPHYS_PAGES'), os.sysconf('SC_PAGE_SIZE')
            if pages >= 0 and size > 0:
                values.append(pages * size)
        except (AttributeError, OSError, ValueError):
            pass
    for directory in cgroup_directories():
        try:
            limit = int(read_resource(directory / 'memory.max'))
            used = int(read_resource(directory / 'memory.current'))
            if limit >= 0 and used >= 0:
                values.append(max(0, limit - used))
        except ValueError:
            pass
    return min(values) if values else None


def default_workers():
    memory = available_memory()
    memory_workers = max(1, (memory - COORDINATOR_MEMORY) // WORKER_MEMORY) if memory is not None else 1
    return min(MAX_WORKERS, available_cpus(), memory_workers)


@contextmanager
def isolated_environment(*, parent=None):
    """Give discovery and each worker batch disposable local state."""
    with tempfile.TemporaryDirectory(prefix='cf-unit-' if parent is None else 'w-', dir=parent) as directory:
        root = Path(directory)
        environment = {}
        for name in ('HOME', 'XDG_CONFIG_HOME', 'XDG_STATE_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME', 'XDG_RUNTIME_DIR'):
            path = root / name.lower()
            path.mkdir(mode=0o700)
            environment[name] = str(path)
        git_config = root / 'gitconfig'
        git_config.write_text('[user]\n\tname = Unit Test\n\temail = unit@localhost\n'
                              '[init]\n\tdefaultBranch = main\n[commit]\n\tgpgSign = false\n')
        temporary = root / 'tmp'
        temporary.mkdir(mode=0o700)
        environment.update(GIT_CONFIG_GLOBAL=str(git_config), GIT_CONFIG_NOSYSTEM='1',
            TMPDIR=str(temporary), PYTHONDONTWRITEBYTECODE='1',
            PYTHONPYCACHEPREFIX=str(root / 'bytecode'),
            PYTHONPATH=os.pathsep.join((str(test_suite.ROOT / 'tests/unit'),
                str(test_suite.ROOT / 'tests/integration'), str(test_suite.ROOT / 'tests'), str(test_suite.ROOT))))
        inherited = {key: value for key, value in os.environ.items()
                     if not key.startswith('GIT_')
                     and key not in ('CF_WORKFLOWS_STATE', 'CF_MAIN_ARTIFACTS', 'CF_AGENT_WORKFLOW')
                     and not (key.startswith('CF_') and key.endswith('_ENGINE'))}
        with patch.dict(os.environ, {**inherited, **environment}, clear=True), \
                patch.object(tempfile, 'tempdir', str(temporary)), \
                patch.object(sys, 'pycache_prefix', str(root / 'bytecode')):
            yield root


def run_group(ids, verbosity, failfast, temporary_parent):
    """Run a whole module in one process, preserving class and module fixtures."""
    output = io.StringIO()
    with isolated_environment(parent=temporary_parent), redirect_stdout(output), redirect_stderr(output):
        test_suite.bootstrap()
        suite = unittest.TestLoader().loadTestsFromNames(ids)
        successful, outcomes = test_suite.run(
            suite, stream=output, verbosity=verbosity, failfast=failfast)
    return successful, outcomes, output.getvalue()


async def execute_parallel(suite, *, workers, temporary_parent, report=None, verbosity=1, failfast=False):
    groups = {}
    for test in test_suite.flatten(suite):
        groups.setdefault(type(test).__module__, []).append(test.id())
    expected = {name for ids in groups.values() for name in ids}
    # Larger modules start first; free workers take the next module immediately.
    pending = iter(sorted(groups.values(), key=len, reverse=True))
    outcomes = {}
    successful = True
    stopped = False
    loop = asyncio.get_running_loop()

    async def consume(pool):
        nonlocal successful, stopped
        while not stopped:
            ids = next(pending, None)
            if ids is None:
                return
            try:
                passed, rows, output = await loop.run_in_executor(
                    pool, run_group, ids, verbosity, failfast, temporary_parent)
            except (Exception, SystemExit) as error:
                passed, rows = False, {}
                output = f'Unit worker failed: {type(error).__name__}\n'
                if isinstance(error, BrokenProcessPool):
                    stopped = True
            sys.stderr.write(output)
            passed = (passed and set(rows) == set(ids)
                      and not outcomes.keys() & rows.keys())
            outcomes.update(rows)
            successful = successful and passed
            if failfast and not passed:
                stopped = True

    with ProcessPoolExecutor(max_workers=min(workers, len(groups)),
                             mp_context=multiprocessing.get_context('spawn')) as pool:
        await asyncio.gather(*(consume(pool) for _ in range(min(workers, len(groups)))))
    successful = (successful and set(outcomes) == expected
                  and all(row['outcome'] == 'passed' for row in outcomes.values()))
    test_suite.write_report(report, successful, dict(sorted(outcomes.items())))
    print(f'Unit suite: {len(outcomes)}/{len(expected)} tests, '
          f'{"passed" if successful else "failed"} ({workers} workers)', file=sys.stderr)
    return 0 if successful else 1


def execute(args, workers, parser):
    with isolated_environment() as temporary_parent:
        suite = test_suite.discover(test_suite.ROOT / 'tests/unit', shard=args.shard, shards=args.shards)
        try:
            suite = test_suite.select(suite, args.test)
        except ValueError as error:
            parser.error(str(error))
        if args.list:
            print('\n'.join(test.id() for test in test_suite.flatten(suite)))
            return 0
        print(f'Unit workers: {workers} ({"automatic" if args.workers is None else "explicit"}, '
              f'cap {MAX_WORKERS})', file=sys.stderr)
        if workers > 1:
            return asyncio.run(execute_parallel(
                suite, workers=workers, temporary_parent=temporary_parent, report=args.report,
                verbosity=2 if args.verbose else 1, failfast=args.failfast))
        return test_suite.execute(suite, report=args.report,
                                  verbosity=2 if args.verbose else 1, failfast=args.failfast)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--shard', type=int, default=0)
    parser.add_argument('--shards', type=int, default=1)
    parser.add_argument('--workers', type=int,
                        help='isolated processes, 1-8 (default: CPU/memory budget, capped at 8)')
    parser.add_argument('--report', type=Path)
    parser.add_argument('--metrics', type=Path, help='separate Linux CPU, I/O and memory measurement')
    parser.add_argument('--list', action='store_true')
    parser.add_argument('--test', action='append', help='optional module, class or method selector')
    parser.add_argument('--failfast', action='store_true')
    parser.add_argument('-v', '--verbose', action='store_true')
    args = parser.parse_args(argv)
    if args.workers is not None and not 1 <= args.workers <= MAX_WORKERS:
        parser.error('--workers must be between 1 and 8')
    workers = default_workers() if args.workers is None else args.workers
    if args.metrics:
        if sys.platform != 'linux' or args.list:
            parser.error('--metrics requires Linux test execution')
        from scripts.unit_capacity import Measurement
        with Measurement(args.metrics, workers=workers, cpu_limit=cpu_capacity(),
                         memory_available=available_memory(),
                         pressure_paths=[directory / 'io.pressure' for directory in cgroup_directories()]) as measured:
            code = execute(args, workers, parser)
            measured.exit_code = code
            return code
    return execute(args, workers, parser)


if __name__ == '__main__':
    sys.exit(main())
