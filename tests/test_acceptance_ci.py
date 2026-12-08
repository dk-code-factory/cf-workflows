"""Acceptance consumes exact unit and integration evidence without executing tests again."""
import copy
import hashlib
import json
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]


class AcceptanceCI(unittest.TestCase):
    def setUp(self):
        self.ci = yaml.safe_load((ROOT / '.github/workflows/ci.yml').read_text())
        self.job = self.ci['jobs']['acceptance']
        self.steps = {step.get('name'): step for step in self.job['steps']}

    def test_static_validation_precedes_exact_catalog_planning(self):
        self.assertEqual(self.job['needs'], ['unit_313', 'integration_313'])
        names = [step.get('name') for step in self.job['steps']]
        self.assertLess(names.index('Download verified unit receipts'),
                        names.index('Verify each acceptance row from original unit and integration results'))
        setup = next(step for step in self.job['steps']
                     if step.get('uses', '').startswith('actions/setup-python@'))
        self.assertEqual(setup['with'], {'python-version': '3.13'})
        self.assertEqual(self.steps['Download verified unit receipts']['with'], {
            'name': 'unit-piece-receipts-py-3.13', 'path': '${{ runner.temp }}/unit-receipts'})

    def test_production_and_consumption_share_one_explicit_shell_environment(self):
        step = self.steps['Verify each acceptance row from original unit and integration results']
        command = step['run']
        for required in ('scripts/check_acceptance.py --run', '--unit-receipts', '--integration-receipts',
                         '--python-minor 3.13', '--ci-run ${{ github.run_id }}',
                         '--ci-attempt ${{ github.run_attempt }}'):
            self.assertIn(required, command)
        self.assertNotIn('continue-on-error', step)
        commands = '\n'.join(item.get('run', '') for item in self.job['steps'])
        for forbidden in ('run_test_pieces.py', '--missing-plan', '--engine', '--allow-components',
                          'CF_AGENT_WORKFLOW', 'pip install'):
            self.assertNotIn(forbidden, commands)

    def test_only_whitelisted_outcomes_are_uploaded_even_after_failure(self):
        retain = self.steps['Retain acceptance outcomes']
        self.assertEqual(retain['if'], '${{ always() }}')
        self.assertEqual(retain['uses'], 'actions/upload-artifact@v6')
        self.assertEqual(retain['with'], {
            'name': 'acceptance-piece-receipts-py-3.13',
            'path': '${{ runner.temp }}/acceptance-piece-receipts.json',
            'if-no-files-found': 'error'})
        self.assertEqual([step for step in self.job['steps']
                          if step.get('uses', '').startswith('actions/upload-artifact@')], [retain])

    def test_git_fixture_pipeline_reuses_each_actual_pass_without_reexecution(self):
        from scripts import check_acceptance as checker, run_test_pieces as runner
        from scripts import test_piece_catalog as catalog, test_piece_summary as summary, unit_ci_shards as unit
        with tempfile.TemporaryDirectory(prefix='acceptance-ci-') as temporary:
            root = Path(temporary) / 'repo'
            (root / 'tests').mkdir(parents=True)
            marker = Path(temporary) / 'executions'
            source = 'from pathlib import Path\nimport unittest\nclass Cases(unittest.TestCase):\n'
            refs = [f'test_fixture.Cases.test_{i}' for i in range(8)]
            for i in range(8):
                source += (f' def test_{i}(self):\n'
                           f'  with Path({str(marker)!r}).open("a") as stream: stream.write("{i}\\n")\n')
            (root / 'tests/test_fixture.py').write_text(source)
            pieces = [{'id': f'fixture-{i}', 'tier': 'unit' if i < 4 else 'integration', 'selectors': [ref],
                       'timeout_seconds': 5, 'requires_engine': False} for i, ref in enumerate(refs)]
            document = {'schema_version': 1, 'pieces': pieces}
            (root / 'tests/pieces.json').write_text(json.dumps(document))
            (root / 'tests/unit-tests.json').write_text(json.dumps({
                'schema_version': 1, 'tests': refs[:4]}))
            all_refs, refs = refs, refs[:4]
            env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
            env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1')
            for args in [('init', '-q'), ('add', '.'), ('-c', 'user.name=Fixture',
                         '-c', 'user.email=fixture@example.invalid', '-c', 'commit.gpgsign=false',
                         'commit', '-qm', 'Fixture')]:
                subprocess.run(['git', '-C', str(root), *args], env=env, check=True,
                               capture_output=True, timeout=10)
            identity = runner.source_identity(root)
            sha = hashlib.sha256((root / 'tests/pieces.json').read_bytes()).hexdigest()
            minor = f'{sys.version_info.major}.{sys.version_info.minor}'
            if minor not in ('3.11', '3.13'):
                with self.assertRaisesRegex(ValueError, 'fixed CI coordinates required'):
                    unit.assignment(pieces, 0, minor, '123', '1', identity, sha)
                return
            reports = {}
            for tier in ('unit', 'integration'):
                selected = [piece for piece in pieces if piece['tier'] == tier]
                receipts = []
                for shard, part in enumerate(unit.partition(selected)):
                    assignment = unit.assignment(selected, shard, minor, '123', '1', identity, sha)
                    raw = runner.run_pieces(part, unit.WORKERS, root=root,
                                            run_id=assignment['run_id'], fail_fast=unit.FAIL_FAST)
                    public = summary.summarize(raw)
                    envelope = {**assignment, 'configuration_sha256': public['configuration_sha256'],
                                'outcomes_sha256': unit.digest(public), 'outcome': 'passed'}
                    receipts.append((envelope, public))
                reports[tier] = unit.verify_union(receipts, selected,
                    {piece['selectors'][0] for piece in selected}, minor, '123', '1', identity, sha)
            good = reports['unit']
            self.assertCountEqual(marker.read_text().splitlines(), list(map(str, range(8))))
            with patch.object(checker, 'ROOT', root), \
                    patch.object(runner, 'run_pieces', side_effect=AssertionError('acceptance reran tests')):
                self.assertEqual(checker.unit_receipt_outcomes(refs, good, minor=minor, run='123', attempt='1'),
                                 (dict.fromkeys(refs, 'passed'), sorted(refs)))
                self.assertEqual(checker.unit_receipt_outcomes(all_refs, good,
                    integration_report=reports['integration'], minor=minor, run='123', attempt='1'),
                    (dict.fromkeys(all_refs, 'passed'), sorted(all_refs)))
                with self.assertRaises(ValueError):
                    checker.unit_receipt_outcomes(all_refs, good, minor=minor, run='123', attempt='1')
                for bad in (good, {**reports['integration'], 'run': '124'}):
                    with self.subTest(integration=bad['format']), self.assertRaises(ValueError):
                        checker.unit_receipt_outcomes(all_refs, good, integration_report=bad,
                            minor=minor, run='123', attempt='1')
                for injury in ('missing', 'duplicate', 'skip', 'aggregate', 'source', 'catalog', 'run',
                               'attempt', 'interpreter', 'unknown-reference'):
                    changed = copy.deepcopy(good)
                    required = refs
                    run, attempt = '123', '1'
                    if injury == 'missing': changed['shards'].pop()
                    elif injury == 'duplicate': changed['shards'][1] = copy.deepcopy(changed['shards'][0])
                    elif injury == 'skip':
                        row = changed['shards'][0]
                        row['outcomes']['pieces'][0]['tests'][0]['outcome'] = 'skipped'
                        row['assignment']['outcomes_sha256'] = unit.digest(row['outcomes'])
                    elif injury == 'aggregate': changed['pieces'].pop()
                    elif injury == 'source': changed['source']['fingerprint'] = '0' * 64
                    elif injury == 'catalog': changed['catalog_sha256'] = '0' * 64
                    elif injury == 'run': run = '124'
                    elif injury == 'attempt': attempt = '2'
                    elif injury == 'interpreter':
                        for row in changed['shards']:
                            row['outcomes']['python']['version'] = minor + '.foreign'
                            row['assignment']['outcomes_sha256'] = unit.digest(row['outcomes'])
                    else: required = refs + ['test_fixture.Cases.test_absent']
                    with self.subTest(injury=injury), self.assertRaises(ValueError):
                        checker.unit_receipt_outcomes(required, changed, minor=minor, run=run, attempt=attempt)
                (root / 'tests/test_fixture.py').write_text(source + '# changed source\n')
                with self.assertRaises(ValueError):
                    checker.unit_receipt_outcomes(refs, good, minor=minor, run='123', attempt='1')
            self.assertCountEqual(marker.read_text().splitlines(), list(map(str, range(8))))


if __name__ == '__main__':
    unittest.main()
