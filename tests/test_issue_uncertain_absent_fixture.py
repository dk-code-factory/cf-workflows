import os
"""Real rollback/restore fixture controls; authenticated engine RPCs are SCRIPTED."""
import copy
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import test_issue_unknown_absent_restore as retained
from cf_workflows import recovery
from tests import issue_scripted_artifacts as scripted
from prfix import capture,core,issue_deadline,issue_disposition as disposal,runtime_controls as runtime

ROOT=Path(__file__).parent/'fixtures/issue_alternatives/uncertain_absent'
spec=importlib.util.spec_from_file_location('fixed_unknown_absent_observer',ROOT/'observer.py')
observer=importlib.util.module_from_spec(spec);spec.loader.exec_module(observer)


class UncertainAbsentFixture(unittest.TestCase):
    def helper(self):
        value=retained.UnknownAbsentRestore('runTest');self.addCleanup(value.doCleanups);value.setUp()
        control=value.base/'fixed-control';control.mkdir(mode=0o700)
        return value,control

    def call(self,helper,control,phase='execute'):
        envelope=helper.disposition_envelope();envelope['phase']=phase;envelope['caller_deadline']['scope']['phase']=phase
        with patch.object(runtime,'_rpc',side_effect=helper.rpc(envelope)):
            with observer.observe(runtime,disposal,core,capture,issue_deadline,control,envelope):
                return disposal.handle(helper.repo,helper.plan,envelope['input']['payload'],envelope)

    def injury(self,helper,control):
        with self.assertRaisesRegex(OSError,observer.FAULT):self.call(helper,control)
        marker=json.loads((control/'post-rmdir-fault.json').read_bytes())
        self.assertEqual(marker['kind'],'post-body-fault');self.assertEqual(marker['phase'],'execute')
        self.assertEqual({r['state'] for r in marker['provisional_rows']},{'complete'})
        rows=helper.rows();pair=[r for r in rows if r['kind'] in ('issue_assessment_disposition','issue_alternatives_dispose_finalized')]
        self.assertEqual(len(pair),2);self.assertEqual({r['state'] for r in pair},{'uncertain'})
        self.assertEqual({r['result'] for r in pair},{marker['intent']})
        self.assertFalse(list(helper.scratch.iterdir()))
        events=[json.loads(line) for line in (control/'events.jsonl').read_text().splitlines()]
        self.assertEqual(sum(e['kind']=='after-rmdir' for e in events),1)
        self.assertEqual(sum(e['kind']=='after-unlink' for e in events),1)
        self.assertEqual(sum(e['kind']=='prior-audit' for e in events),5)
        self.assertLess(marker['time_ns']/1e9,marker['scope_end'])
        return rows,marker

    def test_real_post_body_rollback_twice_suite_restore_preserves_unknown_and_originals(self):
        helper,control=self.helper();rows,marker=self.injury(helper,control)
        artifacts={p.name:p.read_bytes() for p in (helper.scratch.parent/'artifacts').iterdir()}
        for number in (1,2):
            helper.restore('actual-fixed-fault-restore-'+str(number))
            current=helper.rows();self.assertEqual([r for r in current if r['kind']!='issue_assessment_absence_restore'],rows)
            proofs=[core.read_artifact(helper.repo,r['result']) for r in current if r['kind']=='issue_assessment_absence_restore']
            self.assertEqual(len(proofs),number)
            self.assertTrue(all(p['version']==2 and p['geometry']=='uncertain-absent' and p['directory'] is None and
                p['disposition_state']=='uncertain' and p['disposition_result'] is None for p in proofs))
            self.assertTrue(all((helper.scratch.parent/'artifacts'/n).read_bytes()==b for n,b in artifacts.items()))
            self.assertEqual(self.call(helper,control,'reconcile')['outcome'],'unknown');helper.unknown()
            self.assertFalse(list(helper.scratch.iterdir()))
        with self.assertRaisesRegex(AssertionError,'execute was resent'):self.call(helper,control)
        self.assertEqual(json.loads((control/'post-rmdir-fault.json').read_bytes()),marker)
        self.assertEqual(helper.mutations,1)

    def test_expired_carrier_and_foreign_coordinate_or_control_refuse_before_effect(self):
        helper,control=self.helper();before=helper.rows();envelope=helper.disposition_envelope()
        for field,value in (('phase','unknown'),('job_id','foreign'),('step_id','foreign'),('operation','foreign'),('end_ns',1)):
            bad=copy.deepcopy(envelope)
            if field=='phase':bad['phase']=value
            elif field in ('job_id','step_id'):bad['context'][field]=value
            elif field=='operation':bad['input']['operation']=value
            else:bad['caller_deadline'][field]=value
            with self.subTest(field=field),self.assertRaises(ValueError):
                with observer.observe(runtime,disposal,core,capture,issue_deadline,control,bad):self.fail('foreign observation entered')
        link=helper.base/'control-link';link.symlink_to(control,target_is_directory=True)
        with self.assertRaises(OSError):
            with observer.observe(runtime,disposal,core,capture,issue_deadline,link,envelope):self.fail('symlink entered')
        self.assertEqual(helper.rows(),before);helper.preserved()

    def test_foreign_rmdir_frame_and_unscoped_wait_do_not_inject(self):
        helper,control=self.helper();envelope=helper.disposition_envelope();empty=helper.base/'unrelated-empty';empty.mkdir(mode=0o700)
        fd=__import__('os').open(empty.parent,__import__('os').O_RDONLY|__import__('os').O_DIRECTORY)
        try:
            with observer.observe(runtime,disposal,core,capture,issue_deadline,control,envelope):
                self.assertGreater(core._issue_wait(15),0)
                with self.assertRaisesRegex(ValueError,'foreign rmdir frame'):disposal.os.rmdir(empty.name,dir_fd=fd)
            self.assertTrue(empty.exists());self.assertFalse((control/'post-rmdir-fault.json').exists());helper.preserved()
        finally:__import__('os').close(fd)

    def test_real_prior_audit_failure_stays_primary_and_never_removes(self):
        helper,control=self.helper();before=helper.rows();envelope=helper.disposition_envelope()
        def unavailable(*args):raise OSError('actual audit unavailable before any effect')
        with patch.object(runtime,'_rpc',side_effect=unavailable),self.assertRaisesRegex(OSError,'actual audit unavailable'):
            with observer.observe(runtime,disposal,core,capture,issue_deadline,control,envelope):
                disposal.handle(helper.repo,helper.plan,envelope['input']['payload'],envelope)
        helper.preserved();self.assertEqual(before,helper.rows());self.assertFalse((control/'post-rmdir-fault.json').exists())

    def test_actual_isolated_entry_loads_real_driver_and_observer_before_no_effect_handoff(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder=Path(temporary)
            for name in ('post_rmdir_rollback.py','driver.py','observer.py'):shutil.copyfile(ROOT/name,folder/name)
            (folder/'original_helper.py').write_text('''import action,json,sys\nassert action.handle.__code__.co_filename.endswith('/driver.py')\nobserve=action.handle.__globals__['observe']\nassert observe.__wrapped__.__code__.co_filename.endswith('/observer.py')\nprint(json.dumps({'handoff':'real-driver-and-observer-no-effect'}))\n''')
            record={'helpers':str(Path(core.__file__).parents[1]),'workspace':str(folder)}
            path=folder/'spec.json';path.write_text(json.dumps(record))
            command=[sys.executable,'-I','-B',str(folder/'post_rmdir_rollback.py'),str(path),'invoke','/private/unopened.sock']
            value=subprocess.run(command,input='{}',text=True,capture_output=True,timeout=2)
            self.assertEqual(value.returncode,0,value.stderr);self.assertEqual(json.loads(value.stdout),{'handoff':'real-driver-and-observer-no-effect'})
            self.assertFalse((folder/'post-rmdir-fault.json').exists())

    def test_actual_isolated_action_entry_uses_runtime_control_for_real_rollback(self):
        # Only engine audit responses are SCRIPTED. The literal -I entry,
        # copied driver, original helper/action.handle, observer, canonical
        # transaction, physical removals and post-body rollback all run.
        from tests import issue_uncertain_absent_runtime as fixed
        helper,_=self.helper();envelope=helper.disposition_envelope()
        control=helper.repo/'.git/cf-fixture/uncertain-absent-control'
        control.mkdir(parents=True,mode=0o700)
        self.assertFalse(control.with_name('disposition-recovery-control').exists())
        folder=helper.base/'actual isolated helper';fixed.prepare_driver(folder,'post-rmdir-rollback')
        path=folder/'spec.json';log=folder/'original-helper.jsonl'
        queries=('get_current_run','get_current_prior_finalizer_v1','get_current_original_root_source_v1')
        record={'helpers':str(Path(core.__file__).parents[1]),'workspace':str(helper.repo),
            'state':__import__('os').environ['CF_WORKFLOWS_STATE'],'log':str(log),
            'scripted_audits':{name:helper.rpc(envelope)(envelope['task_state'],{'operation':name},
                runtime._read_deadline(envelope['caller_deadline']['end_ns'],2,required=True)) for name in queries}}
        path.write_text(json.dumps(record))
        original=folder/'original_helper.py';source=original.read_text()
        seam='request = json.load(sys.stdin)'
        self.assertEqual(source.count(seam),1)
        source=source.replace(seam,'''def scripted_audit(descriptor, query, deadline):
    import inspect
    assert descriptor == request['task_state']
    assert deadline * 1e9 <= request['caller_deadline']['end_ns']
    assert any(frame.function == 'rpc' and frame.filename.endswith('/observer.py') for frame in inspect.stack())
    return copy.deepcopy(spec['scripted_audits'][query['operation']])
runtime_controls._rpc = scripted_audit
'''+seam)
        original.write_text(source)
        value=subprocess.run([sys.executable,'-I','-B',str(folder/'helper.py'),str(path),'invoke','/private/unopened.sock'],
            input=json.dumps(envelope),text=True,capture_output=True,timeout=2)
        self.assertNotEqual(value.returncode,0,value.stdout)
        self.assertIn('OSError: '+observer.FAULT,value.stderr)
        self.assertNotIn('FileNotFoundError',value.stderr)
        self.assertEqual(json.loads(log.read_text())['operation'],'invoke')
        marker=json.loads((control/'post-rmdir-fault.json').read_bytes())
        self.assertEqual(marker['context']['attempt_id'],envelope['context']['attempt_id'])
        self.assertEqual(marker['runtime_owner'],envelope['runtime_owner'])
        self.assertEqual(marker['original_end_ns'],envelope['caller_deadline']['end_ns'])
        self.assertEqual({row['state'] for row in marker['provisional_rows']},{'complete'})
        rows=[row for row in helper.rows() if row['kind'] in
            ('issue_assessment_disposition','issue_alternatives_dispose_finalized')]
        self.assertEqual(len(rows),2);self.assertEqual({row['state'] for row in rows},{'uncertain'})
        self.assertFalse(list(helper.scratch.iterdir()))
        events=[json.loads(line) for line in (control/'events.jsonl').read_text().splitlines()]
        self.assertEqual(sum(event['kind']=='prior-audit' for event in events),5)
        self.assertEqual(sum(event['kind']=='after-rmdir' for event in events),1)

    def test_runtime_hold_recipe_geometry_and_original_consumer_bounds_are_closed(self):
        from tests import issue_uncertain_absent_artifacts as artifacts
        with scripted.fixture(artifacts,derivative=True):
            import ast
            from tests import issue_uncertain_absent_artifacts as artifacts,issue_uncertain_absent_runtime as fixed
            profile=artifacts.contract();self.assertIsNotNone(profile['common_artifacts']);self.assertIsNotNone(profile['disposition_artifacts'])
            self.assertFalse(profile['runtime_execution_authorized']);self.assertEqual(profile['public_disposal'],'held-unregistered')
            missing=copy.deepcopy(profile);missing['disposition_artifacts']=None;missing['status']='source-only-artifacts-missing'
            with patch.object(artifacts,'PROFILE',__import__('types').SimpleNamespace(parent=artifacts.PROFILE.parent,read_bytes=lambda:json.dumps(missing).encode())), \
                 patch.object(fixed.retained,'original_source',side_effect=AssertionError('no runtime fixture load')), \
                 self.assertRaisesRegex(ValueError,'separate F4 disposition controller is missing'):fixed.perform(self)
            with tempfile.TemporaryDirectory() as temporary:
                destination=Path(temporary)/'derived';recipe=fixed.recipe(destination)
                self.assertEqual(recipe['extra_native_tasks'],0);self.assertEqual(recipe['steps'],['finalize','commit_finalization','dispose'])
                self.assertFalse(recipe['public_activation']);self.assertEqual((recipe['original_caller_seconds'],recipe['piece_seconds'],recipe['authenticated_read_seconds']),(180,240,2))
                import yaml
                original=yaml.safe_load((Path(fixed.retained.__file__).parents[1]/'cf_workflows/workflows/dk-pr-fix/workflows/issue-alternatives-repository.yml').read_bytes())
                derived=yaml.safe_load((destination/'workflows/issue-alternatives-repository.yml').read_bytes())
                self.assertEqual(original['jobs']['finalize_assessments']['if'],'${{ true }}')
                self.assertEqual([s['id'] for s in derived['jobs']['finalize_assessments']['steps']],['finalize','commit_finalization','dispose'])
                self.assertNotIn('container',derived['jobs']['finalize_assessments'])
                self.assertEqual({s['uses'] for s in derived['jobs']['finalize_assessments']['steps']},{'docker://ghcr.io/fixture/helper@sha256:'+'a'*64})
            source=Path(fixed.__file__).read_text();tree=ast.parse(source)
            self.assertNotIn('sqlite3.connect',source);self.assertNotIn('--retry-uncertain',source)
            for actual in ('end=time.monotonic()+180','for cycle in (1,2):','ready_timeout=30','timeout=5','timeout=60',
                           "self.assertEqual(len(first['workers']),5)","self.assertEqual(len(first['messages']),5)",
                           "self.assertEqual(current['attempt']['id'],original_id)","self.assertEqual(current['state'],'admitted')"):
                self.assertIn(actual,source)

    def test_SCRIPTED_common_derivative_strict_reader_joins_temporary_actual_bytes(self):
        from tests import issue_uncertain_absent_artifacts as artifacts
        retained=json.loads(artifacts.PROFILE.read_bytes())
        with scripted.fixture(artifacts,derivative=True)as expected:
            profile,common,derived,receipt,version=artifacts.require_disposition_artifacts()
            self.assertEqual(profile,expected);self.assertEqual(version,'0.2.20')
            self.assertEqual((receipt['cli_sha256'],receipt['binary_sha256']),
                (scripted.sha(common['cli']['path']),scripted.sha(derived['controller']['path'])))
            self.assertEqual(set(receipt),{'commit','source_fingerprint','fixture_sources','cli_sha256',
                'binary_sha256','compiler','flags','environment_sha256'})
            self.assertFalse(profile['runtime_execution_authorized'])
            self.assertEqual(profile['public_disposal'],'held-unregistered')
            bad=copy.deepcopy(expected);bad['disposition_artifacts']['controller']=retained['disposition_artifacts']['controller']
            from types import SimpleNamespace
            with patch.object(artifacts,'PROFILE',SimpleNamespace(parent=artifacts.PROFILE.parent,read_bytes=lambda:json.dumps(bad).encode())),\
                 self.assertRaisesRegex(AssertionError,'retained machine artifact'):
                artifacts.require_disposition_artifacts()
            with self.assertRaisesRegex(AssertionError,'retained machine artifact'):
                Path(retained['disposition_artifacts']['controller_receipt']['path']).lstat()

    def test_SCRIPTED_missing_mutated_foreign_derivative_refuses_real_reader(self):
        from tests import issue_uncertain_absent_artifacts as artifacts
        from types import SimpleNamespace
        with scripted.fixture(artifacts,derivative=True)as profile:
            for field in ('tuple','controller','controller_receipt','coordinator_verification'):
                bad=copy.deepcopy(profile);bad['disposition_artifacts'][field]['sha256']='0'*64
                with patch.object(artifacts,'PROFILE',SimpleNamespace(parent=artifacts.PROFILE.parent,read_bytes=lambda:json.dumps(bad).encode())),self.assertRaisesRegex(ValueError,'artifact bytes'):
                    artifacts.require_disposition_artifacts()
            bad=copy.deepcopy(profile);bad['disposition_artifacts']['controller']=copy.deepcopy(profile['common_artifacts']['controller'])
            with patch.object(artifacts,'PROFILE',SimpleNamespace(parent=artifacts.PROFILE.parent,read_bytes=lambda:json.dumps(bad).encode())),self.assertRaisesRegex(ValueError,'tuple bytes'):
                artifacts.require_disposition_artifacts()
            bad=copy.deepcopy(profile);bad['disposition_artifacts']=None;bad['status']='source-only-artifacts-missing'
            with patch.object(artifacts,'PROFILE',SimpleNamespace(parent=artifacts.PROFILE.parent,read_bytes=lambda:json.dumps(bad).encode())),self.assertRaisesRegex(ValueError,'separate F4 disposition controller is missing'):
                artifacts.require_disposition_artifacts()

    def test_private_observation_sees_committed_wal_and_never_opens_original_sqlite(self):
        import sqlite3
        from tests import issue_uncertain_absent_runtime as fixed
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/'real.sqlite';db=sqlite3.connect(path)
            try:
                db.execute('PRAGMA journal_mode=WAL');db.execute('PRAGMA wal_autocheckpoint=0')
                db.execute('CREATE TABLE retained(value TEXT)');db.commit();db.execute('INSERT INTO retained VALUES(?)',('committed-in-wal',));db.commit()
                before={p.name:(p.stat().st_mode,p.read_bytes()) for p in path.parent.iterdir()};connect=sqlite3.connect;seen=[]
                def private(name,*args,**kwargs):
                    self.assertNotIn(str(path.parent),str(name));seen.append(str(name));return connect(name,*args,**kwargs)
                with patch.object(fixed.store_observer.sqlite3,'connect',side_effect=private):
                    with fixed.observed_store(path) as (copy,cut):
                        self.assertEqual(copy.execute('SELECT value FROM retained').fetchall(),[('committed-in-wal',)])
                self.assertEqual(len(seen),1)
                self.assertEqual({p.name:(p.stat().st_mode,p.read_bytes()) for p in path.parent.iterdir()},before)
            finally:db.close()

    def test_real_post_rmdir_deadline_error_is_primary_not_labeled_intended_fault(self):
        helper,control=self.helper();original=core._issue_wait
        def expired(limit):
            if not list(helper.scratch.iterdir()):raise TimeoutError('real original post-rmdir end exhausted')
            return original(limit)
        with patch.object(core,'_issue_wait',side_effect=expired),self.assertRaisesRegex(TimeoutError,'real original post-rmdir'):
            self.call(helper,control)
        self.assertFalse((control/'post-rmdir-fault.json').exists())
        pair=[r for r in helper.rows() if r['kind'] in ('issue_assessment_disposition','issue_alternatives_dispose_finalized')]
        self.assertEqual(len(pair),2);self.assertEqual({r['state'] for r in pair},{'uncertain'})
        self.assertFalse(list(helper.scratch.iterdir()))


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE'),
    'requires exact genuine common/derivative artifact closure; mandatory component prerequisite')
class ActualArtifacts(unittest.TestCase):
    def test_e613_common_artifact_binding_is_actual_and_derivative_stays_held(self):
        import hashlib
        from tests import issue_uncertain_absent_artifacts as artifacts
        profile,common,derived,receipt,version=artifacts.require_disposition_artifacts()
        self.assertEqual(version,'0.2.20')
        self.assertEqual(receipt['commit'],'e6130f84ef893bff105eed467641ff18b46e50af')
        self.assertEqual(common['cli']['sha256'],'a0ab723a62f5994bfc6251d17cbd8ed63585e8a6bdcf7e829a330c94b0302d3e')
        self.assertEqual(derived['tuple']['sha256'],'8d1e026cab609cdbb99c6f987e2499f8cdd10ca8309c754269f2d57c554c1dad')
        self.assertEqual(derived['controller']['sha256'],'ca0d6dbe1f5c370cbfcd6ea1cef7a793eaed8f6df37daf5d72e84787d570e4e8')
        self.assertEqual(derived['controller_receipt']['sha256'],'a2d222c8e3157227854f03ab39c6f7209e1c17a752807c070e0c682af29c88be')
        self.assertEqual(derived['coordinator_verification']['sha256'],'7efab677ebbb75f9974005c2cae1328878fad4a86b356be09b0f496cb52d0261')
        tuple_value=json.loads(Path(derived['tuple']['path']).read_bytes())
        self.assertEqual(tuple_value['common_tuple_sha256'],'064694ec4908904e8e325421f0f42f5018698a64b489bd1571421bf2e95e6bc6')
        self.assertFalse(profile['runtime_execution_authorized']);self.assertEqual(profile['status'],'source-ready-awaiting-runtime-approval')
        self.assertEqual(profile['public_disposal'],'held-unregistered')
        actual={name:hashlib.sha256((artifacts.ROOT.parent/'f4_disposition'/name).read_bytes()).hexdigest()
            for name in ('controller.go','controller_test.go','bridge.go')}
        actual.update({name:hashlib.sha256((artifacts.ROOT/name).read_bytes()).hexdigest()
            for name in ('helper.py','provider.py','reports.py','lost_ack.py')})
        actual['runtime_test.py']=hashlib.sha256((artifacts.ROOT/'original_engine.py').read_bytes()).hexdigest()
        self.assertEqual(receipt['fixture_sources'],actual)
        for field in ('engine_commit','engine_source_fingerprint'):
            bad=copy.deepcopy(profile);bad[field]='0'*len(bad[field])
            with patch.object(artifacts,'PROFILE',__import__('types').SimpleNamespace(parent=artifacts.PROFILE.parent,read_bytes=lambda:json.dumps(bad).encode())):
                with self.assertRaisesRegex(ValueError,'source hold differs'):artifacts.contract()
        for field in ('tuple','controller','controller_receipt','coordinator_verification'):
            bad=copy.deepcopy(profile);bad['disposition_artifacts'][field]['sha256']='0'*64
            with patch.object(artifacts,'PROFILE',__import__('types').SimpleNamespace(parent=artifacts.PROFILE.parent,read_bytes=lambda:json.dumps(bad).encode())):
                with self.assertRaisesRegex(ValueError,'artifact bytes differ'):artifacts.require_disposition_artifacts()
        bad=copy.deepcopy(profile);bad['disposition_artifacts']['arbitrary-selector']={'path':'/foreign','sha256':'0'*64}
        with patch.object(artifacts,'PROFILE',__import__('types').SimpleNamespace(parent=artifacts.PROFILE.parent,read_bytes=lambda:json.dumps(bad).encode())):
            with self.assertRaisesRegex(ValueError,'artifact closure differs'):artifacts.require_disposition_artifacts()
        bad=copy.deepcopy(profile);bad['disposition_artifacts']['controller']=copy.deepcopy(common['controller'])
        with patch.object(artifacts,'PROFILE',__import__('types').SimpleNamespace(parent=artifacts.PROFILE.parent,read_bytes=lambda:json.dumps(bad).encode())):
            with self.assertRaisesRegex(ValueError,'tuple bytes differ'):artifacts.require_disposition_artifacts()
        bad=copy.deepcopy(profile);bad['disposition_artifacts']['controller_receipt']=copy.deepcopy(common['controller_receipt'])
        with patch.object(artifacts,'PROFILE',__import__('types').SimpleNamespace(parent=artifacts.PROFILE.parent,read_bytes=lambda:json.dumps(bad).encode())):
            with self.assertRaisesRegex(ValueError,'tuple bytes differ'):artifacts.require_disposition_artifacts()
        bad=copy.deepcopy(profile);bad['disposition_artifacts']=None;bad['status']='source-only-artifacts-missing'
        with patch.object(artifacts,'PROFILE',__import__('types').SimpleNamespace(parent=artifacts.PROFILE.parent,read_bytes=lambda:json.dumps(bad).encode())):
            with self.assertRaisesRegex(ValueError,'separate F4 disposition controller is missing'):artifacts.require_disposition_artifacts()
