import os
"""I3 component source checks. Engine rows/ports below are explicitly SCRIPTED.

Real helper application journals and private-copy reads are exercised; this
module provides no engine/session/finalizer runtime qualification.
"""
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
    def test_SCRIPTED_actual_perform_preserves_real_exercise_globals_without_component_effects(self):
        # Reuse the exact original actual-global handoff assertions, under an
        # explicit temp SCRIPTED profile. The strict reader is never replaced.
        with scripted.fixture(artifacts):
            ActualArtifacts.test_actual_perform_enters_real_exercise_with_joined_identity_and_restores_globals(self)

    def injury(self,change,pattern):
        with scripted.fixture(artifacts)as original:
            p=copy.deepcopy(original);change(p)
            with patch.object(artifacts,'PROFILE',SimpleNamespace(read_bytes=lambda:json.dumps(p).encode())),\
                 patch.object(runtime.importlib.util,'spec_from_file_location',side_effect=AssertionError('no old fixture load')),\
                 self.assertRaisesRegex((ValueError,FileNotFoundError),pattern):runtime.perform(self)

    def test_null_artifacts_refuse_before_original_fixture_import(self):
        self.injury(lambda p:p.update(common_artifacts=None),'artifacts missing')
    def test_missing_artifact_refuses_before_original_fixture_import(self):
        with tempfile.TemporaryDirectory()as t:
            self.injury(lambda p:p['common_artifacts']['controller'].update(path=str(Path(t)/'missing')),'missing')
    def test_mutated_artifact_refuses_before_original_fixture_import(self):
        self.injury(lambda p:p['common_artifacts']['controller'].update(sha256='0'*64),'artifact bytes')
    def test_foreign_source_refuses_before_original_fixture_import(self):
        self.injury(lambda p:p.update(engine_commit='0'*40),'source hold')
    def test_foreign_producer_refuses_before_original_fixture_import(self):
        self.injury(lambda p:p['producer_sources'].update({'bridge.go':'0'*64}),'producer source')
    def test_current_source_removal_refuses_before_original_fixture_import(self):
        self.injury(lambda p:p['source_files'].pop('tests/issue_finalizer_source.py'),'current source')
    def test_changed_original_end_or_permission_profile_refuses_before_original_fixture_import(self):
        self.injury(lambda p:p['bounds'].update(original_caller_seconds=181),'bounds')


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

    def test_missing_or_uncertain_application_receipt_never_qualifies_closed_engine_labels(self):
        next(r for r in self.operations if r['kind']=='issue_assessment_finalization')['state']='uncertain'
        with self.assertRaisesRegex(AssertionError,'incomplete'):self.check()

    def test_actual_open_worker_refuses_even_when_finalizer_output_claims_closed(self):
        self.data['workers'][0]['status']='ready'
        with self.assertRaisesRegex(AssertionError,'writer remains'):self.check()

    def test_wrong_physical_action_order_refuses_before_recovery(self):
        a=json.loads(self.data['action_attempts'][1]['record']);a['attempt']['started_at']='2026-12-06T11:59:59Z'
        self.data['action_attempts'][1]['record']=json.dumps(a).encode()
        with self.assertRaisesRegex(AssertionError,'source order'):self.check()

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

    def test_successful_private_read_expiring_same_end_cannot_publish_inventory(self):
        import time
        clock=[100.0]
        real=observer.issue_assessment_recovery._read_store
        from contextlib import contextmanager
        from prfix.core import ledger_path
        source=ledger_path(self.namespace,self.f.plan['logical_run'])
        @contextmanager
        def late(path):
            with real(source)as pair:yield pair
            clock[0]=102.0
        with tempfile.TemporaryDirectory()as t:
            case=SimpleNamespace(base=Path(t))
            with patch.object(observer.cuts,'engine',return_value=self.data),\
                 patch.object(observer.issue_assessment_recovery,'_read_store',side_effect=late),\
                 patch.object(observer.time,'monotonic',side_effect=lambda:clock[0]),\
                 self.assertRaisesRegex(AssertionError,'same original'):
                observer.observe(case,Path(t),self.namespace,self.f.current['root_run_id'],
                    self.f.current['native_plan_identity'],json.dumps(self.f.original).encode(),101.0,self.calls)
            self.assertFalse((Path(t)/'actual original finalizer inventory.json').exists())

    def test_actual_helper_end_cannot_exceed_earlier_persisted_root_bound(self):
        self.calls[0]['caller_deadline']['end_ns']=2
        # Still <= the original observer/caller cap; persisted original bound is1.
        with self.assertRaisesRegex(AssertionError,'persisted original root bound'):self.check()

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
