"""Acceptance piece ownership and selection over literal catalog/index/matrix values."""
import copy
from pathlib import Path
import unittest
from unittest.mock import patch

from scripts import plan_acceptance_pieces as planner, run_test_pieces as runner

FIRST = 'test_fixture.Unit.test_first'
EXTRA = 'test_fixture.Unit.test_supplemental'
COMPONENT = 'test_fixture.Component.test_component'
E2E = 'test_fixture.Full.test_e2e'


def piece(name, tier, selector, engine=False):
    return {'id': name, 'tier': tier, 'selectors': [selector],
            'timeout_seconds': 7, 'requires_engine': engine}


class AcceptancePlanRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('acceptance plan rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        self.document = {'schema_version': 1, 'pieces': [
            piece('other', 'unit', 'test_fixture.Other'),
            piece('unit', 'unit', 'test_fixture.Unit'),
            piece('component', 'component', 'test_fixture.Component', True),
            piece('full', 'e2e', 'test_fixture.Full', True)]}
        self.index = {FIRST: {'tier': 'unit', 'requires_engine': False},
                      EXTRA: {'tier': 'unit', 'requires_engine': False},
                      'test_fixture.Other.test_other': {'tier': 'unit', 'requires_engine': False},
                      COMPONENT: {'tier': 'component', 'requires_engine': True},
                      E2E: {'tier': 'e2e', 'requires_engine': True}}
        self.matrix = {'rows': [{'skill': 'sample', 'direct': [FIRST], 'composed': [FIRST], 'recovery': [FIRST]}],
                       'defects': [], 'configuration_admission': []}

    def plan(self, refs=(FIRST,), **kwargs):
        return planner.build_plan(self.document, self.index, refs, **kwargs)

    def test_reference_extraction_deduplicates_owners_without_borrowing_other_methods(self):
        refs = planner.matrix_references(self.matrix)
        self.assertEqual(refs, {FIRST: [('sample', 'direct'), ('sample', 'composed'), ('sample', 'recovery')]})
        self.assertEqual(self.plan(refs)['pieces'], [self.document['pieces'][1]])

    def test_selected_class_group_preserves_all_five_fields_and_supplemental_methods(self):
        plan = self.plan()
        self.assertEqual(plan, {'schema_version': 1, 'pieces': [self.document['pieces'][1]]})
        self.assertEqual(set(plan['pieces'][0]), planner.catalog.FIELDS)
        self.assertEqual({name for name in self.index if name.startswith('test_fixture.Unit.')}, {FIRST, EXTRA})
        runner._validate(plan['pieces'], 1, None)  # Plan contract only; never launches workers.
        plan['pieces'][0]['selectors'].append('mutated output')
        self.assertEqual(self.document['pieces'][1]['selectors'], ['test_fixture.Unit'])

    def test_catalog_order_is_stable_when_reference_order_changes(self):
        refs = [FIRST, 'test_fixture.Other.test_other']
        self.assertEqual(self.plan(refs), self.plan(list(reversed(refs))))
        self.assertEqual([p['id'] for p in self.plan(refs)['pieces']], ['other', 'unit'])

    def test_prefixed_and_multiple_method_selectors_keep_exact_owners(self):
        self.document['pieces'][1]['selectors'] = ['tests.' + EXTRA, FIRST]
        # The neighboring class must not become an owner through a partial
        # prefix, and either method must retain the complete owning piece.
        for refs in ([FIRST], [EXTRA], [EXTRA, FIRST], [FIRST, EXTRA]):
            with self.subTest(refs=refs):
                self.assertEqual(self.plan(refs)['pieces'], [self.document['pieces'][1]])
        self.assertEqual(self.plan(['test_fixture.Other.test_other'])['pieces'],
                         [self.document['pieces'][0]])

    def test_every_reference_must_be_a_real_indexed_method(self):
        for refs in ([], [FIRST, FIRST], ['test_fixture.Unit'], ['test_fixture.Unit.test_absent'],
                     ['test_fixture.*'], [None]):
            with self.subTest(refs=refs), self.assertRaises(planner.PlanError):
                self.plan(refs)

    def test_full_catalog_completeness_is_checked_before_selection(self):
        for document in ({**self.document, 'pieces': self.document['pieces'][1:]},
                         {**self.document, 'pieces': self.document['pieces'] * 2}):
            with self.subTest(document=document), self.assertRaises(planner.catalog.CatalogError):
                planner.build_plan(document, self.index, [FIRST])
        document = copy.deepcopy(self.document)
        document['pieces'][2]['tier'] = 'unit'
        with self.assertRaises(planner.catalog.CatalogError):
            planner.build_plan(document, self.index, [FIRST])

    def test_nonunit_references_require_both_optin_and_executable(self):
        with self.assertRaisesRegex(planner.PlanError, 'component acceptance references'):
            self.plan([COMPONENT])
        with self.assertRaisesRegex(planner.PlanError, 'requires an explicit engine'):
            self.plan([COMPONENT], allow_components=True)
        executable = Path('/virtual/engine')
        for is_file, executable_bit in ((False, True), (True, False)):
            with patch.object(Path, 'is_file', return_value=is_file), \
                 patch.object(planner.os, 'access', return_value=executable_bit), \
                 self.subTest(is_file=is_file, executable_bit=executable_bit), \
                 self.assertRaisesRegex(planner.PlanError, 'executable file'):
                self.plan([COMPONENT], allow_components=True, engine=executable)
        with patch.object(Path, 'is_file', return_value=True), patch.object(planner.os, 'access', return_value=True):
            selected = self.plan([COMPONENT], allow_components=True, engine=executable)
        self.assertEqual(selected['pieces'], [self.document['pieces'][2]])
        with self.assertRaisesRegex(planner.PlanError, 'requires --allow-components'):
            self.plan(engine=executable)

    def test_e2e_is_refused_even_with_component_optin_and_engine(self):
        for options in ({}, {'allow_components': True, 'engine': Path('/virtual/engine')}):
            with patch.object(Path, 'is_file', return_value=True), patch.object(planner.os, 'access', return_value=True), \
                 self.subTest(options=options), self.assertRaisesRegex(planner.PlanError, 'E2E.*deferred'):
                self.plan([E2E], **options)

    def test_allow_components_requires_a_boolean_without_coercion(self):
        for option in (None, 0, 1, 'true', []):
            with self.subTest(option=option), self.assertRaisesRegex(planner.PlanError, 'must be boolean'):
                self.plan(allow_components=option)
        self.assertTrue(self.plan(allow_components=False)['pieces'])

    def test_invalid_matrix_structure_is_rejected_before_planning(self):
        for value in ({}, {'rows': [{'skill': 'sample'}]}, {'rows': None}):
            with self.subTest(value=value), self.assertRaisesRegex(planner.PlanError, 'invalid acceptance reference structure'):
                planner.matrix_references(value)
        self.assertEqual(set(planner.matrix_references(self.matrix)), {FIRST})

    def test_catalog_validation_preserves_real_integration_owners_and_exact_selection(self):
        self.document['pieces'][1]['tier'] = 'integration'
        self.index[FIRST]['tier'] = self.index[EXTRA]['tier'] = 'integration'
        selected = self.plan()
        self.assertEqual(selected['pieces'], [self.document['pieces'][1]])
        self.assertEqual(selected['pieces'][0]['tier'], 'integration')
        selected['pieces'][0]['timeout_seconds'] = 999
        self.assertEqual(self.document['pieces'][1]['timeout_seconds'], 7)


if __name__ == '__main__':
    unittest.main()
