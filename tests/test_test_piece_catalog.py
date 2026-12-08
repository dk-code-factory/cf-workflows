"""Verify import-free planning and compare its IDs with discovery independently."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import test_piece_catalog as catalog


def piece(name='sample', tier='unit', selectors=None, **changes):
    return {'id': name, 'tier': tier, 'selectors': ['test_sample.Case'] if selectors is None else selectors,
            'timeout_seconds': 30, 'requires_engine': False, **changes}


def document(*pieces):
    return {'schema_version': 1, 'pieces': list(pieces)}


class Catalog(unittest.TestCase):
    def test_class_and_base_names_cannot_be_statically_rebound(self):
        prefix = '''import os, unittest
class Base(unittest.TestCase):
 def test_one(self): os.getenv('CF_PLAN_ENGINE')
class Child(Base): pass
'''
        suffixes = ('class Base(unittest.TestCase):\n def test_one(self): pass',
                    'Base = replacement', 'def Base(): pass', 'del Base',
                    'from other import Base', 'import other as Base',
                    'if condition:\n Base = replacement', 'for Base in (): pass',
                    'unittest = replacement')
        for suffix in suffixes:
            with self.subTest(suffix=suffix), tempfile.TemporaryDirectory() as temp:
                (Path(temp) / 'test_fixture.py').write_text(prefix + suffix + '\n')
                with self.assertRaisesRegex(catalog.CatalogError, 'rebound class/base name'):
                    catalog.index_tests(temp)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'test_fixture.py'
            path.write_text(prefix + 'Base: type\n')
            self.assertEqual(catalog.index_tests(temp)['test_fixture.Child.test_one']['tier'], 'component')
            path.write_text('''import unittest as unit
class Case(unit.TestCase):
 def test_one(self): pass
import other as unit
''')
            with self.assertRaisesRegex(catalog.CatalogError, 'rebound class/base name'):
                catalog.index_tests(temp)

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

    def test_unresolved_or_cyclic_test_classes_reject_instead_of_disappearing(self):
        for source in ('class Case(Missing):\n def test_one(self): pass\n',
                       'class A(B): pass\nclass B(A): pass\n'):
            with self.subTest(source=source), tempfile.TemporaryDirectory() as temp:
                (Path(temp) / 'test_fixture.py').write_text(source)
                with self.assertRaises(catalog.CatalogError):
                    catalog.index_tests(temp)

    def test_mixed_class_and_inherited_engine_requirements_remain_separate(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'test_fixture.py').write_text('''import os, unittest
class Mixed(unittest.TestCase):
 def test_fast(self): pass
 @unittest.skipUnless(os.environ.get('CF_AGENT_WORKFLOW'), 'engine source')
 def test_full(self): pass
class InstalledSessionEngine(unittest.TestCase):
 def setUp(self): self.engine = os.environ.get('CF_PLAN_ENGINE')
 def test_session(self): pass
class Child(InstalledSessionEngine):
 def test_child(self): pass
class Cold(unittest.TestCase):
 def test_inspect(self):
  engine = os.environ.get('CF_PLAN_ENGINE')
class Shared(unittest.TestCase):
 @classmethod
 def setUpClass(cls): cls.engine = os.environ['CF_PLAN_ENGINE']
 def test_shared(self): pass
''')
            found = catalog.index_tests(root)
            self.assertEqual(found['test_fixture.Mixed.test_fast']['tier'], 'unit')
            self.assertEqual(found['test_fixture.Mixed.test_full']['tier'], 'e2e')
            self.assertEqual(found['test_fixture.Cold.test_inspect']['tier'], 'component')
            self.assertEqual(found['test_fixture.Shared.test_shared']['tier'], 'component')
            self.assertEqual(found['test_fixture.Child.test_child']['tier'], 'e2e')
            self.assertTrue(found['test_fixture.Child.test_session']['requires_engine'])

    def test_noncallable_shadows_remove_inherited_ids_and_dynamic_shadows_reject(self):
        source = '''import unittest
class Base(unittest.TestCase):
 def test_one(self): pass
 def test_two(self): pass
class Disabled(Base):
 test_one = None
 test_two: object = 7
class Restored(Disabled):
 def test_one(self): pass
class Alias(unittest.TestCase):
 test_one = Base.test_one
'''
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'test_fixture.py'
            path.write_text(source)
            found = catalog.index_tests(temp)
            self.assertFalse(any('.Disabled.' in name for name in found))
            self.assertIn('test_fixture.Restored.test_one', found)
            self.assertIn('test_fixture.Alias.test_one', found)
            self.assertNotIn('test_fixture.Restored.test_two', found)
            for binding in ('test_one = factory()', 'test_one = external.method',
                            'if condition:\n  test_one = None'):
                path.write_text(source + '\nclass Dynamic(Base):\n ' + binding + '\n')
                with self.subTest(binding=binding), self.assertRaises(catalog.CatalogError):
                    catalog.index_tests(temp)

    def test_destructuring_and_class_control_bindings_reject(self):
        statements = ('test_added, unused = (helper, None)',
                      '[test_added, unused] = [helper, None]',
                      'setUp, unused = (helper, None)',
                      'for test_added in (helper,):\n  pass',
                      'for tearDown in (helper,):\n  pass')
        for statement in statements:
            with self.subTest(statement=statement), tempfile.TemporaryDirectory() as temp:
                (Path(temp) / 'test_fixture.py').write_text(
                    'import unittest\nclass Case(unittest.TestCase):\n'
                    ' def helper(self): pass\n ' + statement + '\n')
                with self.assertRaisesRegex(catalog.CatalogError, 'unsupported class'):
                    catalog.index_tests(temp)

    def test_conditional_module_classes_reject_but_function_local_fixtures_are_ignored(self):
        for prefix in ('if True:', 'for unused in (1,):', 'with context():'):
            with self.subTest(prefix=prefix), tempfile.TemporaryDirectory() as temp:
                (Path(temp) / 'test_fixture.py').write_text(
                    'import unittest\n' + prefix + '\n class Added(unittest.TestCase):\n  def test_added(self): pass\n')
                with self.assertRaisesRegex(catalog.CatalogError, 'unsupported nested module class'):
                    catalog.index_tests(temp)
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / 'test_fixture.py').write_text('''import unittest
def fixture():
 class Local(unittest.TestCase):
  def test_local(self): pass
class Case(unittest.TestCase):
 def test_only(self): pass
''')
            self.assertEqual(set(catalog.index_tests(temp)), {'test_fixture.Case.test_only'})

    def test_all_lifecycle_hooks_and_module_fixtures_contribute_engine_requirements(self):
        for hook in catalog.CLASS_HOOKS:
            with self.subTest(hook=hook), tempfile.TemporaryDirectory() as temp:
                (Path(temp) / 'test_fixture.py').write_text(
                    'import os, unittest\nclass Case(unittest.TestCase):\n'
                    f' def {hook}(self): os.environ.get("CF_PLAN_ENGINE")\n def test_one(self): pass\n')
                found = catalog.index_tests(temp)['test_fixture.Case.test_one']
                self.assertEqual(found['tier'], 'component')
                self.assertTrue(found['requires_engine'])
        for hook in catalog.MODULE_HOOKS:
            with self.subTest(hook=hook), tempfile.TemporaryDirectory() as temp:
                (Path(temp) / 'test_fixture.py').write_text(
                    f'import os, unittest\ndef {hook}(): os.environ.get("CF_PLAN_ENGINE")\n'
                    'class Case(unittest.TestCase):\n def test_one(self): pass\n')
                self.assertEqual(catalog.index_tests(temp)['test_fixture.Case.test_one']['tier'], 'component')

    def test_cooperative_lifecycle_hooks_keep_parent_engine_requirements(self):
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / 'test_fixture.py').write_text('''import os, unittest
class Parent(unittest.TestCase):
 def setUp(self): os.environ.get('CF_PLAN_ENGINE')
 def tearDown(self): os.environ.get('CF_PLAN_ENGINE')
 def test_one(self): pass
class Child(Parent):
 def setUp(self): super().setUp()
 def tearDown(self): super().tearDown()
''')
            self.assertEqual(catalog.index_tests(temp)['test_fixture.Child.test_one']['tier'], 'component')

    def test_dynamic_module_fixtures_reject(self):
        for source in ('setUpModule = factory()', 'setUpModule, unused = (factory, None)',
                       'if True:\n def tearDownModule(): pass',
                       'for tearDownModule in (factory,): pass'):
            with self.subTest(source=source), tempfile.TemporaryDirectory() as temp:
                (Path(temp) / 'test_fixture.py').write_text('import unittest\n' + source + '\n')
                with self.assertRaisesRegex(catalog.CatalogError, 'unsupported .*module fixture'):
                    catalog.index_tests(temp)

    def test_keyword_engine_lookups_include_tests_decorators_and_lifecycle_hooks(self):
        for getter in ('os.getenv', 'os.environ.get', '(os).getenv', '(os.environ).get'):
            with self.subTest(getter=getter), tempfile.TemporaryDirectory() as temp:
                (Path(temp) / 'test_fixture.py').write_text(f'''import os, unittest
class Method(unittest.TestCase):
 def test_one(self): {getter}(key='CF_PLAN_ENGINE')
@unittest.skipUnless({getter}(key='CF_AGENT_WORKFLOW'), 'source')
class Decorated(unittest.TestCase):
 def test_one(self): pass
class Hook(unittest.TestCase):
 def tearDown(self): {getter}(key='CF_PLAN_ENGINE')
 def test_one(self): pass
''')
                (Path(temp) / 'test_module.py').write_text(
                    f'import os, unittest\ndef tearDownModule(): {getter}(key="CF_PLAN_ENGINE")\n'
                    'class ModuleCase(unittest.TestCase):\n def test_one(self): pass\n')
                found = catalog.index_tests(temp)
                self.assertEqual(found['test_fixture.Method.test_one']['tier'], 'component')
                self.assertEqual(found['test_fixture.Decorated.test_one']['tier'], 'e2e')
                self.assertEqual(found['test_fixture.Hook.test_one']['tier'], 'component')
                self.assertEqual(found['test_module.ModuleCase.test_one']['tier'], 'component')

        for lookup in ("other.getenv('CF_PLAN_ENGINE')",
                       "wrapper.os.environ.get('CF_PLAN_ENGINE')",
                       "factory().environ['CF_PLAN_ENGINE']",
                       "os.environ.other('CF_PLAN_ENGINE')"):
            with self.subTest(lookup=lookup), tempfile.TemporaryDirectory() as temp:
                (Path(temp) / 'test_fixture.py').write_text(
                    'import unittest\nclass Case(unittest.TestCase):\n'
                    f' def test_one(self): {lookup}\n')
                self.assertEqual(catalog.index_tests(temp)['test_fixture.Case.test_one']['tier'], 'unit')

    def test_imported_module_and_class_lifecycle_bindings_reject(self):
        imports = ('from support import setUpModule', 'from support import helper as tearDownModule',
                   'import support as setUpModule', 'from support import *',
                   'if True:\n from support import setUpModule')
        for source in imports:
            with self.subTest(source=source), tempfile.TemporaryDirectory() as temp:
                (Path(temp) / 'test_fixture.py').write_text(source + '\n')
                with self.assertRaisesRegex(catalog.CatalogError, 'unsupported module fixture import'):
                    catalog.index_tests(temp)
        for source in ('from support import setUp', 'from support import helper as test_added',
                       'import support as tearDown', 'from support import runTest'):
            with self.subTest(source=source), tempfile.TemporaryDirectory() as temp:
                (Path(temp) / 'test_fixture.py').write_text(
                    'import unittest\nclass Case(unittest.TestCase):\n ' + source + '\n')
                with self.assertRaisesRegex(catalog.CatalogError, 'unsupported class declaration'):
                    catalog.index_tests(temp)

    def test_run_test_fallback_is_direct_or_inherited_and_only_without_callable_tests(self):
        source = '''import os, unittest
class Direct(unittest.TestCase):
 def runTest(self): os.getenv(key='CF_PLAN_ENGINE')
class Inherited(Direct): pass
class DisabledTests(Direct): test_disabled = None
class OrdinaryTests(Direct):
 def test_one(self): pass
'''
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'test_fixture.py'
            path.write_text(source)
            found = catalog.index_tests(temp)
            self.assertEqual(set(found), {'test_fixture.Direct.runTest', 'test_fixture.Inherited.runTest',
                                         'test_fixture.DisabledTests.runTest', 'test_fixture.OrdinaryTests.test_one'})
            self.assertEqual(found['test_fixture.Inherited.runTest']['tier'], 'component')
            self.assertEqual(found['test_fixture.OrdinaryTests.test_one']['tier'], 'unit')
            for binding in ('None', 'factory()'):
                path.write_text(source + f'class Unsupported(Direct): runTest = {binding}\n')
                with self.subTest(binding=binding), self.assertRaisesRegex(catalog.CatalogError, 'unsupported runTest binding'):
                    catalog.index_tests(temp)

    def test_diamond_uses_c3_for_test_and_setup_overrides(self):
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / 'test_fixture.py').write_text('''import os, unittest
class A(unittest.TestCase):
 def test_target(self): pass
 def setUp(self): pass
class B(A):
 def test_target(self): os.environ.get('CF_PLAN_ENGINE')
class C(A): pass
class D(C, B): pass
class SetupB(A):
 def setUp(self): os.environ.get('CF_PLAN_ENGINE')
class SetupD(C, SetupB): pass
class DisabledB(A): test_target = None
class DisabledD(C, DisabledB): pass
class AliasBase(unittest.case.TestCase): pass
class SharedBase(A, AliasBase): pass
''')
            found = catalog.index_tests(temp)
            self.assertEqual(found['test_fixture.A.test_target']['tier'], 'unit')
            self.assertEqual(found['test_fixture.D.test_target']['tier'], 'component')
            self.assertEqual(found['test_fixture.SetupD.test_target']['tier'], 'component')
            self.assertNotIn('test_fixture.DisabledD.test_target', found)
            self.assertEqual(found['test_fixture.SharedBase.test_target']['tier'], 'unit')

    def test_inconsistent_c3_inheritance_rejects(self):
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / 'test_fixture.py').write_text('''import unittest
class A(unittest.TestCase): pass
class B(unittest.TestCase): pass
class Left(A, B): pass
class Right(B, A): pass
class Inconsistent(Left, Right): pass
''')
            with self.assertRaisesRegex(catalog.CatalogError, 'inconsistent test class MRO'):
                catalog.index_tests(temp)

    def test_unknown_mixins_reject_without_own_tests_and_local_mixins_resolve(self):
        for source in ('from support import Base\nclass Child(Base): pass',
                       'class Case(ExternalMixin, unittest.TestCase): pass',
                       'class Local(ExternalMixin): pass\nclass Case(Local, unittest.TestCase): pass'):
            with self.subTest(source=source), tempfile.TemporaryDirectory() as temp:
                (Path(temp) / 'test_fixture.py').write_text('import unittest\n' + source + '\n')
                with self.assertRaisesRegex(catalog.CatalogError, 'unresolved test ancestry'):
                    catalog.index_tests(temp)
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / 'test_fixture.py').write_text('''import os, unittest
class LocalMixin:
 def setUp(self): os.environ.get('CF_PLAN_ENGINE')
 def test_inherited(self): pass
class Case(LocalMixin, unittest.TestCase): pass
''')
            found = catalog.index_tests(temp)
            self.assertEqual(set(found), {'test_fixture.Case.test_inherited'})
            self.assertEqual(found['test_fixture.Case.test_inherited']['tier'], 'component')

    def test_audited_non_case_helpers_reject_ancestry_test_or_lifecycle_drift(self):
        for qualified, (_, name) in catalog.NON_CASE_HELPERS.items():
            with self.subTest(helper=qualified), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                helper = root / 'helper.py'
                module, _, imported = qualified.rpartition('.')
                (root / 'test_fixture.py').write_text(f'from {module} import {imported}\nclass Child({imported}): pass\n')
                with patch.dict(catalog.NON_CASE_HELPERS, {qualified: (helper, name)}, clear=True):
                    helper.write_text(f'class {name}:\n def helper(self): pass\n')
                    self.assertEqual(catalog.index_tests(root), {})
                    for declaration in (f'class {name}(object): pass',
                                        f'class {name}:\n def test_added(self): pass',
                                        f'class {name}:\n def runTest(self): pass',
                                        f'class {name}:\n def tearDown(self): pass',
                                        f'class {name}:\n setUp = helper'):
                        helper.write_text(declaration + '\n')
                        with self.subTest(declaration=declaration), self.assertRaisesRegex(catalog.CatalogError, 'non-TestCase helper gained'):
                            catalog.index_tests(root)

    def test_object_and_base_exception_shadowing_rejects_without_losing_children(self):
        for name in sorted(catalog.BUILTIN_BASES):
            sources = (f'import unittest\nclass {name}(unittest.TestCase):\n def test_one(self): pass\nclass Child({name}): pass',
                       f'from unittest import TestCase as {name}\nclass Child({name}):\n def test_one(self): pass',
                       f'import unittest as {name}\nclass Child({name}.TestCase): pass')
            for source in sources:
                with self.subTest(name=name, source=source), tempfile.TemporaryDirectory() as temp:
                    (Path(temp) / 'test_fixture.py').write_text(source + '\n')
                    with self.assertRaisesRegex(catalog.CatalogError, 'shadowed builtin base name'):
                        catalog.index_tests(temp)
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / 'test_fixture.py').write_text('''import unittest
class LocalMixin(object):
 def test_one(self): pass
class Child(LocalMixin, unittest.TestCase): pass
class Interrupted(BaseException): pass
''')
            self.assertEqual(set(catalog.index_tests(temp)), {'test_fixture.Child.test_one'})

    def test_broad_fixture_optins_remain_deferred_to_e2e(self):
        for optin in sorted(catalog.BROAD_FIXTURE_OPT_INS):
            with self.subTest(optin=optin), tempfile.TemporaryDirectory() as temp:
                (Path(temp) / 'test_fixture.py').write_text(
                    f'import os, unittest\nclass Case(unittest.TestCase):\n'
                    f' def test_plugin_suite(self): os.environ.get({optin!r})\n')
                found = catalog.index_tests(temp)
                self.assertEqual(found['test_fixture.Case.test_plugin_suite']['tier'], 'e2e')

    def test_schema_and_bounds_reject(self):
        tests = {'test_sample.Case.test_one': {'tier': 'unit', 'requires_engine': False}}
        variants = [{}, {'schema_version': True, 'pieces': [piece()]}, document(),
                    document(piece(timeout_seconds=True)), document(piece(timeout_seconds=0)),
                    document(piece(timeout_seconds=-1)), document(piece(requires_engine=1)),
                    document(piece(tier='unknown')), document(piece(selectors=[])),
                    document(piece(selectors=['test_sample.*'])), document(piece(extra=True))]
        for bad in variants:
            with self.subTest(bad=bad), self.assertRaises(catalog.CatalogError):
                catalog.validate(bad, tests)

    def test_missing_new_or_overlapping_tests_reject(self):
        tests = {'test_sample.Case.test_one': {'tier': 'unit', 'requires_engine': False}}
        variants = [document(piece(selectors=['test_absent.Case'])),
                    document(piece(), piece()),
                    document(piece(), piece('second')),
                    document(piece(selectors=['test_sample.Case', 'test_sample.Case.test_one']))]
        for bad in variants:
            with self.subTest(bad=bad), self.assertRaises(catalog.CatalogError):
                catalog.validate(bad, tests)
        additional = {**tests, 'test_added.New.test_two': {'tier': 'unit', 'requires_engine': False}}
        with self.assertRaisesRegex(catalog.CatalogError, 'unassigned tests'):
            catalog.validate(document(piece()), additional)

    def test_known_class_selector_covers_new_methods_without_reducing_coverage(self):
        tests = {f'test_sample.Case.test_{name}': {'tier': 'unit', 'requires_engine': False}
                 for name in ('old', 'new')}
        self.assertEqual(catalog.validate(document(piece()), tests), document(piece()))

    def test_unit_alias_cannot_include_engine_or_full_gate(self):
        for tier in ('component', 'e2e'):
            tests = {'test_sample.Case.test_engine': {'tier': tier, 'requires_engine': True}}
            with self.subTest(tier=tier), self.assertRaises(catalog.CatalogError):
                catalog.validate(document(piece()), tests)
        tests = {'test_sample.Case.test_engine': {'tier': 'component', 'requires_engine': True}}
        with self.assertRaisesRegex(catalog.CatalogError, 'needs an engine'):
            catalog.validate(document(piece(tier='component')), tests)

    def test_duplicate_canonical_selector_rejects(self):
        tests = {'test_sample.Case.test_one': {'tier': 'unit', 'requires_engine': False}}
        with self.assertRaises(catalog.CatalogError):
            catalog.validate(document(piece(selectors=['test_sample.Case', 'tests.test_sample.Case'])), tests)

    def test_module_prefix_is_not_an_explicit_class_or_method_selector(self):
        tests = {'dk_pr_fix.test_action.Case.test_one': {'tier': 'unit', 'requires_engine': False}}
        for selector in ('dk_pr_fix.test_action', 'tests.dk_pr_fix.test_action'):
            with self.subTest(selector=selector), self.assertRaisesRegex(catalog.CatalogError, 'missing selector'):
                catalog.validate(document(piece(selectors=[selector])), tests)
        for selector in ('dk_pr_fix.test_action.Case', 'dk_pr_fix.test_action.Case.test_one'):
            catalog.validate(document(piece(selectors=[selector])), tests)

    def test_defaults_select_only_unit_and_preserve_input(self):
        source = document(piece(), piece('cold', 'component'), piece('full', 'e2e'))
        before = copy.deepcopy(source)
        self.assertEqual([p['id'] for p in catalog.select(source)['pieces']], ['sample'])
        self.assertEqual(catalog.select(source, ids=['cold'])['pieces'], [source['pieces'][1]])
        self.assertEqual(catalog.select(source, tier='e2e')['pieces'], [source['pieces'][2]])
        self.assertEqual(source, before)

    def test_unknown_duplicate_empty_or_conflicting_selection_rejects(self):
        source = document(piece(), piece('cold', 'component'))
        for args in ({'ids': ['absent']}, {'ids': ['sample', 'sample']}, {'ids': ['']},
                     {'ids': 'sample'}, {'tier': 'invalid'}, {'tier': 'e2e'},
                     {'ids': ['cold'], 'tier': 'unit'}):
            with self.subTest(args=args), self.assertRaises(catalog.CatalogError):
                catalog.select(source, **args)

    def test_committed_catalog_covers_current_sources_without_loading_tests(self):
        checked = catalog.load()
        unit = catalog.select(checked)
        self.assertTrue(unit['pieces'])
        self.assertTrue(all(p['tier'] == 'unit' and not p['requires_engine'] for p in unit['pieces']))
        package_pieces = [p for p in catalog.select(checked, tier='integration')['pieces']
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
        command = [sys.executable, '-B', str(catalog.ROOT / 'scripts/test_piece_catalog.py')]
        good = subprocess.run(command + ['--piece', 'package-descriptor', '--json'],
                              capture_output=True, text=True, timeout=10)
        self.assertEqual(good.returncode, 0, good.stderr)
        plan = json.loads(good.stdout)
        self.assertEqual(plan['schema_version'], 1)
        self.assertEqual([p['id'] for p in plan['pieces']], ['package-descriptor'])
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
