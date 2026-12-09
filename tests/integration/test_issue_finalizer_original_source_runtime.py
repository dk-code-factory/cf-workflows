"""Tests that require the real agent-workflow engine."""
from test_issue_finalizer_original_source import *
import os
import ast
import copy
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from tests import issue_scripted_artifacts as scripted
from tests import issue_finalizer_original_artifacts as artifacts
from tests import issue_finalizer_original_runtime as runtime
from tests import issue_finalizer_original_observer as observer
from tests import test_issue_finalization as original_final
import test_issue_finalizer_original_source as _offline


def function(raw,name,cls=None):
    tree=ast.parse(raw)
    nodes=tree.body if cls is None else next(n for n in tree.body if isinstance(n,ast.ClassDef)and n.name==cls).body
    return next(n for n in nodes if isinstance(n,ast.FunctionDef)and n.name==name)


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE'),
    'requires exact genuine common/derivative artifact closure; mandatory component prerequisite')
class ActualArtifacts(unittest.TestCase):
    def test_actual_artifact_source_producer_join_and_no_stock_image_or_runtime_authority(self):
        p,a,receipt,version=artifacts.require_artifacts()
        self.assertEqual(version,'0.2.20');self.assertEqual(receipt['commit'],artifacts.COMMIT)
        self.assertEqual(len(receipt['fixture_sources']),8)
        self.assertEqual(a['cli']['sha256'],'a0ab723a62f5994bfc6251d17cbd8ed63585e8a6bdcf7e829a330c94b0302d3e')
        self.assertEqual(a['controller']['sha256'],'3797be2fa04b320d17a8c0fc393fb4bf675d9dda0cb24d4523ffe31c70b301d6')
        self.assertFalse(p['runtime_execution_authorized']);self.assertFalse(p['stock_image_consumed'])
        self.assertEqual(p['public_disposal'],'held-unregistered')
        self.assertEqual(p['bounds'],artifacts.BOUNDS)


    def test_actual_perform_enters_real_exercise_with_joined_identity_and_restores_globals(self):
        # No engine, plugin build or source staging: actual perform and actual
        # exercise run until installed() observes their real execution globals.
        # The sentinel is raised before the first external component operation.
        from types import ModuleType
        _,joined,receipt,_=artifacts.require_artifacts()
        original=ModuleType('I3_identity_entry_standin')
        original.COMMIT='historical';original.FINGERPRINT='historical';original.FIXTURES=Path('/historical')
        original.identity=object();prior=original.identity
        seen=[]
        test=self
        class Entry(unittest.TestCase):
            def setUp(inner):
                inner.cli=joined['cli']['path'];inner.controller=Path(joined['controller']['path'])
                def installed(host):
                    test.assertEqual(host,'codex')
                    actual=runtime.exercise.__globals__['identity']
                    test.assertIs(actual,original.identity)
                    value=actual(inner.cli,inner.controller)
                    test.assertEqual(value,{k:receipt[k]for k in
                        ('commit','source_fingerprint','fixture_sources','cli_sha256','binary_sha256')})
                    # A real foreign owned file must fail the same byte join.
                    with tempfile.TemporaryDirectory()as t:
                        foreign=Path(t)/'controller';foreign.write_bytes(b'foreign controller')
                        with test.assertRaisesRegex(ValueError,'execution artifacts differ'):
                            actual(inner.cli,foreign)
                    seen.append(value)
                    raise RuntimeError('I3 identity handoff reached before component effects')
                inner.installed=installed
        original.IssueAlternativesEngine=Entry
        loader=SimpleNamespace(loader=SimpleNamespace(exec_module=lambda module:None))
        self.assertNotIn('identity',runtime.__dict__)
        with patch.object(runtime.importlib.util,'spec_from_file_location',return_value=loader),\
             patch.object(runtime.importlib.util,'module_from_spec',return_value=original),\
             patch.object(runtime,'activated_source',side_effect=AssertionError('no staging')),\
             patch.object(runtime.subprocess,'run',side_effect=AssertionError('no process')),\
             self.assertRaisesRegex(AssertionError,'I3 identity handoff reached before component effects'):
            runtime.perform(self)
        self.assertEqual(len(seen),1)
        self.assertIs(original.identity,prior)
        self.assertEqual((original.COMMIT,original.FINGERPRINT,original.FIXTURES),
            ('historical','historical',Path('/historical')))
        self.assertNotIn('identity',runtime.__dict__)
