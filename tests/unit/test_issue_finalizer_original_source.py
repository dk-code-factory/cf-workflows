"""I3 component source checks. Engine rows/ports below are explicitly SCRIPTED.

Real helper application journals and private-copy reads are exercised; this
module provides no engine/session/finalizer runtime qualification.
"""
from tests.issue_historical_source import authored_two_step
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


def function(raw,name,cls=None):
    tree=ast.parse(raw)
    nodes=tree.body if cls is None else next(n for n in tree.body if isinstance(n,ast.ClassDef)and n.name==cls).body
    return next(n for n in nodes if isinstance(n,ast.FunctionDef)and n.name==name)


class Source(unittest.TestCase):
    def test_original_exercise_AST_exact_after_only_two_counts_and_pre_recovery_observation_removed(self):
        old=function((artifacts.ROOT/'original_engine.py').read_text(),'exercise','IssueAlternativesEngine')
        new=function(Path(runtime.__file__).read_text(),'exercise')
        removed=0
        for n in list(new.body):
            if isinstance(n,ast.Assign)and isinstance(n.value,ast.Call)and isinstance(n.value.func,ast.Attribute)and isinstance(n.value.func.value,ast.Name)and n.value.func.value.id=='observer':
                self.assertEqual(n.value.func.attr,'observe');new.body.remove(n);removed+=1
        self.assertEqual(removed,1)
        for n in ast.walk(new):
            if isinstance(n,ast.Call)and isinstance(n.func,ast.Name)and n.func.id=='Counter'and n.keywords:
                extra=[k for k in n.keywords if k.arg in ('issue_alternatives_finalize','issue_alternatives_commit_finalization')]
                self.assertEqual({k.arg:ast.literal_eval(k.value)for k in extra},
                    {'issue_alternatives_finalize':1,'issue_alternatives_commit_finalization':1})
                n.keywords=[k for k in n.keywords if k not in extra]
        self.assertEqual(ast.dump(new),ast.dump(old))
        actual=Path(runtime.__file__).read_text()
        self.assertIn('activated_source(source)',actual)
        self.assertNotIn('held_original',actual)
        self.assertNotIn('source_variant',actual)
        self.assertNotIn('sqlite3.connect',actual)


    @authored_two_step
    def test_SCRIPTED_actual_strict_artifact_reader_joins_temporary_bytes_and_receipt(self):
        # SCRIPTED metadata, actual unchanged strict reader, no binary executes.
        retained=json.loads(artifacts.PROFILE.read_bytes())
        with scripted.fixture(artifacts)as expected:
            profile,joined,receipt,version=artifacts.require_artifacts()
            self.assertEqual(profile,expected);self.assertEqual(version,'0.2.20')
            self.assertEqual((receipt['cli_sha256'],receipt['binary_sha256']),
                (scripted.sha(joined['cli']['path']),scripted.sha(joined['controller']['path'])))
            self.assertEqual(receipt['fixture_sources'],profile['producer_sources'])
            self.assertEqual(set(receipt),{'commit','source_fingerprint','fixture_sources','cli_sha256',
                'binary_sha256','compiler','flags','environment_sha256'})
            self.assertFalse(profile['runtime_execution_authorized'])
            self.assertEqual(profile['public_disposal'],'held-unregistered')
            self.assertEqual(set(profile['source_files']),set(retained['source_files']))
            self.assertEqual(set(profile['source_files']),set(artifacts.SOURCES))
            self.assertEqual(profile['source_files'],
                {name:scripted.sha(artifacts.SOURCE/name)for name in artifacts.SOURCES})
            stale=copy.deepcopy(expected);stale['source_files']['cf_workflows/recovery.py']='0'*64
            with patch.object(artifacts,'PROFILE',SimpleNamespace(read_bytes=lambda:json.dumps(stale).encode())),\
                 self.assertRaisesRegex(ValueError,'^original I3 current source differs$'):
                artifacts.require_artifacts()
            # Exercise both an escaped descriptor through the real reader and
            # direct metadata inspection of the genuine retained controller.
            bad=copy.deepcopy(expected);bad['common_artifacts']['cli']=retained['common_artifacts']['cli']
            with patch.object(artifacts,'PROFILE',SimpleNamespace(read_bytes=lambda:json.dumps(bad).encode())),\
                 self.assertRaisesRegex(AssertionError,'retained machine artifact'):
                artifacts.require_artifacts()
            with self.assertRaisesRegex(AssertionError,'retained machine artifact'):
                Path(retained['common_artifacts']['controller']['path']).lstat()
    @authored_two_step
    def test_SCRIPTED_actual_perform_preserves_real_exercise_globals_without_component_effects(self):
        # Reuse the exact original actual-global handoff assertions, under an
        # explicit temp SCRIPTED profile. The strict reader is never replaced.
        from test_issue_finalizer_original_source_runtime import ActualArtifacts
        with scripted.fixture(artifacts):
            ActualArtifacts.test_actual_perform_enters_real_exercise_with_joined_identity_and_restores_globals(self)

    def injury(self,change,pattern):
        with scripted.fixture(artifacts)as original:
            p=copy.deepcopy(original);change(p)
            with patch.object(artifacts,'PROFILE',SimpleNamespace(read_bytes=lambda:json.dumps(p).encode())),\
                 patch.object(runtime.importlib.util,'spec_from_file_location',side_effect=AssertionError('no old fixture load')),\
                 self.assertRaisesRegex((ValueError,FileNotFoundError),pattern):runtime.perform(self)

    @authored_two_step
    def test_missing_artifact_refuses_before_original_fixture_import(self):
        with tempfile.TemporaryDirectory()as t:
            self.injury(lambda p:p['common_artifacts']['controller'].update(path=str(Path(t)/'missing')),'missing')
    @authored_two_step
    def test_mutated_artifact_refuses_before_original_fixture_import(self):
        self.injury(lambda p:p['common_artifacts']['controller'].update(sha256='0'*64),'artifact bytes')


class Observed(unittest.TestCase):
    def setUp(self):
        # Use the original full Walk/application Ledger, only engine RPC is SCRIPTED.
        self.f=original_final.IssueFinalization(methodName='runTest');self.f.setUp();self.addCleanup(self.f.doCleanups)
        rpc=self.f.rpc
        def five(envelope):
            call=rpc(envelope)
            def respond(*args):
                value=call(*args)
                if value.get('kind')=='helper-native-handles-v1':
                    for i,h in enumerate(value['handles']):
                        h['messages']=[m for m in h['messages']if m['status']=='succeeded']
                        h['messages'][0]['session_fingerprint']=observer.hashlib.sha256(
                            ('scripted-session'+str(i)).encode()).hexdigest()
                return value
            return respond
        self.f.rpc=five
        self.output=self.f.finalize()['result']['output']
        from prfix.core import Ledger,state_directory
        self.namespace=state_directory(self.f.repo)
        with Ledger(self.f.repo,self.f.plan['logical_run'],None,read_only=True)as ledger:
            self.operations=[dict(r)for r in ledger.db.execute('SELECT * FROM operations')]
        root=self.f.current['root_run_id'];self.calls=[{'caller_deadline':{'end_ns':1},'runtime_owner':{'run_id':root}}];scope=self.output['native_handles'];start='2026-12-06T12:00:00Z';finish='2026-12-06T12:00:01Z'
        def row(v,**columns):return {**columns,'record':json.dumps(v).encode()}
        def action(step,operation,payload,begin,end):
            attempt={'id':('9'if step=='finalize'else'7')*32,'status':'succeeded','started_at':begin,'finished_at':end}
            return row({'context':{'run_id':root,'job_id':'finalize_assessments','step_id':step,
                'iteration':1,'attempt_id':attempt['id']},'attempt':attempt,'state':'completed',
                'input':{'operation':operation,'payload':payload},'result':{'output':self.output}})
        self.data={'runs':[row({'status':'succeeded'},id=root,snapshot=json.dumps({'caller_deadline':{'end_ns':1}}))],
            'action_attempts':[action('finalize','issue_alternatives_finalize',{},start,finish),
                action('commit_finalization','issue_alternatives_commit_finalization',{'closure':self.output},finish,finish)],
            'attempts':[],'workers':[],'messages':[],'native_handle_workers':[],
            'native_handle_scopes':[row({'root_run_id':root,'native_plan_identity':scope['native_plan_identity'],
                'capture_identity':scope['capture_identity'],'job':'finalize_assessments','step':'finalize'},id=scope['scope_digest'])]}
        for i,h in enumerate(scope['handles']):
            worker='worker'+str(i);session='scripted-session'+str(i)
            self.data['attempts'].append(row({'agent_task':{'agent':h['agent']}},id=h['attempt_id'],status='succeeded'))
            self.data['workers'].append({'id':worker,'status':'closed'})
            message=h['messages'][0];message['session_fingerprint']=observer.hashlib.sha256(session.encode()).hexdigest()
            self.data['messages'].append(row({'status':'succeeded','execution_generation':message['generation'],
                'result':{'session_id':session}},id=message['message_id']))
            self.data['native_handle_workers'].append({'worker_id':worker,'scope_id':scope['scope_digest']})

    def check(self):
        return observer.check(self.data,self.operations,self.f.current['root_run_id'],
            self.f.current['native_plan_identity'],json.dumps(self.f.original).encode(),self.namespace,2,self.calls)

    def test_real_application_finalizer_pair_and_scripted_engine_shape_join_before_recovery(self):
        self.assertEqual(self.check()['kind'],'actual-original-finalizer-before-recovery')
        self.assertEqual(self.f.mutations,1)


    def test_actual_private_SQL_cuts_and_blob_inventory_leave_both_sources_unchanged(self):
        import shutil
        import time
        from prfix.core import ledger_path
        with tempfile.TemporaryDirectory()as temporary:
            workspace=Path(temporary);parent=workspace/'.agent-workflow';parent.mkdir()
            engine=parent/'state.db'
            with sqlite3.connect(engine)as db:
                for table in ('runs','attempts','action_attempts','workers','messages','invocations','native_handle_scopes','native_handle_workers'):
                    rows=self.data.get(table,[])
                    keys=list(rows[0])if rows else ['unused']
                    db.execute('CREATE TABLE '+table+'('+','.join(keys)+')')
                    for row in rows:db.execute('INSERT INTO '+table+' VALUES('+','.join('?'for _ in keys)+')',tuple(row[k]for k in keys))
            db.close()
            source=ledger_path(self.namespace,self.f.plan['logical_run'])
            actual=ledger_path(self.namespace,'original_issue');shutil.copyfile(source,actual)
            before={str(p):p.read_bytes()for p in (engine,actual)}
            real=sqlite3.connect;seen=[]
            def private(path,*args,**kwargs):
                self.assertNotIn(str(workspace),str(path));self.assertNotIn(str(self.namespace),str(path))
                seen.append(str(path));return real(path,*args,**kwargs)
            case=SimpleNamespace(base=workspace)
            with patch.object(observer.issue_assessment_recovery.sqlite3,'connect',side_effect=private):
                proof=observer.observe(case,workspace,self.namespace,self.f.current['root_run_id'],
                    self.f.current['native_plan_identity'],json.dumps(self.f.original).encode(),time.monotonic()+2,self.calls)
            self.assertEqual(len(seen),2)
            self.assertEqual(before,{str(p):p.read_bytes()for p in (engine,actual)})
            self.assertFalse(Path(str(engine)+'-shm').exists());self.assertFalse(Path(str(actual)+'-shm').exists())
            inventory=json.loads((workspace/'actual original finalizer inventory.json').read_bytes())
            self.assertEqual(inventory['scope_fences'][0]['record']['kind'],'sqlite-blob-base64-v1')
            self.assertEqual(proof['root'],self.f.current['root_run_id'])




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
