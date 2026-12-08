"""Unit/integration boundaries preserve coverage and original CI evidence."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from scripts import run_test_pieces as runner
from scripts import test_piece_catalog as catalog
from scripts import unit_ci_shards as shards


class TierRules(unittest.TestCase):
    def test_default_selection_excludes_integration_and_mixed_shards_refuse(self):
        pieces = [{'id': 'p' + str(i), 'tier': tier, 'selectors': ['test_fixture.Case.test_' + str(i)],
                   'timeout_seconds': 5, 'requires_engine': False}
                  for i, tier in enumerate(['unit'] * 4 + ['integration'] * 4)]
        document = {'schema_version': 1, 'pieces': pieces}
        self.assertEqual(catalog.select(document)['pieces'], pieces[:4])
        self.assertEqual(catalog.select(document, tier='integration')['pieces'], pieces[4:])
        with self.assertRaises(ValueError):
            shards.partition(pieces)
        for tier in ('unit', 'integration'):
            selected = catalog.select(document, tier=tier)['pieces']
            runner._validate(selected, 1, None)
            changed = copy.deepcopy(selected); changed[0]['requires_engine'] = True
            with self.assertRaises(ValueError):
                runner._validate(changed, 1, Path('/fake-engine'))

    def test_integration_receipts_cannot_be_substituted_for_units(self):
        source = {'commit': 'a' * 40, 'fingerprint': 'b' * 64}
        pieces = [{'id': 'p' + str(i), 'tier': 'integration',
                   'selectors': ['test_fixture.Case.test_' + str(i)],
                   'timeout_seconds': 5, 'requires_engine': False} for i in range(4)]
        receipts = []
        for shard, part in enumerate(shards.partition(pieces)):
            assignment = shards.assignment(pieces, shard, '3.13', '123', '1', source, 'c' * 64)
            self.assertEqual(assignment['format'], 'cf-integration-ci-shard-v1')
            self.assertTrue(assignment['run_id'].startswith('ci-integration-'))
            public = {'format': 'cf-test-piece-outcomes-v1', 'run_id': assignment['run_id'],
                'context_unchanged': True, 'source_unchanged': True, 'duration_seconds': .1,
                'outcome': 'passed', 'source': source,
                'python': {'executable': '/fixture/python', 'version': '3.13.fixture'},
                'configuration_sha256': 'd' * 64,
                'pieces': [{**{key: p[key] for key in ('id', 'tier', 'selectors')},
                    'outcome': 'passed', 'exit_code': 0, 'duration_seconds': .01, 'error_count': 0,
                    'tests': [{'id': p['selectors'][0], 'outcome': 'passed', 'duration_seconds': .01}]}
                    for p in part]}
            receipts.append(({**assignment, 'configuration_sha256': 'd' * 64,
                              'outcomes_sha256': shards.digest(public), 'outcome': 'passed'}, public))
        ids = {p['selectors'][0] for p in pieces}
        result = shards.verify_union(receipts, pieces, ids, '3.13', '123', '1', source, 'c' * 64)
        self.assertEqual(result['format'], 'cf-integration-shard-outcomes-v1')
        unit_pieces = [{**p, 'tier': 'unit'} for p in pieces]
        with self.assertRaises(ValueError):
            shards.verify_union(receipts, unit_pieces, ids, '3.13', '123', '1', source, 'c' * 64)
        changed = copy.deepcopy(receipts)
        changed[0][1]['pieces'][0]['tier'] = 'unit'
        changed[0][0]['outcomes_sha256'] = shards.digest(changed[0][1])
        with self.assertRaises(ValueError):
            shards.verify_union(changed, pieces, ids, '3.13', '123', '1', source, 'c' * 64)


class TierInventory(unittest.TestCase):
    def fixture(self, root, units):
        (root / 'test_fixture.py').write_text('''import os, unittest
class Pure(unittest.TestCase):
 def test_one(self): pass
 def test_new(self): pass
class Stateful(Pure): pass
class Engine(unittest.TestCase):
 def test_one(self): os.getenv('CF_PLAN_ENGINE')
''')
        (root / 'unit-tests.json').write_text(json.dumps({'schema_version': 1, 'tests': units}))

    def test_unreviewed_methods_and_inherited_ids_default_to_integration(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.fixture(root, ['test_fixture.Pure.test_one'])
            index = catalog.index_tests(root)
            self.assertEqual(index['test_fixture.Pure.test_one']['tier'], 'unit')
            for test in ('test_fixture.Pure.test_new', 'test_fixture.Stateful.test_one',
                         'test_fixture.Stateful.test_new'):
                self.assertEqual(index[test]['tier'], 'integration')
            self.assertEqual(index['test_fixture.Engine.test_one']['tier'], 'component')
            document = {'schema_version': 1, 'pieces': [
                {'id': 'mixed', 'tier': 'unit', 'selectors': ['test_fixture.Pure'],
                 'timeout_seconds': 5, 'requires_engine': False}]}
            with self.assertRaisesRegex(catalog.CatalogError, 'belongs to integration'):
                catalog.validate(document, index)

    def test_stale_duplicate_and_engine_inventory_entries_refuse(self):
        for units in (['test_fixture.Missing.test_one'], ['test_fixture.Engine.test_one'],
                      ['test_fixture.Pure.test_one'] * 2):
            with self.subTest(units=units), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary); self.fixture(root, units)
                with self.assertRaises(catalog.CatalogError):
                    catalog.index_tests(root)

    def test_repository_integration_coverage_keeps_the_expensive_scenarios(self):
        checked, index = catalog.load_with_index()
        units = shards.expected_tests(catalog.select(checked)['pieces'], index)
        integration = shards.expected_tests(catalog.select(checked, tier='integration')['pieces'], index)
        self.assertFalse(units.intersection(integration))
        self.assertEqual(units | integration,
                         {test for test, value in index.items() if not value['requires_engine']
                          and value['tier'] != 'e2e'})
        # Protect real workflow boundaries without forcing all field-level
        # checks in these modules to keep an infrastructure fixture forever.
        for test in (
                'test_selected_revised_accepted.RevisedAccepted.test_fresh_transport_and_reopened_real_ledger_read_exact_same_committed_history',
                'test_selected_revised_accepted.RevisedAccepted.test_invalid_validator_result_clears_cached_proof_without_new_session',
                'test_selected_assessment_input_binding.InputBinding.test_rehashed_two_actual_files_fresh_transport_refuses_unchanged_canonical_history',
                'test_selected_projection_association.ProjectionAssociation.test_original_initial_projection_and_both_real_observers_keep_all_full_projection_checks',
                'test_selected_projection_association.ProjectionAssociation.test_changed_actual_configuration_still_hits_original_projection_guard'):
            self.assertIn(test, integration)
        rules = {test for test in index if test.startswith('test_selected_semantic_rules.')}
        self.assertTrue(rules)
        self.assertLessEqual(rules, units)
