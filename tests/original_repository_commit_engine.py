"""One closed actual repository-only commit graph, held until exact tuple freeze."""
from collections import Counter
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

from cf_workflows import admission, dk_pr_fix, installed_workflow_state, recovery
from scripts import check_package_build as build
from tests import test_installed_main_engine as main
from tests.fixtures.repository_commit import binding, evidence
from tests.test_installed_dispatch_engine import read_only, snapshot
from tests.iter_completed_observation import database_rows, unchanged

FIXTURE = binding.FIXTURE


@unittest.skipUnless(os.environ.get('CF_REPOSITORY_COMMIT_COMPONENT') == binding.PROFILE and
                     os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_MAIN_CONTROLLER'),
                     'requires separately approved exact a039 repository commit component')
class RepositoryCommitEngine(unittest.TestCase):
    command = main.InstalledMainEngine.command
    stop_controller = main.InstalledMainEngine.stop_controller

    def setUp(self):
        self.binding, expected, artifacts = binding.closed_inputs(os.environ)
        exact=self.binding['engine_tuple']
        with patch.object(build,'TOOLCHAIN_COMMIT',exact['commit']), patch.object(main,'SOURCE_FINGERPRINT',exact['source_fingerprint']), \
                patch.object(main,'controller_identity',lambda cli,binary:expected), \
                patch.dict(os.environ,{'CF_MAIN_ARTIFACTS':str(artifacts)}):
            main.InstalledMainEngine.setUp(self)
        self.assertTrue(self.base.is_relative_to(artifacts))
        (self.base/'actual retained environment.json').write_text(json.dumps({
            'CF_REPOSITORY_COMMIT_ARTIFACTS':str(artifacts),'CF_TEST_PIECE_RUN_ID':os.environ.get('CF_TEST_PIECE_RUN_ID'),
            'CF_PLAN_ENGINE':self.cli,'CF_MAIN_CONTROLLER':str(self.controller)},indent=2))

    def installed(self, host):
        self.assertEqual(host,'codex')
        staged,self.stage_receipt=binding.stage(self.base/('staged '+host),self.base/'original staged assets')
        output=self.base/('built '+host)
        result=subprocess.run([self.cli,'plugin','build','--target',host,'--output',str(output),str(staged)],
            capture_output=True,text=True,timeout=60)
        (self.base/'actual package build.json').write_text(json.dumps({'returncode':result.returncode,
            'stdout':result.stdout,'stderr':result.stderr,'stage_receipt':self.stage_receipt},indent=2))
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        installed=self.base/('relocated package '+host)
        shutil.copytree(output/'cf-workflows/plugins/cf-workflows',installed);read_only(installed)
        (self.base/'actual installed package.json').write_text(json.dumps({'root':str(installed),'snapshot':snapshot(installed)},indent=2))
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
        shutil.copyfile(FIXTURE/'reports.py',private/'reports.py')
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
        # Explicit supporting-component setup allowance. Shared main default10
        # is unchanged; execution's original180 end begins only after readiness.
        log = (self.base / (workspace.name + ' controller.log')).open('ab')
        self.addCleanup(log.close)
        process = subprocess.Popen([str(self.controller), str(workspace), sys.executable,
            str(FIXTURE / 'helper.py'), str(spec)], cwd=workspace, env=self.environment,
            stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        process.cf_owner = main.process_identity(process.pid)
        process.cf_address = process.cf_socket = None
        self.addCleanup(self.stop_controller, workspace, process)
        self.assertIsNotNone(process.cf_owner)
        self.assertEqual(process.cf_owner[2], process.pid)
        started = time.monotonic()
        while True:
            self.assertIsNone(process.poll(), 'authenticated controller exited')
            try:
                address = workspace / '.agent-workflow/controller.address'
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                    connection.settimeout(1); connection.connect(address.read_text().strip())
                    connection.sendall(b'GET /health HTTP/1.0\r\n\r\n')
                    if connection.recv(4096).startswith(b'HTTP/1.0 200'):
                        self.assertEqual(main.process_identity(process.pid), process.cf_owner)
                        process.cf_address, process.cf_socket = main.address_identity(address), Path(address.read_text().strip())
                        self.startup=getattr(self,'startup',[])+[{'pid':process.pid,'owner':process.cf_owner,
                            'elapsed_seconds':time.monotonic()-started,'ready_allowance_seconds':30}]
                        (self.base/'controller startups.json').write_text(json.dumps(self.startup,indent=2))
                        return process
            except OSError:
                pass
            self.assertLess(time.monotonic() - started, 30, 'repository commit controller setup30')
            time.sleep(.05)

    def dispatch(self, installed, workspace, request_id, entry, deadline):
        self.assertEqual(entry,'dk-commit-message')
        path=self.base/'original request.json'
        raw=json.dumps({'inputs':{'schema_version':1,'kind':'cf-workflows-admission','phase':'run',
            'request':{'repository':'github.com/fixture/repository','logical_run':'original_repository_draft',
                'instructions':'Describe only my local changes.'},
            'deployment':{'controller':{'run-timeout':'3m'},'execution':{'mode':'container',
                'image':'ghcr.io/fixture/helper@sha256:'+'a'*64},'agents':{'selected':{
                'provider':admission.CODEX_PROVIDER,'sandbox':'read-only'}}},'configuration':None}},sort_keys=True)
        if path.exists():self.assertEqual(path.read_text(),raw)
        else:path.write_text(raw)
        remaining=deadline-time.monotonic();self.assertGreater(remaining,0,'original repository root deadline')
        argv=[self.cli,'plugin','dispatch','--plugin-root',str(installed),'--workspace',str(workspace),
            '--request-id',request_id,'--request-file',str(path),'--caller-end-monotonic-ns',str(int(deadline*1e9)),entry]
        number=getattr(self,'dispatch_number',0)+1;self.dispatch_number=number
        try:
            result=subprocess.run(argv,cwd=workspace,env=self.environment,capture_output=True,text=True,timeout=min(45,remaining))
        except subprocess.TimeoutExpired as error:
            (self.base/('dispatch '+str(number)+'.json')).write_text(json.dumps({'caller_end_ns':int(deadline*1e9),
                'timeout':min(45,remaining),'stdout':(error.stdout or b'').decode() if isinstance(error.stdout,bytes) else error.stdout,
                'stderr':(error.stderr or b'').decode() if isinstance(error.stderr,bytes) else error.stderr},indent=2))
            raise
        (self.base/('dispatch '+str(number)+'.json')).write_text(json.dumps({'caller_end_ns':int(deadline*1e9),
            'returncode':result.returncode,'stdout':result.stdout,'stderr':result.stderr},indent=2))
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertLess(time.monotonic(),deadline,'original repository root deadline')
        value=json.loads(result.stdout)
        if value.get('run_id'):
            with closing(sqlite3.connect((workspace/'.agent-workflow/state.db').as_uri()+'?mode=ro',uri=True)) as db:
                row=db.execute('SELECT snapshot FROM runs WHERE id=?',(value['run_id'],)).fetchone()
                self.assertIsNotNone(row); current=json.loads(row[0])['caller_deadline']
                if hasattr(self,'first_deadline'):self.assertEqual(current,self.first_deadline)
                else:self.first_deadline=current
                self.assertLessEqual(current['end_ns'],int(deadline*1e9))
        return value

    def test_codex_commit_original_root_reentry_restart_restore(self):
        host, entry = 'codex', 'dk-commit-message'
        installed=self.installed(host);package_before=snapshot(installed)
        workspace,spec_path=self.workspace(host,installed);spec=json.loads(spec_path.read_text())
        initial={name:(workspace/name).read_bytes() for name in ('AGENTS.md','agents.yml','code.py','new.txt','.github/issue_template.md')}
        process=self.start_controller(workspace,spec_path)
        deadline=time.monotonic()+180
        original_end_ns=int(deadline*1e9)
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
        self.assertEqual(operations,expected)
        self.assertEqual(len({v['context']['operation_key'] for v in execute}),sum(expected.values()))
        self.assertTrue(calls)
        self.assertTrue(all(v['caller_deadline']['end_ns'] <= original_end_ns for v in calls))
        with closing(sqlite3.connect((workspace/'.agent-workflow/state.db').as_uri()+'?mode=ro',uri=True)) as db:
            roots=[(json.loads(record),json.loads(snap)) for record,snap in db.execute('SELECT record,snapshot FROM runs WHERE id=?',(root,))]
            self.assertEqual(len(roots),1)
            original_deadline=roots[0][1]['caller_deadline']
            self.assertLessEqual(original_deadline['end_ns'],original_end_ns)
            self.assertTrue(all(v['runtime_owner']['run_id']==root for v in calls))
        turns=[json.loads(line) for line in (workspace/'.git/cf-fixture/native.jsonl').read_text().splitlines()]
        self.assertEqual(sum(v['method']=='thread/start' for v in turns),1)
        self.assertEqual(sum(v['method']=='turn/start' for v in turns),1)
        [native_start]=[v['params'] for v in turns if v['method']=='thread/start']
        self.assertEqual((native_start['approvalPolicy'],native_start['sandbox'],native_start['model']),
                         ('never','read-only','configured-codex'))
        database=list((state/'runs').glob('*.sqlite'));self.assertEqual(len(database),1)
        with closing(sqlite3.connect(database[0].as_uri()+'?mode=ro',uri=True)) as db:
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
        family_before,_=database_rows(workspace/'.agent-workflow/state.db')
        (self.base/'family before recovery.json').write_text(json.dumps(evidence.family(family_before),indent=2)+'\n')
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
        family_after,_=database_rows(workspace/'.agent-workflow/state.db')
        unchanged(family_before,family_after)
        (self.base/'family after recovery.json').write_text(json.dumps(evidence.family(family_after),indent=2)+'\n')
        self.assertEqual(snapshot(installed),package_before)
        self.assertEqual({name:(workspace/name).read_bytes() for name in initial},initial)
        self.assertFalse(self.forbidden.exists())
        self.stop_controller(workspace,process)
        evidence.write_report(self.base/('qualification '+entry+' '+host+'.json'), {'entry':entry,'host':host,'root':root,
            'engine_commit':self.binding['engine_tuple']['commit'],'engine_source_fingerprint':self.binding['engine_tuple']['source_fingerprint'],'helper_executions':dict(operations),
            'native_sessions':1,'claims':claims,'native_threads':sorted({v['params']['threadId'] for v in turns if v['method']=='turn/start'}),
            'controller_receipt_sha256':os.environ['CF_MAIN_CONTROLLER_RECEIPT_SHA256'],
            'engine_sha256':hashlib.sha256(Path(self.cli).read_bytes()).hexdigest(),
            'installed_identity':manifest['installation'],'complete':observed,
            'restored_original_attempt':True,'original_caller_end_ns':original_end_ns,
            'durable_first_deadline':original_deadline,'helper_max_end_minus_original_ns':max(v['caller_deadline']['end_ns'] for v in calls)-original_end_ns,
            'stage_receipt':self.stage_receipt,'package_snapshot':package_before,
            'scope':'scripted native protocol/local authenticated helper boundary; no Git descendant fault or engine total-loss qualification',
            'startups':self.startup}, family_before=family_before, family_after=family_after)
