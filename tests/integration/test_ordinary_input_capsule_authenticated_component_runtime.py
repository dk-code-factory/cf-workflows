"""Tests that require the real agent-workflow engine."""
from test_ordinary_input_capsule_authenticated_component import *
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import test_ordinary_input_capsule_authenticated_component as _offline

class OrdinaryCapsuleAuthenticated(unittest.TestCase):
    def setUp(self):
        selected=os.environ.get('CF_PLAN_ENGINE')
        if not selected:self.skipTest('requires explicit frozen authenticated capsule helper test artifact')
        supplied=os.environ.get('CF_ORDINARY_CAPSULE_TUPLE')
        if not supplied:raise AssertionError('missing frozen capsule component tuple')
        self.tuple_path=Path(supplied)
        self.binding=json.loads(self.tuple_path.read_bytes())
        self.engine=Path(selected).resolve(strict=True)
        expected=self.binding['probe']
        self.assertEqual(self.engine,Path(expected['path']))
        self.assertEqual(hashlib.sha256(self.engine.read_bytes()).hexdigest(),expected['sha256'])
        self.assertEqual(hashlib.sha256(WRAPPER.read_bytes()).hexdigest(),self.binding['wrapper_sha256'])
        self.assertEqual(self.binding['bounds'],{'caller_seconds':15,'reader_seconds':2,'component_seconds':15})

    def test_actual_original_inputs_prepare_recovery_checkpoint_and_refusals(self):
        packet=self.binding['packet'];raw=Path(packet['path']).read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),packet['sha256'])
        original=json.loads(raw)
        with tempfile.TemporaryDirectory(prefix='cf-ordinary-capsule-') as temp, \
                tempfile.TemporaryDirectory(prefix='cf-oc-',dir='/tmp') as short:
            evidence=Path(temp)/'evidence'
            env={**os.environ,'TMPDIR':short,'AW_CF_ORDINARY_CAPSULE_PACKET':packet['path'],
                'AW_CF_ORDINARY_CAPSULE_PACKET_SHA':packet['sha256'],
                'AW_CF_ORDINARY_CAPSULE_WRAPPER':str(WRAPPER),
                'AW_CF_ORDINARY_CAPSULE_WRAPPER_SHA':self.binding['wrapper_sha256'],
                'AW_CF_ORDINARY_CAPSULE_EVIDENCE':str(evidence)}
            timeout=None
            try:
                result=subprocess.run([str(self.engine),'-test.run=^TestAuthenticatedOrdinaryInputCapsulePrepare$',
                    '-test.count=1','-test.timeout=15s','-test.v'],env=env,capture_output=True,timeout=17)
            except subprocess.TimeoutExpired as error:
                timeout=error
                result=subprocess.CompletedProcess(error.cmd,None,error.stdout or b'',error.stderr or b'')
            # Retain original failures before any assertions or interpretation.
            retain=os.environ.get('CF_ORDINARY_CAPSULE_ARTIFACTS')
            if retain:
                out=Path(retain);out.mkdir(mode=0o700,parents=True,exist_ok=False)
                (out/'stdout').write_bytes(result.stdout);(out/'stderr').write_bytes(result.stderr)
                (out/'actual-returncode.json').write_text(json.dumps({'returncode':result.returncode,'timed_out':timeout is not None})+'\n')
                import shutil
                if evidence.exists():shutil.copytree(evidence,out/'evidence')
            if timeout is not None:raise timeout
            self.assertEqual(result.returncode,0,(result.stdout+result.stderr).decode(errors='replace'))
            self.assertNotIn(b'SKIP',result.stdout)
            report=json.loads((evidence/'prepare.json').read_bytes())
            self.assertEqual(report['engine'],self.binding['engine'])
            self.assertEqual(report['packet_sha256'],packet['sha256'])
            self.assertEqual(report['original_request_sha256'],original['original_request_sha256'])
            self.assertEqual(report['execution_authority'],'none')
            self.assertEqual(report['provider_calls'],0);self.assertIs(report['actual_container'],False)
            records=report['records']
            self.assertEqual([r['mode'] for r in records],['prepare','reentry','checkpoint','changed-checkpoint',
                'changed-input','foreign-request','stale-owner','expired','changed-mount','final-revoked'])
            self.assertEqual(records[0]['original_result_sha256'],records[1]['original_result_sha256'])
            for record in records[:2]:
                self.assertEqual((record['claims'],record['accepted_reports']),(0,0))
                self.assertEqual(record['preparation_receipts'],1)
                reader=record['reader']
                self.assertLess(reader['finished_ns'],reader['end_ns'])
                self.assertLessEqual(reader['end_ns'],reader['caller_end_ns'])
                self.assertLessEqual(reader['end_ns']-reader['started_ns'],2_000_000_000)
            self.assertTrue(records[2]['valid']);self.assertFalse(records[3]['valid'])
            self.assertTrue(all(r['refused'] and r['preparation_receipts']==1 for r in records[4:]))
            before,after=report['original_current_run'],report['recovered_current_run']
            self.assertEqual(before['original_action'],after['original_action'])
            self.assertGreater(after['runtime_owner']['generation'],before['runtime_owner']['generation'])
            self.assertEqual(before['native_plan_identity'],after['native_plan_identity'])
            self.assertEqual(hashlib.sha256(Path(packet['path']).read_bytes()).hexdigest(),packet['sha256'])
            self.assertEqual(hashlib.sha256(self.engine.read_bytes()).hexdigest(),self.binding['probe']['sha256'])
            print(json.dumps(report,sort_keys=True))
