"""Directory discovery shared by the independent unit and engine runners."""
import hashlib
import importlib
import inspect
import json
import os
from pathlib import Path
import sys
import subprocess
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]


def bootstrap():
    sys.path.insert(0, str(ROOT))
    import tests  # Sets up shared fixture imports, without discovering tests.
    return tests


def flatten(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from flatten(test)
        else:
            yield test


def select(suite, selectors):
    if not selectors:
        return suite
    tests = list(flatten(suite))
    if any(not any(test.id() == name or test.id().startswith(name + '.')
                   for test in tests) for name in selectors):
        raise ValueError('selector does not name an existing test in this suite')
    return unittest.TestSuite(test for test in tests if any(
        test.id() == name or test.id().startswith(name + '.') for name in selectors))


def discover(directory, *, shard=0, shards=1):
    """Discover concrete tests defined in this directory, excluding fixture imports.

    File ownership determines sharding. Adding a file, class or method requires
    no inventory or catalog edit. Inherited methods on a locally declared class
    remain included, exactly as in unittest.
    """
    bootstrap()
    directory = Path(directory).resolve()
    if shards < 1 or not 0 <= shard < shards:
        raise ValueError('shard must be between zero and shards - 1')
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for path in sorted(directory.rglob('test*.py')):
        relative = path.relative_to(directory).with_suffix('')
        if int.from_bytes(hashlib.sha256(str(relative).encode()).digest(), 'big') % shards != shard:
            continue
        name = '.'.join(relative.parts)
        module = importlib.import_module(name)
        if Path(module.__file__).resolve() != path:
            raise ValueError('test module name collision: ' + name)
        for value in vars(module).values():
            if (inspect.isclass(value) and issubclass(value, unittest.TestCase)
                    and value.__module__ == name):
                suite.addTests(loader.loadTestsFromTestCase(value))
    ids = [test.id() for test in flatten(suite)]
    if not ids or len(ids) != len(set(ids)):
        raise ValueError('empty suite or duplicate test IDs')
    return suite


class Result(unittest.TextTestResult):
    """Retain actual per-test outcomes for acceptance without rerunning tests."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.outcomes = {}

    def startTest(self, test):
        self.started = time.monotonic()
        super().startTest(test)

    def _record(self, test, outcome):
        self.outcomes[test.id()] = {
            'outcome': outcome,
            'duration_seconds': time.monotonic() - getattr(self, 'started', time.monotonic())}

    def addSuccess(self, test):
        self._record(test, 'passed')
        super().addSuccess(test)

    def addFailure(self, test, err):
        self._record(test, 'failed')
        super().addFailure(test, err)

    def addError(self, test, err):
        self._record(test, 'error')
        super().addError(test, err)

    def addSkip(self, test, reason):
        self._record(test, 'skipped')
        super().addSkip(test, reason)

    def addExpectedFailure(self, test, err):
        self._record(test, 'expected_failure')
        super().addExpectedFailure(test, err)

    def addUnexpectedSuccess(self, test):
        self._record(test, 'unexpected_success')
        super().addUnexpectedSuccess(test)

    def addSubTest(self, test, subtest, err):
        if err is not None:
            self._record(test, 'failed')
        super().addSubTest(test, subtest, err)


def run(suite, *, stream=None, verbosity=1, failfast=False):
    expected = {test.id() for test in flatten(suite)}
    result = unittest.TextTestRunner(
        stream=stream, verbosity=verbosity, resultclass=Result, failfast=failfast).run(suite)
    successful = (result.wasSuccessful() and not result.skipped
                  and not result.expectedFailures and set(result.outcomes) == expected
                  and all(row['outcome'] == 'passed' for row in result.outcomes.values()))
    return successful, result.outcomes


def write_report(report, successful, outcomes):
    if report:
        Path(report).write_text(json.dumps({
            'format': 'cf-test-suite-v1', 'python': sys.version,
            'commit': subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip(),
            'ci_run': os.environ.get('GITHUB_RUN_ID'),
            'ci_attempt': os.environ.get('GITHUB_RUN_ATTEMPT'),
            'outcome': 'passed' if successful else 'failed',
            'tests': outcomes}, indent=2) + '\n')


def verify_reports(directory, *, root=ROOT, run=None, attempt=None):
    """Require a passing, disjoint and complete union from this source and Python."""
    paths = sorted(Path(directory).rglob('*.json'))
    if not paths:
        raise ValueError('no unit suite reports')
    commit = subprocess.check_output(['git', '-C', str(root), 'rev-parse', 'HEAD'], text=True).strip()
    outcomes = {}
    for path in paths:
        report = json.loads(path.read_text())
        if (not isinstance(report, dict) or report.get('format') != 'cf-test-suite-v1'
                or report.get('outcome') != 'passed' or report.get('commit') != commit
                or report.get('python') != sys.version):
            raise ValueError('unit suite report has failed or mismatched context')
        if run and (report.get('ci_run') != run or report.get('ci_attempt') != attempt):
            raise ValueError('unit report is from a different CI attempt')
        if not isinstance(report.get('tests'), dict):
            raise ValueError('invalid unit suite tests')
        for name, value in report['tests'].items():
            if name in outcomes:
                raise ValueError('duplicate test in unit suite reports')
            if not isinstance(value, dict) or value.get('outcome') != 'passed':
                raise ValueError('nonpassing test in unit suite reports')
            outcomes[name] = value
    expected = {test.id() for test in flatten(discover(Path(root) / 'tests/unit'))}
    if set(outcomes) != expected:
        raise ValueError('incomplete unit suite reports')
    return outcomes


def execute(suite, *, report=None, verbosity=1, failfast=False):
    successful, outcomes = run(suite, verbosity=verbosity, failfast=failfast)
    write_report(report, successful, outcomes)
    return 0 if successful else 1
