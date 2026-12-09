"""Tests that require the real agent-workflow engine."""
from test_selected_preparation_component import *
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from scripts.build_selected_source_request import build
from test_selected_authenticated_component_runtime import ENGINE_COMMIT, ENGINE_FINGERPRINT, WRAPPER
import test_selected_preparation_component as _offline

class SelectedPreparation(unittest.TestCase):
    def test_codex_original_compiler_and_assignment_join_authenticated_controls(self):
        engine=os.environ.get('CF_PLAN_ENGINE')
        if not engine:self.skipTest('requires explicit selected authenticated component artifact')
        self.qualify(False,engine)

    def test_claude_child_original_compiler_and_assignment_join_authenticated_controls(self):
        engine=os.environ.get('CF_PLAN_ENGINE')
        if not engine:self.skipTest('requires explicit selected authenticated component artifact')
        self.qualify(True,engine)

    def qualify(self, child, engine):
        with tempfile.TemporaryDirectory(prefix='cf-selected-preparation-') as directory, \
                tempfile.TemporaryDirectory(prefix='cf-sel-',dir='/tmp') as socket:
            base=Path(directory)
            packet=build(base/'request',child=child,prepare=True)
            request=json.loads((base/'request/request.json').read_bytes())
            original=request['inputs']['component']
            env={**os.environ,'TMPDIR':socket,'AW_CF_SELECTED_REQUEST':str(base/'request/request.json'),
                'AW_CF_SELECTED_REQUEST_SHA':packet['request_sha256'],'AW_CF_SELECTED_WRAPPER':str(WRAPPER),
                'AW_CF_SELECTED_WRAPPER_SHA':hashlib.sha256(WRAPPER.read_bytes()).hexdigest(),
                'AW_CF_SELECTED_EVIDENCE':str(base/'evidence')}
            observed=subprocess.run([engine,'-test.run=^TestAuthenticatedSelectedPreparedCFConsumer$',
                '-test.count=1','-test.timeout=18s','-test.v'],env=env,capture_output=True,text=True,timeout=20)
            self.assertEqual(observed.returncode,0,observed.stdout+observed.stderr)
            self.assertNotIn('SKIP',observed.stdout)
            report=json.loads((base/'evidence/selected-prepare.json').read_bytes())
            self.assertEqual(report['engine']['commit'],ENGINE_COMMIT)
            self.assertEqual(report['engine']['source_fingerprint'],ENGINE_FINGERPRINT)
            self.assertEqual(report['engine']['dirty'],'false')
            self.assertEqual(report['request_sha256'],packet['request_sha256'])
            self.assertEqual(report['wrapper_sha256'],env['AW_CF_SELECTED_WRAPPER_SHA'])
            self.assertEqual(report['provider_calls'],0);self.assertIs(report['actual_container'],False)
            self.assertEqual(report['execution_authority'],'none')
            self.assertEqual([event['operation'] for event in report['operations']],['get_current_run',
                'get_current_source_closure_v1','inspect_selected_component_controls_v1','get_current_run'])
            self.assertTrue(all(event['status']==200 for event in report['operations']))
            consumer=report['consumer'];prepared=consumer['prepared'];reader=consumer['reader']
            self.assertEqual(prepared['kind'],'cf-selected-prepared-initial-v1')
            self.assertEqual(prepared['execution_authority'],'none')
            self.assertEqual(prepared['task'],original['task']['id'])
            self.assertEqual(prepared['local_git_head'],original['preparation']['snapshot']['head'])
            self.assertEqual(prepared['local_git_tree'],original['preparation']['snapshot']['local_tree'])
            self.assertEqual((prepared['claims'],prepared['accepted_reports']),(0,0))
            self.assertEqual(prepared['plan'],'artifacts/'+prepared['plan_sha256']+'.json')
            self.assertEqual(consumer['controls']['selected_skill']['profile'],
                'claude-sdk@0.3.332/sonnet46-one-read-child-v1' if child else
                'codex-app-server@0.172.0/local-skill-no-delegation-v1')
            self.assertLess(reader['finished_ns'],reader['end_ns'])
            self.assertLessEqual(reader['end_ns']-reader['started_ns'],2_000_000_000)
            self.assertLessEqual(reader['end_ns'],report['caller_deadline']['end_ns'])
            print(json.dumps({'kind':'cf-selected-mounted-preparation-component-v1','required_child':child,
                              'record':report},sort_keys=True))
