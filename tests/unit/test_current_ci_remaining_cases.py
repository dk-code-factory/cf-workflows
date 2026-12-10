"""Source-only fixed case routing; scripted ports grant no runtime credit."""
import ast
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests import current_ci_remaining_cases as component
from tests import current_ci_5522_owned_wait as original_wait

CurrentCIWaitBoundary = component.CurrentCIWaitBoundary


class RemainingCurrentCISource(unittest.TestCase):
    def test_exact_original_bounds_and_missing_future_artifacts(self):
        value = component.source_binding()
        self.assertEqual(value['bounds'], {'work_seconds':45, 'foreground_seconds':30,
                                          'cleanup_seconds':15, 'piece_seconds':60})
        self.assertIsNone(value['engine_tuple'])
        self.assertIs(value['runtime_authorized'], False)
        self.assertEqual(component.CurrentCIWaitBoundary.__bases__, (original_wait.CurrentCIWaitBoundary,))

    def test_constructor_hold_precedes_every_parent_and_artifact_port(self):
        for name, host in [('success','codex'), ('failure','codex'),
                           ('configured-exception','codex'), ('success','claude')]:
            with self.subTest(name=name,host=host), \
                 patch.object(original_wait.CurrentCIWaitBoundary, '__init__') as parent, \
                 patch('tests.current_ci_5522_component.current_engine') as engine, \
                 patch('tests.current_ci_5522_component.current_receipt') as image:
                with self.assertRaisesRegex(ValueError, 'artifacts missing'):
                    component.CurrentCIWaitBoundary(self,name,host)
                parent.assert_not_called(); engine.assert_not_called(); image.assert_not_called()

    def test_original_three_method_bodies_have_only_fixed_boundary_substitution(self):
        root = Path(__file__).resolve().parents[1] / 'integration'
        old = ast.parse((root/'test_current_ci_5522_image_runtime.py').read_text())
        original = next(x for x in old.body if isinstance(x,ast.ClassDef) and x.name=='CurrentPublicCIRuntime')
        current = ast.parse((root/'test_current_ci_remaining_cases_runtime.py').read_text())
        fixed = next(x for x in current.body if isinstance(x,ast.ClassDef) and x.name=='RemainingCurrentCIRuntime')
        names = ['test_codex_five_cycle_failed_attempt_and_lookup_reentry',
                 'test_codex_configured_exception_and_lookup_reentry',
                 'test_claude_exact_head_success_and_lookup_reentry']
        self.assertEqual([x.name for x in fixed.body if isinstance(x,ast.FunctionDef)],names)
        for name in names:
            before = next(x for x in original.body if isinstance(x,ast.FunctionDef) and x.name==name)
            after = next(x for x in fixed.body if isinstance(x,ast.FunctionDef) and x.name==name)
            for node in ast.walk(after):
                if isinstance(node,ast.Name) and node.id=='CurrentCIWaitBoundary':
                    node.id='CurrentCIRuntimeBoundary'
            self.assertEqual(ast.dump(after,include_attributes=False),ast.dump(before,include_attributes=False))
        # The already-qualified first case remains in its original exact method.
        first = ast.parse((root/'test_current_ci_5522_owned_wait_runtime.py').read_text())
        first = next(x for x in first.body if isinstance(x,ast.ClassDef) and x.name=='CurrentCIWaitRuntime')
        self.assertEqual([x.name for x in first.body if isinstance(x,ast.FunctionDef)],
                         ['test_original_codex_success_and_lookup_reentry'])

    def test_each_fixed_case_reaches_same_wait_boundary_in_original_order(self):
        events=[]
        class ScriptedBoundary:
            def __init__(self,case,name='success',host='codex'):
                events.append(('constructor',name,host))
            def prepare(self):events.append(('prepare',))
            def execute(self):events.append(('execute',))
        # Directly call the authored methods with SCRIPTED expensive ports.
        # No unittest skip or runtime authority is bypassed for a real case.
        from tests import test_current_ci_remaining_cases_runtime as runtime
        with patch.object(runtime, 'CurrentCIWaitBoundary', ScriptedBoundary):
            for method in ('test_codex_five_cycle_failed_attempt_and_lookup_reentry',
                           'test_codex_configured_exception_and_lookup_reentry',
                           'test_claude_exact_head_success_and_lookup_reentry'):
                getattr(runtime.RemainingCurrentCIRuntime,method)(self)
        self.assertEqual(events,[('constructor','failure','codex'),('prepare',),('execute',),
            ('constructor','configured-exception','codex'),('prepare',),('execute',),
            ('constructor','success','claude'),('prepare',),('execute',)])

    def test_manifest_scope_mutations_and_changed_original_source_refuse(self):
        original=json.loads(component.MANIFEST.read_bytes())
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'manifest.json'
            for key,value in [('engine_tuple',{}),('runtime_authorized',True),
                              ('bounds',{**component.BOUNDS,'work_seconds':46}),
                              ('cases',[['success','codex']])]:
                changed={**original,key:value};raw=json.dumps(changed).encode();path.write_bytes(raw)
                with patch.object(component,'MANIFEST',path),patch.object(component,'MANIFEST_SHA256',hashlib.sha256(raw).hexdigest()):
                    with self.assertRaisesRegex(ValueError,'scope differs'):component.source_binding()
            changed=json.loads(json.dumps(original));first=next(iter(changed['source_files']))
            changed['source_files'][first]['sha256']='0'*64
            raw=json.dumps(changed).encode();path.write_bytes(raw)
            with patch.object(component,'MANIFEST',path),patch.object(component,'MANIFEST_SHA256',hashlib.sha256(raw).hexdigest()):
                with self.assertRaisesRegex(ValueError,'source differs'):component.source_binding()


def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
