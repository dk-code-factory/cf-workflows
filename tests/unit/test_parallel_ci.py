"""Check parallel CI selection and public outcomes without running the suite."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import yaml

from scripts import test_piece_summary


ROOT = Path(__file__).resolve().parents[2]


class ParallelCI(unittest.TestCase):
    def setUp(self):
        self.jobs = yaml.safe_load((ROOT / '.github/workflows/ci.yml').read_text())['jobs']
        self.unit = self.jobs['unit']
        self.aggregate = self.jobs['unit_summary']
        self.steps = {step.get('name'): step for step in self.unit['steps']}

    def test_unit_selection_is_bounded_and_outside_the_checkout(self):
        self.assertEqual(set(self.unit['strategy']['matrix']), {'python', 'shard'})
        command = self.steps['Unit tests']['run']
        self.assertIn('scripts/run_unit_tests.py', command)
        self.assertIn('--shard ${{ matrix.shard }} --shards ${{ inputs.unsharded == true && 1 || 2 }}', command)
        self.assertNotIn('--workers', command)
        self.assertIn('--report "$RUNNER_TEMP/unit-results/unit.json"', command)
        self.assertNotIn('pieces', command)
        self.assertNotIn('--engine', command)
        self.assertNotIn('continue-on-error', self.steps['Unit tests'])

    def test_public_receipts_are_retained_after_failure_without_raw_report_upload(self):
        retain = self.steps['Retain unit test outcomes']
        self.assertIn(retain['if'], ('always()', '${{ always() }}'))
        self.assertEqual(retain['uses'], 'actions/upload-artifact@v6')
        self.assertEqual(retain['with']['name'], 'unit-py-${{ matrix.python }}-shard-${{ matrix.shard }}')
        self.assertEqual(retain['with']['path'], '${{ runner.temp }}/unit-results/unit.json')
        self.assertEqual(retain['with']['if-no-files-found'], 'error')
        commands = ' '.join(step.get('run', '') for step in self.aggregate['steps'])
        self.assertIn('--suite-reports', commands)


    def test_actual_summary_command_writes_public_receipts_for_present_and_missing_reports(self):
        report = {'run_id': 'fixture', 'context_unchanged': True, 'source_unchanged': True,
            'duration_seconds': .2, 'outcome': 'passed', 'source': {'commit': 'a' * 40, 'fingerprint': 'b' * 64},
            'python': {'executable': '/usr/bin/python3', 'version': 'fixture'}, 'configuration': {}, 'pieces': []}
        with tempfile.TemporaryDirectory(prefix='parallel-ci-summary-') as directory:
            source, destination = Path(directory) / 'raw.json', Path(directory) / 'public.json'
            for contents, outcome in ((None, 'missing'), (json.dumps(report), 'passed')):
                with self.subTest(outcome=outcome):
                    if contents is not None: source.write_text(contents)
                    self.assertEqual(test_piece_summary.main([
                        '--report', str(source), '--output', str(destination)]), int(outcome == 'missing'))
                    public = json.loads(destination.read_text())
                    self.assertEqual(public['format'], test_piece_summary.FORMAT)
                    self.assertEqual(public['outcome'], outcome); self.assertEqual(public['pieces'], [])

    def test_actual_test_source_and_symlink_define_owned_failure_locations(self):
        with tempfile.TemporaryDirectory(prefix='parallel-ci-frames-') as directory:
            root = Path(directory)
            (root / 'tests').mkdir()
            source = ('import unittest\nclass Case(unittest.TestCase):\n'
                      ' def test_failed(self):\n  self.fail("private assertion text")\n')
            (root / 'tests/test_fixture.py').write_text(source)
            frame = {'path': 'tests/test_fixture.py', 'line': 4}
            test = {'id': 'test_fixture.Case.test_failed', 'outcome': 'failed', 'failure_frames': [frame, frame]}
            with patch.object(test_piece_summary, 'ROOT', root):
                self.assertEqual(test_piece_summary.failure_locations(test), [frame])
                foreign = root / 'foreign.py'; foreign.write_text(source)
                (root / 'tests/test_link.py').symlink_to(foreign)
                self.assertEqual(test_piece_summary.failure_locations({
                    **test, 'id': 'test_link.Case.test_failed',
                    'failure_frames': [{'path': 'tests/test_link.py', 'line': 4}]}), [])


if __name__ == '__main__':
    unittest.main()
