"""Catalog validation and source-AST rules over literal indexes and source documents.

Only source enumeration, file metadata and text reads are substituted. The
production parser, inheritance resolution, hook scanning and selection run whole.
"""
import contextlib
import copy
import fnmatch
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from scripts import test_piece_catalog as catalog


def piece(name='sample', tier='unit', selectors=None, **changes):
    return {'id': name, 'tier': tier, 'selectors': ['test_sample.Case'] if selectors is None else selectors,
            'timeout_seconds': 30, 'requires_engine': False, **changes}


def document(*pieces):
    return {'schema_version': 1, 'pieces': list(pieces)}


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            self.enterContext(patch(target, side_effect=AssertionError('catalog rule attempted I/O: ' + target)))


class CatalogRules(RuleCase):

    def test_schema_and_bounds_reject(self):
        tests = {'test_sample.Case.test_one': {'tier': 'unit', 'requires_engine': False}}
        variants = [{}, {'schema_version': True, 'pieces': [piece()]}, document(), document(piece(timeout_seconds=True)), document(piece(timeout_seconds=0)), document(piece(timeout_seconds=-1)), document(piece(requires_engine=1)), document(piece(tier='unknown')), document(piece(selectors=[])), document(piece(selectors=['test_sample.*'])), document(piece(extra=True))]
        for bad in variants:
            with self.subTest(bad=bad), self.assertRaises(catalog.CatalogError):
                catalog.validate(bad, tests)

    def test_missing_new_or_overlapping_tests_reject(self):
        tests = {'test_sample.Case.test_one': {'tier': 'unit', 'requires_engine': False}}
        variants = [document(piece(selectors=['test_absent.Case'])), document(piece(), piece()), document(piece(), piece('second')), document(piece(selectors=['test_sample.Case', 'test_sample.Case.test_one']))]
        for bad in variants:
            with self.subTest(bad=bad), self.assertRaises(catalog.CatalogError):
                catalog.validate(bad, tests)
        additional = {**tests, 'test_added.New.test_two': {'tier': 'unit', 'requires_engine': False}}
        with self.assertRaisesRegex(catalog.CatalogError, 'unassigned tests'):
            catalog.validate(document(piece()), additional)

    def test_known_class_selector_covers_new_methods_without_reducing_coverage(self):
        tests = {f'test_sample.Case.test_{name}': {'tier': 'unit', 'requires_engine': False} for name in ('old', 'new')}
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
        for args in ({'ids': ['absent']}, {'ids': ['sample', 'sample']}, {'ids': ['']}, {'ids': 'sample'}, {'tier': 'invalid'}, {'tier': 'e2e'}, {'ids': ['cold'], 'tier': 'unit'}):
            with self.subTest(args=args), self.assertRaises(catalog.CatalogError):
                catalog.select(source, **args)


class SourceIndexRules(RuleCase):
    def setUp(self):
        super().setUp()
        self.sources = {}
        def read(path):
            if path not in self.sources:
                raise OSError('unconfigured source read: ' + str(path))
            return self.sources[path]
        def enumerate_sources(root, pattern):
            return [path for path in self.sources if root in path.parents and fnmatch.fnmatch(path.name, pattern)]
        self.enterContext(patch.object(Path, 'read_text', read))
        self.enterContext(patch.object(Path, 'rglob', enumerate_sources))
        self.enterContext(patch.object(Path, 'is_file', lambda path: path in self.sources))
        self.enterContext(patch.object(Path, 'resolve', lambda path, **kwargs: path))

    @contextlib.contextmanager
    def source_documents(self):
        self.sources = {}
        yield Path('/virtual/tests')

    def test_class_and_base_names_cannot_be_statically_rebound(self):
        prefix = "import os, unittest\nclass Base(unittest.TestCase):\n def test_one(self): os.getenv('CF_PLAN_ENGINE')\nclass Child(Base): pass\n"
        suffixes = ('class Base(unittest.TestCase):\n def test_one(self): pass', 'Base = replacement', 'def Base(): pass', 'del Base', 'from other import Base', 'import other as Base', 'if condition:\n Base = replacement', 'for Base in (): pass', 'unittest = replacement')
        for suffix in suffixes:
            with self.subTest(suffix=suffix), self.source_documents() as temp:
                self.sources[Path(temp) / 'test_fixture.py'] = prefix + suffix + '\n'
                with self.assertRaisesRegex(catalog.CatalogError, 'rebound class/base name'):
                    catalog.index_tests(temp)
        with self.source_documents() as temp:
            path = Path(temp) / 'test_fixture.py'
            self.sources[path] = prefix + 'Base: type\n'
            self.assertEqual(catalog.index_tests(temp)['test_fixture.Child.test_one']['tier'], 'component')
            self.sources[path] = 'import unittest as unit\nclass Case(unit.TestCase):\n def test_one(self): pass\nimport other as unit\n'
            with self.assertRaisesRegex(catalog.CatalogError, 'rebound class/base name'):
                catalog.index_tests(temp)

    def test_unresolved_or_cyclic_test_classes_reject_instead_of_disappearing(self):
        for source in ('class Case(Missing):\n def test_one(self): pass\n', 'class A(B): pass\nclass B(A): pass\n'):
            with self.subTest(source=source), self.source_documents() as temp:
                self.sources[Path(temp) / 'test_fixture.py'] = source
                with self.assertRaises(catalog.CatalogError):
                    catalog.index_tests(temp)

    def test_mixed_class_and_inherited_engine_requirements_remain_separate(self):
        with self.source_documents() as temp:
            root = Path(temp)
            self.sources[root / 'test_fixture.py'] = "import os, unittest\nclass Mixed(unittest.TestCase):\n def test_fast(self): pass\n @unittest.skipUnless(os.environ.get('CF_AGENT_WORKFLOW'), 'engine source')\n def test_full(self): pass\nclass InstalledSessionEngine(unittest.TestCase):\n def setUp(self): self.engine = os.environ.get('CF_PLAN_ENGINE')\n def test_session(self): pass\nclass Child(InstalledSessionEngine):\n def test_child(self): pass\nclass Cold(unittest.TestCase):\n def test_inspect(self):\n  engine = os.environ.get('CF_PLAN_ENGINE')\nclass Shared(unittest.TestCase):\n @classmethod\n def setUpClass(cls): cls.engine = os.environ['CF_PLAN_ENGINE']\n def test_shared(self): pass\n"
            found = catalog.index_tests(root)
            self.assertEqual(found['test_fixture.Mixed.test_fast']['tier'], 'unit')
            self.assertEqual(found['test_fixture.Mixed.test_full']['tier'], 'e2e')
            self.assertEqual(found['test_fixture.Cold.test_inspect']['tier'], 'component')
            self.assertEqual(found['test_fixture.Shared.test_shared']['tier'], 'component')
            self.assertEqual(found['test_fixture.Child.test_child']['tier'], 'e2e')
            self.assertTrue(found['test_fixture.Child.test_session']['requires_engine'])

    def test_noncallable_shadows_remove_inherited_ids_and_dynamic_shadows_reject(self):
        source = 'import unittest\nclass Base(unittest.TestCase):\n def test_one(self): pass\n def test_two(self): pass\nclass Disabled(Base):\n test_one = None\n test_two: object = 7\nclass Restored(Disabled):\n def test_one(self): pass\nclass Alias(unittest.TestCase):\n test_one = Base.test_one\n'
        with self.source_documents() as temp:
            path = Path(temp) / 'test_fixture.py'
            self.sources[path] = source
            found = catalog.index_tests(temp)
            self.assertFalse(any(('.Disabled.' in name for name in found)))
            self.assertIn('test_fixture.Restored.test_one', found)
            self.assertIn('test_fixture.Alias.test_one', found)
            self.assertNotIn('test_fixture.Restored.test_two', found)
            for binding in ('test_one = factory()', 'test_one = external.method', 'if condition:\n  test_one = None'):
                self.sources[path] = source + '\nclass Dynamic(Base):\n ' + binding + '\n'
                with self.subTest(binding=binding), self.assertRaises(catalog.CatalogError):
                    catalog.index_tests(temp)

    def test_destructuring_and_class_control_bindings_reject(self):
        statements = ('test_added, unused = (helper, None)', '[test_added, unused] = [helper, None]', 'setUp, unused = (helper, None)', 'for test_added in (helper,):\n  pass', 'for tearDown in (helper,):\n  pass')
        for statement in statements:
            with self.subTest(statement=statement), self.source_documents() as temp:
                self.sources[Path(temp) / 'test_fixture.py'] = 'import unittest\nclass Case(unittest.TestCase):\n def helper(self): pass\n ' + statement + '\n'
                with self.assertRaisesRegex(catalog.CatalogError, 'unsupported class'):
                    catalog.index_tests(temp)

    def test_conditional_module_classes_reject_but_function_local_fixtures_are_ignored(self):
        for prefix in ('if True:', 'for unused in (1,):', 'with context():'):
            with self.subTest(prefix=prefix), self.source_documents() as temp:
                self.sources[Path(temp) / 'test_fixture.py'] = 'import unittest\n' + prefix + '\n class Added(unittest.TestCase):\n  def test_added(self): pass\n'
                with self.assertRaisesRegex(catalog.CatalogError, 'unsupported nested module class'):
                    catalog.index_tests(temp)
        with self.source_documents() as temp:
            self.sources[Path(temp) / 'test_fixture.py'] = 'import unittest\ndef fixture():\n class Local(unittest.TestCase):\n  def test_local(self): pass\nclass Case(unittest.TestCase):\n def test_only(self): pass\n'
            self.assertEqual(set(catalog.index_tests(temp)), {'test_fixture.Case.test_only'})

    def test_all_lifecycle_hooks_and_module_fixtures_contribute_engine_requirements(self):
        for hook in catalog.CLASS_HOOKS:
            with self.subTest(hook=hook), self.source_documents() as temp:
                self.sources[Path(temp) / 'test_fixture.py'] = f'import os, unittest\nclass Case(unittest.TestCase):\n def {hook}(self): os.environ.get("CF_PLAN_ENGINE")\n def test_one(self): pass\n'
                found = catalog.index_tests(temp)['test_fixture.Case.test_one']
                self.assertEqual(found['tier'], 'component')
                self.assertTrue(found['requires_engine'])
        for hook in catalog.MODULE_HOOKS:
            with self.subTest(hook=hook), self.source_documents() as temp:
                self.sources[Path(temp) / 'test_fixture.py'] = f'import os, unittest\ndef {hook}(): os.environ.get("CF_PLAN_ENGINE")\nclass Case(unittest.TestCase):\n def test_one(self): pass\n'
                self.assertEqual(catalog.index_tests(temp)['test_fixture.Case.test_one']['tier'], 'component')

    def test_cooperative_lifecycle_hooks_keep_parent_engine_requirements(self):
        with self.source_documents() as temp:
            self.sources[Path(temp) / 'test_fixture.py'] = "import os, unittest\nclass Parent(unittest.TestCase):\n def setUp(self): os.environ.get('CF_PLAN_ENGINE')\n def tearDown(self): os.environ.get('CF_PLAN_ENGINE')\n def test_one(self): pass\nclass Child(Parent):\n def setUp(self): super().setUp()\n def tearDown(self): super().tearDown()\n"
            self.assertEqual(catalog.index_tests(temp)['test_fixture.Child.test_one']['tier'], 'component')

    def test_dynamic_module_fixtures_reject(self):
        for source in ('setUpModule = factory()', 'setUpModule, unused = (factory, None)', 'if True:\n def tearDownModule(): pass', 'for tearDownModule in (factory,): pass'):
            with self.subTest(source=source), self.source_documents() as temp:
                self.sources[Path(temp) / 'test_fixture.py'] = 'import unittest\n' + source + '\n'
                with self.assertRaisesRegex(catalog.CatalogError, 'unsupported .*module fixture'):
                    catalog.index_tests(temp)

    def test_keyword_engine_lookups_include_tests_decorators_and_lifecycle_hooks(self):
        for getter in ('os.getenv', 'os.environ.get', '(os).getenv', '(os.environ).get'):
            with self.subTest(getter=getter), self.source_documents() as temp:
                self.sources[Path(temp) / 'test_fixture.py'] = f"import os, unittest\nclass Method(unittest.TestCase):\n def test_one(self): {getter}(key='CF_PLAN_ENGINE')\n@unittest.skipUnless({getter}(key='CF_AGENT_WORKFLOW'), 'source')\nclass Decorated(unittest.TestCase):\n def test_one(self): pass\nclass Hook(unittest.TestCase):\n def tearDown(self): {getter}(key='CF_PLAN_ENGINE')\n def test_one(self): pass\n"
                self.sources[Path(temp) / 'test_module.py'] = f'import os, unittest\ndef tearDownModule(): {getter}(key="CF_PLAN_ENGINE")\nclass ModuleCase(unittest.TestCase):\n def test_one(self): pass\n'
                found = catalog.index_tests(temp)
                self.assertEqual(found['test_fixture.Method.test_one']['tier'], 'component')
                self.assertEqual(found['test_fixture.Decorated.test_one']['tier'], 'e2e')
                self.assertEqual(found['test_fixture.Hook.test_one']['tier'], 'component')
                self.assertEqual(found['test_module.ModuleCase.test_one']['tier'], 'component')
        for lookup in ("other.getenv('CF_PLAN_ENGINE')", "wrapper.os.environ.get('CF_PLAN_ENGINE')", "factory().environ['CF_PLAN_ENGINE']", "os.environ.other('CF_PLAN_ENGINE')"):
            with self.subTest(lookup=lookup), self.source_documents() as temp:
                self.sources[Path(temp) / 'test_fixture.py'] = f'import unittest\nclass Case(unittest.TestCase):\n def test_one(self): {lookup}\n'
                self.assertEqual(catalog.index_tests(temp)['test_fixture.Case.test_one']['tier'], 'unit')

    def test_imported_module_and_class_lifecycle_bindings_reject(self):
        imports = ('from support import setUpModule', 'from support import helper as tearDownModule', 'import support as setUpModule', 'from support import *', 'if True:\n from support import setUpModule')
        for source in imports:
            with self.subTest(source=source), self.source_documents() as temp:
                self.sources[Path(temp) / 'test_fixture.py'] = source + '\n'
                with self.assertRaisesRegex(catalog.CatalogError, 'unsupported module fixture import'):
                    catalog.index_tests(temp)
        for source in ('from support import setUp', 'from support import helper as test_added', 'import support as tearDown', 'from support import runTest'):
            with self.subTest(source=source), self.source_documents() as temp:
                self.sources[Path(temp) / 'test_fixture.py'] = 'import unittest\nclass Case(unittest.TestCase):\n ' + source + '\n'
                with self.assertRaisesRegex(catalog.CatalogError, 'unsupported class declaration'):
                    catalog.index_tests(temp)

    def test_run_test_fallback_is_direct_or_inherited_and_only_without_callable_tests(self):
        source = "import os, unittest\nclass Direct(unittest.TestCase):\n def runTest(self): os.getenv(key='CF_PLAN_ENGINE')\nclass Inherited(Direct): pass\nclass DisabledTests(Direct): test_disabled = None\nclass OrdinaryTests(Direct):\n def test_one(self): pass\n"
        with self.source_documents() as temp:
            path = Path(temp) / 'test_fixture.py'
            self.sources[path] = source
            found = catalog.index_tests(temp)
            self.assertEqual(set(found), {'test_fixture.Direct.runTest', 'test_fixture.Inherited.runTest', 'test_fixture.DisabledTests.runTest', 'test_fixture.OrdinaryTests.test_one'})
            self.assertEqual(found['test_fixture.Inherited.runTest']['tier'], 'component')
            self.assertEqual(found['test_fixture.OrdinaryTests.test_one']['tier'], 'unit')
            for binding in ('None', 'factory()'):
                self.sources[path] = source + f'class Unsupported(Direct): runTest = {binding}\n'
                with self.subTest(binding=binding), self.assertRaisesRegex(catalog.CatalogError, 'unsupported runTest binding'):
                    catalog.index_tests(temp)

    def test_diamond_uses_c3_for_test_and_setup_overrides(self):
        with self.source_documents() as temp:
            self.sources[Path(temp) / 'test_fixture.py'] = "import os, unittest\nclass A(unittest.TestCase):\n def test_target(self): pass\n def setUp(self): pass\nclass B(A):\n def test_target(self): os.environ.get('CF_PLAN_ENGINE')\nclass C(A): pass\nclass D(C, B): pass\nclass SetupB(A):\n def setUp(self): os.environ.get('CF_PLAN_ENGINE')\nclass SetupD(C, SetupB): pass\nclass DisabledB(A): test_target = None\nclass DisabledD(C, DisabledB): pass\nclass AliasBase(unittest.case.TestCase): pass\nclass SharedBase(A, AliasBase): pass\n"
            found = catalog.index_tests(temp)
            self.assertEqual(found['test_fixture.A.test_target']['tier'], 'unit')
            self.assertEqual(found['test_fixture.D.test_target']['tier'], 'component')
            self.assertEqual(found['test_fixture.SetupD.test_target']['tier'], 'component')
            self.assertNotIn('test_fixture.DisabledD.test_target', found)
            self.assertEqual(found['test_fixture.SharedBase.test_target']['tier'], 'unit')

    def test_inconsistent_c3_inheritance_rejects(self):
        with self.source_documents() as temp:
            self.sources[Path(temp) / 'test_fixture.py'] = 'import unittest\nclass A(unittest.TestCase): pass\nclass B(unittest.TestCase): pass\nclass Left(A, B): pass\nclass Right(B, A): pass\nclass Inconsistent(Left, Right): pass\n'
            with self.assertRaisesRegex(catalog.CatalogError, 'inconsistent test class MRO'):
                catalog.index_tests(temp)

    def test_unknown_mixins_reject_without_own_tests_and_local_mixins_resolve(self):
        for source in ('from support import Base\nclass Child(Base): pass', 'class Case(ExternalMixin, unittest.TestCase): pass', 'class Local(ExternalMixin): pass\nclass Case(Local, unittest.TestCase): pass'):
            with self.subTest(source=source), self.source_documents() as temp:
                self.sources[Path(temp) / 'test_fixture.py'] = 'import unittest\n' + source + '\n'
                with self.assertRaisesRegex(catalog.CatalogError, 'unresolved test ancestry'):
                    catalog.index_tests(temp)
        with self.source_documents() as temp:
            self.sources[Path(temp) / 'test_fixture.py'] = "import os, unittest\nclass LocalMixin:\n def setUp(self): os.environ.get('CF_PLAN_ENGINE')\n def test_inherited(self): pass\nclass Case(LocalMixin, unittest.TestCase): pass\n"
            found = catalog.index_tests(temp)
            self.assertEqual(set(found), {'test_fixture.Case.test_inherited'})
            self.assertEqual(found['test_fixture.Case.test_inherited']['tier'], 'component')

    def test_audited_non_case_helpers_reject_ancestry_test_or_lifecycle_drift(self):
        for qualified, (_, name) in catalog.NON_CASE_HELPERS.items():
            with self.subTest(helper=qualified), self.source_documents() as temp:
                root = Path(temp)
                helper = root / 'helper.py'
                module, _, imported = qualified.rpartition('.')
                self.sources[root / 'test_fixture.py'] = f'from {module} import {imported}\nclass Child({imported}): pass\n'
                with patch.dict(catalog.NON_CASE_HELPERS, {qualified: (helper, name)}, clear=True):
                    self.sources[helper] = f'class {name}:\n def helper(self): pass\n'
                    self.assertEqual(catalog.index_tests(root), {})
                    for declaration in (f'class {name}(object): pass', f'class {name}:\n def test_added(self): pass', f'class {name}:\n def runTest(self): pass', f'class {name}:\n def tearDown(self): pass', f'class {name}:\n setUp = helper'):
                        self.sources[helper] = declaration + '\n'
                        with self.subTest(declaration=declaration), self.assertRaisesRegex(catalog.CatalogError, 'non-TestCase helper gained'):
                            catalog.index_tests(root)

    def test_object_and_base_exception_shadowing_rejects_without_losing_children(self):
        for name in sorted(catalog.BUILTIN_BASES):
            sources = (f'import unittest\nclass {name}(unittest.TestCase):\n def test_one(self): pass\nclass Child({name}): pass', f'from unittest import TestCase as {name}\nclass Child({name}):\n def test_one(self): pass', f'import unittest as {name}\nclass Child({name}.TestCase): pass')
            for source in sources:
                with self.subTest(name=name, source=source), self.source_documents() as temp:
                    self.sources[Path(temp) / 'test_fixture.py'] = source + '\n'
                    with self.assertRaisesRegex(catalog.CatalogError, 'shadowed builtin base name'):
                        catalog.index_tests(temp)
        with self.source_documents() as temp:
            self.sources[Path(temp) / 'test_fixture.py'] = 'import unittest\nclass LocalMixin(object):\n def test_one(self): pass\nclass Child(LocalMixin, unittest.TestCase): pass\nclass Interrupted(BaseException): pass\n'
            self.assertEqual(set(catalog.index_tests(temp)), {'test_fixture.Child.test_one'})

    def test_broad_fixture_optins_remain_deferred_to_e2e(self):
        for optin in sorted(catalog.BROAD_FIXTURE_OPT_INS):
            with self.subTest(optin=optin), self.source_documents() as temp:
                self.sources[Path(temp) / 'test_fixture.py'] = f'import os, unittest\nclass Case(unittest.TestCase):\n def test_plugin_suite(self): os.environ.get({optin!r})\n'
                found = catalog.index_tests(temp)
                self.assertEqual(found['test_fixture.Case.test_plugin_suite']['tier'], 'e2e')



    def test_reviewed_unit_inventory_keeps_unlisted_source_methods_in_integration(self):
        with self.source_documents() as root:
            self.sources[root / 'test_fixture.py'] = (
                'import unittest\nclass Case(unittest.TestCase):\n'
                ' def test_unit(self): pass\n def test_state(self): pass\n')
            self.sources[root / 'unit-tests.json'] = json.dumps({
                'schema_version': 1, 'tests': ['test_fixture.Case.test_unit']})
            found = catalog.index_tests(root)
            self.assertEqual(found['test_fixture.Case.test_unit']['tier'], 'unit')
            self.assertEqual(found['test_fixture.Case.test_state']['tier'], 'integration')
            self.assertFalse(any(row['requires_engine'] for row in found.values()))

    def test_unit_inventory_schema_duplicates_missing_ids_and_engine_aliases_reject(self):
        valid_source = 'import unittest\nclass Case(unittest.TestCase):\n def test_one(self): pass\n'
        test_id = 'test_fixture.Case.test_one'
        invalid = ({}, {'schema_version': True, 'tests': [test_id]},
                   {'schema_version': 1, 'tests': [test_id, test_id]},
                   {'schema_version': 1, 'tests': ['test_fixture.Case.test_missing']},
                   {'schema_version': 1, 'tests': None})
        with self.source_documents() as root:
            self.sources[root / 'test_fixture.py'] = valid_source
            for value in invalid:
                self.sources[root / 'unit-tests.json'] = json.dumps(value)
                with self.subTest(value=value), self.assertRaises(catalog.CatalogError):
                    catalog.index_tests(root)
            self.sources[root / 'unit-tests.json'] = json.dumps({'schema_version': 1, 'tests': [test_id]})
            self.sources[root / 'test_fixture.py'] = valid_source.replace(
                'import unittest', 'import os, unittest').replace('pass', 'os.getenv("CF_PLAN_ENGINE")')
            with self.assertRaisesRegex(catalog.CatalogError, 'missing or engine test'):
                catalog.index_tests(root)

if __name__ == '__main__':
    unittest.main()
