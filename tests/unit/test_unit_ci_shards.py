"""Real CI source, private diagnostic files, original runner and shell wiring.

Partition/receipt/value permutations run directly in test_ci_shard_rules.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[2]


class UnitCIShards(unittest.TestCase):
    def proc_record(self, unit):
        return {'format': unit.PROC_FORMAT, 'selector': unit.PROC_TEST,
            'run_id': 'ci-123-1-py313-shard0',
            'source_sha256': hashlib.sha256((ROOT / unit.PROC_SOURCE).read_bytes()).hexdigest(),
            'ownership_before': 'exact', 'procfd_observed': True, 'victim_reaped': True,
            'stop_outcome': 'failed', 'receipt_status': 'present', 'error_categories': ['errno_3'],
            'stages': ['shutdown_ok', 'term', 'kill'], 'survivors': 'none', 'owner_receipt_match': True}

    def test_optional_proc_diagnostic_has_closed_finite_schema_and_private_original_file(self):
        from scripts import unit_ci_shards as unit
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); path = root / unit.PROC_FILE; value = self.proc_record(unit)
            unit.write(path, value)
            self.assertEqual(unit.read_proc_diagnostic(path, value['run_id'])[0], value)
            for mode in (0o644, 0o666, 0o700):
                path.chmod(mode)
                with self.subTest(mode=mode), self.assertRaises(ValueError):
                    unit.read_proc_diagnostic(path, value['run_id'])
            path.chmod(0o600)
            linked = root / 'hardlink'; os.link(path, linked)
            with self.assertRaises(ValueError): unit.read_proc_diagnostic(path, value['run_id'])
            linked.unlink()
            symbolic = root / 'symbolic'; symbolic.symlink_to(path)
            with self.assertRaises(ValueError): unit.read_proc_diagnostic(symbolic, value['run_id'])
            directory_link = root / 'directory-link'; directory_link.symlink_to(root, target_is_directory=True)
            with self.assertRaises(ValueError): unit.read_proc_diagnostic(directory_link / path.name, value['run_id'])
            fifo = root / 'fifo'; os.mkfifo(fifo, 0o600)
            with self.assertRaises(ValueError): unit.read_proc_diagnostic(fifo, value['run_id'])
            path.write_bytes(b'x' * 8193)
            with self.assertRaises(ValueError): unit.read_proc_diagnostic(path, value['run_id'])

    def test_optional_proc_publication_preserves_failed_outcome_and_binds_original_shard_source(self):
        from scripts import unit_ci_shards as unit
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); path = root / 'original.json'; value = self.proc_record(unit)
            unit.write(path, value)
            pieces = [{'selectors': ['test_main_fixture_reports.MainCleanup']}]
            item = {'source': {'commit': 'a' * 40, 'fingerprint': 'b' * 64},
                'run_id': value['run_id'], 'shard': 0, 'shard_plan_sha256': 'c' * 64}
            public = {'source': item['source'], 'run_id': value['run_id'], 'outcome': 'failed',
                'pieces': [{'tests': [{'id': unit.PROC_TEST, 'outcome': 'failed'}]}]}
            target = root / unit.PROC_FILE
            unit.publish_proc_diagnostic(path, target, item, pieces, public)
            unit.verify_proc_diagnostic(target, item, pieces, public)
            self.assertEqual(public['outcome'], 'failed')
            target.chmod(0o644)  # Exact artifact-service public extraction mode.
            unit.verify_proc_diagnostic(target, item, pieces, public)
            target.chmod(0o666)
            with self.assertRaises(ValueError): unit.verify_proc_diagnostic(target, item, pieces, public)
            # Even when publication rejects the actual failed test outcome,
            # its independently validated finite diagnostic is retained first.
            from types import SimpleNamespace
            area = root / 'failed-publication'; area.mkdir()
            selected = [{'id': 'owned', 'selectors': ['test_main_fixture_reports.MainCleanup']}]
            original_item = {**item, 'shard_plan_sha256': unit.digest(selected)}
            raw = {'source': item['source'], 'engine': None, 'engine_unchanged': True, 'duplicate_test_ids': []}
            (area / 'private.json').write_text(json.dumps({'assignment': original_item,
                'context': {'source': item['source']}, 'expected_tests': [unit.PROC_TEST]}))
            (area / 'plan.json').write_text(json.dumps({'pieces': selected}))
            (area / 'report.json').write_text(json.dumps(raw))
            args = SimpleNamespace(private=area/'private.json', plan=area/'plan.json', report=area/'report.json',
                output=area/'outcomes.json', assignment=area/'assignment.json', proc_diagnostic=path)
            with patch.object(unit.runner, 'source_identity', return_value=item['source']), \
                    patch.object(unit.summary, 'summarize', return_value=public):
                self.assertEqual(unit.publish(args), 1)
            self.assertEqual(json.loads(args.output.read_text())['outcome'], 'failed')
            self.assertEqual(json.loads(args.assignment.read_text())['outcome'], 'failed')
            self.assertTrue((area / unit.PROC_FILE).is_file())

    def test_named_proc_receipt_is_sanitized_before_backstop_and_diagnostic_failure_cannot_mask_primary(self):
        from tests.test_main_fixture_reports import MainCleanup
        from scripts import unit_ci_shards as unit
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); case = MainCleanup(); case.base = root
            process = Mock(pid=123, cf_owner=(123, 4, 123, os.getuid()))
            victim = Mock(returncode=-15)
            primary = AssertionError('original-fixture-failure')
            receipt = {'owner': list(process.cf_owner), 'errors': [
                '[Errno 3] private-workspace/token', 'private-unknown-value'],
                'survivors': [], 'stages': [{'stop_response': 'HTTP/1.0 200 OK private'}, {'signal': 15}, {'signal': 9}]}
            (root / 'cleanup 123.json').write_text(json.dumps([receipt]))
            with patch.dict(os.environ, {'CF_PR212_DIAGNOSTIC_ROOT': str(root / 'original-stopped-witness'),
                                         'CF_TEST_PIECE_RUN_ID': 'ci-123-1-py313-shard0'}):
                case.retain_proc_observation(process, ['private proc path'], victim, 'exact', primary)
            path = root / 'unit-main-proc-diagnostic' / unit.PROC_FILE
            record = unit.read_proc_diagnostic(path, 'ci-123-1-py313-shard0')[0]
            self.assertEqual(record['error_categories'], ['errno_3', 'other'])
            self.assertEqual(record['stages'], ['shutdown_ok', 'term', 'kill'])
            self.assertTrue(record['owner_receipt_match'])
            self.assertFalse((root / 'original-stopped-witness').exists())
            for forbidden in ('private', 'token', 'workspace', '123.json'):
                self.assertNotIn(forbidden, path.read_text())
            with patch('tests.test_installed_main_engine.process_identity', return_value=process.cf_owner), \
                    patch.object(case, 'retain_proc_observation', side_effect=OSError('private-diagnostic-failure')):
                with self.assertRaises(AssertionError) as caught:
                    with case.retained_proc_observation(process, [], victim):
                        raise primary
            self.assertIs(caught.exception, primary)
            self.assertEqual(primary.__notes__, ['bounded proc cleanup diagnostic failed: OSError'])

    def test_required_checks_use_independent_complete_four_shard_jobs(self):
        jobs = yaml.safe_load((ROOT / '.github/workflows/ci.yml').read_text())['jobs']
        job = jobs['unit']
        self.assertEqual(job['strategy']['matrix'],
                         {'python': '${{ fromJSON(inputs.pre_release == true && \'["3.11", "3.x"]\' || \'["3.11"]\') }}',
                          'shard': "${{ fromJSON(inputs.unsharded == true && '[0]' || '[0, 1]') }}"})
        self.assertIs(job['strategy']['fail-fast'], False)
        run = next(step['run'] for step in job['steps'] if step.get('name') == 'Unit tests')
        self.assertIn('scripts/run_unit_tests.py', run)
        self.assertNotIn('--workers', run)
        self.assertIn('--shard ${{ matrix.shard }} --shards ${{ inputs.unsharded == true && 1 || 2 }}', run)
        self.assertNotIn('run_test_pieces', run)
        self.assertNotIn('--engine', run)
        self.assertEqual(job['timeout-minutes'], 40)
        self.assertEqual(next(step['timeout-minutes'] for step in job['steps']
                              if step.get('name') == 'Unit tests'), 30)
        self.assertNotIn('continue-on-error', job)
        self.assertNotIn('acceptance', jobs)
        self.assertEqual(jobs['unit_summary']['needs'], ['unit'])
        self.assertIn('Verify acceptance from the complete unit suite',
                      [step.get('name') for step in jobs['unit_summary']['steps']])

    def test_runner_temp_is_only_used_in_the_shared_unit_step_environment(self):
        jobs = yaml.safe_load((ROOT / '.github/workflows/ci.yml').read_text())['jobs']
        job = jobs['unit']
        self.assertNotIn('runner.', json.dumps(job.get('env', {})))
        step = next(item for item in job['steps'] if item.get('name') == 'Unit tests')
        self.assertNotIn('env', step)
        self.assertIn('--report "$RUNNER_TEMP/', step['run'])
        self.assertIn('scripts/run_unit_tests.py', step['run'])
        self.assertNotIn('integration_shards_311', jobs)
        self.assertNotIn('integration_shards_313', jobs)

    @staticmethod
    def pieces(count=8):
        return [{'id': 'p' + str(n), 'tier': 'unit', 'selectors': ['test_finite.Case.test_' + str(n)],
                 'timeout_seconds': 30, 'requires_engine': False} for n in range(count)]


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

    def test_real_shell_plan_runner_publish_share_the_original_context(self):
        self.shell_pipeline()

    def shell_pipeline(self):
        from scripts import test_suite
        with tempfile.TemporaryDirectory(prefix='unit-directory-cli-') as directory:
            root = Path(directory) / 'repo'
            (root / 'scripts').mkdir(parents=True)
            (root / 'tests/unit').mkdir(parents=True)
            for name in ('run_unit_tests.py', 'test_suite.py', 'unit_capacity.py'):
                shutil.copyfile(ROOT / 'scripts' / name, root / 'scripts' / name)
            shutil.copyfile(ROOT / 'tests/__init__.py', root / 'tests/__init__.py')
            for number in range(24):
                (root / 'tests/unit' / ('test_finite_' + str(number) + '.py')).write_text(
                    'import unittest\nclass Case(unittest.TestCase):\n def test_one(self): pass\n')
            environment = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
            environment.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1',
                               RUNNER_TEMP=directory, PYTHONDONTWRITEBYTECODE='1', PYTHONPATH=str(root))
            for args in [('init', '-q'), ('add', '.'), ('-c', 'commit.gpgSign=false',
                '-c', 'user.name=Fixture', '-c', 'user.email=fixture@localhost', 'commit', '-q', '-m', 'Fixture')]:
                subprocess.run(['git', '-C', str(root), *args], env=environment,
                               check=True, capture_output=True, timeout=5)
            job = yaml.safe_load((ROOT / '.github/workflows/ci.yml').read_text())['jobs']['unit']
            template = next(step['run'] for step in job['steps'] if step.get('name') == 'Unit tests')
            commit = subprocess.check_output(['git', '-C', str(root), 'rev-parse', 'HEAD'], text=True).strip()
            expected = {'test_finite_' + str(n) + '.Case.test_one' for n in range(24)}
            for shards in (1, 2):
                union = set()
                for shard in range(shards):
                    area = Path(directory) / ('mode-' + str(shards) + '-shard-' + str(shard))
                    area.mkdir()
                    environment['RUNNER_TEMP'] = str(area)
                    command = template.replace('python3', sys.executable).replace(
                        '${{ matrix.shard }}', str(shard)).replace(
                        '${{ inputs.unsharded == true && 1 || 2 }}', str(shards))
                    shell = area / 'step.sh'; shell.write_text(command)
                    completed = subprocess.run(['bash', '-e', '-o', 'pipefail', str(shell)],
                        cwd=root, env=environment, capture_output=True, timeout=15)
                    self.assertEqual(completed.returncode, 0, completed.stderr.decode())
                    report = json.loads((area / 'unit-results/unit.json').read_text())
                    self.assertEqual(report['outcome'], 'passed')
                    self.assertEqual(report['python'], sys.version)
                    self.assertEqual(report['commit'], commit)
                    self.assertTrue(report['tests'])
                    self.assertFalse(union.intersection(report['tests']))
                    union.update(report['tests'])
                    metrics = json.loads((area / 'unit-capacity.json').read_text())
                    for key in ('commit', 'python', 'ci_run', 'ci_attempt'):
                        self.assertEqual(metrics[key], report[key])
                    self.assertEqual(metrics['exit_code'], 0)
                self.assertEqual(union, expected)
            self.assertFalse((root / 'tests/unit-tests.json').exists())
            self.assertFalse((root / 'tests/pieces.json').exists())
            # A real failing selected test must reach the shell and retained report.
            first = next(iter(report['tests'])).split('.')[0]
            path = root / 'tests/unit' / (first + '.py')
            path.write_text(path.read_text().replace('pass', 'self.fail("private fixture assertion")'))
            failed = subprocess.run(['bash', '-e', '-o', 'pipefail', str(shell)],
                cwd=root, env=environment, capture_output=True, timeout=15)
            self.assertNotEqual(failed.returncode, 0)
            raw = (area / 'unit-results/unit.json').read_text()
            self.assertEqual(json.loads(raw)['outcome'], 'failed')
            self.assertNotIn('private fixture assertion', raw)
