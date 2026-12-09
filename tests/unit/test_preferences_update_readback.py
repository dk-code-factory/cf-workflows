"""Actual readback producer and the exact runtime fixture assertion; no engine."""
import ast
import copy
import inspect
from pathlib import Path
import tempfile
import textwrap
import unittest

from cf_workflows import configuration, writes
from tests import preferences_update_component as component
from tests import test_preference_readback_rules as rules


class ReadbackAuthority(unittest.TestCase):
    def produced(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        store = writes.FileStore(Path(directory.name) / 'configuration.json')
        store.write(None, component.seed_document())
        before = store.read()
        operation = {'op': 'set_preference', 'scope': 'repo', 'record': {
            'id': component.SAVED_ID, 'text': component.NEW_TEXT,
            'include': component.INCLUDE, 'exclude': component.EXCLUDE}}
        revised, changes = configuration.apply_operations(before, [operation], 'dk-preferences',
            {'repository': component.REPOSITORY},
            {'default_applies_to': {'value': ['implementation']}}, repository=component.REPOSITORY)
        store.write(before['revision'], revised)
        persisted = store.read()
        [saved] = configuration.readback_records(persisted, changes,
            {'repository': component.REPOSITORY, 'pr': None, 'upstream': None})['preferences']
        expected = {**before['scopes'][1]['preferences'][0], 'text': component.NEW_TEXT}
        return before, persisted, saved, expected

    def runtime_assertion(self, before, saved, expected):
        if not hasattr(self, '_readback_assertion'):
            method = ast.parse(textwrap.dedent(inspect.getsource(
                component.PreferenceUpdateFixture.exercise_update))).body[0]
            # Execute the actual authored runtime assertion, never a copied comparator.
            [statement] = [node for node in method.body if isinstance(node, ast.Expr)
                and isinstance(node.value, ast.Call) and node.value.args
                and isinstance(node.value.args[0], ast.Name) and node.value.args[0].id == 'saved']
            module = ast.Module(body=[copy.deepcopy(statement)], type_ignores=[])
            self._readback_assertion = compile(ast.fix_missing_locations(module),
                                              '<actual fixture saved assertion>', 'exec')
        exec(self._readback_assertion,
             {'self': self, 'before_document': before, 'saved': saved, 'expected': expected})

    def test_actual_CAS_readback_requires_scope_owner_and_keeps_persisted_shape(self):
        before, persisted, saved, expected = self.produced()
        # The old exact assertion demonstrably rejects the real producer output.
        with self.assertRaises(AssertionError):
            self.assertEqual(saved, expected)
        self.runtime_assertion(before, saved, expected)
        self.assertEqual(persisted['scopes'][0], before['scopes'][0])
        self.assertEqual(persisted['scopes'][1], {**before['scopes'][1], 'preferences': [expected]})
        self.assertNotIn('scope', persisted['scopes'][1]['preferences'][0])
        self.assertNotIn('owner', persisted['scopes'][1]['preferences'][0])
        self.assertEqual(saved['id'], component.SAVED_ID)
        self.assertEqual(saved['applies_to'], ['review'])
        self.assertNotEqual(persisted['revision'], before['revision'])

    def test_actual_runtime_assertion_refuses_missing_foreign_or_extra_authority(self):
        before, _, saved, expected = rules.produced_values()
        self.runtime_assertion(before, saved, expected)
        injuries = []
        for key in ('scope', 'owner'):
            value = copy.deepcopy(saved); value.pop(key); injuries.append(value)
        for key, replacement in (('scope', 'personal'), ('owner', {'kind': 'repository', 'id': 'foreign'}),
                                  ('owner', {'kind': 'personal', 'id': component.REPOSITORY}),
                                  ('id', 'foreign-id'), ('applies_to', ['implementation']),
                                  ('include', []), ('exclude', []), ('condition', 'foreign'),
                                  ('text', component.OLD_TEXT), ('extra', True)):
            value = copy.deepcopy(saved); value[key] = replacement; injuries.append(value)
        for value in injuries:
            with self.subTest(value=value), self.assertRaises(AssertionError):
                self.runtime_assertion(before, value, expected)

    def test_only_public_saved_assertion_changes_original_exercise(self):
        source = Path(component.__file__).read_text()
        new = "self.assertEqual(saved, {'scope': before_document['scopes'][1]['id'],\n                                 'owner': before_document['scopes'][1]['selector'], **expected})"
        self.assertEqual(source.count(new), 1)
        old = source.replace(new, 'self.assertEqual(saved, expected)')
        # Test metadata and import paths move with the suite. The original
        # exercise must still differ only at the public saved-value assertion.
        import hashlib
        import json
        exercise = next(node for node in ast.walk(ast.parse(old))
                        if isinstance(node, ast.FunctionDef) and node.name == 'exercise_update')
        def syntax(node):
            if isinstance(node, ast.AST):
                # Python 3.12 added this field; an empty list changes no syntax.
                return type(node).__name__, [(name, syntax(value)) for name, value in ast.iter_fields(node)
                                             if name != 'type_params' or value]
            if isinstance(node, list):
                return [syntax(value) for value in node]
            return repr(node)
        canonical = json.dumps(syntax(exercise), separators=(',', ':')).encode()
        self.assertEqual(hashlib.sha256(canonical).hexdigest(), '247b3e6d3c0e50792b468f5f0784917e81290f606ec448ef1881c7e8fc0c9cc1')
