"""One original authored-root engine component; runtime remains separately held."""
from collections import Counter
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import unittest
from unittest.mock import patch
from cf_workflows import admission,dk_pr_fix,runtime_package,recovery
from tests import issue_finalizer_original_artifacts as fixed
from tests import issue_finalizer_original_observer as observer
from tests.issue_finalizer_source import activated_source
from tests import test_installed_main_engine_runtime as main
from tests.test_installed_dispatch_engine_runtime import snapshot, read_only

COMMIT=fixed.COMMIT
FINGERPRINT=fixed.FINGERPRINT
FIXTURES=fixed.ROOT

def exercise(self,host,entry='dk-issue-alternatives',*,require_original_deadline=True,lost_ack=False,partial_restore=False):
    installed=self.installed(host);before=snapshot(installed)
    workspace,spec_path=self.workspace(host,installed);spec=json.loads(spec_path.read_bytes())
    if partial_restore:(workspace/'.git/cf-fixture/pause-inventory').write_text('retain original active claim\n')
    process=self.start_controller(workspace,spec_path);deadline=time.monotonic()+180
    partial_done=False
    (self.base/'original caller end.json').write_text(json.dumps({'end_ns':int(deadline*1e9),'observed_ns':time.monotonic_ns()}))
    request_id=entry+'-'+host
    if lost_ack:
        import importlib.util
        loader=importlib.util.spec_from_file_location('issue_lost_ack_fixture',FIXTURES/'lost_ack.py')
        fault=importlib.util.module_from_spec(loader);loader.loader.exec_module(fault)
        with fault.lose_start_ack(workspace/'.agent-workflow/controller.address',self.socket_root/'lost-ack.sock',self.base/'lost acknowledgement.json') as dropped:
            uncertain=self.dispatch(installed,workspace,request_id,entry,deadline)
            self.assertTrue(dropped.is_set());self.assertTrue(uncertain.get('uncertain'),uncertain)
        lost=json.loads((self.base/'lost acknowledgement.json').read_bytes())
        [sent]=[item for item in lost if item['route']=='/dispatcher/start-workflow']
        self.assertTrue(sent['dropped']);self.assertEqual(sent['upstream_status'],200)
    observed=self.dispatch(installed,workspace,request_id,entry,deadline)
    if lost_ack:self.assertEqual(observed['run_id'],sent['root_run_id'])
    root=observed.get('run_id');self.assertIsNotNone(root,observed)
    while not (observed.get('status')=='complete' and observed['engine_status']['terminal']):
        if partial_restore and not partial_done and (workspace/'.git/cf-fixture/native paused.json').exists():
            self.partial_restore(installed,workspace,request_id,entry,deadline)
            partial_done=True
            (workspace/'.git/cf-fixture/pause-inventory').unlink()
        self.assertIn(observed['status'],('waiting','complete'),observed)
        self.assertNotIn(observed.get('engine_status',{}).get('workflow',{}).get('status'),('failed','needs_attention','canceled'),observed)
        self.assertFalse(observed.get('engine_status',{}).get('terminal') and not observed['engine_status']['succeeded'],observed)
        time.sleep(min(.5,max(0,deadline-time.monotonic())))
        observed=self.dispatch(installed,workspace,request_id,entry,deadline);self.assertEqual(observed.get('run_id'),root,observed)
    self.assertTrue(observed['engine_status']['succeeded'],observed)
    self.assertTrue(observed['complete']);self.assertFalse(observed['ready']);self.assertEqual(observed['disposal']['status'],'held')
    self.assertEqual(self.dispatch(installed,workspace,request_id,entry,deadline),observed)
    calls=[json.loads(v) for v in Path(spec['log']).read_text().splitlines()]
    execute=[v for v in calls if v['phase']=='execute']
    operations=Counter(v['input']['operation'] if v['operation']=='invoke' else v['operation'] for v in execute)
    self.assertEqual(operations,Counter(issue_alternatives_snapshot_request=1,prepare_issue=1,issue_alternatives_bind_owner=1,
        alternatives_next=6,alternatives_accept=5,alternatives_status=1,
        issue_alternatives_finalize=1,issue_alternatives_commit_finalization=1))
    deadline_evidence={'original_end_ns':int(deadline*1e9),'helper_end_ns':[v['caller_deadline']['end_ns'] for v in calls]}
    (self.base/'caller deadline comparison.json').write_text(json.dumps(deadline_evidence,indent=2)+'\n')
    deadline_ok=all(v['caller_deadline']['end_ns']<=int(deadline*1e9) for v in calls)
    self.assertTrue(all(v['runtime_owner']['run_id'] and v['task_state']=={'socket':'/engine-task-state/rpc.sock','present':True} for v in calls))
    turns=[json.loads(v) for v in (workspace/'.git/cf-fixture/native.jsonl').read_text().splitlines()]
    self.assertEqual(sum(v['method']=='turn/start' for v in turns),5)
    self.assertEqual(sum(v['method']=='thread/start' for v in turns),5)
    key=admission.digest({'workspace':str(workspace),'request_id':request_id,'skill':entry})
    retained=Path(self.environment['XDG_STATE_HOME'])/'cf-workflows/installed-sessions'/key
    pointer=json.loads((retained/'workflows'/(key+'.json')).read_bytes())
    namespace=Path(pointer['namespace']);original=(namespace/pointer['attempt_ref']).read_bytes()
    journal=json.loads(original);self.assertTrue(journal['attempted'])
    self.assertEqual(journal['workflow']['expected_identity'],observed['engine_status']['plan_identity'])
    self.assertEqual(journal['workflow']['intent']['inputs']['settings']['alternatives']['requirements'],
        [{'source':'issue:27','text':'Values must stay bounded and observable.'}])
    terminal=json.loads((namespace/observed['analysis']).read_bytes())
    self.assertEqual(len(terminal['attempts']),5)
    owner=json.loads((namespace/terminal['owner']).read_bytes())
    self.assertEqual(owner['root_run_id'],root);self.assertEqual(owner['native_plan_identity'],journal['workflow']['expected_identity'])
    self.assertEqual(owner['package'],journal['binding']['identity'])
    self.assertIsNone(json.loads((namespace/terminal['source']).read_bytes())['plan']['pr'])
    proof=observer.observe(self,workspace,namespace,root,journal['workflow']['expected_identity'],original,deadline,calls)
    self.stop_controller(workspace,process)
    process=self.start_controller(workspace,spec_path)
    self.assertEqual(self.dispatch(installed,workspace,request_id,entry,deadline),observed)
    backup=self.base/'original state backup'
    manifest=recovery.backup(Path(self.environment['XDG_STATE_HOME']),backup,install=installed)
    recovery.verify(backup)
    self.assertEqual(manifest['installation']['kind'],'generated_installation_v1')
    self.assertTrue(any('issue-assessments/' in name for name in manifest['stores']))
    shutil.rmtree(self.environment['XDG_STATE_HOME'])
    recovery.restore(backup,Path(self.environment['XDG_STATE_HOME']),install=installed)
    self.assertEqual((namespace/pointer['attempt_ref']).read_bytes(),original)
    self.assertEqual(self.dispatch(installed,workspace,request_id,entry,deadline),observed)
    self.assertEqual([json.loads(v) for v in Path(spec['log']).read_text().splitlines()],calls)
    self.assertEqual([json.loads(v) for v in (workspace/'.git/cf-fixture/native.jsonl').read_text().splitlines()],turns)
    self.assertEqual(snapshot(installed),before);self.assertFalse(self.forbidden.exists())
    self.stop_controller(workspace,process)
    (self.base/'qualification.json').write_text(json.dumps({'entry':entry,'host':host,'root':root,'engine_commit':COMMIT,
        'engine_source_fingerprint':FINGERPRINT,'helper_executions':dict(operations),'native_stages':5,'disposal':'held',
        'result':observed,'original_deadline_ns':int(deadline*1e9),'original_deadline_qualified':deadline_ok,
        'functional_release_qualified':False,'original_state_restored':True,'lost_start_ack':lost_ack,'partial_restore':partial_done,
        'fixture_sources':identity(self.cli,self.controller)['fixture_sources']},sort_keys=True,indent=2)+'\n')

    if require_original_deadline:self.assertTrue(deadline_ok,deadline_evidence)


def perform(case):
    value,artifacts,receipt,version=fixed.require_artifacts()  # Refuse before importing the old fixture.
    spec=importlib.util.spec_from_file_location('issue_I3_original_fixture',FIXTURES/'original_engine.py')
    original=importlib.util.module_from_spec(spec);spec.loader.exec_module(original)
    def identity(cli,binary):
        if (fixed.sha(cli),fixed.sha(binary))!=(artifacts['cli']['sha256'],artifacts['controller']['sha256']):
            raise ValueError('original I3 execution artifacts differ')
        return {k:receipt[k]for k in ('commit','source_fingerprint','fixture_sources','cli_sha256','binary_sha256')}
    class Fixture(original.IssueAlternativesEngine):
        def installed(self,host):
            source=self.base/'original authored finalizer source';activated_source(source)
            staged=runtime_package.stage(self.base/'staged original finalizer',source=source)
            descriptor=staged/'plugin.yaml';text=descriptor.read_text()
            self.assertEqual(text.count('engine-version: 0.2.15'),1)
            descriptor.write_text(text.replace('engine-version: 0.2.15','engine-version: '+version))
            index=staged/runtime_package.MODULES/'source-installation.json';record=json.loads(index.read_bytes())
            record['descriptor']=descriptor.read_text();index.write_text(json.dumps(record,sort_keys=True,indent=2)+'\n')
            dk_pr_fix.write_closure(staged);dk_pr_fix.verify_installation(staged)
            output=self.base/'built original authored finalizer'
            result=subprocess.run([self.cli,'plugin','build','--target',host,'--output',str(output),str(staged)],
                capture_output=True,text=True,timeout=60)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            relocated=self.base/'relocated original authored finalizer'
            shutil.copytree(output/'cf-workflows/plugins/cf-workflows',relocated);read_only(relocated)
            return relocated
        def runTest(self):
            self.assertEqual(self.cli,artifacts['cli']['path'])
            self.assertEqual(str(self.controller),artifacts['controller']['path'])
            exercise(self,'codex',lost_ack=True)
    with patch.object(original,'COMMIT',COMMIT),patch.object(original,'FINGERPRINT',FINGERPRINT),\
         patch.object(original,'FIXTURES',FIXTURES),patch.object(original,'identity',identity),\
         patch.dict(globals(),{'identity':identity}):
        result=unittest.TestResult();Fixture(methodName='runTest').run(result)
    case.assertTrue(result.wasSuccessful(),repr(result.errors+result.failures))
