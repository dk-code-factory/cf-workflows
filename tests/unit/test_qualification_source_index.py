"""Source indexing preserves exact AST spans without importing test fixtures."""
import ast
from pathlib import Path
import tempfile
import unittest

from cf_workflows import qualification


class SourceIndex(unittest.TestCase):
    def test_spans_match_ast_for_unicode_formfeeds_decorators_and_line_endings(self):
        source = '''"""Module café."""
raise AssertionError('source indexing must not import tests')
class Café:
    """Class naïve."""
    @decorator
    def test_multiline(self):
        """é\u2028 and a form feed\f stay inside this line."""
        return '你好'
    def test_inline(self): return 'é'; trailing = 'outside the method'
class Inline: def_placeholder = None
'''
        for newline in ('\n', '\r\n', '\r'):
            with self.subTest(newline=repr(newline)), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                path = root / 'test_fixture.py'
                path.write_bytes(source.replace('\n', newline).encode())
                normalized = path.read_text()
                found = qualification.index_tests(root)
                expected = {}
                for node in ast.parse(normalized).body:
                    if isinstance(node, ast.ClassDef):
                        for method in node.body:
                            if isinstance(method, ast.FunctionDef):
                                expected[f'test_fixture.{node.name}.{method.name}'] = ast.get_source_segment(normalized, method)
                self.assertEqual({name: item['source'] for name, item in found.items()}, expected)
                self.assertEqual(len(found), 2)
                for item in found.values():
                    self.assertEqual(item['path'], 'tests/test_fixture.py')
                    self.assertEqual(item['module_doc'], 'Module café.')
                    self.assertEqual(item['class_doc'], 'Class naïve.')

    def test_each_call_reads_changed_sources_and_reports_new_methods(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / 'test_fixture.py'
            path.write_text('class Case:\n def test_one(self): return "before"\n')
            first = qualification.index_tests(root)
            path.write_text('class Case:\n def test_one(self): return "after!"\n def test_new(self): pass\n')
            second = qualification.index_tests(root)
            self.assertIn('"before"', first['test_fixture.Case.test_one']['source'])
            self.assertIn('"after!"', second['test_fixture.Case.test_one']['source'])
            self.assertEqual(set(second) - set(first), {'test_fixture.Case.test_new'})
