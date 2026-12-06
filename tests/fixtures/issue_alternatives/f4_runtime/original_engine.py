"""Original issue graph, authenticated helpers and real engine/native journals.

Only app-server responses and the container launch boundary are deterministic
fixtures. This is a component source tuple, not container/provider qualification.
"""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import time
import unittest
from unittest.mock import patch

from cf_workflows import admission, dk_pr_fix, installed_workflow_state, runtime_package, recovery
from scripts import check_package_build as build
from tests import test_installed_main_engine as main
from tests.test_installed_dispatch_engine import snapshot, read_only

COMMIT = '8228024ab6eb11b0c3f390f80ae5e7154c03b760'
FIXTURES = Path(__file__).resolve().parent/'fixtures/issue_alternatives'
# Filled from the independently verified clean Git archive, never an environment selector.
FINGERPRINT = '5439c930c9f1fcc93da821269d8818b521c71c49d47c2b4873cd85d4e8ff14ae'
OVERLAYS = ('controller.go', 'controller_test.go', 'bridge.go', 'helper.py', 'provider.py', 'reports.py', 'lost_ack.py')


def identity(cli, binary):
    return {'commit': COMMIT, 'source_fingerprint': FINGERPRINT,
        'fixture_sources': {**{name: hashlib.sha256((FIXTURES/name).read_bytes()).hexdigest() for name in OVERLAYS},
                            'runtime_test.py':hashlib.sha256(Path(__file__).read_bytes()).hexdigest()},
        'cli_sha256': hashlib.sha256(Path(cli).read_bytes()).hexdigest(),
        'binary_sha256': hashlib.sha256(Path(binary).read_bytes()).hexdigest()}


def build_controller(engine, work, *, go, cli=None):
    """Build only owned overlays; remove them and reverify the complete archive."""
    source=work/'agent-workflow source'
    cli=Path(cli).resolve(strict=True) if cli is not None else work/'bin/agent-workflow'
    reuse_cli=cli.exists()
    binary=work/'bin/cf-issue-fixture'
    fingerprint=build.source_fingerprint(engine,COMMIT,source)
    build.require(fingerprint==FINGERPRINT,'issue source fingerprint differs')
    environment={**os.environ,**build.GO_ENV,'GOTOOLCHAIN':'local','GOENV':'off'}
    compiler=main.compiler_identity(go,environment,source)
    metadata='github.com/dk-code-factory/agent-workflow/internal/buildinfo.'
    flags=f'-X {metadata}Commit={COMMIT} -X {metadata}Dirty=false -X {metadata}SourceFingerprint={fingerprint}'
    # The CLI and controller use the same recorded compiler and immutable source.
    if not reuse_cli:
        built=subprocess.run([str(go),'build','-ldflags',flags,'-o',str(cli),'./cmd/agent-workflow'],
            cwd=source,env=environment,capture_output=True,timeout=600)
        build.require(built.returncode==0,built.stderr.decode())
    observed=json.loads(subprocess.run([str(cli),'version'],capture_output=True,check=True,timeout=30).stdout)
    build.require((observed['commit'],observed['source_fingerprint'],observed['dirty'])==
        (COMMIT,FINGERPRINT,'false'),'issue fixture CLI source identity differs')
    cli_sha256=hashlib.sha256(cli.read_bytes()).hexdigest()
    command=source/'cmd/cf-issue-fixture';bridge=source/'pkg/workflows/cf_issue_fixture_bridge.go'
    command.mkdir()
    bridge_created=False
    try:
        with bridge.open('xb') as output:output.write((FIXTURES/'bridge.go').read_bytes())
        bridge_created=True
        shutil.copyfile(FIXTURES/'controller.go',command/'main.go')
        shutil.copyfile(FIXTURES/'controller_test.go',command/'main_test.go')
        checked=subprocess.run([str(go),'test','./cmd/cf-issue-fixture'],cwd=source,env=environment,capture_output=True,timeout=120)
        build.require(checked.returncode==0,checked.stderr.decode()+checked.stdout.decode())
        built=subprocess.run([str(go),'build','-ldflags',flags,'-o',str(binary),'./cmd/cf-issue-fixture'],
            cwd=source,env=environment,capture_output=True,timeout=600)
        build.require(built.returncode==0,built.stderr.decode())
        build.require(main.compiler_identity(go,environment,source)==compiler,'issue fixture compiler changed')
        build.require(hashlib.sha256(cli.read_bytes()).hexdigest()==cli_sha256,'issue fixture CLI changed')
    finally:
        shutil.rmtree(command)
        if bridge_created:bridge.unlink()
        build.require(build.source_fingerprint(engine,COMMIT,source)==fingerprint,'issue overlay changed production archive')
    receipt={**identity(cli,binary),'compiler':compiler,'flags':flags,'environment_sha256':admission.digest(environment)}
    binary.with_suffix('.json').write_text(json.dumps(receipt,sort_keys=True,indent=2)+'\n')
    return cli,binary


@unittest.skipUnless(os.environ.get('CF_ISSUE_CONTROLLER') and os.environ.get('CF_PLAN_ENGINE'),
                     'requires the independently supplied authenticated issue fixture tuple')
class IssueAlternativesEngine(unittest.TestCase):
    command=main.InstalledMainEngine.command
    stop_controller=main.InstalledMainEngine.stop_controller

    def setUp(self):
        selected={'CF_MAIN_CONTROLLER':os.environ['CF_ISSUE_CONTROLLER'],
            'CF_MAIN_CONTROLLER_RECEIPT_SHA256':os.environ['CF_ISSUE_CONTROLLER_RECEIPT_SHA256']}
        if os.environ.get('CF_ISSUE_ARTIFACTS'):selected['CF_MAIN_ARTIFACTS']=os.environ['CF_ISSUE_ARTIFACTS']
        with patch.dict(os.environ,selected),patch.object(build,'TOOLCHAIN_COMMIT',COMMIT), \
                patch.object(main,'SOURCE_FINGERPRINT',FINGERPRINT),patch.object(main,'controller_identity',identity):
            main.InstalledMainEngine.setUp(self)
        if os.environ.get('CF_ISSUE_ARTIFACTS'):
            self._cleanups=[v for v in self._cleanups if not(v[0] is main.writable and v[1]==(self.base,))]

    def installed(self,host):
        staged=runtime_package.stage(self.base/('staged '+host))
        descriptor=staged/'plugin.yaml';text=descriptor.read_text()
        self.assertEqual(text.count('engine-version: 0.2.15'),1)
        descriptor.write_text(text.replace('engine-version: 0.2.15','engine-version: 0.2.19'))
        record=staged/runtime_package.MODULES/'source-installation.json'
        source=json.loads(record.read_bytes());source['descriptor']=descriptor.read_text()
        record.write_text(json.dumps(source,sort_keys=True,indent=2)+'\n');dk_pr_fix.write_closure(staged)
        output=self.base/('built '+host)
        completed=subprocess.run([self.cli,'plugin','build','--target',host,'--output',str(output),str(staged)],capture_output=True,text=True,timeout=60)
        self.assertEqual(completed.returncode,0,completed.stdout+completed.stderr)
        installed=self.base/('relocated package '+host)
        shutil.copytree(output/'cf-workflows/plugins/cf-workflows',installed);read_only(installed)
        return installed

    def workspace(self,host,installed):
        root=self.base/('issue repository '+host);root.mkdir()
        def git(*args):
            return subprocess.run(['git','-c','core.hooksPath='+os.devnull,*args],cwd=root,env=self.environment,
                capture_output=True,check=True,timeout=15).stdout.decode().strip()
        git('init','-q','-b','main');git('config','user.name','Issue Fixture');git('config','user.email','fixture@example.invalid')
        git('config','commit.gpgsign','false');(root/'.git/info/exclude').write_text('.agent-workflow/\n')
        private=root/'.git/cf-fixture';private.mkdir()
        provider=private/'provider';provider.write_text('#!'+__import__('sys').executable+'\n'+(FIXTURES/'provider.py').read_text());provider.chmod(0o700)
        shutil.copyfile(FIXTURES/'reports.py',private/'reports.py')
        auth=private/'auth.json';auth.write_text(json.dumps({'tokens':{'access_token':'SYNTHETIC_NOT_A_CREDENTIAL','account_id':'fixture-account'}}))
        (root/'agents.yml').write_text('controller: {run-timeout: 3m}\nagent-runtime: selected\nagents:\n  selected:\n'
            '    provider: codex-app-server\n    sandbox: read-only\n    model: configured-codex\n    command: '+json.dumps(str(provider))+'\n'
            '    authentication: {mode: native, credential-file: '+json.dumps(str(auth))+'}\n')
        (root/'AGENTS.md').write_text('Inspect the original issue requirements and repository. Publish nothing.\n')
        (root/'code.py').write_text('value = 1\n');git('add','.');git('commit','-qm','Retain original issue input')
        state=dk_pr_fix.state_namespace(Path(self.environment['XDG_STATE_HOME']),root,repository='github.com/fixture/repository')
        spec=self.base/('issue '+host+'.json');spec.write_text(json.dumps({'workspace':str(root),'state':str(state),
            'helpers':str(installed/'workflows/helpers'),'log':str(self.base/('helpers '+host+'.jsonl'))}))
        return root,spec

    def start_controller(self,workspace,spec):
        with patch.object(main,'FIXTURES',FIXTURES):
            return main.InstalledMainEngine.start_controller(self,workspace,spec,ready_timeout=30)

    def dispatch(self,installed,workspace,request_id,entry,deadline):
        path=self.base/(request_id+'.json')
        inputs={'schema_version':1,'kind':'cf-workflows-admission','phase':'run',
            'request':{'repository':'github.com/fixture/repository','logical_run':'original_issue',
                'instructions':'Compare the complete original issue.','authorizations':{}},
            'deployment':{'controller':{'run-timeout':'3m'},'execution':{'mode':'container','image':'ghcr.io/fixture/helper@sha256:'+'a'*64},
                'agents':{'selected':{'provider':admission.CODEX_PROVIDER,'sandbox':'read-only'}}},'configuration':None,
            'entry_inputs':{'requirements':[{'source':'issue:27','text':'Values must stay bounded and observable.'}]}}
        if entry=='dk-alternatives-review':inputs['entry_inputs']['route']='whole-problem'
        path.write_text(json.dumps({'inputs':inputs}))
        remaining=deadline-time.monotonic();self.assertGreater(remaining,0,'original issue caller deadline')
        completed=subprocess.run([self.cli,'plugin','dispatch','--plugin-root',str(installed),'--workspace',str(workspace),
            '--request-id',request_id,'--request-file',str(path),'--caller-end-monotonic-ns',str(int(deadline*1e9)),entry],
            cwd=workspace,env=self.environment,capture_output=True,text=True,timeout=min(45,remaining))
        self.assertEqual(completed.returncode,0,completed.stdout+completed.stderr)
        observed=json.loads(completed.stdout);(self.base/('latest '+entry+'.json')).write_text(completed.stdout)
        return observed

    def partial_restore(self,installed,workspace,request_id,entry,deadline):
        state_home=Path(self.environment['XDG_STATE_HOME'])
        key=admission.digest({'workspace':str(workspace),'request_id':request_id,'skill':entry})
        retained=state_home/'cf-workflows/installed-sessions'/key
        pointer=json.loads((retained/'workflows'/(key+'.json')).read_bytes())
        namespace=Path(pointer['namespace']);original=(namespace/pointer['attempt_ref']).read_bytes()
        [scratch]=list((namespace/'issue-assessments').glob('*/issue.alignment.sqlite'))
        def records(path):
            from contextlib import closing
            with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
                return {name:db.execute('SELECT * FROM '+name+' ORDER BY rowid').fetchall()
                    for name in ('attempts','reservations','grants','answers','requests','meta')}
        before=records(scratch)
        # First assessment is retained while the original inventory native writer
        # is still alive with its original open claim; no helper SQLite writer is active.
        self.assertEqual(len(before['attempts']),2)
        backup=self.base/'partial original state backup'
        manifest=recovery.backup(state_home,backup,install=installed);recovery.verify(backup)
        self.assertTrue(any('issue-assessments/' in name for name in manifest['stores']))
        shutil.rmtree(state_home)
        recovery.restore(backup,state_home,install=installed)
        self.assertEqual((namespace/pointer['attempt_ref']).read_bytes(),original)
        self.assertEqual(records(scratch),before)
        self.assertLess(time.monotonic(),deadline,'partial restore preserves the original caller end')
        # This exact original helper/native occurrence now resumes against the
        # restored scratch authority, without rewriting its historical owner marker.
        (self.base/'partial restore observed.json').write_text(json.dumps({'attempts':2,
            'original_attempt_sha256':hashlib.sha256(original).hexdigest(),'reservations':len(before['reservations']),
            'original_end_ns':int(deadline*1e9)},sort_keys=True,indent=2)+'\n')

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
            alternatives_next=6,alternatives_accept=5,alternatives_status=1))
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

    def test_codex_analysis_native_recovery_with_explicit_deadline_hold(self):self.exercise('codex',require_original_deadline=False,lost_ack=True)
    def test_claude_analysis_native_recovery_with_explicit_deadline_hold(self):self.exercise('claude',require_original_deadline=False,lost_ack=True,partial_restore=True)

    def test_codex_original_issue_full_walk_and_restart(self):self.exercise('codex')
    def test_claude_original_issue_full_walk_and_restart(self):self.exercise('claude')
