"""Source-bound closed producer setup for the three supporting public entries.

This owns no release claim. Component consumers require an explicit opt-in and
independently supplied immutable CLI/controller receipt; ordinary tests never run it.
"""
from collections import Counter
from contextlib import closing
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

from cf_workflows import admission, dk_pr_fix, installed_recovery, installed_workflow_state, recovery, runtime_package
from scripts import check_package_build as build
from tests import test_installed_main_engine_runtime as main
from tests.test_installed_dispatch_engine_runtime import read_only, snapshot

FIXTURES=Path(__file__).resolve().parents[1]/'fixtures/supporting_public'
COMMIT='1f3c991604866064df7b1d4b0d818578b365bd68'
FINGERPRINT='78e0f89f0515b92ce1817b7c31ffc909c9fbac1643f2fe801f5452c55e5103d9'


def controller_identity(cli,binary):
    expected=json.loads((FIXTURES/'manifest.json').read_text())['controller']
    return {'commit':COMMIT,'source_fingerprint':FINGERPRINT,'fixture_sources':expected['fixture_sources'],
        'cli_sha256':hashlib.sha256(Path(cli).read_bytes()).hexdigest(),
        'binary_sha256':hashlib.sha256(Path(binary).read_bytes()).hexdigest()}


def completed_observation_end(record, snapshot, original_deadline, now_ns):
    """A bounded completed-result read never renews the original execution."""
    assert record['status']=='succeeded', 'only a durably succeeded original may receive a new observation caller'
    assert snapshot['caller_deadline']==original_deadline, 'original execution deadline changed'
    assert type(now_ns) is int and now_ns>=0
    return math.nextafter((now_ns+30_000_000_000)/1e9,-math.inf)


def incomplete_observation_end(record, snapshot, original_deadline, now_ns):
    """Incomplete work retains its original bound or stays on an explicit hold."""
    assert record['status']!='succeeded', 'completed observation uses its own guard'
    assert snapshot['caller_deadline']==original_deadline, 'original execution deadline changed'
    assert type(now_ns) is int and now_ns<original_deadline['end_ns'], 'expired incomplete original requires resume authority'
    return math.nextafter(original_deadline['end_ns']/1e9,-math.inf)


class SupportingEngine(main.InstalledMainEngine):
    test_codex_full_default_main_original_root=None
    test_claude_full_default_main_original_root=None
    command=main.InstalledMainEngine.command
    stop_controller=main.InstalledMainEngine.stop_controller
    workspace_base=main.InstalledMainEngine.workspace
    entry=None
    profile=None
    root_seconds=120

    def setUp(self):
        manifest=json.loads((FIXTURES/'manifest.json').read_text())
        for path,digest in manifest['sources'].items():
            self.assertEqual(hashlib.sha256((Path(__file__).resolve().parents[2]/path).read_bytes()).hexdigest(),digest,path)
        with patch.object(build,'TOOLCHAIN_COMMIT',COMMIT),patch.object(main,'SOURCE_FINGERPRINT',FINGERPRINT), \
                patch.object(main,'controller_identity',controller_identity):
            main.InstalledMainEngine.setUp(self)
        self.assertEqual(hashlib.sha256(self.controller.read_bytes()).hexdigest(),manifest['controller']['binary_sha256'])
        self.assertEqual(os.environ['CF_MAIN_CONTROLLER_RECEIPT_SHA256'],manifest['controller']['receipt_sha256'])
        if os.environ.get('CF_MAIN_ARTIFACTS'):
            self._cleanups=[item for item in self._cleanups if not (item[0] is main.writable and item[1]==(self.base,))]

    def installed(self,host):
        staged=runtime_package.stage(self.base/('staged '+host))
        descriptor=staged/'plugin.yaml'
        original=descriptor.read_text()
        old='engine-version: 0.2.15'
        self.assertEqual(original.count(old),1)
        descriptor.write_text(original.replace(old,'engine-version: 0.2.19'))
        projected={}
        for name in ('helper.yml','native.yml','publication.yml'):
            path=staged/'workflows'/name
            raw=path.read_bytes();self.assertIn(b'protocol: action-v1',raw)
            (self.base/(host+' original '+name)).write_bytes(raw)
            # Preserve indentation for both helper/native and direct publication primitives.
            lines=[]
            for line in raw.splitlines(keepends=True):
                lines.append(line)
                if line.strip()==b'protocol: action-v1':
                    lines.append(line[:len(line)-len(line.lstrip())]+b'caller-deadline: original-context-v1\n')
            path.write_bytes(b''.join(lines))
            projected['workflows/'+name]=hashlib.sha256(path.read_bytes()).hexdigest()
            (self.base/(host+' projected '+name)).write_bytes(path.read_bytes())
        source_path=staged/runtime_package.MODULES/'source-installation.json'
        source=json.loads(source_path.read_text());source['descriptor']=descriptor.read_text();source['files'].update(projected)
        source_path.write_text(json.dumps(source,sort_keys=True,indent=2)+'\n')
        dk_pr_fix.write_closure(staged)
        (self.base/(host+' source derivative.json')).write_text(json.dumps({'original_engine_pin':'0.2.15',
            'component_engine':'0.2.19','source_files':projected,'source_record_sha256':hashlib.sha256(source_path.read_bytes()).hexdigest()},indent=2))
        output=self.base/('built '+host)
        result=subprocess.run([self.cli,'plugin','build','--target',host,'--output',str(output),str(staged)],
                              capture_output=True,text=True,timeout=60)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        installed=self.base/('relocated package '+host)
        shutil.copytree(output/'cf-workflows/plugins/cf-workflows',installed);read_only(installed)
        return installed

    def workspace(self,host,installed):
        workspace,spec=self.workspace_base(host,installed)
        private=workspace/'.git/cf-fixture'
        shutil.copyfile(FIXTURES/'provider.py',private/'provider')
        (private/'provider').write_text('#!'+sys.executable+'\n'+(private/'provider').read_text());(private/'provider').chmod(0o700)
        shutil.copyfile(FIXTURES/'reports.py',private/'reports.py')
        shutil.copyfile(main.FIXTURES/'reports.py',private/'base_reports.py')
        config=json.loads(spec.read_text())
        # The closed read fixture's original PR7 has GraphQL fullDatabaseId117.
        # Add that numeric identity only to this owned capture, never the shared main fixture.
        self.assertEqual(config['evidence']['metadata']['number'],7)
        self.assertEqual(config['evidence']['metadata']['html_url'],'https://github.com/fixture/repository/pull/7')
        self.assertEqual(config['evidence']['metadata']['base']['repo']['full_name'],'fixture/repository')
        config['evidence']['metadata']['id']=117
        config.update(profile=self.profile,world=str(private/'world.json'),read_fixture=str(main.FIXTURES))
        if self.profile=='ci-approve':
            config['evidence']['viewer']={'id':2,'login':'maintainer'}
            config['evidence']['metadata']['head']['repo']['full_name']='contributor/repository'
        world={'evidence':config['evidence'],'writes':[]}
        if self.profile=='ci-approve':
            world['run']={'id':41,'run_attempt':1,'event':'pull_request','head_sha':config['head'],
                'status':'action_required','conclusion':'action_required','repository':{'full_name':'fixture/repository'},
                'head_repository':{'full_name':'contributor/repository'},'head_branch':'fix','pull_requests':[{'number':7}],
                'path':'.github/workflows/unit.yml@refs/pull/7/merge'}
        (private/'world.json').write_text(json.dumps(world));spec.write_text(json.dumps(config))
        return workspace,spec

    def start_controller(self,workspace,spec):
        with patch.object(main,'FIXTURES',FIXTURES):
            return main.InstalledMainEngine.start_controller(self,workspace,spec,ready_timeout=30)

    def git(self,workspace,*args):
        result=subprocess.run(['git','-c','core.hooksPath='+os.devnull,*args],cwd=workspace,env=self.environment,
                              capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stderr)
        return result.stdout.strip()

    def request_inputs(self):
        actions={} if self.profile=='flakes' else {('edit_pr' if self.profile=='publish' else 'approve_fork_ci'):
            {'request_id':'original-'+self.profile,'instruction':self.instruction,'source':'fixture-user:original'}}
        return {'schema_version':1,'kind':'cf-workflows-admission','phase':'run','request':{
            'pr':'https://github.com/fixture/repository/pull/7','instructions':self.instruction,'authorizations':actions},
            'invocation':{'permissions':{action:True for action in actions}} if actions else None,
            'configuration':None,'deployment':{'controller':{'run-timeout':'2h'},
                'execution':{'mode':'container','image':'ghcr.io/fixture/helper@sha256:'+'a'*64},
                'agents':{'selected':{'provider':admission.CODEX_PROVIDER,'sandbox':'read-only'}}}}

    def dispatch(self,installed,workspace,request_id,deadline):
        request=self.base/(request_id+'.json');request.write_text(json.dumps({'inputs':self.request_inputs()}))
        remaining=deadline-time.monotonic();self.assertGreater(remaining,0,'original supporting caller deadline')
        result=subprocess.run([self.cli,'plugin','dispatch','--plugin-root',str(installed),'--workspace',str(workspace),
            '--request-id',request_id,'--request-file',str(request),'--caller-end-monotonic-ns',str(int(deadline*1e9)),self.entry],
            cwd=workspace,env=self.environment,capture_output=True,text=True,timeout=min(45,remaining))
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertNotIn(self.environment['INSTALLED_FIXTURE_TOKEN'],result.stdout+result.stderr)
        (self.base/('latest '+workspace.name+'.json')).write_text(result.stdout)
        return json.loads(result.stdout)

    def original(self,workspace,request_id):
        key=installed_recovery.request_key({'workspace':str(workspace),'request_id':request_id,'skill':self.entry})
        retained=Path(self.environment['XDG_STATE_HOME'])/'cf-workflows/installed-sessions'/key
        saved=json.loads((retained/'workflows'/(key+'.json')).read_text())
        installed_workflow_state.validate(saved,retained,saved['binding']['scope'])
        self.assertTrue(saved['attempted']);self.assertEqual(saved['binding']['scope']['skill'],self.entry)
        return saved

    def durable_original(self,workspace,root):
        database=workspace/'.agent-workflow/state.db'
        with closing(sqlite3.connect(database.as_uri()+'?mode=ro',uri=True)) as db:
            [row]=db.execute('SELECT record,snapshot,status FROM runs WHERE id=?',(root,)).fetchall()
            family=db.execute('SELECT id,status,record,snapshot,origin_id,generation FROM runs ORDER BY id').fetchall()
        record=json.loads(row[0])
        self.assertEqual(record['status'],row[2],'durable original status columns differ')
        return record,json.loads(row[1]),hashlib.sha256(repr(family).encode()).hexdigest()

    def retained_execution(self,workspace,spec):
        """Compare semantic DB rows and original event bytes; WAL layout may change."""
        config=json.loads(spec.read_text())
        files={name:hashlib.sha256(path.read_bytes()).hexdigest() for name,path in (
            ('helpers',Path(config['log'])),('native',workspace/'.git/cf-fixture/native.jsonl'),
            ('world',Path(config['world'])))}
        journals={}
        state=Path(config['state'])
        for path in sorted(state.rglob('*.sqlite')):
            with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
                names=[row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
                tables={name:db.execute('SELECT * FROM "'+name.replace('"','""')+'" ORDER BY rowid').fetchall() for name in names}
            journals[str(path.relative_to(state))]=hashlib.sha256(repr(tables).encode()).hexdigest()
        return {'files':files,'journals':journals}

    def completed_observation(self,installed,workspace,spec,request_id,result,original_deadline,family,execution):
        binding=self.original(workspace,request_id)
        record,captured,current_family=self.durable_original(workspace,result['run_id'])
        self.assertEqual(current_family,family)
        self.assertEqual(self.retained_execution(workspace,spec),execution)
        new_end=completed_observation_end(record,captured,original_deadline,time.monotonic_ns())
        self.assertEqual(self.dispatch(installed,workspace,request_id,new_end),result)
        after,after_snapshot,after_family=self.durable_original(workspace,result['run_id'])
        self.assertEqual(after['status'],'succeeded')
        self.assertEqual(after_snapshot['caller_deadline'],original_deadline)
        self.assertEqual(after_family,family,'completed observation changed the original family')
        self.assertEqual(self.original(workspace,request_id),binding,'completed observation replaced the original reservation')
        self.assertEqual(self.retained_execution(workspace,spec),execution,'completed observation replayed retained execution')
        return int(new_end*1e9)

    def terminal(self,installed,workspace,request_id,deadline):
        root=binding=None
        while True:
            result=self.dispatch(installed,workspace,request_id,deadline)
            self.assertIn(result['status'],('waiting','complete'),result)
            if root is None:root,binding=result['run_id'],self.original(workspace,request_id)
            self.assertEqual(result['run_id'],root);self.assertEqual(self.original(workspace,request_id),binding)
            status=result.get('engine_status',{})
            self.assertNotIn(status.get('workflow',{}).get('status'),('needs_attention','failed','canceled'),result)
            if result['status']=='complete' and status['terminal'] and status['succeeded']:return result
            self.assertLess(time.monotonic(),deadline,result);time.sleep(.1)

    def observed(self,workspace,spec,deadline):
        config=json.loads(spec.read_text());calls=[json.loads(line) for line in Path(config['log']).read_text().splitlines()]
        executed=[call for call in calls if call['phase']=='execute'];keys=[call['context']['operation_key'] for call in executed]
        self.assertEqual(len(keys),len(set(keys)),'original helper executed twice')
        for call in calls:self.assertLessEqual(call['caller_deadline']['end_ns'],int(deadline*1e9))
        operations=Counter(call['input']['operation'] if call['operation']=='invoke' else call['operation'] for call in executed)
        native=[json.loads(line) for line in (workspace/'.git/cf-fixture/native.jsonl').read_text().splitlines()]
        turns=sum(call['method']=='turn/start' for call in native)
        world=json.loads(Path(config['world']).read_text())
        managed={}
        if self.profile!='flakes':
            [prepared]=[call['input']['payload'] for call in executed if call['operation']=='invoke' and call['input']['operation']=='prepare']
            expected={'edit_pr'} if self.profile=='publish' else {'approve_fork_ci'}
            self.assertEqual({key for key,value in prepared['controls']['permissions'].items() if value},expected)
            ledgers=[path for path in (Path(config['state'])/'runs').glob('*.sqlite') if len(path.stem)==64]
            self.assertEqual(len(ledgers),1)
            with closing(sqlite3.connect(ledgers[0].as_uri()+'?mode=ro',uri=True)) as db:
                claims=list(db.execute('SELECT task,state,agent FROM claims ORDER BY rowid'))
                self.assertTrue(all(row[1]=='complete' for row in claims))
                self.assertEqual(len({row[2] for row in claims}),len(claims),'independent native handles must remain distinct')
                self.assertEqual(db.execute('SELECT count(*) FROM report_rejections').fetchone()[0],0)
                effects=[{'id':row[0],'state':row[1],'kind':json.loads(row[2])['kind']} for row in db.execute('SELECT id,state,value FROM publication_intents ORDER BY rowid')]
                self.assertEqual(len(effects),1);self.assertEqual(effects[0]['state'],'applied')
                self.assertEqual(effects[0]['kind'],'edit_pr' if self.profile=='publish' else 'approve_fork_ci')
            managed={'claims':claims,'effects':effects}
        return {'helper_executions':len(executed),'helper_operations':dict(operations),'native_turns':turns,'world':world,**managed}

    def exercise(self,host):
        import importlib.util
        module=importlib.util.spec_from_file_location('supporting_lost_ack',FIXTURES/'lost_ack.py')
        lost=importlib.util.module_from_spec(module);module.loader.exec_module(lost)
        installed=self.installed(host);original_package=snapshot(installed)
        workspace,spec=self.workspace(host,installed);original_head=self.git(workspace,'rev-parse','HEAD')
        controller=self.start_controller(workspace,spec);deadline=time.monotonic()+self.root_seconds;request_id=self.profile+'-'+host
        ack=self.base/'lost start acknowledgement.json'
        with lost.lose_start_ack(workspace/'.agent-workflow/controller.address',self.socket_root/'lost.sock',ack) as dropped:
            first=self.dispatch(installed,workspace,request_id,deadline)
            self.assertTrue(first['uncertain']);self.assertTrue(dropped.is_set())
        result=self.terminal(installed,workspace,request_id,deadline)
        [event]=[event for event in json.loads(ack.read_text()) if event['dropped']]
        self.assertEqual(event['root_run_id'],result['run_id'])
        observed=self.observed(workspace,spec,deadline);self.assert_result(result,observed)
        durable,captured,family=self.durable_original(workspace,result['run_id'])
        original_deadline=captured['caller_deadline']
        self.assertEqual(durable['status'],'succeeded')
        self.assertLessEqual(original_deadline['end_ns'],int(deadline*1e9))
        execution=self.retained_execution(workspace,spec)
        self.completed_observation(installed,workspace,spec,request_id,result,original_deadline,family,execution)
        self.stop_controller(workspace,controller)
        state=Path(self.environment['XDG_STATE_HOME']);backup=self.base/'completed supporting backup'
        recovery.backup(state,backup);shutil.rmtree(state);recovery.restore(backup,state)
        controller=self.start_controller(workspace,spec)
        restored_observation_end=self.completed_observation(installed,workspace,spec,request_id,result,original_deadline,family,execution)
        self.assertEqual(self.observed(workspace,spec,deadline),observed)
        self.assertEqual(self.git(workspace,'rev-parse','HEAD'),original_head)
        self.assertEqual(snapshot(installed),original_package);self.assertFalse(self.forbidden.exists())
        self.stop_controller(workspace,controller)
        evidence={'host':host,'entry':self.entry,'root':result['run_id'],'original_end_monotonic_ns':int(deadline*1e9),
            'original_root_bound_seconds':self.root_seconds,'durable_original_deadline':original_deadline,
            'completed_observation_caller_end_ns':restored_observation_end,'completed_observation_bound_seconds':30,
            'immutable_family_sha256':family,'immutable_execution':execution,'outputs':result['workflow_result']['outputs'],**observed,
            'release_qualification':False,'cleanup':'owned_controller_stopped','boundaries':'scripted provider/GitHub/local container boundary'}
        (self.base/(self.profile+' qualification '+host+'.json')).write_text(json.dumps(evidence,indent=2))
        print('supporting_public_evidence '+json.dumps(evidence,sort_keys=True))
