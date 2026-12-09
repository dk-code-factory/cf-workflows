"""Tiny source/catalog/matrix fixtures plan references without test execution."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from scripts import plan_acceptance_pieces as planner, run_test_pieces as runner

FIRST = 'test_fixture.Unit.test_first'
EXTRA = 'test_fixture.Unit.test_supplemental'
COMPONENT = 'test_fixture.Component.test_component'
E2E = 'test_fixture.Full.test_e2e'


def piece(name, tier, selector, engine=False):
    return {'id': name, 'tier': tier, 'selectors': [selector],
            'timeout_seconds': 7, 'requires_engine': engine}


class AcceptancePiecePlan(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.temp)
        self.tests_root = self.root / 'tests'
        self.tests_root.mkdir()
        self.marker = self.root / 'test-module-imported'
        (self.tests_root / 'test_fixture.py').write_text(
            f'from pathlib import Path\nPath({str(self.marker)!r}).touch()\n'
            'import os, unittest\n'
            'class Unit(unittest.TestCase):\n'
            ' def test_first(self): raise AssertionError("must not execute")\n'
            ' def test_supplemental(self): raise AssertionError("must not execute")\n'
            'class Other(unittest.TestCase):\n def test_other(self): pass\n'
            'class Component(unittest.TestCase):\n'
            ' def test_component(self): os.environ.get("CF_PLAN_ENGINE")\n'
            'class Full(unittest.TestCase):\n'
            ' def test_e2e(self): os.environ.get("CF_AGENT_WORKFLOW")\n')
        self.document = {'schema_version': 1, 'pieces': [
            piece('other', 'unit', 'test_fixture.Other'),
            piece('unit', 'unit', 'test_fixture.Unit'),
            piece('component', 'component', 'test_fixture.Component', True),
            piece('full', 'e2e', 'test_fixture.Full', True)]}
        self.index = planner.catalog.index_tests(self.tests_root)
        self.matrix = {'rows': [{'skill': 'sample', 'direct': [FIRST], 'composed': [FIRST], 'recovery': [FIRST]}],
                       'defects': [], 'configuration_admission': []}

    def plan(self, refs=(FIRST,), **kwargs):
        return planner.build_plan(self.document, self.index, refs, **kwargs)


    def test_nonunit_references_require_both_optin_and_executable(self):
        executable = self.root / 'engine'
        executable.write_text('not executed')
        executable.chmod(0o600)
        with self.assertRaisesRegex(planner.PlanError, 'executable file'):
            self.plan([COMPONENT], allow_components=True, engine=executable)
        executable.chmod(0o700)
        selected = self.plan([COMPONENT], allow_components=True, engine=executable)
        self.assertEqual(selected['pieces'], [self.document['pieces'][2]])
        runner._validate(selected['pieces'], 1, executable)


    def test_cli_emits_only_runner_plan_json_without_importing_test_sources(self):
        catalog_path = self.root / 'catalog.json'
        matrix_path = self.root / 'matrix.json'
        catalog_path.write_text(json.dumps(self.document))
        matrix_path.write_text(json.dumps(self.matrix))
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            result = planner.main(['--root', str(self.root), '--catalog', str(catalog_path),
                                   '--matrix', str(matrix_path)])
        self.assertEqual(result, 0)
        self.assertEqual(json.loads(output.getvalue()), self.plan())
        self.assertFalse(self.marker.exists())


    def test_invalid_matrix_structure_is_a_bounded_cli_failure(self):
        path = self.root / 'matrix.json'
        path.write_text('{}')
        catalog_path = self.root / 'catalog.json'
        catalog_path.write_text(json.dumps(self.document))
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            result = planner.main(['--root', str(self.root), '--catalog', str(catalog_path), '--matrix', str(path)])
        self.assertEqual(result, 2)
        self.assertIn('rejected: invalid acceptance reference structure', errors.getvalue())


class CurrentAcceptanceCatalog(unittest.TestCase):
    def test_current_matrix_plans_units_and_integrations_and_retains_runtime_obligations(self):
        # Real CI integration: AST-index the complete source without importing tests.
        root = Path(__file__).resolve().parents[2]
        document = json.loads((root / 'tests/pieces.json').read_text())
        matrix = json.loads((root / 'baselines/acceptance-matrix.json').read_text())
        index = planner.catalog.index_tests(root / 'tests')
        plan = planner.build_plan(document, index, planner.matrix_references(matrix))
        self.assertTrue(plan['pieces'])
        self.assertTrue(all(p['tier'] in ('unit', 'integration') and not p['requires_engine']
                            for p in plan['pieces']))
        # Runtime requirements remain machine-readable without entering unit CI.
        obligations = json.loads((root / 'baselines/runtime-acceptance-components.json').read_text())
        self.assertEqual(set(obligations), {'schema_version', 'kind', 'required', 'rows'})
        self.assertEqual(obligations['schema_version'], 1)
        self.assertEqual(obligations['kind'], 'required_runtime_acceptance_components')
        self.assertIs(obligations['required'], True)
        self.assertTrue(obligations['rows'])
        rows = {row['skill']: row for row in matrix['rows']}
        self.assertEqual(len(obligations['rows']), len({r['skill'] for r in obligations['rows']}))
        prefixes = ('test_installed_decisions_engine_runtime.InstalledDecisionsEngine.',
                    'test_installed_prose_engine_runtime.InstalledProseEngine.',
                    'test_installed_splitting_engine_runtime.InstalledSplittingEngine.',
                    'test_installed_splitting_rewrite_engine_runtime.InstalledSplittingRewriteEngine.',
                    'test_installed_manual_split_engine_runtime.InstalledManualSplitEngine.')
        required_runtime = {reference for reference in index if reference.startswith(prefixes)}
        for aspect in ('direct', 'recovery'):
            self.assertEqual({reference for row in obligations['rows'] for reference in row[aspect]},
                             required_runtime, 'separate runtime obligation missing or invented')
        for row in obligations['rows']:
            self.assertEqual(set(row), {'skill', 'direct', 'recovery'})
            self.assertIn(row['skill'], rows)
            for aspect in ('direct', 'recovery'):
                self.assertTrue(row[aspect])
                for reference in row[aspect]:
                    self.assertIn(reference, index)
                    owners = [p for p in document['pieces'] if any(
                        reference == selector.removeprefix('tests.') or
                        reference.startswith(selector.removeprefix('tests.') + '.')
                        for selector in p['selectors'])]
                    self.assertEqual(len(owners), 1, reference)
                    self.assertEqual(owners[0]['tier'], 'e2e', reference)
                    self.assertTrue(owners[0]['requires_engine'], reference)
                    self.assertNotIn(reference, planner.matrix_references(matrix))
                    self.assertIn(reference, rows[row['skill']]['remaining'])


if __name__ == '__main__':
    unittest.main()
