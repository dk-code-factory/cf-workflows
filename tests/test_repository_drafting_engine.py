"""Generated host plus original engine/native lifecycle; no live provider/container.

The closed submitted393 tuple is a component prerequisite, not the release pin.
The unchanged reviewed main controller replaces only container execution with
real original helpers. The app-server wire response alone is synthetic.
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

from cf_workflows import admission, dk_pr_fix, installed_workflow_state, recovery, runtime_package
from scripts import check_package_build as build
from tests import test_installed_main_engine as main
from tests.test_installed_dispatch_engine import snapshot

COMMIT = '4e7a46f847de4c562e6891e03fbd0555a9e0cdc7'
FINGERPRINT = '9ce137cdd30db307c163a935290cc6883bba965f5c8e7c1a699e012783cc6d7d'
FIXTURES = Path(__file__).resolve().parent/'fixtures/repository_drafting'


@unittest.skipUnless(os.environ.get('CF_REPOSITORY_DRAFT_393_COMPONENT')=='1' and
                     os.environ.get('CF_MAIN_CONTROLLER') and os.environ.get('CF_PLAN_ENGINE'),
                     'requires the source-bound submitted393 CLI/controller tuple')
class RepositoryDraftingEngine(unittest.TestCase):
    command = main.InstalledMainEngine.command
    stop_controller = main.InstalledMainEngine.stop_controller

    def setUp(self):
        # Independent exact expected source identity; paths can be relocated,
        # but environment input cannot replace the accepted source tuple.
        retained=os.environ.get('CF_REPOSITORY_DRAFT_ARTIFACTS',os.environ.get('CF_MAIN_ARTIFACTS'))
        with patch.dict(os.environ,{'CF_MAIN_ARTIFACTS':retained} if retained else {}), \
                patch.object(build,'TOOLCHAIN_COMMIT',COMMIT), patch.object(main,'SOURCE_FINGERPRINT',FINGERPRINT):
            main.InstalledMainEngine.setUp(self)
        fixture=json.loads((FIXTURES/'manifest.json').read_text())
        self.assertEqual(fixture['engine'],{'commit':COMMIT,'source_fingerprint':FINGERPRINT,'version':'0.2.19'})
        for name,digest in fixture['sources'].items():
            self.assertEqual(hashlib.sha256((FIXTURES.parent/name).read_bytes()).hexdigest(),digest,name)
        if retained:
            # Retained qualification artifacts keep their actual private modes.
            # The generic harness only needs writable() to remove temp roots.
            self._cleanups=[entry for entry in self._cleanups if not (
                entry[0] is main.writable and entry[1]==(self.base,))]

    def installed(self, host):
        staged=runtime_package.stage(self.base/('staged '+host))
        # Component-only source copy binds the actual 0.2.19 tuple. This leaves
        # the package release pin and checked-in descriptor unchanged.
        descriptor=staged/'plugin.yaml'
        text=descriptor.read_text();self.assertEqual(text.count('engine-version: 0.2.15'),1)
        descriptor.write_text(text.replace('engine-version: 0.2.15','engine-version: 0.2.19'))
        record=staged/runtime_package.MODULES/'source-installation.json'
        source=json.loads(record.read_text());source['descriptor']=descriptor.read_text()
        record.write_text(json.dumps(source,sort_keys=True,indent=2)+'\n')
        dk_pr_fix.write_closure(staged)
        output=self.base/('built '+host)
        completed=subprocess.run([self.cli,'plugin','build','--target',host,'--output',str(output),str(staged)],
            capture_output=True,text=True,timeout=60)
        self.assertEqual(completed.returncode,0,completed.stdout+completed.stderr)
        installed=self.base/('relocated package '+host)
        shutil.copytree(output/'cf-workflows/plugins/cf-workflows',installed)
        from tests.test_installed_dispatch_engine import read_only
        read_only(installed)
        return installed

    def workspace(self, host, installed):
        root = self.base/('repository '+host)
        root.mkdir()
        def git(*args):
            return subprocess.run(['git','-c','core.hooksPath='+os.devnull,*args],cwd=root,
                env=self.environment,check=True,capture_output=True,timeout=15).stdout.decode().strip()
        git('init','-q','-b','main');git('config','user.name','Repository Fixture')
        git('config','user.email','fixture@example.invalid');git('config','commit.gpgsign','false')
        (root/'.git/info/exclude').write_text('.agent-workflow/\n')
        private=root/'.git/cf-fixture';private.mkdir()
        provider=private/'provider'
        provider.write_text('#!'+__import__('sys').executable+'\n'+(main.FIXTURES/'provider.py').read_text())
        provider.chmod(0o700)
        shutil.copyfile(FIXTURES/'reports.py',private/'reports.py')
        auth=private/'auth.json';auth.write_text(json.dumps({'tokens':{'access_token':'SYNTHETIC_NOT_A_CREDENTIAL','account_id':'fixture-account'}}))
        (root/'agents.yml').write_text('controller: {run-timeout: 3m}\nagent-runtime: selected\nagents:\n  selected:\n'
            '    provider: codex-app-server\n    sandbox: read-only\n    model: configured-codex\n'
            '    command: '+json.dumps(str(provider))+'\n'
            '    authentication: {mode: native, credential-file: '+json.dumps(str(auth))+'}\n')
        (root/'AGENTS.md').write_text('Read original local input. Publish nothing.\n')
        (root/'code.py').write_text('original\n')
        (root/'.github').mkdir();(root/'.github/issue_template.md').write_text('## Problem\n\n## Expected behavior\n')
        git('add','.');git('commit','-qm','Retain original repository inputs')
        (root/'code.py').write_text('local change\n');(root/'new.txt').write_text('original untracked input\n')
        state=dk_pr_fix.state_namespace(Path(self.environment['XDG_STATE_HOME']),root,repository='github.com/fixture/repository')
        spec=self.base/('repository '+host+'.json')
        spec.write_text(json.dumps({'workspace':str(root),'state':str(state),'helpers':str(installed/'workflows/helpers'),
            'log':str(self.base/('helpers '+host+'.jsonl'))}))
        return root,spec

    def start_controller(self, workspace, spec):
        started=time.monotonic()
        with patch.object(main,'FIXTURES',FIXTURES):
            process=main.InstalledMainEngine.start_controller(self,workspace,spec,ready_timeout=30)
        fields=(Path('/proc')/str(process.pid)/'stat').read_text().rsplit(')',1)[1].split()
        cpu=(int(fields[11])+int(fields[12]))/os.sysconf('SC_CLK_TCK')
        record={'elapsed_seconds':time.monotonic()-started,'controller_cpu_seconds':cpu,
            'pid':process.pid,'owner':process.cf_owner,'ready_allowance_seconds':30}
        self.startup=getattr(self,'startup',[])+[record]
        (self.base/'controller startups.json').write_text(json.dumps(self.startup,indent=2))
        return process

    def dispatch(self, installed, workspace, request_id, entry, deadline):
        path=self.base/(request_id+'.json')
        inputs={'schema_version':1,'kind':'cf-workflows-admission','phase':'run',
            'request':{'repository':'github.com/fixture/repository','logical_run':'original_repository_draft',
                'instructions':'Draft an issue asking for the missing test.' if entry=='dk-issue' else 'Describe only my local changes.'},
            'deployment':{'controller':{'run-timeout':'3m'},'execution':{'mode':'container','image':'ghcr.io/fixture/helper@sha256:'+'a'*64},
                'agents':{'selected':{'provider':admission.CODEX_PROVIDER,'sandbox':'read-only'}}},'configuration':None}
        if entry=='dk-issue':inputs['entry_inputs']={'options':{'template':'.github/issue_template.md'}}
        path.write_text(json.dumps({'inputs':inputs}))
        remaining=deadline-time.monotonic();self.assertGreater(remaining,0,'original repository root deadline')
        completed=subprocess.run([self.cli,'plugin','dispatch','--plugin-root',str(installed),'--workspace',str(workspace),
            '--request-id',request_id,'--request-file',str(path),'--caller-end-monotonic-ns',str(int(deadline*1e9)),entry],cwd=workspace,env=self.environment,
            capture_output=True,text=True,timeout=min(45,remaining))
        self.assertEqual(completed.returncode,0,completed.stdout+completed.stderr)
        observed=json.loads(completed.stdout)
        (self.base/('latest '+entry+' '+workspace.name+'.json')).write_text(completed.stdout)
        self.assertLess(time.monotonic(),deadline,'original repository root deadline')
        return observed

    def exercise(self, host, entry):
        installed=self.installed(host);package_before=snapshot(installed)
        workspace,spec_path=self.workspace(host,installed);spec=json.loads(spec_path.read_text())
        initial={name:(workspace/name).read_bytes() for name in ('AGENTS.md','agents.yml','code.py','new.txt','.github/issue_template.md')}
        process=self.start_controller(workspace,spec_path)
        deadline=time.monotonic()+180
        request_id=entry+'-'+host
        observed=self.dispatch(installed,workspace,request_id,entry,deadline)
        root=observed.get('run_id');self.assertIsNotNone(root,observed)
        while observed['status'] in ('waiting','complete') and not (observed['status']=='complete' and
                observed['engine_status']['terminal'] and observed['engine_status']['succeeded']):
            self.assertFalse(observed.get('engine_status',{}).get('terminal') and
                not observed['engine_status']['succeeded'],observed)
            time.sleep(min(.5,max(0,deadline-time.monotonic())))
            observed=self.dispatch(installed,workspace,request_id,entry,deadline)
            self.assertEqual(observed.get('run_id'),root,observed)
        self.assertEqual(observed['status'],'complete',observed)
        self.assertEqual([observed[k] for k in ('complete','ready','clean_review','provisional')],[True,False,False,False])
        self.assertEqual(self.dispatch(installed,workspace,request_id,entry,deadline),observed)
        key=admission.digest({'workspace':str(workspace),'request_id':request_id,'skill':entry})
        retained=Path(self.environment['XDG_STATE_HOME'])/'cf-workflows/installed-sessions'/key
        saved=json.loads((retained/'workflows'/(key+'.json')).read_text())
        installed_workflow_state.validate(saved,retained,saved['binding']['scope'])
        self.assertTrue(saved['attempted']);self.assertEqual(saved['binding']['scope']['skill'],entry)
        self.assertEqual(saved['workflow']['intent']['inputs']['permissions'],{})
        state=Path(spec['state']);calls=[json.loads(line) for line in Path(spec['log']).read_text().splitlines()]
        execute=[v for v in calls if v['phase']=='execute']
        operations=Counter(v['input']['operation'] if v['operation']=='invoke' else v['operation'] for v in execute)
        expected=Counter(snapshot_request=1,prepare=1,alignment_gate=1,claim=1,native_accept=1,task_status=1,coverage=1,completion=1)
        if entry=='dk-issue':expected['publication_list']=1
        self.assertEqual(operations,expected)
        self.assertEqual(len({v['context']['operation_key'] for v in execute}),sum(expected.values()))
        turns=[json.loads(line) for line in (workspace/'.git/cf-fixture/native.jsonl').read_text().splitlines()]
        self.assertEqual(sum(v['method']=='thread/start' for v in turns),1)
        self.assertEqual(sum(v['method']=='turn/start' for v in turns),1)
        [native_start]=[v['params'] for v in turns if v['method']=='thread/start']
        self.assertEqual((native_start['approvalPolicy'],native_start['sandbox'],native_start['model']),
                         ('never','read-only','configured-codex'))
        database=list((state/'runs').glob('*.sqlite'));self.assertEqual(len(database),1)
        with sqlite3.connect(database[0].as_uri()+'?mode=ro',uri=True) as db:
            claims=db.execute('SELECT id,task,state,agent,report FROM claims').fetchall()
            self.assertEqual(len(claims),1)
            self.assertEqual(claims[0][2],'complete')
            self.assertRegex(claims[0][3],r'^agent_[a-f0-9]{32}$')
            self.assertEqual(db.execute('SELECT count(*) FROM accepted_reports').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT count(*) FROM publication_intents').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT count(*) FROM groups').fetchone()[0],0)
        # Closed helper processes are essential: no fixture writer keeps WAL or
        # SHM available to make an otherwise unreadable production result pass.
        self.stop_controller(workspace,process)
        process=self.start_controller(workspace,spec_path)
        self.assertEqual(self.dispatch(installed,workspace,request_id,entry,deadline),observed)
        backup=self.base/'original state backup'
        recovery.backup(Path(self.environment['XDG_STATE_HOME']),backup,install=installed)
        recovery.verify(backup)
        manifest=json.loads((backup/'manifest.json').read_text())
        self.assertEqual(manifest['installation']['kind'],'generated_installation_v1')
        self.assertEqual(manifest['installation']['host_digests'][entry],saved['binding']['scope']['host_digest'])
        shutil.rmtree(self.environment['XDG_STATE_HOME'])
        recovery.restore(backup,Path(self.environment['XDG_STATE_HOME']),install=installed)
        self.assertEqual(self.dispatch(installed,workspace,request_id,entry,deadline),observed)
        final_calls=[json.loads(v) for v in Path(spec['log']).read_text().splitlines()]
        self.assertEqual([v for v in final_calls if v['phase']=='execute'],execute)
        final_native=[json.loads(v) for v in (workspace/'.git/cf-fixture/native.jsonl').read_text().splitlines()]
        self.assertEqual(final_native,turns)
        self.assertEqual(snapshot(installed),package_before)
        self.assertEqual({name:(workspace/name).read_bytes() for name in initial},initial)
        self.assertFalse(self.forbidden.exists())
        self.stop_controller(workspace,process)
        (self.base/('qualification '+entry+' '+host+'.json')).write_text(json.dumps({'entry':entry,'host':host,'root':root,
            'engine_commit':COMMIT,'engine_source_fingerprint':FINGERPRINT,'helper_executions':dict(operations),
            'native_sessions':1,'claims':claims,'native_threads':sorted({v['params']['threadId'] for v in turns if v['method']=='turn/start'}),
            'controller_receipt_sha256':os.environ['CF_MAIN_CONTROLLER_RECEIPT_SHA256'],
            'engine_sha256':hashlib.sha256(Path(self.cli).read_bytes()).hexdigest(),
            'installed_identity':manifest['installation'],'complete':observed,
            'restored_original_attempt':True,'startups':self.startup},indent=2))

    def test_codex_commit_original_root_reentry_restart_restore(self):self.exercise('codex','dk-commit-message')
    def test_claude_commit_original_root_reentry_restart_restore(self):self.exercise('claude','dk-commit-message')
    def test_codex_issue_original_root_reentry_restart_restore(self):self.exercise('codex','dk-issue')
    def test_claude_issue_original_root_reentry_restart_restore(self):self.exercise('claude','dk-issue')
