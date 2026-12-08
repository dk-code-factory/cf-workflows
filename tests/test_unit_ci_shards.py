"""Fixed unit CI partition and provenance controls; no engine or provider."""
import copy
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

ROOT = Path(__file__).resolve().parents[1]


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
            for field, bad in [('selector', 'foreign'), ('run_id', 'foreign'), ('source_sha256', 'f' * 64),
                ('ownership_before', 'arbitrary-secret'), ('error_categories', ['private /workspace/token']),
                ('stages', ['unbounded']), ('victim_reaped', 1), ('extra', 'private')]:
                changed = copy.deepcopy(value); changed[field] = bad
                with self.subTest(field=field), self.assertRaises(ValueError):
                    unit.proc_diagnostic(changed, value['run_id'], value['source_sha256'])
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
            for injury in ('source', 'run_id', 'shard', 'plan', 'foreign_piece', 'skip'):
                changed = copy.deepcopy(item); selection = pieces; observation = copy.deepcopy(public)
                if injury == 'source': changed['source']['fingerprint'] = 'd' * 64
                elif injury == 'run_id': changed['run_id'] = 'foreign'
                elif injury == 'shard': changed['shard'] = 1
                elif injury == 'plan': changed['shard_plan_sha256'] = 'd' * 64
                elif injury == 'foreign_piece': selection = [{'selectors': ['test_other.Case']}]
                else: observation['pieces'][0]['tests'][0]['outcome'] = 'skipped'
                with self.subTest(injury=injury), self.assertRaises(ValueError):
                    if injury == 'skip': unit.retain_proc_diagnostic(path, pieces, observation, item['run_id'])
                    else: unit.verify_proc_diagnostic(target, changed, selection, observation)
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
        from scripts import unit_ci_shards as unit
        self.assertEqual(unit.WORKERS, 1)
        self.assertIs(unit.FAIL_FAST, True)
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
                self.assertIn('--jobs 1', run)
                self.assertIn('--fail-fast', run)
                self.assertNotIn('--jobs 2', run)
                self.assertEqual(shard['timeout-minutes'], 30)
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
                self.assertNotIn('env', step)
                integration = next(item for item in jobs['integration_shards_' + suffix]['steps']
                    if item.get('name') == 'Integration tests')
                self.assertEqual(integration['env'], {
                    'CF_PR212_DIAGNOSTIC_ROOT': '${{ runner.temp }}/integration-stopped-witness-diagnostic'})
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

    def test_expected_tests_matches_dotted_boundaries_and_concrete_inherited_ids(self):
        from scripts import unit_ci_shards as unit
        index = {'test_finite.Case.test_one', 'test_finite.Case.test_one_more',
            'test_finite.CaseExtra.test_one', 'test_finite.Case.test_two',
            'nested.test_finite.Child.test_inherited', 'nested.test_finite.ChildExtra.test_inherited'}
        for selectors in (['tests.test_finite.Case'], ['test_finite.Case.test_one'],
                          ['tests.nested.test_finite.Child'], ['test_missing.Case'],
                          ['tests.test_finite.Case', 'test_finite.Case.test_one',
                           'nested.test_finite.Child.test_inherited']):
            with self.subTest(selectors=selectors):
                expected = {test for test in index for selector in selectors
                    if test == selector.removeprefix('tests.') or
                    test.startswith(selector.removeprefix('tests.') + '.')}
                self.assertEqual(unit.expected_tests([{'selectors': selectors}], index), expected)
                self.assertEqual(unit.expected_tests([{'selectors': selectors}], dict.fromkeys(index)), expected)
        self.assertEqual(unit.expected_tests([], index), set())
        self.assertEqual(unit.expected_tests([{'selectors': ['test_finite.Case']}], set()), set())

    def test_budget_partition_is_deterministic_complete_and_balances_large_pieces(self):
        from scripts import unit_ci_shards as unit
        pieces = self.pieces(12)
        for index, piece in enumerate(pieces):
            piece['timeout_seconds'] = 300 if index % 4 == 0 else 30
        before = copy.deepcopy(pieces)
        parts = unit.partition(pieces)
        self.assertEqual(parts, unit.partition(copy.deepcopy(pieces)))
        self.assertEqual(pieces, before)
        self.assertTrue(all(parts))
        self.assertEqual(sorted(piece['id'] for part in parts for piece in part),
                         sorted(piece['id'] for piece in pieces))
        old_max = max(sum(piece['timeout_seconds'] for piece in pieces[index::unit.COUNT])
                      for index in range(unit.COUNT))
        new_max = max(sum(piece['timeout_seconds'] for piece in part) for part in parts)
        self.assertLess(new_max, old_max)
        for part in parts:
            for piece in part:
                self.assertEqual(piece, before[int(piece['id'][1:])])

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
        for tier in ('unit', 'integration'):
            with self.subTest(tier=tier):
                self.shell_pipeline(tier)

    def shell_pipeline(self, tier):
        """Actual CLI pipeline, real Git and runner; only local minor fixture substitution."""
        with tempfile.TemporaryDirectory(prefix='unit-shard-wire-') as temporary:
            area = Path(temporary); root = area / 'repo'; outputs = area / 'receipts'
            executable = os.environ.get('CF_UNIT_SHARD_PIPELINE_PYTHON', sys.executable)
            minor = subprocess.check_output([executable, '-B', '-c',
                'import sys; print(str(sys.version_info.major)+"."+str(sys.version_info.minor))'],
                text=True, timeout=5).strip()
            (root / 'scripts').mkdir(parents=True); (root / 'tests').mkdir(); outputs.mkdir()
            for name in ('run_test_pieces.py', 'test_piece_catalog.py', 'test_piece_summary.py', 'unit_ci_shards.py'):
                source = (ROOT / 'scripts' / name).read_text()
                if name == 'unit_ci_shards.py':
                    # Local3.14 is not production3.11 qualification. Only closed
                    # fixture minor literals change; all original APIs/guards run.
                    source = source.replace('3.11', minor)
                (root / 'scripts' / name).write_text(source)
            (root / 'tests/test_finite.py').write_text('import unittest\nclass Case(unittest.TestCase):\n'
                + ''.join(f' def test_{n}(self): self.assertTrue(True)\n' for n in range(4)))
            pieces = [{'id': 'p' + str(n), 'tier': tier,
                'selectors': ['test_finite.Case.test_' + str(n)], 'timeout_seconds': 3,
                'requires_engine': False} for n in range(4)]
            (root / 'tests/pieces.json').write_text(json.dumps({'schema_version': 1, 'pieces': pieces}))
            (root / 'tests/unit-tests.json').write_text(json.dumps({
                'schema_version': 1, 'tests': [p['selectors'][0] for p in pieces] if tier == 'unit' else []}))
            env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
            env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1',
                       RUNNER_TEMP=str(outputs), PYTHONDONTWRITEBYTECODE='1')
            for args in [('init', '-q'), ('add', '.'), ('-c', 'commit.gpgSign=false',
                '-c', 'user.name=Fixture', '-c', 'user.email=fixture@localhost', 'commit', '-q', '-m', 'Fixture')]:
                subprocess.run(['git', '-C', str(root), *args], env=env,
                               check=True, capture_output=True, timeout=5)
            job = yaml.safe_load((ROOT / '.github/workflows/ci.yml').read_text())['jobs'][tier + '_shards_311']
            command = next(x['run'] for x in job['steps'] if x.get('name') == tier.title() + ' tests')
            command = command.replace('python3', executable).replace('--python 3.11', minor.join(['--python ', '']))
            command = command.replace('-py311-', '-py' + minor.replace('.', '') + '-')
            command = command.replace('${{ matrix.shard }}', '0').replace('${{ github.run_id }}', '123')
            command = command.replace('${{ github.run_attempt }}', '1')
            command += '\n' + next(x['run'] for x in job['steps'] if x.get('name') == 'Prepare public ' + tier + ' receipts').replace('python3', executable)
            shell = area / 'step.sh'; shell.write_text(command)
            # The planner is the sole catalog gate in the actual CI shell. A
            # missing test must stop it before any plan or worker is produced.
            catalog_path = root / 'tests/pieces.json'
            catalog_path.write_text(json.dumps({'schema_version': 1, 'pieces': pieces[:-1]}))
            refused = subprocess.run(['bash', '--noprofile', '--norc', '-e', '-o', 'pipefail', str(shell)],
                cwd=root, env=env, capture_output=True, timeout=15)
            self.assertNotEqual(refused.returncode, 0)
            for name in (f'{tier}-pieces.json', f'{tier}-shard-private.json', f'{tier}-piece-report.json'):
                self.assertFalse((outputs / name).exists(), name)
            catalog_path.write_text(json.dumps({'schema_version': 1, 'pieces': pieces}))
            result = subprocess.run(['bash', '--noprofile', '--norc', '-e', '-o', 'pipefail', str(shell)],
                cwd=root, env=env, capture_output=True, timeout=15)
            private = json.loads((outputs / f'{tier}-shard-private.json').read_text())
            raw = json.loads((outputs / f'{tier}-piece-report.json').read_text())
            self.assertEqual(private['context']['configuration']['jobs'], 1)
            self.assertEqual(raw['configuration']['jobs'], 1)
            self.assertIs(private['context']['configuration']['fail_fast'], True)
            self.assertIs(raw['configuration']['fail_fast'], True)
            retained = os.environ.get('CF_UNIT_SHARD_PIPELINE_EVIDENCE')
            if retained:
                destination = Path(retained); destination.mkdir(mode=0o700)
                for name in (f'{tier}-shard-private.json', f'{tier}-piece-report.json'):
                    (destination / name).write_bytes((outputs / name).read_bytes())
                (destination / 'shell.sh').write_text(command)
                (destination / 'stdout').write_bytes(result.stdout); (destination / 'stderr').write_bytes(result.stderr)
                for path in (outputs / f'{tier}-shard-public').glob('*.json'):
                    (destination / path.name).write_bytes(path.read_bytes())
            self.assertEqual({key: raw[key] for key in private['context']}, private['context'],
                             'actual shell plan/runner context must be identical before publication')
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
            self.assertEqual(json.loads((outputs / f'{tier}-shard-public/assignment.json').read_text())['outcome'], 'passed')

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
