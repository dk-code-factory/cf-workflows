"""Receipt-plan file loading and CLI row attribution, without running the matrix.

Replay/validation permutations run directly in test_receipt_reuse_rules.
"""
import contextlib
import copy
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SPEC = importlib.util.spec_from_file_location('acceptance_receipt_checker', ROOT / 'scripts/check_acceptance.py')
checker = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(checker)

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
        if not run_id:
            raise ValueError('run_id required')
        for item in pieces:
            if item['tier'] == 'e2e':
                raise ValueError('E2E is refused')
        return {'schema_version': 1, 'run_id': run_id,
                'source': {'fingerprint': self.source, 'commit': self.commit},
                'python': {'executable': sys.executable, 'version': sys.version}, 'engine': None,
                'configuration': {'root': str(root), 'jobs': jobs,
                    'plan_sha256': hashlib.sha256(json.dumps(pieces, sort_keys=True).encode()).hexdigest(),
                    'environment_sha256': self.environment}}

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


class AcceptanceReceiptReuse(unittest.TestCase):
    def setUp(self):
        self.runner = Runner()
        self.plan = [piece('first', FIRST)]
        self.receipt = self.runner.report(self.plan)
        self.enterContext(patch.object(checker, '_receipt_runner', return_value=self.runner))

    def consume(self, ids=(FIRST,), report=None, **kwargs):
        return checker.run_with_receipt(ids, self.receipt if report is None else report, self.plan,
                                        run_id='invocation', **kwargs)

    def rejects(self, report, message='receipt|piece|test|subtest'):
        with self.assertRaisesRegex((ValueError, checker.qualification.MatrixError), message):
            self.consume(report=report)
        self.assertEqual(self.runner.calls, [])


    def test_plan_file_schema_and_cli_option_combinations_refuse(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'plan.json'
            path.write_text(json.dumps({'schema_version': 1, 'pieces': self.plan}))
            self.assertEqual(checker.load_piece_plan(path), self.plan)

    def test_cli_reused_results_retain_each_matrix_rows_own_attribution(self):
        matrix = {'rows': [{'skill': 'alpha'}, {'skill': 'beta'}], 'defects': [],
                  'configuration_admission': []}
        cited = {FIRST: [('alpha', 'direct')], SECOND: [('alpha', 'composed'), ('beta', 'direct')]}
        accepted = {'combinations': 0, 'native_rows': [], 'procedures': {}}
        with tempfile.TemporaryDirectory() as temp, contextlib.ExitStack() as stack:
            root = Path(temp)
            (root / 'baselines').mkdir()
            (root / 'docs').mkdir()
            (root / 'baselines/inventory.json').write_text('{}')
            (root / 'docs/qualification.md').write_text('fixture')
            stack.enter_context(patch.object(checker, 'ROOT', root))
            stack.enter_context(patch.object(checker.package, 'check', return_value={
                'descriptor': {'skills': [], 'engine-version': 'fixture'}, 'closure_digest': 'fixture'}))
            returns = {'load': matrix, 'read_records': {}, 'index_tests': {},
                       'validate': accepted, 'references': cited}
            for name, value in returns.items():
                stack.enter_context(patch.object(checker.qualification, name, return_value=value))
            for name in ('check_paths', 'check_engine_blockers', 'check_provenance'):
                stack.enter_context(patch.object(checker.qualification, name))
            stack.enter_context(patch.object(checker, 'check_guide'))
            plan = [piece('both', FIRST, SECOND)]
            (root / 'plan.json').write_text(json.dumps({'schema_version': 1, 'pieces': plan}))
            (root / 'receipt.json').write_text(json.dumps(self.runner.report(plan)))
            output = io.StringIO()
            stack.enter_context(contextlib.redirect_stdout(output))
            result = checker.main(['--run', '--receipts', str(root / 'receipt.json'),
                                   '--receipt-plan', str(root / 'plan.json'), '--run-id', 'invocation'])
        self.assertEqual(result, 0)
        summary = json.loads(output.getvalue())['run']
        self.assertEqual(summary, {'tests': 2, 'failed': {},
                                  'owners': {'alpha': 'passed', 'beta': 'passed'},
                                  'reused': [FIRST, SECOND]})
        self.assertEqual(self.runner.calls, [])


if __name__ == '__main__':
    unittest.main()
