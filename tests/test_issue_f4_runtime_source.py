"""Source fit only; retained source and exact entry call grant no engine credit."""
import ast
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests import issue_f4_runtime as fixed


class F4RuntimeSource(unittest.TestCase):
    def test_qualified_artifacts_are_absent_and_neither_entry_can_cross_hold(self):
        value=fixed.contract()
        self.assertIsNone(value['common_artifacts']);self.assertIsNone(value['disposition_artifacts'])
        for host in ('codex','claude'):
            with patch.object(fixed,'original_source',side_effect=AssertionError('no original fixture load')),\
                 self.assertRaisesRegex(ValueError,'artifacts are missing'):
                fixed.compatibility(self,host)

    def test_foreign_bounds_source_and_artifact_shape_fail_before_fixture_load(self):
        original=json.loads(fixed.PROFILE.read_bytes())
        for change in (lambda v:v.update(original_caller_seconds=True),
                       lambda v:v.update(authenticated_read_seconds=3),
                       lambda v:v.update(engine_commit='0'*40),
                       lambda v:v.update(public_disposal='enabled'),
                       lambda v:v['retained_sources'].update({'original_engine.py':'0'*64}),
                       lambda v:v.update(common_artifacts={'cli':'caller-supplied'})):
            damaged=json.loads(json.dumps(original));change(damaged)
            with tempfile.TemporaryDirectory() as temporary:
                path=Path(temporary)/'profile.json';path.write_text(json.dumps(damaged))
                with patch.object(fixed,'PROFILE',path),\
                     patch.object(fixed,'original_source',side_effect=AssertionError('no fixture load')),\
                     self.assertRaises(ValueError):
                    fixed.compatibility(self,'codex')

    def test_existing_original_exercise_keeps_strict_deadline_and_recovery_body(self):
        raw=(fixed.ROOT/'original_engine.py').read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),fixed.contract()['retained_sources']['original_engine.py'])
        tree=ast.parse(raw)
        cls=next(node for node in tree.body if isinstance(node,ast.ClassDef) and node.name=='IssueAlternativesEngine')
        exercise=next(node for node in cls.body if isinstance(node,ast.FunctionDef) and node.name=='exercise')
        defaults={arg.arg:default for arg,default in zip(exercise.args.kwonlyargs,exercise.args.kw_defaults)}
        self.assertIs(defaults['require_original_deadline'].value,True)
        text=ast.get_source_segment(raw.decode(),exercise)
        for actual in ('manifest=recovery.backup','recovery.restore(',"self.assertEqual(len(terminal['attempts']),5)",
                       "self.assertEqual(owner['root_run_id'],root)",'if require_original_deadline:self.assertTrue(deadline_ok,deadline_evidence)'):
            self.assertIn(actual,text)
        calltree=ast.parse(Path(fixed.__file__).read_text())
        calls=[node for node in ast.walk(calltree) if isinstance(node,ast.Call) and
               isinstance(node.func,ast.Attribute) and node.func.attr=='exercise']
        self.assertEqual(len(calls),1)
        call=calls[0]
        self.assertEqual({k.arg:ast.literal_eval(k.value) for k in call.keywords},
                         {'entry':'dk-alternatives-review','lost_ack':True})
