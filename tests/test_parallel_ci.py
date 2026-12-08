"""Check parallel CI selection and public outcomes without running the suite."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import yaml

from scripts import test_piece_summary


ROOT = Path(__file__).resolve().parents[1]


class ParallelCI(unittest.TestCase):
    def setUp(self):
        self.jobs = yaml.safe_load((ROOT / '.github/workflows/ci.yml').read_text())['jobs']
        self.unit = self.jobs['unit_shards_311']
        self.aggregate = self.jobs['unit_311']
        self.steps = {step.get('name'): step for step in self.unit['steps']}

    def test_unit_selection_is_bounded_and_outside_the_checkout(self):
        self.assertEqual(self.unit['strategy']['matrix']['shard'], [0, 1, 2, 3])
        integration = {step.get('name'): step for step in self.jobs['integration_shards_311']['steps']}
        self.assertNotIn('Package check', self.steps)
        self.assertNotIn('Acceptance matrix', self.steps)
        self.assertEqual(integration['Package check']['run'], 'python3 -B -m cf_workflows.package')
        self.assertEqual(integration['Acceptance matrix']['run'],
                         'python3 -B scripts/check_acceptance.py')
        self.assertNotIn('Plan unit pieces', self.steps)
        command = self.steps['Unit tests']['run']
        self.assertLess(command.index('scripts/unit_ci_shards.py plan'),
                        command.index('scripts/run_test_pieces.py'))
        self.assertIn('scripts/run_test_pieces.py', command)
        self.assertIn('--plan "$RUNNER_TEMP/unit-pieces.json" --jobs 1', command)
        self.assertIn('--run-id "$run_id"',
                      command)
        self.assertIn('--report "$RUNNER_TEMP/unit-piece-report.json"', command)
        self.assertNotIn('--engine', command)
        self.assertNotIn('continue-on-error', self.steps['Unit tests'])
        self.assertNotIn('env', self.unit)
        self.assertNotIn('env', self.steps['Unit tests'])

    def test_public_receipts_are_retained_after_failure_without_raw_report_upload(self):
        prepare, retain = self.steps['Prepare public unit receipts'], self.steps['Retain unit outcomes']
        self.assertEqual(prepare['if'], '${{ always() }}')
        self.assertEqual(retain['if'], '${{ always() }}')
        self.assertIn('scripts/unit_ci_shards.py publish', prepare['run'])
        self.assertIn('--report "$RUNNER_TEMP/unit-piece-report.json"', prepare['run'])
        self.assertIn('--output "$RUNNER_TEMP/unit-shard-public/outcomes.json"', prepare['run'])
        self.assertEqual(retain['uses'], 'actions/upload-artifact@v6')
        self.assertEqual(retain['with']['name'], 'unit-piece-shard-py-3.11-${{ matrix.shard }}')
        self.assertEqual(retain['with']['path'], '${{ runner.temp }}/unit-shard-public')
        self.assertEqual(retain['with']['if-no-files-found'], 'error')
        self.assertNotIn('unit-piece-report.json', retain['with']['path'])
        aggregate = {step.get('name'): step for step in self.aggregate['steps']}
        verify = aggregate['Verify complete original unit coverage']
        self.assertEqual(verify['if'], '${{ always() }}')
        self.assertIn('--shards-result "${{ needs.unit_shards_311.result }}"', verify['run'])
        self.assertIn('scripts/unit_ci_shards.py verify', verify['run'])
        self.assertEqual(aggregate['Retain unit outcomes']['with']['name'], 'unit-piece-receipts-py-3.11')
        self.assertNotIn('Retain sanitized stopped witness diagnostic', aggregate)
        integration = {step.get('name'): step for step in self.jobs['integration_311']['steps']}
        diagnostic = integration['Retain sanitized stopped witness diagnostic']
        self.assertEqual(diagnostic['if'], '${{ always() }}')
        self.assertEqual(diagnostic['uses'], 'actions/upload-artifact@v6')
        self.assertEqual(diagnostic['with'], {
            'name': 'integration-stopped-witness-diagnostic-py-3.11',
            'path': '${{ runner.temp }}/stopped-witness.json',
            'if-no-files-found': 'error'})

    def test_summary_retains_each_test_outcome_and_discards_diagnostic_values(self):
        secret = 'fixture-secret-do-not-publish'
        report = {
            'run_id': 'fixture', 'context_unchanged': True, 'source_unchanged': True,
            'duration_seconds': .2, 'outcome': 'failed',
            'source': {'commit': 'a' * 40, 'fingerprint': 'b' * 64, 'extra': secret},
            'python': {'executable': '/usr/bin/python3', 'version': 'fixture', 'extra': secret},
            'configuration': {'environment_sha256': 'c' * 64, 'extra': secret},
            'extra': secret, 'pieces': [{
                'id': 'one', 'tier': 'unit', 'selectors': ['fixture.Case'],
                'outcome': 'failed', 'exit_code': 0, 'duration_seconds': .1,
                'stdout': secret, 'stderr': secret, 'reason': secret,
                'errors': [{'error': secret}], 'tests': [
                    {'id': 'fixture.Case.test_pass', 'outcome': 'passed', 'duration_seconds': .03},
                    {'id': 'fixture.Case.test_fail', 'outcome': 'failed', 'duration_seconds': .04,
                     'error': secret, 'reason': secret,
                     'subtests': [{'id': secret, 'outcome': 'failed', 'error': secret}]}]}]}
        before = json.dumps(report, sort_keys=True)
        public = test_piece_summary.summarize(report)
        self.assertEqual(public['format'], test_piece_summary.FORMAT)
        self.assertEqual(public['outcome'], 'failed')
        self.assertEqual(public['pieces'][0]['error_count'], 1)
        self.assertEqual(public['pieces'][0]['tests'], [
            {'id': 'fixture.Case.test_pass', 'outcome': 'passed', 'duration_seconds': .03},
            {'id': 'fixture.Case.test_fail', 'outcome': 'failed', 'duration_seconds': .04}])
        self.assertNotIn(secret, json.dumps(public))
        self.assertEqual(len(public['configuration_sha256']), 64)
        self.assertEqual(json.dumps(report, sort_keys=True), before)

    def test_missing_or_invalid_report_is_retained_without_claiming_success(self):
        with tempfile.TemporaryDirectory(prefix='parallel-ci-summary-') as directory:
            source, destination = Path(directory) / 'raw.json', Path(directory) / 'public.json'
            for contents, outcome in ((None, 'missing'), ('{broken', 'invalid'), ('{}', 'invalid')):
                with self.subTest(outcome=outcome, contents=contents):
                    if contents is not None:
                        source.write_text(contents)
                    self.assertEqual(test_piece_summary.main([
                        '--report', str(source), '--output', str(destination)]), 1)
                    self.assertEqual(json.loads(destination.read_text()), {
                        'format': test_piece_summary.FORMAT, 'outcome': outcome, 'pieces': []})

    def test_failure_locations_allow_only_owned_test_source_coordinates(self):
        with tempfile.TemporaryDirectory(prefix='parallel-ci-frames-') as directory:
            root = Path(directory)
            (root / 'tests').mkdir()
            source = ('import unittest\nclass Case(unittest.TestCase):\n'
                      ' def test_failed(self):\n  self.fail("private assertion text")\n')
            (root / 'tests/test_fixture.py').write_text(source)
            frame = {'path': 'tests/test_fixture.py', 'line': 4}
            test = {'id': 'test_fixture.Case.test_failed', 'outcome': 'failed',
                    'failure_frames': [frame, frame]}
            with patch.object(test_piece_summary, 'ROOT', root):
                self.assertEqual(test_piece_summary.failure_locations(test), [frame])
                for path in ('/tmp/test_fixture.py', '/home/runner/test_fixture.py',
                             '../tests/test_fixture.py', 'tests/../tests/test_fixture.py',
                             'tests//test_fixture.py', 'tests\\test_fixture.py',
                             'tests/test_other.py', 'tests/test_fixture.py\x1b[31m',
                             'ｔests/test_fixture.py', 'tests/test_ﬁxture.py', None, ['secret']):
                    with self.subTest(path=path):
                        self.assertEqual(test_piece_summary.failure_locations(
                            {**test, 'failure_frames': [{'path': path, 'line': 4}]}), [])
                for line in (None, True, False, -1, 0, 5, 1.5, '4', 10 ** 100):
                    with self.subTest(line=line):
                        self.assertEqual(test_piece_summary.failure_locations(
                            {**test, 'failure_frames': [{**frame, 'line': line}]}), [])
                for frames in ('malicious traceback\x1b[31m', {}, None, [None],
                               [{**frame, 'source': 'private source text'}]):
                    with self.subTest(frames=frames):
                        self.assertEqual(test_piece_summary.failure_locations(
                            {**test, 'failure_frames': frames}), [])
                for test_id in ('test_fixture.Other.test_failed', 'test_fixture.Case.test_absent',
                                'test_fixture.Case.helper', 'test_fixture.Ｃase.test_failed',
                                'test_fixture.Case.test_failed\x1b[31m', '../test_fixture.Case.test_failed'):
                    with self.subTest(test_id=test_id):
                        self.assertEqual(test_piece_summary.failure_locations({**test, 'id': test_id}), [])
                self.assertEqual(test_piece_summary.failure_locations({**test, 'outcome': 'passed'}), [])
                foreign = root / 'foreign.py'
                foreign.write_text(source)
                (root / 'tests/test_link.py').symlink_to(foreign)
                self.assertEqual(test_piece_summary.failure_locations({
                    **test, 'id': 'test_link.Case.test_failed',
                    'failure_frames': [{'path': 'tests/test_link.py', 'line': 4}]}), [])


if __name__ == '__main__':
    unittest.main()
