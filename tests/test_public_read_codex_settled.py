"""Current source controls; the original public Codex Read runtime remains separately gated."""
import copy
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cf_workflows import admission, runtime_package
from tests import installed_feedback_fixture as original
from tests import public_read_codex_settled as driver
from tests.public_read_codex_settled import COUNTS
from tests.public_entry_read_component import ReadCodexTerminal


class ReadCodexSettledSource(unittest.TestCase):
    def test_closed_original_request_engine_image_and_limits(self):
        value = driver.source_binding()
        self.assertEqual(value['engine_tuple']['engine_identity']['commit'], 'e6130f84ef893bff105eed467641ff18b46e50af')
        self.assertEqual(value['engine_tuple']['engine_identity']['version'], '0.2.20')
        self.assertEqual(value['request_sha256'], admission.digest(original.public_request()))
        self.assertEqual(driver.CurrentReadCodexTerminal.host_target, 'codex')
        self.assertIs(driver.CurrentReadCodexTerminal.start_original, ReadCodexTerminal.start_original)
        self.assertIs(driver.CurrentReadCodexTerminal.terminal_evidence, ReadCodexTerminal.terminal_evidence)
        self.assertEqual(driver.facade().public_request(), original.public_request())
        self.assertEqual(driver.facade().deployment(), original.deployment())

    def test_actual_staged_callers_source_inventory_and_closure(self):
        from cf_workflows import dk_pr_fix
        with tempfile.TemporaryDirectory() as directory:
            project = driver.facade().stage(Path(directory) / 'project')
            record = admission.load_json((project / runtime_package.MODULES / 'source-installation.json').read_bytes())
            self.assertIn('engine-version: 0.2.20', record['descriptor'])
            for name,count in COUNTS.items():
                raw = (project / name).read_bytes()
                self.assertEqual(raw.count(b'caller-deadline: original-context-v1'), count)
                self.assertEqual(raw.count(b'/actions/helpers/current_ci_ingress.py'), count)
            for name,digest in record['files'].items():
                self.assertEqual(hashlib.sha256((project / name).read_bytes()).hexdigest(), digest, name)
            closure = admission.load_json((project / dk_pr_fix.CLOSURE).read_bytes())
            self.assertEqual(closure['files'], dk_pr_fix.closure_digests(project))

    def test_foreign_source_engine_or_image_refuses_before_preparation(self):
        value = driver.source_binding()
        with patch.object(driver, 'current_engine', side_effect=ValueError('foreign engine')):
            with self.assertRaisesRegex(ValueError, 'foreign engine'): driver.qualified_inputs()
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / 'receipt.json';image.write_bytes(b'{}')
            with patch.object(driver, 'current_engine', return_value=value['engine_tuple']), \
                    patch.dict(os.environ, {'CF_F03F_IMAGE_RECEIPT':str(image)}):
                with self.assertRaisesRegex(ValueError, 'image receipt differs'): driver.qualified_inputs()
            manifest = Path(directory) / 'manifest.json'; altered = copy.deepcopy(value)
            altered['source_files'][next(iter(altered['source_files']))] = '0'*64
            manifest.write_bytes(admission.canonical(altered))
            with patch.object(driver, 'MANIFEST', manifest), \
                    patch.object(driver, 'MANIFEST_SHA256', hashlib.sha256(manifest.read_bytes()).hexdigest()):
                with self.assertRaisesRegex(ValueError, 'consumed source differs'): driver.source_binding()


    def test_zero_root_pre_admission_inventory_never_credits_dispatched_attempt(self):
        with tempfile.TemporaryDirectory() as directory:
            c=driver.CurrentReadCodexTerminal.__new__(driver.CurrentReadCodexTerminal)
            c.workspace=Path(directory);c.namespace=Path(directory)/'state';c.receipt={};c.completed=False
            path=c.workspace/'.agent-workflow/state.db';path.parent.mkdir()
            with sqlite3.connect(path) as db:db.execute('CREATE TABLE runs (id TEXT)')
            c.capture_deadline_proof()
            self.assertEqual(c.receipt['actual_original_helper_deadline_proof'],{'status':'not-admitted','roots':0})
            c.receipt['caller_deadline_cli_ingresses']=[{'end_ns':1}]
            with self.assertRaisesRegex(ValueError,'admitted attempt'):c.capture_deadline_proof()


    def test_original_procedure_and_obligation_guards_are_preserved(self):
        from tests.installed_feedback_component import FeedbackBoundary
        self.assertIs(driver.CurrentReadCodexTerminal.start_original,ReadCodexTerminal.start_original)
        self.assertIs(driver.CurrentReadCodexTerminal.terminal_result,ReadCodexTerminal.terminal_result)
        self.assertIs(driver.CurrentReadCodexTerminal.terminal_evidence,ReadCodexTerminal.terminal_evidence)
        self.assertIsNot(driver.CurrentReadCodexTerminal.observe_root,FeedbackBoundary.observe_root)
        self.assertIs(driver.CurrentReadCodexTerminal.owned_get,FeedbackBoundary.owned_get)
        self.assertEqual(driver.facade().public_request()['inputs']['request']['authorizations'],{})
        value=driver.source_binding()
        self.assertEqual(value['operations'],['snapshot_request','prepare','alignment_gate','claim',
            'native_accept','task_status','coverage','completion'])
        self.assertEqual(value['native_tasks'],1)

    def test_retention_does_not_run_leaf_deletion_or_change_readonly_modes(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); target=root/'installation';target.mkdir();target.chmod(0o555)
            c=driver.CurrentReadCodexTerminal.__new__(driver.CurrentReadCodexTerminal)
            c.base=root;c.receipt={};c.temp=SimpleNamespace(cleanup=lambda: self.fail('delete attempted'))
            c._dispose_base()
            self.assertEqual(target.stat().st_mode & 0o777,0o555)
            self.assertEqual(c.receipt['base_disposal'],'retained-full-private-capture')
            target.chmod(0o700)



class _ObservationClock:
    def __init__(self):
        self.now=10.0;self.sleeps=[];self.early=False
    def monotonic(self):return self.now
    def sleep(self,seconds):
        self.sleeps.append(seconds)
        self.now+=seconds/2 if self.early else seconds
        self.early=False


class ReadObserverCadence(unittest.TestCase):
    def component(self, clock, latency=0):
        c=driver.CurrentReadCodexTerminal.__new__(driver.CurrentReadCodexTerminal)
        c.receipt={};c.deadline=55.0;c.case=self
        c.public_fixture=lambda:SimpleNamespace(WORKFLOW='workflows/feedback-read.yml')
        def budget(limit):
            remaining=c.deadline-clock.monotonic()
            if remaining<=0:raise TimeoutError('original work end')
            return min(limit,remaining)
        c.budget=budget
        starts=[]
        def get(path,expected,**kwargs):
            self.assertEqual(path,'/runs/'+'a'*32)
            self.assertEqual(expected,{'version':1,'id':'a'*32,'origin_run_id':'a'*32,
                'execution_generation':1,'workflow_ref':'workflows/feedback-read.yml','native_plan_sha':'b'*64})
            stamp=clock.monotonic();starts.append(stamp)
            clock.now+=latency
            c.receipt.setdefault('run_observations',[]).append({'path':path,'started_monotonic':stamp})
            return {'id':'a'*32,'status':'running','fresh_get':len(starts)}
        c.owned_get=get
        return c,starts

    def response(self):return {'run_id':'a'*32,'engine_status':{'plan_identity':'b'*64}}









    def test_real_clock_request_entry_cadence_with_one_existing_absolute_end(self):
        import time
        clock=_ObservationClock();clock.monotonic=time.monotonic;clock.sleep=time.sleep
        clock.now=time.monotonic();c,starts=self.component(clock);c.deadline=time.monotonic()+10
        # The finite stub models only an original successful GET diagnostic;
        # production socket/peer/watchdog guards remain inherited and unchanged.
        with patch.object(driver,'time',clock):c.observe_root(self.response());c.observe_root(self.response())
        self.assertGreaterEqual(starts[1]-starts[0],1.0)
        self.assertGreaterEqual(starts[1]-starts[0],.5)  # Original minimum remains respected.
        self.assertEqual(len(starts),2)

    def test_terminal_checks_and_original_runtime_bounds_remain_mandatory(self):
        self.assertIs(driver.CurrentReadCodexTerminal.start_original,ReadCodexTerminal.start_original)
        self.assertIs(driver.CurrentReadCodexTerminal.terminal_result,ReadCodexTerminal.terminal_result)
        self.assertIs(driver.CurrentReadCodexTerminal.terminal_evidence,ReadCodexTerminal.terminal_evidence)
        self.assertEqual(driver.source_binding()['bounds'],{'work_seconds':45,'foreground_seconds':30,
            'cleanup_seconds':15,'piece_seconds':60})
        self.assertEqual(driver.source_binding()['native_tasks'],1)
        from tests.installed_feedback_component import FeedbackBoundary
        self.assertIs(driver.CurrentReadCodexTerminal.owned_get,FeedbackBoundary.owned_get)


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_F03F_RUN_BOUNDARIES') == '1',
                     'one separately approved original Codex Read terminal attempt required')
class CurrentReadCodexRuntime(unittest.TestCase):
    def test_original_terminal_warm_and_cold_same_attempt(self):
        component=driver.CurrentReadCodexTerminal(self);component.prepare();component.execute()
