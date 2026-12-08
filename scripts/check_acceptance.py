#!/usr/bin/env python3
"""Check the 29-row acceptance matrix, defect coverage and release evidence; never contacts a network.

Without --run it checks the matrix against the inventory, the plugin
descriptor, the test sources, local Git provenance and the qualification
guide, and that each installed row names the engine blockers its workflow
graph has. With --run it also runs every referenced test method on its own and
reports each row from its own results: a skipped, failing or missing test fails
its row, and a passing suite elsewhere never stands in for it.

With --suite-reports, reuse the complete unit-directory result union from the
current commit, interpreter and CI attempt. Missing or duplicate tests fail.

With --receipts, reuse per-test passes from the same explicit piece plan,
invocation, source, interpreter and configuration. A partial receipt requires
an explicit --missing-plan naming exactly the remaining test methods. Those
pieces run through the isolated piece runner; complete E2E remains refused.
With --unit-receipts and --integration-receipts, validate the original four
CI shard contexts for each tier and exact per-test outcomes without reexecution. This path requires the current CI run,
attempt and exact Python version; it does not fabricate a one-run receipt.
Reuse requires a Git source context. External imports, dependencies and runtime
data are outside the runner's tracked/nonignored-file source identity.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cf_workflows import package, qualification  # noqa: E402

GUIDE = 'docs/qualification.md'


def git(*args):
    return subprocess.run(['git', '-C', str(ROOT), *args], check=True, capture_output=True).stdout


def check_guide(matrix, text):
    """The guide's row table lists every matrix row exactly once, in matrix order, with its status."""
    rows = re.findall(r'^\| `cf-workflows:([a-z0-9-]+)` \| ([^|]+)\| ([^|]+)\|', text, re.M)
    names = [name for name, _, _ in rows]
    qualification.require(names == [row['skill'] for row in matrix['rows']],
                          f'{GUIDE}: the row table must list every matrix row once, in matrix order')
    for (name, composition, native), row in zip(rows, matrix['rows']):
        qualification.require(composition.strip() == row['composition']
                              and native.strip() == row['status']['native_execution'],
                              f'{GUIDE}: {name} composition or native status differs from the matrix')


def run(ids):
    """Run each test ID once; return {id: outcome}."""
    sys.path.insert(0, str(ROOT / 'tests'))
    from scripts import test_suite
    test_suite.bootstrap()
    outcomes = {}

    class Result(unittest.TestResult):
        def addSuccess(self, test):
            outcomes[test.id()] = 'passed'

        def addFailure(self, test, err):
            outcomes[test.id()] = 'failed'

        def addError(self, test, err):
            outcomes[getattr(test, 'id', lambda: str(test))()] = 'error'

        def addSkip(self, test, reason):
            outcomes[test.id()] = 'skipped'

        def addExpectedFailure(self, test, err):
            outcomes[test.id()] = 'expected failure'

        def addUnexpectedSuccess(self, test):
            outcomes[test.id()] = 'unexpected success'

        def addSubTest(self, test, subtest, err):
            if err is not None:
                outcomes[test.id()] = 'failed'
            super().addSubTest(test, subtest, err)

    loader = unittest.TestLoader()
    result = Result()
    for test_id in sorted(ids):
        try:
            suite = loader.loadTestsFromName(test_id)
        except Exception as error:  # noqa: BLE001
            outcomes[test_id] = f'not loadable: {error}'
            continue
        suite.run(result)
        if outcomes.get(test_id) is None:
            outcomes[test_id] = 'not run'
    return outcomes


def _receipt_runner():
    try:
        from scripts import run_test_pieces
    except ImportError as error:
        raise ValueError('receipt reuse requires the test piece runner') from error
    if not callable(getattr(run_test_pieces, 'receipt_context', None)):
        raise ValueError('receipt reuse requires the piece runner receipt_context API')
    return run_test_pieces


def receipt_outcomes(report, pieces, context):
    """Validate a complete piece receipt before using any individual result."""
    require = qualification.require
    require(isinstance(report, dict), 'piece receipt must be an object')
    require(type(report.get('schema_version')) is int and report['schema_version'] == 1,
            'unsupported piece receipt schema')
    source = context.get('source')
    require(isinstance(source, dict) and isinstance(source.get('commit'), str) and bool(source['commit']),
            'receipt reuse requires a Git source context; non-Git fixtures are synthetic only')
    for key, value in context.items():
        require(report.get(key) == value, f'piece receipt has stale or mismatched {key}')
    for key in ('source_unchanged', 'engine_unchanged', 'context_unchanged'):
        require(report.get(key) is True, f'piece receipt does not establish {key}')
    require(report.get('outcome') == 'passed' and report.get('duplicate_test_ids') == [],
            'piece receipt failed or has duplicate test IDs')
    results = report.get('pieces')
    require(isinstance(results, list) and len(results) == len(pieces),
            'piece receipt is incomplete')
    outcomes, seen = {}, set()
    expected = {piece['id']: piece for piece in pieces}
    for result in results:
        require(isinstance(result, dict) and isinstance(result.get('id'), str)
                and result['id'] in expected,
                'piece receipt contains an unknown piece')
        name = result['id']
        require(name not in seen, 'piece receipt repeats a piece')
        seen.add(name)
        piece = expected[name]
        require(result.get('tier') == piece['tier'] and result.get('selectors') == piece['selectors'],
                f'{name}: piece receipt selection differs from the plan')
        require(result.get('outcome') == 'passed' and result.get('reason') is None
                and type(result.get('exit_code')) is int and result['exit_code'] == 0
                and result.get('suite_completed') is True
                and result.get('errors') == [], f'{name}: piece did not complete successfully')
        tests = result.get('tests')
        require(isinstance(tests, list) and bool(tests), f'{name}: piece has no test results')
        for test in tests:
            require(isinstance(test, dict) and isinstance(test.get('id'), str),
                    f'{name}: invalid test result')
            test_id = test['id']
            require(test_id not in outcomes, f'duplicate receipt test ID: {test_id}')
            require(any(test_id == selector or test_id.startswith(selector + '.')
                        for selector in piece['selectors']), f'{test_id}: outside piece selection')
            require(test.get('outcome') == 'passed', f'{test_id}: test did not pass')
            subtests = test.get('subtests', [])
            require(isinstance(subtests, list) and all(isinstance(subtest, dict)
                    and subtest.get('outcome') == 'passed' for subtest in subtests),
                    f'{test_id}: subtest did not pass')
            outcomes[test_id] = 'passed'
    return outcomes


def run_with_receipt(ids, report, pieces, *, run_id, jobs=1, engine=None, missing_pieces=None):
    """Reuse exact test passes; run only explicitly planned missing methods."""
    runner = _receipt_runner()
    context = runner.receipt_context(pieces, jobs, root=ROOT, engine=engine, run_id=run_id)
    recorded = receipt_outcomes(report, pieces, context)
    required = set(ids)
    outcomes = {test_id: recorded[test_id] for test_id in required & recorded.keys()}
    reused = sorted(outcomes)
    missing = required - outcomes.keys()
    if missing:
        qualification.require(isinstance(missing_pieces, list) and bool(missing_pieces),
                              'missing-plan required for tests: ' + ', '.join(sorted(missing)))
        # Validate tiers and engine requirements before inspecting their selectors.
        missing_context = runner.receipt_context(missing_pieces, jobs, root=ROOT,
                                                 engine=engine, run_id=run_id)
        selectors = [selector for piece in missing_pieces for selector in piece['selectors']]
        qualification.require(len(selectors) == len(set(selectors)) and set(selectors) == missing,
                              'missing-plan must name exactly the missing test methods: '
                              + ', '.join(sorted(missing)))
        fresh = runner.run_pieces(missing_pieces, jobs, root=ROOT, engine=engine, run_id=run_id)
        executed = receipt_outcomes(fresh, missing_pieces, missing_context)
        qualification.require(set(executed) == missing, 'missing-plan did not run exactly its test methods')
        outcomes.update(executed)
    else:
        qualification.require(missing_pieces is None, 'missing-plan supplied when no tests are missing')
    qualification.require(runner.receipt_context(pieces, jobs, root=ROOT, engine=engine,
                                               run_id=run_id) == context,
                          'receipt context changed during acceptance')
    return outcomes, reused


def load_piece_plan(path):
    plan = json.loads(path.read_text())
    qualification.require(isinstance(plan, dict) and set(plan) == {'schema_version', 'pieces'}
                          and type(plan['schema_version']) is int and plan['schema_version'] == 1
                          and isinstance(plan['pieces'], list), 'invalid receipt piece plan')
    return plan['pieces']


def unit_receipt_outcomes(ids, report, *, minor, run, attempt, integration_report=None):
    """Consume each tier's original shards, without rerunning referenced tests."""
    from scripts import test_piece_catalog as catalog, unit_ci_shards as unit

    require = qualification.require
    require(sys.version_info[:2] == tuple(map(int, minor.split('.'))),
            'acceptance interpreter differs from unit Python minor')
    document, index = catalog.load_with_index(ROOT / 'tests/pieces.json', root=ROOT)
    source = unit.runner.source_identity(ROOT)
    require(isinstance(source.get('commit'), str), 'unit acceptance requires a Git source context')
    reports = {'unit': report}
    if integration_report is not None:
        reports['integration'] = integration_report
    passed = set()
    for tier, original in reports.items():
        pieces = catalog.select(document, tier=tier)['pieces']
        require(type(original) is dict and type(original.get('shards')) is list,
                f'original {tier} shard union required')
        require(all(type(row) is dict and set(row) == {'assignment', 'outcomes'}
                    for row in original['shards']), 'closed original shard contexts required')
        verified = unit.verify_union(
            [(row['assignment'], row['outcomes']) for row in original['shards']],
            pieces, unit.expected_tests(pieces, index), minor, run, attempt, source,
            hashlib.sha256((ROOT / 'tests/pieces.json').read_bytes()).hexdigest())
        require(verified == original, f'{tier} aggregate differs from its verified original shards')
        require(all(row['outcomes']['python']['version'] == sys.version for row in verified['shards']),
                f'acceptance interpreter differs from original {tier} interpreter')
        tier_ids = {test['id'].removeprefix('tests.') for piece in verified['pieces'] for test in piece['tests']}
        require(not passed.intersection(tier_ids), 'test occurs in both CI tiers')
        passed.update(tier_ids)
    require(set(ids) <= passed, 'acceptance references missing from the passing CI unions')
    require(unit.runner.source_identity(ROOT) == source, 'source changed during acceptance')
    return dict.fromkeys(ids, 'passed'), sorted(ids)


def suite_report_outcomes(ids, directory, *, run=None, attempt=None):
    """Reuse only a complete, current directory-suite result union."""
    outcomes = {}
    reports = sorted(directory.rglob('*.json'))
    qualification.require(bool(reports), 'no unit suite reports')
    for path in reports:
        report = json.loads(path.read_text())
        qualification.require(report.get('format') == 'cf-test-suite-v1'
            and report.get('outcome') == 'passed'
            and report.get('commit') == git('rev-parse', 'HEAD').decode().strip()
            and report.get('python') == sys.version,
            'unit suite report has failed or mismatched context')
        if run:
            qualification.require(report.get('ci_run') == run
                and report.get('ci_attempt') == attempt, 'unit report is from a different CI attempt')
        for name, value in report['tests'].items():
            qualification.require(name not in outcomes, 'duplicate test in unit suite reports')
            qualification.require(value.get('outcome') == 'passed', 'nonpassing test in unit suite reports')
            outcomes[name] = 'passed'
    from scripts import test_suite
    expected = {test.id() for test in test_suite.flatten(
        test_suite.discover(ROOT / 'tests/unit'))}
    qualification.require(set(outcomes) == expected, 'incomplete unit suite reports')
    qualification.require(set(ids) <= outcomes.keys(), 'missing acceptance tests in unit suite reports')
    outcomes = {name: outcomes[name] for name in ids}
    return outcomes, sorted(outcomes)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', action='store_true', help='also run every referenced test and report per row')
    parser.add_argument('--suite-reports', type=Path, help='reuse the complete directory-runner unit reports')
    parser.add_argument('--receipts', type=Path, help='reuse a matching piece-runner receipt')
    parser.add_argument('--receipt-plan', type=Path, help='exact plan that produced --receipts')
    parser.add_argument('--missing-plan', type=Path, help='explicit pieces for missing referenced methods')
    parser.add_argument('--run-id', help='current invocation ID, also supplied to the piece runner')
    parser.add_argument('--jobs', type=int, default=1, help='piece runner concurrency (default: 1)')
    parser.add_argument('--engine', type=Path, help='same explicit engine as the receipt producer')
    parser.add_argument('--unit-receipts', type=Path, help='verified original unit-shard union; no test execution')
    parser.add_argument('--integration-receipts', type=Path, help='verified original integration-shard union; no test execution')
    parser.add_argument('--python-minor', choices=('3.11', '3.13'))
    parser.add_argument('--ci-run')
    parser.add_argument('--ci-attempt')
    args = parser.parse_args(argv)
    if args.unit_receipts:
        if not (args.run and args.python_minor and args.ci_run and args.ci_attempt):
            parser.error('--unit-receipts requires --run, --python-minor, --ci-run and --ci-attempt')
        if any((args.receipts, args.receipt_plan, args.missing_plan, args.run_id, args.engine, args.jobs != 1)):
            parser.error('unit receipts cannot be combined with piece receipt options')
    elif args.integration_receipts or args.python_minor or ((args.ci_run or args.ci_attempt) and not args.suite_reports):
        parser.error('unit coordinates require --unit-receipts')
    if args.receipts:
        if not (args.run and args.receipt_plan and args.run_id):
            parser.error('--receipts requires --run, --receipt-plan and --run-id')
    elif args.receipt_plan or args.missing_plan or args.run_id or args.engine or args.jobs != 1:
        parser.error('receipt options require --receipts')
    inventory = json.loads((ROOT / 'baselines/inventory.json').read_text())
    checked = package.check(package.ROOT)
    descriptor = checked['descriptor']
    matrix = qualification.load(ROOT)
    records = qualification.read_records(matrix, ROOT)
    tests = qualification.index_tests(ROOT / 'tests')
    accepted = qualification.validate(
        matrix, inventory, descriptor_skills={skill['name'] for skill in descriptor['skills']}, tests=tests,
        records=records, closure_digest=checked['closure_digest'], engine_version=descriptor['engine-version'])
    qualification.check_paths(matrix, ROOT)
    qualification.check_engine_blockers(matrix, package.ROOT,
                                        {skill['name']: skill['workflow'] for skill in descriptor['skills']})
    qualification.check_provenance(matrix, tests, git)
    check_guide(matrix, (ROOT / GUIDE).read_text())
    cited = qualification.references(matrix)
    summary = {'rows': len(matrix['rows']), 'defects': len(matrix['defects']),
               'admission_cases': len(matrix['configuration_admission']), 'test_references': len(cited),
               'verified_combinations': accepted['combinations'],
               'native_rows': sorted(accepted['native_rows']),
               'live_acceptance': {name: sorted(rows) for name, rows in accepted['procedures'].items()}}
    if args.run:
        if args.suite_reports:
            outcomes, reused = suite_report_outcomes(cited, args.suite_reports,
                run=args.ci_run, attempt=args.ci_attempt)
        elif args.unit_receipts:
            outcomes, reused = unit_receipt_outcomes(
                cited, json.loads(args.unit_receipts.read_text()), minor=args.python_minor,
                run=args.ci_run, attempt=args.ci_attempt,
                integration_report=json.loads(args.integration_receipts.read_text()) if args.integration_receipts else None)
        elif args.receipts:
            outcomes, reused = run_with_receipt(
                cited, json.loads(args.receipts.read_text()), load_piece_plan(args.receipt_plan),
                run_id=args.run_id, jobs=args.jobs, engine=args.engine,
                missing_pieces=load_piece_plan(args.missing_plan) if args.missing_plan else None)
        else:
            outcomes, reused = run(cited), []
        failed = {ref: outcome for ref, outcome in outcomes.items() if outcome != 'passed'}
        owners = {}
        for ref, places in cited.items():
            for owner, _ in places:
                owners.setdefault(owner, []).append(ref)
        summary['run'] = {'tests': len(outcomes), 'failed': failed,
                          'owners': {owner: 'failed' if any(ref in failed for ref in refs) else 'passed'
                                     for owner, refs in owners.items()}}
        if args.receipts or args.unit_receipts or args.suite_reports:
            summary['run']['reused'] = reused
        print(json.dumps(summary, indent=2))
        return 1 if failed else 0
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (qualification.MatrixError, package.PackageError, OSError, ValueError) as error:
        print(f'acceptance matrix rejected: {error}', file=sys.stderr)
        sys.exit(1)
