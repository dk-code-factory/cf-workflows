"""Real source/catalog discovery and independent import-only unittest traversal.

Catalog schema, selector and source-AST rule permutations live in
test_piece_catalog_rules over explicit in-memory source/index values.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts import test_piece_catalog as catalog


def piece(name='sample', tier='unit', selectors=None, **changes):
    return {'id': name, 'tier': tier, 'selectors': ['test_sample.Case'] if selectors is None else selectors,
            'timeout_seconds': 30, 'requires_engine': False, **changes}


def document(*pieces):
    return {'schema_version': 1, 'pieces': list(pieces)}


class Catalog(unittest.TestCase):

    def test_default_unittest_filename_pattern_and_package_layout(self):
        source = 'import unittest\nclass Case(unittest.TestCase):\n def test_one(self): pass\n'
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'testextra.py').write_text(source)
            (root / 'test_extra.py').write_text(source)
            (root / 'spec.py').write_text(source)
            nested = root / 'nested'
            nested.mkdir()
            (nested / '__init__.py').write_text('')
            (nested / 'testnested.py').write_text(source)
            self.assertEqual(set(catalog.index_tests(root)), {'testextra.Case.test_one',
                             'test_extra.Case.test_one', 'nested.testnested.Case.test_one'})
            (nested / '__init__.py').unlink()
            with self.assertRaisesRegex(catalog.CatalogError, 'unsupported test layout'):
                catalog.index_tests(root)

    def test_source_index_includes_inherited_tests_without_importing_modules(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            marker = root / 'module-was-imported'
            (root / 'test_base.py').write_text(
                f'from pathlib import Path\nPath({str(marker)!r}).touch()\nimport unittest\n'
                'class Base(unittest.TestCase):\n def test_base(self): pass\n')
            (root / 'test_child.py').write_text(
                'from test_base import Base as Parent\n'
                'class Child(Parent):\n def test_child(self): pass\n')
            found = catalog.index_tests(root)
            self.assertEqual(set(found), {'test_base.Base.test_base', 'test_child.Child.test_base',
                                         'test_child.Child.test_child'})
            self.assertFalse(marker.exists())


    def test_committed_catalog_covers_current_sources_without_loading_tests(self):
        checked = catalog.load()
        unit = catalog.select(checked)
        self.assertTrue(unit['pieces'])
        self.assertTrue(all(p['tier'] == 'unit' and not p['requires_engine'] for p in unit['pieces']))
        package_pieces = [p for p in catalog.select(checked, tier='unit')['pieces']
                          if any(s.startswith('test_package.PackageBuild.') for s in p['selectors'])]
        self.assertTrue(package_pieces)
        for package_piece in package_pieces:
            self.assertEqual(len(package_piece['selectors']), 1)
            self.assertEqual(package_piece['timeout_seconds'], 30)
            self.assertFalse(package_piece['requires_engine'])
            self.assertNotIn('test_pinned_unreleased_toolchain', package_piece['selectors'][0])
            self.assertEqual(catalog.select(checked, ids=[package_piece['id']])['pieces'], [package_piece])
        self.assertFalse(any('EngineIntegration' in s for p in unit['pieces'] for s in p['selectors']))
        deferred = {'assessment-engine-engine-fixtures', 'configuration-engine-engine-fixtures',
                    'review-skill-installation-review-fixtures', 'skill-installation-specialization-component'}
        self.assertTrue(all(p['tier'] == 'e2e' for p in checked['pieces'] if p['id'] in deferred))
        indexed = catalog.index_tests(catalog.ROOT / 'tests')
        for case in ('test_installed_configuration_engine.InstalledConfigurationEngine',
                     'test_installed_semantic_engine.InstalledSemanticEngine'):
            for method in ('test_both_hosts_complete_reopen_and_restart_without_another_provider_turn',
                           'test_assertion_cleanup_stops_cold_started_replacement_after_tracked_process_exits'):
                self.assertNotIn(case + '.' + method, indexed)
        source_checks = [test for test in indexed if test in catalog.SOURCE_ONLY or test.rsplit('.', 1)[0] in catalog.SOURCE_ONLY]
        self.assertTrue(source_checks)
        self.assertTrue(all(indexed[test]['tier'] == 'e2e' and not indexed[test]['requires_engine'] for test in source_checks))
        for entry in checked['pieces']:
            if entry['id'] in ('dk-pr-fix-persistent-state-e2e', 'validator-binding-engine-vocabulary'):
                self.assertFalse(entry['requires_engine'])

    def test_cli_json_is_only_a_plan_and_unknown_piece_fails(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            scripts = root / 'scripts'; scripts.mkdir()
            tests = root / 'tests'; tests.mkdir()
            # The CLI derives its source root from __file__; --catalog selects
            # only the catalog. Copy the exact entry point beside a tiny source
            # tree so both real child processes validate that tree.
            script = scripts / 'test_piece_catalog.py'
            script.write_bytes((catalog.ROOT / 'scripts/test_piece_catalog.py').read_bytes())
            (tests / 'test_sample.py').write_text(
                "raise AssertionError('planning must not import tests')\n"
                'import unittest\nclass Case(unittest.TestCase):\n'
                " def test_one(self): raise AssertionError('planning must not run tests')\n")
            (tests / 'unit-tests.json').write_text(json.dumps(
                {'schema_version': 1, 'tests': ['test_sample.Case.test_one']}))
            target = root / 'cli-pieces.json'
            selected = piece(name='package-descriptor')
            target.write_text(json.dumps(document(selected)))
            command = [sys.executable, '-B', str(script), '--catalog', str(target)]
            good = subprocess.run(command + ['--piece', 'package-descriptor', '--json'],
                                  capture_output=True, text=True, timeout=10)
            self.assertEqual(good.returncode, 0, good.stderr)
            plan = json.loads(good.stdout)
            self.assertEqual(plan, {'schema_version': 1, 'pieces': [selected]})
            self.assertNotIn('results', plan)
            bad = subprocess.run(command + ['--piece', 'does-not-exist', '--json'],
                                 capture_output=True, text=True, timeout=10)
            self.assertEqual(bad.returncode, 2)
            self.assertIn('unknown piece', bad.stderr)

    def test_indexed_load_rechecks_sources_and_preserves_coverage_failures(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            tests = root / 'tests'; tests.mkdir()
            source = tests / 'test_sample.py'
            source.write_text('import os, unittest\nclass Case(unittest.TestCase):\n'
                              ' def test_one(self): pass\n')
            target = root / 'pieces.json'
            target.write_text(json.dumps(document(piece())))
            checked, index = catalog.load_with_index(target, root=root)
            self.assertEqual(checked, document(piece()))
            self.assertEqual(set(index), {'test_sample.Case.test_one'})
            self.assertEqual(catalog.load(target, root=root), checked)
            # A later call must inspect changed requirements and new methods.
            source.write_text(source.read_text().replace('pass', "os.getenv('CF_PLAN_ENGINE')"))
            with self.assertRaisesRegex(catalog.CatalogError, 'belongs to component'):
                catalog.load_with_index(target, root=root)
            target.write_text(json.dumps(document(piece(tier='component', requires_engine=True))))
            self.assertEqual(catalog.load_with_index(target, root=root)[1]
                             ['test_sample.Case.test_one']['tier'], 'component')
            source.write_text(source.read_text() + ' def test_added(self): pass\n')
            target.write_text(json.dumps(document(piece(tier='component', requires_engine=True,
                                                       selectors=['test_sample.Case.test_one']))))
            with self.assertRaisesRegex(catalog.CatalogError, 'unassigned tests'):
                catalog.load_with_index(target, root=root)

    def test_bad_json_and_missing_catalog_are_catalog_errors(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / 'catalog.json'
            with self.assertRaises(catalog.CatalogError):
                catalog.load(target)
            target.write_text('{bad json')
            with self.assertRaises(catalog.CatalogError):
                catalog.load(target)


class DiscoveryOracle(unittest.TestCase):
    """Import-only oracle: 20s real discovery + 2s control inside a 30s piece.

    Python 3.11 CI exceeded the former nested 10s limit. The parent piece stays
    at 30s; this corrects the child budget and does not claim a speedup.
    """

    def _discovered_ids(self, root, *, timeout):
        discover = '''import json, sys, unittest
from pathlib import Path
loader = unittest.TestLoader()
if Path('tests/unit').is_dir():
    from scripts import test_suite
    suite = unittest.TestSuite([test_suite.discover('tests/unit'), test_suite.discover('tests/integration')])
else:
    suite = loader.discover('tests')
if loader.errors:
    raise RuntimeError('\\n'.join(loader.errors))
def ids(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from ids(item)
        else:
            yield item.id().removeprefix('tests.')
Path(sys.argv[1]).write_text(json.dumps(sorted(set(ids(suite)))))
'''
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / 'discovered-ids.json'
            private_home = Path(temp) / 'home'
            private_home.mkdir()
            environment = {key: value for key, value in os.environ.items()
                           if key != 'CF_AGENT_WORKFLOW' and not (key.startswith('CF_') and key.endswith('_ENGINE'))}
            environment.update(HOME=str(private_home), TMPDIR=temp, PYTHONDONTWRITEBYTECODE='1')
            result = subprocess.run([sys.executable, '-B', '-c', discover, str(target)],
                                    cwd=root, env=environment, capture_output=True, text=True, timeout=timeout)
            self.assertEqual(result.returncode, 0, result.stderr)
            return set(json.loads(target.read_text()))

    def _assert_matching_ids(self, indexed, discovered):
        self.assertEqual(sorted(discovered - indexed), [], 'unittest IDs missing from the static index')
        self.assertEqual(sorted(indexed - discovered), [], 'static IDs absent from unittest discovery')

    def test_static_index_matches_unique_unittest_discovery_ids(self):
        # Runtime-generated IDs must be observed independently, not inferred from
        # the static index. Neither the fixture nor repository cases may run.
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            tests = root / 'tests'
            tests.mkdir()
            (tests / 'test_oracle_fixture.py').write_text('''import unittest
class Case(unittest.TestCase):
    def test_static(self): raise AssertionError('discovery must not run cases')
def never_run(self): raise AssertionError('discovery must not run cases')
Generated = type('Generated', (unittest.TestCase,),
                 {'__module__': __name__, 'test_runtime': never_run})
''')
            indexed = set(catalog.index_tests(tests))
            discovered = self._discovered_ids(root, timeout=2)
            self.assertEqual(discovered - indexed, {'test_oracle_fixture.Generated.test_runtime'})
            with self.assertRaisesRegex(AssertionError, 'unittest IDs missing from the static index'):
                self._assert_matching_ids(indexed, discovered)

        discovered = self._discovered_ids(catalog.ROOT, timeout=20)
        indexed = set(catalog.index_tests(catalog.ROOT / 'tests'))
        self._assert_matching_ids(indexed, discovered)


if __name__ == '__main__':
    unittest.main()
