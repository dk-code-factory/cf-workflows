from tests.issue_historical_source import authored_two_step
"""Exact I3 source/current-vs-historical separation; no engine authority."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cf_workflows import dk_pr_fix, package, runtime_package
from tests import issue_finalizer_source as fixed
from tests.test_installed_dispatch_engine_runtime import snapshot


class OriginalSource(unittest.TestCase):
    @authored_two_step
    def test_true_direct_capture_equals_unchanged_historical_recipe_without_mutating_current(self):
        before=snapshot(package.ROOT)
        original=package.ROOT
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            record=fixed.activated_source(root/'direct')
            spec=importlib.util.spec_from_file_location('original_held_finalizer_recipe',
                Path(__file__).parents[1]/'fixtures/issue_alternatives/finalizer_recipe.py')
            recipe=importlib.util.module_from_spec(spec);spec.loader.exec_module(recipe)
            with fixed.held_original() as held:
                self.assertNotEqual(held,original)
                self.assertEqual(package.ROOT,held)
                self.assertEqual(hashlib.sha256((held/fixed.ROOT).read_bytes()).hexdigest(),fixed.HELD)
                recipe.source_variant(root/'historical')
            self.assertEqual(package.ROOT,original)
            self.assertEqual(snapshot(root/'direct'),snapshot(root/'historical'))
            self.assertEqual(record['source_change'],'none')
            self.assertEqual(record['runtime'],'unqualified')
            staged=runtime_package.stage(root/'staged',source=root/'direct')
            captured=json.loads((staged/runtime_package.MODULES/'source-installation.json').read_bytes())
            self.assertEqual(captured['files'][fixed.ROOT],fixed.ACTIVE)
            dk_pr_fix.verify_installation(staged)
        self.assertEqual(snapshot(package.ROOT),before)

    @authored_two_step
    def test_unknown_root_refuses_before_copy_and_owned_context_restores_on_failure(self):
        original=package.ROOT
        with self.assertRaisesRegex(RuntimeError,'injury'):
            with fixed.held_original() as held:
                self.assertEqual(package.ROOT,held)
                raise RuntimeError('injury')
        self.assertEqual(package.ROOT,original)
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);fake=root/'changed';(fake/Path(fixed.ROOT).parent).mkdir(parents=True)
            (fake/fixed.ROOT).write_bytes((original/fixed.ROOT).read_bytes()+b'# foreign\n')
            with patch.object(package,'ROOT',fake):
                with self.assertRaisesRegex(ValueError,'authored I3'):
                    fixed.activated_source(root/'must-not-exist')
                self.assertFalse((root/'must-not-exist').exists())
                with self.assertRaisesRegex(ValueError,'authored I3'),fixed.held_original():pass
        self.assertEqual(package.ROOT,original)
