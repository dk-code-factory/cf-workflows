"""Directory discovery and the independent offline/engine runner boundaries."""
from contextlib import redirect_stdout, redirect_stderr
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

from scripts import run_integration_tests, run_unit_tests, test_suite


class SuiteLayout(unittest.TestCase):
    def source(self, root, name, text):
        path = root / (name + '.py')
        path.write_text(text)
        self.addCleanup(sys.modules.pop, name, None)
        return path

    def test_new_files_methods_and_inherited_tests_need_no_inventory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            name = 'test_discovery_' + uuid.uuid4().hex
            self.source(root, name, '''import unittest
class Parent(unittest.TestCase):
    def test_original(self): pass
class Child(Parent):
    def test_added(self): pass
''')
            with patch.object(sys, 'path', [str(root), *sys.path]):
                ids = {test.id() for test in test_suite.flatten(test_suite.discover(root))}
            self.assertEqual(ids, {name + suffix for suffix in (
                '.Parent.test_original', '.Child.test_original', '.Child.test_added')})
            self.assertEqual(list(root.glob('*.json')), [])

    def test_imported_fixture_tests_are_not_discovered_again(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            helper = 'fixture_' + uuid.uuid4().hex
            name = 'test_discovery_' + uuid.uuid4().hex
            self.source(root, helper, 'import unittest\nclass Borrowed(unittest.TestCase):\n def test_foreign(self): pass\n')
            self.source(root, name, 'import unittest\nfrom ' + helper + ' import Borrowed\n'
                        'class Local(unittest.TestCase):\n def test_local(self): pass\n')
            with patch.object(sys, 'path', [str(root), *sys.path]):
                ids = [test.id() for test in test_suite.flatten(test_suite.discover(root))]
            self.assertEqual(ids, [name + '.Local.test_local'])

    def test_file_shards_form_an_exact_disjoint_union(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            prefix = 'test_discovery_shard_fixture_'
            for number in range(24):
                self.source(root, prefix + str(number),
                    'import unittest\nclass Case(unittest.TestCase):\n def test_one(self): pass\n')
            with patch.object(sys, 'path', [str(root), *sys.path]):
                whole = {test.id() for test in test_suite.flatten(test_suite.discover(root))}
                parts = [{test.id() for test in test_suite.flatten(
                    test_suite.discover(root, shard=shard, shards=4))} for shard in range(4)]
            self.assertEqual(set.union(*parts), whole)
            self.assertEqual(sum(map(len, parts)), len(whole))
            self.assertEqual(len(whole), 24)

    def test_unit_entry_clears_engine_optins_before_discovery(self):
        class Case(unittest.TestCase):
            def test_one(self): pass
        def discover(*args, **kwargs):
            self.assertNotIn('CF_AGENT_WORKFLOW', os.environ)
            self.assertNotIn('CF_PLAN_ENGINE', os.environ)
            return unittest.TestSuite([Case('test_one')])
        with patch.dict(os.environ, {'CF_AGENT_WORKFLOW': '/unused', 'CF_PLAN_ENGINE': '/unused'}), \
                patch.object(test_suite, 'discover', side_effect=discover), redirect_stdout(io.StringIO()):
            self.assertEqual(run_unit_tests.main(['--list']), 0)

    def test_integration_refuses_missing_engine_before_discovery(self):
        with patch.object(test_suite, 'discover') as discover, redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                run_integration_tests.main([])
            self.assertEqual(error.exception.code, 2)
            discover.assert_not_called()

    def test_skips_fail_and_private_failure_text_is_absent_from_report(self):
        class Case(unittest.TestCase):
            def test_failed(self): self.fail('private fixture message')
            def test_skipped(self): self.skipTest('private skipped reason')
        with tempfile.TemporaryDirectory() as directory, redirect_stderr(io.StringIO()):
            report = Path(directory) / 'report.json'
            self.assertEqual(test_suite.execute(unittest.TestSuite([
                Case('test_failed'), Case('test_skipped')]), report=report), 1)
            value = json.loads(report.read_text())
            self.assertEqual(value['outcome'], 'failed')
            self.assertEqual({row['outcome'] for row in value['tests'].values()}, {'failed', 'skipped'})
            self.assertNotIn('private fixture message', report.read_text())
            self.assertNotIn('private skipped reason', report.read_text())
