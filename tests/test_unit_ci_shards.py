"""Fixed unit CI partition and provenance controls; no engine or provider."""
import copy
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]


class UnitCIShards(unittest.TestCase):
    def test_required_checks_use_independent_complete_four_shard_jobs(self):
        jobs = yaml.safe_load((ROOT / '.github/workflows/ci.yml').read_text())['jobs']
        for minor, suffix in [('3.11', '311'), ('3.13', '313')]:
            with self.subTest(python=minor):
                shard_id = 'unit_shards_' + suffix
                self.assertIn(shard_id, jobs, 'unit CI still has one runner per Python')
                shard = jobs[shard_id]
                self.assertEqual(shard['strategy']['matrix'], {'shard': [0, 1, 2, 3]})
                self.assertIs(shard['strategy']['fail-fast'], False)
                aggregate = jobs['unit_' + suffix]
                self.assertEqual(aggregate['name'], 'Unit tests (Python ' + minor + ')')
                self.assertEqual(aggregate['needs'], [shard_id])
                self.assertEqual(aggregate['if'], '${{ always() }}')
                run = next(s['run'] for s in shard['steps'] if s.get('name') == 'Unit tests')
                self.assertIn('scripts/run_test_pieces.py', run)
                self.assertIn('--jobs 4', run)
                self.assertNotIn('--engine', run)
                self.assertNotIn('continue-on-error', shard)
        self.assertEqual(jobs['acceptance']['name'], 'Acceptance matrix (per-row tests)')
        self.assertEqual(jobs['baselines']['name'], 'Baselines against pinned upstream sources')

    def test_runner_temp_is_only_used_in_the_shared_unit_step_environment(self):
        jobs = yaml.safe_load((ROOT / '.github/workflows/ci.yml').read_text())['jobs']
        for suffix in ('311', '313'):
            with self.subTest(python=suffix):
                job = jobs['unit_shards_' + suffix]
                self.assertNotIn('runner.', json.dumps(job.get('env', {})),
                                 'runner context is unavailable in job-level env')
                step = next(item for item in job['steps'] if item.get('name') == 'Unit tests')
                self.assertEqual(step['env'], {
                    'CF_PR212_DIAGNOSTIC_ROOT': '${{ runner.temp }}/unit-stopped-witness-diagnostic'})
                self.assertIn('scripts/unit_ci_shards.py plan', step['run'])
                self.assertIn('scripts/run_test_pieces.py', step['run'])

    @staticmethod
    def pieces(count=8):
        return [{'id': 'p' + str(n), 'tier': 'unit', 'selectors': ['test_finite.Case.test_' + str(n)],
                 'timeout_seconds': 30, 'requires_engine': False} for n in range(count)]

    def test_fixed_partitions_preserve_all_original_fields_and_refuse_bad_selection(self):
        from scripts import unit_ci_shards as unit
        for count in (4, 5, 8):
            pieces = self.pieces(count); before = copy.deepcopy(pieces)
            parts = unit.partition(pieces)
            self.assertEqual(parts, [pieces[i::4] for i in range(4)])
            self.assertEqual(pieces, before)
            self.assertEqual(sorted(p['id'] for part in parts for p in part), sorted(p['id'] for p in pieces))
        for injury in ('empty', 'duplicate', 'engine', 'component'):
            pieces = self.pieces()
            if injury == 'empty': pieces = pieces[:3]
            elif injury == 'duplicate': pieces[-1] = copy.deepcopy(pieces[0])
            elif injury == 'engine': pieces[0]['requires_engine'] = True
            else: pieces[0]['tier'] = 'component'
            with self.subTest(injury=injury), self.assertRaises(ValueError): unit.partition(pieces)

    def test_real_runner_failure_and_public_sanitizer_remain_truthful(self):
        from scripts import run_test_pieces as runner
        from scripts import test_piece_summary as summary
        from scripts import unit_ci_shards as unit
        with tempfile.TemporaryDirectory(prefix='unit-shard-runner-') as temporary:
            root = Path(temporary)
            (root / 'test_finite.py').write_text('import unittest\nclass Case(unittest.TestCase):\n'
                ' def test_ok(self): self.assertTrue(True)\n'
                ' def test_bad(self): self.fail("private-finite-failure")\n')
            environment = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
            environment.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1')
            commands = [('init', '-q'), ('add', '.'), ('-c', 'commit.gpgSign=false',
                        '-c', 'user.name=Fixture', '-c', 'user.email=fixture@localhost',
                        'commit', '-q', '-m', 'Fixture')]
            for args in commands:
                subprocess.run(['git', '-C', str(root), *args], env=environment,
                               check=True, capture_output=True, timeout=5)
            for selector, wanted in [('test_finite.Case.test_ok', 'passed'), ('test_finite.Case.test_bad', 'failed')]:
                piece = {'id': 'finite', 'tier': 'unit', 'selectors': [selector],
                         'timeout_seconds': 3, 'requires_engine': False}
                report = runner.run_pieces([piece], jobs=1, root=root, run_id='finite-shard')
                self.assertEqual(report['outcome'], wanted)
                public = summary.summarize(report)
                self.assertEqual(public['outcome'], wanted)
                self.assertNotIn('private-finite-failure', json.dumps(public))
                self.assertNotIn('stdout', public['pieces'][0])
                if wanted == 'passed':
                    unit.check_piece_results(public, [piece], {'test_finite.Case.test_ok'})
                else:
                    with self.assertRaises(ValueError): unit.check_piece_results(public, [piece], {'test_finite.Case.test_bad'})

    def test_full_union_rejects_foreign_missing_duplicate_or_changed_receipts(self):
        from scripts import unit_ci_shards as unit
        pieces = self.pieces(); parts = unit.partition(pieces)
        source = {'commit': 'a' * 40, 'fingerprint': 'b' * 64}
        original = []
        for shard, part in enumerate(parts):
            assignment = unit.assignment(pieces, shard, '3.11', '123', '1', source, 'c' * 64)
            public = {'format': 'cf-test-piece-outcomes-v1', 'run_id': assignment['run_id'],
                'context_unchanged': True, 'source_unchanged': True, 'duration_seconds': .1,
                'outcome': 'passed', 'source': source,
                'python': {'executable': '/fixture/python3', 'version': '3.11.fixture'},
                'configuration_sha256': 'd' * 64,
                'pieces': [{'id': p['id'], 'tier': 'unit', 'selectors': p['selectors'],
                    'outcome': 'passed', 'exit_code': 0, 'duration_seconds': .01, 'error_count': 0,
                    'tests': [{'id': p['selectors'][0], 'outcome': 'passed', 'duration_seconds': .01}]}
                    for p in part]}
            envelope = {**assignment, 'configuration_sha256': 'd' * 64,
                'outcomes_sha256': unit.digest(public), 'outcome': 'passed'}
            original.append((envelope, public))
        expected = {p['selectors'][0] for p in pieces}
        good = unit.verify_union(original, pieces, expected, '3.11', '123', '1', source, 'c' * 64)
        self.assertEqual(good['format'], 'cf-unit-shard-outcomes-v1')
        self.assertEqual(len(good['shards']), 4)
        self.assertEqual(len(good['pieces']), len(pieces))
        self.assertNotIn('configuration_sha256', good)  # no fabricated one-run context
        for injury in ('missing', 'duplicate', 'source', 'run', 'plan', 'python', 'engine',
                       'context', 'piece', 'selector', 'test', 'skip', 'errors', 'outcome'):
            changed = copy.deepcopy(original)
            envelope, public = changed[0]
            if injury == 'missing': changed.pop()
            elif injury == 'duplicate': changed[1] = copy.deepcopy(changed[0])
            elif injury == 'source': envelope['source']['fingerprint'] = 'e' * 64
            elif injury == 'run': envelope['run_id'] = 'foreign'
            elif injury == 'plan': envelope['shard_plan_sha256'] = 'e' * 64
            elif injury == 'python': envelope['python_minor'] = '3.13'
            elif injury == 'engine': envelope['engine'] = {'sha256': 'e' * 64}
            elif injury == 'context': public['context_unchanged'] = False
            elif injury == 'piece': public['pieces'][0]['id'] = 'foreign'
            elif injury == 'selector': public['pieces'][0]['selectors'] = ['test_finite.Foreign.test_bad']
            elif injury == 'test': public['pieces'][0]['tests'][0]['id'] = 'test_finite.Foreign.test_bad'
            elif injury == 'skip': public['pieces'][0]['tests'][0]['outcome'] = 'skipped'
            elif injury == 'errors': public['pieces'][0]['error_count'] = 1
            else: public['outcome'] = 'failed'
            envelope['outcomes_sha256'] = unit.digest(public)
            with self.subTest(injury=injury), self.assertRaises(ValueError):
                unit.verify_union(changed, pieces, expected, '3.11', '123', '1', source, 'c' * 64)
