"""The fixed finalizer recipe validates its acquired source before writing."""
import importlib.util
import unittest
from unittest.mock import Mock, patch
from tests import test_issue_component_recipe as original

spec = importlib.util.spec_from_file_location('_finalizer_recipe_rules', original.FIXTURES / 'finalizer_recipe.py')
recipe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recipe)


class WriteBoundary(BaseException):
    pass


class FinalizerRecipeRules(unittest.TestCase):
    def destination(self, raw):
        source = Mock(spec=['read_bytes', 'write_bytes'])
        source.read_bytes.return_value = raw
        source.write_bytes.side_effect = WriteBoundary
        destination = Mock(spec=['__truediv__'])
        destination.__truediv__ = Mock(return_value=source)
        return destination, source

    def test_unknown_or_multiple_original_hold_cannot_become_a_component(self):
        for raw in (b'jobs:\n    if: ${{ true }}\n',
                b'jobs:\n    if: ${{ false }}\n    if: ${{ false }}\n'):
            destination, source = self.destination(raw)
            with self.subTest(raw=raw), patch.object(recipe.shutil, 'copytree') as copy, \
                    self.assertRaisesRegex(ValueError, 'hold differs'):
                recipe.source_variant(destination)
            copy.assert_called_once_with(recipe.package.ROOT, destination)
            destination.__truediv__.assert_called_once_with(recipe.ROOT)
            source.read_bytes.assert_called_once_with()
            source.write_bytes.assert_not_called()

    def test_single_original_hold_reaches_exact_projection_write(self):
        destination, source = self.destination(b'jobs:\n    if: ${{ false }}\n')
        with patch.object(recipe.shutil, 'copytree'), self.assertRaises(WriteBoundary):
            recipe.source_variant(destination)
        source.write_bytes.assert_called_once_with(b'jobs:\n    if: ${{ true }}\n')
