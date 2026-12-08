"""CI shard partition, closed receipt and diagnostic rules over literal values."""
import copy
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from scripts import unit_ci_shards as unit

SOURCE_BYTES = b'original pinned proc fixture source\n'
SOURCE_SHA = hashlib.sha256(SOURCE_BYTES).hexdigest()
RUN_ID = 'ci-123-1-py313-shard0'


def observation():
    return {'format': 'cf-main-proc-cleanup-diagnostic-v1',
        'selector': 'test_main_fixture_reports.MainCleanup.test_unrelated_process_exits_after_proc_stat_open_without_aborting_normal_stop',
        'run_id': RUN_ID, 'source_sha256': SOURCE_SHA, 'ownership_before': 'exact',
        'procfd_observed': True, 'victim_reaped': True, 'stop_outcome': 'failed',
        'receipt_status': 'present', 'error_categories': ['errno_3'],
        'stages': ['shutdown_ok', 'term', 'kill'], 'survivors': 'none', 'owner_receipt_match': True}


def context():
    return {'source': {'commit': 'a' * 40, 'fingerprint': 'b' * 64},
            'run_id': RUN_ID, 'shard': 0, 'shard_plan_sha256': 'c' * 64}


def public(item):
    return {'source': copy.deepcopy(item['source']), 'run_id': RUN_ID, 'outcome': 'failed',
            'pieces': [{'tests': [{'id': observation()['selector'], 'outcome': 'failed'}]}]}


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            self.enterContext(patch(target, side_effect=AssertionError('CI shard rule attempted I/O: ' + target)))


class PartitionRules(RuleCase):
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


class DiagnosticRules(RuleCase):
    def ports(self, values):
        def read(path, *, published=False):
            return json.dumps(values[Path(path)]).encode()
        def source(path):
            if path != unit.ROOT / unit.PROC_SOURCE:
                raise AssertionError('unconfigured source read: ' + str(path))
            return SOURCE_BYTES
        self.enterContext(patch.object(unit, '_proc_bytes', side_effect=read))
        self.enterContext(patch.object(Path, 'read_bytes', source))

    def test_optional_proc_diagnostic_has_closed_finite_schema(self):
        value = observation()
        self.assertEqual(unit.proc_diagnostic(value, RUN_ID, SOURCE_SHA), value)
        for field, bad in [('selector', 'foreign'), ('run_id', 'foreign'), ('source_sha256', 'f' * 64),
            ('ownership_before', 'arbitrary-secret'), ('error_categories', ['private /workspace/token']),
            ('stages', ['unbounded']), ('victim_reaped', 1), ('extra', 'private'),
            ('error_categories', ['errno_3', 'errno_3']), ('stages', ['term', 'term']),
            ('procfd_observed', None), ('owner_receipt_match', 1)]:
            changed = copy.deepcopy(value)
            changed[field] = bad
            with self.subTest(field=field, bad=bad), self.assertRaises(ValueError):
                unit.proc_diagnostic(changed, RUN_ID, SOURCE_SHA)
        for ownership in ('exact', 'absent', 'changed', 'unavailable'):
            self.assertEqual(unit.proc_diagnostic({**value, 'ownership_before': ownership}, RUN_ID, SOURCE_SHA)
                             ['ownership_before'], ownership)

    def test_diagnostic_readback_binds_original_shard_source_and_test_identity(self):
        path = Path('/virtual/public.json')
        item = context()
        pieces = [{'selectors': ['test_main_fixture_reports.MainCleanup']}]
        result = public(item)
        value = {'format': 'cf-unit-proc-cleanup-evidence-v1', 'context': copy.deepcopy(item), 'observation': observation()}
        self.ports({path: value})
        unit.verify_proc_diagnostic(path, item, pieces, result)
        self.assertEqual(result['outcome'], 'failed')
        for injury in ('source', 'run_id', 'shard', 'plan', 'foreign_piece', 'skip'):
            changed = copy.deepcopy(item)
            selection, outcomes = copy.deepcopy(pieces), copy.deepcopy(result)
            if injury == 'source': changed['source']['fingerprint'] = 'd' * 64
            elif injury == 'run_id': changed['run_id'] = 'foreign'
            elif injury == 'shard': changed['shard'] = 1
            elif injury == 'plan': changed['shard_plan_sha256'] = 'd' * 64
            elif injury == 'foreign_piece': selection = [{'selectors': ['test_other.Case']}]
            else: outcomes['pieces'][0]['tests'][0]['outcome'] = 'skipped'
            with self.subTest(injury=injury), self.assertRaises(ValueError):
                unit.verify_proc_diagnostic(path, changed, selection, outcomes)
        for mutate in (lambda v: v.update(extra=True), lambda v: v.update(format='foreign'),
                       lambda v: v['observation'].update(source_sha256='0' * 64)):
            changed = copy.deepcopy(value)
            mutate(changed)
            with patch.object(unit, '_proc_bytes', return_value=json.dumps(changed).encode()), self.assertRaises(ValueError):
                unit.verify_proc_diagnostic(path, item, pieces, result)

    def test_only_the_original_executed_diagnostic_owner_is_retainable(self):
        path = Path('/virtual/original.json')
        item = context()
        pieces, result = [{'selectors': ['test_main_fixture_reports.MainCleanup']}], public(item)
        self.ports({path: observation()})
        self.assertEqual(unit.retain_proc_diagnostic(path, pieces, result, RUN_ID)[0], observation())
        for outcomes in ('skipped', 'not_run', 'running'):
            changed = copy.deepcopy(result)
            changed['pieces'][0]['tests'][0]['outcome'] = outcomes
            with self.assertRaisesRegex(ValueError, 'did not execute'):
                unit.retain_proc_diagnostic(path, pieces, changed, RUN_ID)
        with self.assertRaisesRegex(ValueError, 'foreign'):
            unit.retain_proc_diagnostic(path, [{'selectors': ['test_other.Case']}], result, RUN_ID)

    def test_publication_keeps_failed_outcomes_and_writes_only_the_bound_finite_record(self):
        path, target = Path('/virtual/original.json'), Path('/virtual/published.json')
        item = context()
        pieces, result = [{'selectors': ['test_main_fixture_reports.MainCleanup']}], public(item)
        self.ports({path: observation()})
        before = copy.deepcopy(result)
        with patch.object(unit.os.path, 'lexists', side_effect=lambda actual: actual == path), \
             patch.object(unit, 'write') as write:
            unit.publish_proc_diagnostic(path, target, item, pieces, result)
            write.assert_called_once_with(target, {'format': 'cf-unit-proc-cleanup-evidence-v1',
                                                   'context': item, 'observation': observation()})
            write.reset_mock()
            for changes in ({'run_id': 'foreign'}, {'source': {'commit': 'foreign'}}):
                with self.assertRaisesRegex(ValueError, 'context differs'):
                    unit.publish_proc_diagnostic(path, target, item, pieces, {**result, **changes})
                write.assert_not_called()
            unit.publish_proc_diagnostic(None, target, item, pieces, result)
            write.assert_not_called()
        self.assertEqual(result, before)


class ReceiptValueRules(RuleCase):
    def test_public_piece_durations_are_finite_nonnegative_numbers_with_complete_results(self):
        piece = {'id': 'p0', 'tier': 'unit', 'selectors': ['test_finite.Case.test_0'],
                 'timeout_seconds': 30, 'requires_engine': False}
        test = {'id': piece['selectors'][0], 'outcome': 'passed', 'duration_seconds': 0.01}
        row = {**{key: piece[key] for key in ('id', 'tier', 'selectors')}, 'outcome': 'passed', 'exit_code': 0,
               'duration_seconds': 0.02, 'error_count': 0, 'tests': [test]}
        value = {'format': 'cf-test-piece-outcomes-v1', 'run_id': 'ci-run', 'context_unchanged': True,
                 'source_unchanged': True, 'duration_seconds': 0.03, 'outcome': 'passed',
                 'source': {'commit': 'a' * 40, 'fingerprint': 'b' * 64},
                 'python': {'executable': '/virtual/python', 'version': '3.13.fixture'},
                 'configuration_sha256': 'c' * 64, 'pieces': [row]}
        unit.check_piece_results(value, [piece], {test['id']})
        for location in ('shard', 'piece', 'test'):
            for bad in (True, -1, float('nan'), float('inf'), None):
                changed = copy.deepcopy(value)
                target = changed if location == 'shard' else changed['pieces'][0] if location == 'piece' else changed['pieces'][0]['tests'][0]
                target['duration_seconds'] = bad
                with self.subTest(location=location, bad=bad), self.assertRaises(ValueError):
                    unit.check_piece_results(changed, [piece], {test['id']})

    def test_assignment_uses_exact_ci_coordinates_and_owned_diagnostic_selection(self):
        pieces = PartitionRules.pieces(4)
        source = {'commit': 'a' * 40, 'fingerprint': 'b' * 64}
        for tier in ('unit', 'integration'):
            selected = [{**piece, 'tier': tier} for piece in pieces]
            assignment = unit.assignment(selected, 0, '3.13', '123', '1', source, 'c' * 64)
            self.assertEqual(assignment['format'], f'cf-{tier}-ci-shard-v1')
            self.assertEqual(assignment['shard_plan_sha256'], unit.digest(unit.partition(selected)[0]))
        for shard, minor, run, attempt in ((True, '3.13', '123', '1'), (4, '3.13', '123', '1'),
                                           (0, '3.14', '123', '1'), (0, '3.13', '0', '1'), (0, '3.13', '123', '0')):
            with self.subTest(shard=shard, minor=minor, run=run, attempt=attempt), self.assertRaises(ValueError):
                unit.assignment(pieces, shard, minor, run, attempt, source, 'c' * 64)
        owner = unit.DIAGNOSTIC.rsplit('.', 1)[0]
        self.assertTrue(unit.owns_diagnostic([{'selectors': [owner]}]))
        self.assertFalse(unit.owns_diagnostic([{'selectors': [owner + 'Extra']}]))


if __name__ == '__main__':
    unittest.main()
