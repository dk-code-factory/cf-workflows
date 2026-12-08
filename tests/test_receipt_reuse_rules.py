"""Receipt replay rules with literal results and real production context/plan validation."""
import contextlib
import copy
import hashlib
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from scripts import check_acceptance as checker, run_test_pieces as piece_runner

FIRST = 'test_receipt_fixture.Cases.test_first'
SECOND = 'test_receipt_fixture.Cases.test_second'


def piece(name, *selectors):
    return {'id': name, 'tier': 'unit', 'selectors': list(selectors),
            'timeout_seconds': 5, 'requires_engine': False}


class Runner:
    """A deterministic external port; no test selection is executed here."""
    def __init__(self):
        self.source = 'current source'
        self.commit = 'a' * 40
        self.environment = 'current environment'
        self.calls = []
        self.after_run = lambda: None
        self.fresh_change = lambda report: None

    def receipt_context(self, pieces, jobs=1, *, root, engine=None, run_id):
        return piece_runner.receipt_context(pieces, jobs, root=root, engine=engine, run_id=run_id)

    def report(self, pieces, *, run_id='invocation', jobs=1):
        return {**self.receipt_context(pieces, jobs, root=checker.ROOT, run_id=run_id),
                'source_unchanged': True, 'engine_unchanged': True, 'context_unchanged': True,
                'duplicate_test_ids': [], 'outcome': 'passed',
                'pieces': [{'id': item['id'], 'tier': item['tier'], 'selectors': item['selectors'],
                            'outcome': 'passed', 'reason': None, 'exit_code': 0, 'errors': [],
                            'suite_completed': True,
                            'tests': [{'id': selector, 'outcome': 'passed', 'duration_seconds': 0.001}
                                      for selector in item['selectors']]} for item in pieces]}

    def run_pieces(self, pieces, jobs=1, *, root, engine=None, run_id):
        self.calls.append(copy.deepcopy(pieces))
        report = self.report(pieces, run_id=run_id, jobs=jobs)
        self.fresh_change(report)
        self.after_run()
        return report


class ReceiptReuseRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            self.enterContext(patch(target, side_effect=AssertionError('receipt rule attempted I/O: ' + target)))
        self.runner = Runner()
        self.enterContext(patch.object(checker, 'ROOT', Path('/virtual/repository')))
        self.enterContext(patch.object(Path, 'resolve', lambda path, **kwargs: path))
        self.enterContext(patch.object(piece_runner, 'source_identity', side_effect=lambda root:
            {'fingerprint': hashlib.sha256(self.runner.source.encode()).hexdigest(), 'commit': self.runner.commit}))
        self.enterContext(patch.object(piece_runner, '_base_environment', side_effect=lambda root, run_id:
            {'FIXTURE_SETTING': self.runner.environment, 'RUN_ID': run_id}))
        self.enterContext(patch.object(piece_runner, '_interpreter_cache_roots', return_value=(Path('/virtual/stdlib'),)))
        self.enterContext(patch.object(piece_runner, 'run_pieces', side_effect=self.runner.run_pieces))
        self.plan = [piece('first', FIRST)]
        self.receipt = self.runner.report(self.plan)

    def consume(self, ids=(FIRST,), report=None, **kwargs):
        return checker.run_with_receipt(ids, self.receipt if report is None else report, self.plan,
                                        run_id='invocation', **kwargs)

    def rejects(self, report, message='receipt|piece|test|subtest'):
        with self.assertRaisesRegex((ValueError, checker.qualification.MatrixError), message):
            self.consume(report=report)
        self.assertEqual(self.runner.calls, [])

    def test_complete_receipt_reuses_exact_ids_without_execution(self):
        outcomes, reused = self.consume()
        self.assertEqual(outcomes, {FIRST: 'passed'})
        self.assertEqual(reused, [FIRST])
        self.assertEqual(self.runner.calls, [])

    def test_partial_receipt_runs_only_explicit_missing_method(self):
        missing = [piece('second', SECOND)]
        outcomes, reused = self.consume((FIRST, SECOND), missing_pieces=missing)
        self.assertEqual(outcomes, {FIRST: 'passed', SECOND: 'passed'})
        self.assertEqual(reused, [FIRST])
        self.assertEqual(self.runner.calls, [missing])

    def test_partial_receipt_requires_exact_nonoverlapping_missing_plan(self):
        for plan in (None, [], [piece('broad', 'test_receipt_fixture.Cases')],
                     [piece('extra', FIRST, SECOND)], [piece('duplicate', SECOND, SECOND)]):
            with self.subTest(plan=plan), self.assertRaisesRegex(
                    ValueError, 'missing-plan|duplicate selector'):
                self.consume((FIRST, SECOND), missing_pieces=plan)
        self.assertEqual(self.runner.calls, [])

    def test_missing_plan_cannot_enable_e2e_or_run_when_not_missing(self):
        e2e = {**piece('e2e', SECOND), 'tier': 'e2e'}
        with self.assertRaisesRegex(ValueError, 'E2E'):
            self.consume((FIRST, SECOND), missing_pieces=[e2e])
        with self.assertRaisesRegex(checker.qualification.MatrixError, 'no tests are missing'):
            self.consume(missing_pieces=[piece('extra', SECOND)])
        self.assertEqual(self.runner.calls, [])

    def test_current_source_configuration_interpreter_engine_and_run_are_compared(self):
        for key in ('source', 'python', 'engine', 'configuration', 'run_id'):
            changed = copy.deepcopy(self.receipt)
            changed[key] = 'different'
            with self.subTest(key=key):
                self.rejects(changed, key)
        self.runner.environment = 'changed actual environment'
        self.rejects(self.receipt, 'configuration')
        self.runner.environment = 'current environment'
        self.runner.source = 'changed actual source'
        self.rejects(self.receipt, 'source')
        self.runner.commit = None
        self.rejects(self.runner.report(self.plan), 'Git source context')

    def test_source_engine_and_configuration_changes_during_original_run_refuse(self):
        for key in ('source_unchanged', 'engine_unchanged', 'context_unchanged'):
            for value in (False, None, 1):
                changed = copy.deepcopy(self.receipt)
                changed[key] = value
                with self.subTest(key=key, value=value):
                    self.rejects(changed, key)

    def test_aggregate_success_never_replaces_per_test_pass(self):
        for outcome in ('skipped', 'failed', 'error', 'not_run', 'running',
                        'expected_failure', 'unexpected_success', None):
            changed = copy.deepcopy(self.receipt)
            changed['pieces'][0]['tests'][0]['outcome'] = outcome
            with self.subTest(outcome=outcome):
                self.rejects(changed, 'test did not pass')
        for outcome in ('failed', 'skipped'):
            changed = copy.deepcopy(self.receipt)
            changed['pieces'][0]['tests'][0]['subtests'] = [{'outcome': outcome}]
            self.rejects(changed, 'subtest did not pass')

    def test_incomplete_duplicate_or_foreign_piece_and_test_results_refuse(self):
        mutations = [lambda r: r.update(pieces=[]),
                     lambda r: r['pieces'][0].update(tests=[]),
                     lambda r: r['pieces'][0].update(id='unknown'),
                     lambda r: r['pieces'][0].update(selectors=[SECOND]),
                     lambda r: r['pieces'][0]['tests'].append(r['pieces'][0]['tests'][0]),
                     lambda r: r['pieces'][0]['tests'][0].update(id=SECOND),
                     lambda r: r.update(duplicate_test_ids=[FIRST]),
                     lambda r: r.update(schema_version=True),
                     lambda r: r.update(schema_version=1.0)]
        for mutate in mutations:
            changed = copy.deepcopy(self.receipt)
            mutate(changed)
            with self.subTest(mutation=mutate):
                self.rejects(changed, 'receipt|piece|test|schema')

    def test_worker_errors_nonzero_exit_or_timeout_refuse(self):
        for fields in ({'errors': [{'error': 'setUpClass failed'}]}, {'exit_code': 1},
                       {'exit_code': False}, {'reason': 'timed_out'}, {'outcome': 'failed'},
                       {'suite_completed': False}, {'suite_completed': None}, {'suite_completed': 1}):
            changed = copy.deepcopy(self.receipt)
            changed['pieces'][0].update(fields)
            with self.subTest(fields=fields):
                self.rejects(changed, 'complete successfully')

    def test_missing_execution_must_itself_complete_every_required_test(self):
        def remove_test(report):
            report['pieces'][0]['tests'] = []
        self.runner.fresh_change = remove_test
        with self.assertRaisesRegex(checker.qualification.MatrixError, 'no test results'):
            self.consume((FIRST, SECOND), missing_pieces=[piece('second', SECOND)])

    def test_context_is_rechecked_after_missing_execution(self):
        self.runner.after_run = lambda: setattr(self.runner, 'source', 'changed while running')
        with self.assertRaisesRegex(checker.qualification.MatrixError, 'changed during acceptance'):
            self.consume((FIRST, SECOND), missing_pieces=[piece('second', SECOND)])

    def test_plan_schema_requires_the_exact_fields_integer_version_and_piece_array(self):
        path = Path('/virtual/plan.json')
        with patch.object(Path, 'read_text', return_value=json.dumps({'schema_version': 1, 'pieces': self.plan})):
            self.assertEqual(checker.load_piece_plan(path), self.plan)
        invalid = ({'schema_version': True, 'pieces': self.plan}, {'schema_version': 1.0, 'pieces': self.plan},
                   {'schema_version': 1, 'pieces': {}}, {'schema_version': 1},
                   {'schema_version': 1, 'pieces': self.plan, 'extra': True}, [])
        for value in invalid:
            with patch.object(Path, 'read_text', return_value=json.dumps(value)), \
                 self.subTest(value=value), self.assertRaisesRegex(checker.qualification.MatrixError, 'invalid receipt piece plan'):
                checker.load_piece_plan(path)

    def test_cli_receipt_options_require_their_complete_original_run_context(self):
        for argv in (['--receipts', 'report.json'], ['--run', '--receipt-plan', 'plan.json'],
                     ['--run', '--missing-plan', 'plan.json'], ['--run', '--run-id', 'invocation']):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                checker.main(argv)
            self.assertEqual(error.exception.code, 2)

    def test_receipt_context_validates_real_runner_controls_before_considering_reuse(self):
        for changes in ({'jobs': True}, {'jobs': 0}, {'jobs': 33}, {'run_id': ''}, {'run_id': 'run with spaces'}):
            arguments = {'root': Path('/virtual/repository'), 'run_id': 'invocation', **changes}
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                piece_runner.receipt_context(self.plan, **arguments)
        self.assertEqual(piece_runner.receipt_context(self.plan, root=Path('/virtual/repository'), run_id='invocation'),
                         self.runner.receipt_context(self.plan, root=Path('/virtual/repository'), run_id='invocation'))


if __name__ == '__main__':
    unittest.main()
