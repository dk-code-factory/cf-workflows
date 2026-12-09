"""One fixed real post-rmdir rollback and two suite restores; runtime HOLD."""
from collections import Counter
from contextlib import contextmanager
import base64
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import time
import unittest
from unittest.mock import patch
from cf_workflows import admission,dk_pr_fix,recovery,runtime_package,issue_assessment_recovery as store_observer
from tests import issue_f4_runtime as retained
from tests import issue_uncertain_absent_artifacts as fixed
from tests import test_installed_main_engine_runtime as main
from tests.test_installed_dispatch_engine_runtime import read_only, snapshot

FIXTURES=fixed.ROOT.parent/'uncertain_absent'
CASES={'post-rmdir-rollback':'post_rmdir_rollback.py'}

def recipe(destination):
    spec=importlib.util.spec_from_file_location('fixed_disposition_recovery_recipe',FIXTURES/'recipe.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    from tests.issue_finalizer_source import held_original
    with held_original():return module.stage(destination)

def prepare_driver(destination,injury):
    if injury not in CASES:raise ValueError('fixed original recovery injury required')
    destination=Path(destination);destination.mkdir(mode=0o700)
    files={'helper.py':FIXTURES/CASES[injury],'driver.py':FIXTURES/'driver.py','observer.py':FIXTURES/'observer.py',
        'original_helper.py':fixed.ROOT/'helper.py'}
    for name,path in files.items():shutil.copyfile(path,destination/name)
    return {name:hashlib.sha256(path.read_bytes()).hexdigest() for name,path in files.items()}

@contextmanager
def observed_store(path,end=None):
    # A changing live source is not a valid cut. Retry ONLY that explicit cut
    # injury under the already-existing original caller end; never mint owner.
    while True:
        context=store_observer._read_store(path)
        try:observed=context.__enter__()
        except admission.AdmissionError as error:
            if 'disposition discovery source' not in str(error) or end is None or time.monotonic()>=end:raise
            time.sleep(min(.01,max(0,end-time.monotonic())));continue
        break
    try:yield observed
    except BaseException:
        context.__exit__(*__import__('sys').exc_info());raise
    else:context.__exit__(None,None,None)


def engine(workspace,end=None):
    # The whole pure read, including the source-cut EXIT fence, must succeed.
    # A rejected cut publishes no rows; a retry never executes engine work.
    while True:
        if end is not None and time.monotonic()>=end:
            raise TimeoutError('same original observer end exhausted')
        try:
            with observed_store(workspace/'.agent-workflow/state.db',end) as (db,cut):
                db.row_factory=sqlite3.Row
                rows={name:[dict(row) for row in db.execute('SELECT * FROM '+name)] for name in
                    ('runs','attempts','action_attempts','workers','messages','invocations','native_handle_scopes','native_handle_workers')}
            if end is not None and time.monotonic()>=end:
                raise TimeoutError('same original observer end exhausted')
            return rows
        except admission.AdmissionError as error:
            if (error.path!='issue_assessment' or error.message not in (
                'disposition discovery source changed','disposition discovery source changed before copy',
                'disposition discovery source changed during copy','disposition discovery source bytes changed',
                'disposition discovery source shortened','disposition discovery source grew') or
                end is None or time.monotonic()>=end):raise
            time.sleep(min(.01,max(0,end-time.monotonic())))

def decoded(row):return json.loads(row['record'])


def _write_original_injury_inventory(path,value):
    # Evidence only: retain the actual SQLite BLOB bytes, never reinterpret
    # them as authority or silently decode/drop/replace the original record.
    scopes=[]
    for row in value['scope_fences']:
        raw=row['record']
        if type(raw) is not bytes:raise ValueError('original scope fence record must be SQLite BLOB bytes')
        scopes.append({**row,'record':{'kind':'sqlite-blob-base64-v1',
            'data':base64.b64encode(raw).decode('ascii'),'size':len(raw),
            'sha256':hashlib.sha256(raw).hexdigest()}})
    path.write_text(json.dumps({**value,'scope_fences':scopes},sort_keys=True,indent=2)+'\n')

def perform(case):
    injury='post-rmdir-rollback'
    if injury not in CASES:raise ValueError('fixed original recovery injury required')
    value,common,artifacts,receipt,version=fixed.require_disposition_artifacts()
    original=retained.original_source()
    class Fixture(original.IssueAlternativesEngine):
        def installed(self,host):
            source=self.base/'fixed original recovery source';record=recipe(source)
            (self.base/'fixed derived recipe.json').write_text(json.dumps(record,indent=2)+'\n')
            checked=subprocess.run([self.cli,'validate','--workspace',str(source),'workflows/issue-alternatives-repository.yml'],
                capture_output=True,text=True,timeout=5)
            (self.base/'actual candidate validation.json').write_text(json.dumps({'returncode':checked.returncode,
                'stdout':checked.stdout,'stderr':checked.stderr,'root_sha256':record['after_sha256']},indent=2)+'\n')
            self.assertEqual(checked.returncode,0,checked.stdout+checked.stderr)
            staged=runtime_package.stage(self.base/'staged original recovery',source=source)
            descriptor=staged/'plugin.yaml';text=descriptor.read_text();self.assertEqual(text.count('engine-version: 0.2.15'),1)
            descriptor.write_text(text.replace('engine-version: 0.2.15','engine-version: '+version))
            index=staged/runtime_package.MODULES/'source-installation.json';data=json.loads(index.read_bytes())
            data['descriptor']=descriptor.read_text();index.write_text(json.dumps(data,sort_keys=True,indent=2)+'\n')
            dk_pr_fix.write_closure(staged);dk_pr_fix.verify_installation(staged)
            output=self.base/'built original recovery'
            built=subprocess.run([self.cli,'plugin','build','--target',host,'--output',str(output),str(staged)],capture_output=True,text=True,timeout=60)
            self.assertEqual(built.returncode,0,built.stdout+built.stderr)
            relocated=self.base/'relocated original recovery';shutil.copytree(output/'cf-workflows/plugins/cf-workflows',relocated);read_only(relocated)
            return relocated
        def start_controller(self,workspace,spec):
            with patch.object(main,'FIXTURES',self.driver):
                return main.InstalledMainEngine.start_controller(self,workspace,spec,ready_timeout=30)
        def runTest(self):
            self.assertEqual(self.cli,common['cli']['path']);self.assertEqual(str(self.controller),artifacts['controller']['path'])
            self.driver=self.base/'fixed recovery driver';sources=prepare_driver(self.driver,injury)
            installed=self.installed('codex');before=snapshot(installed)
            workspace,spec_path=self.workspace('codex',installed);spec=json.loads(spec_path.read_bytes())
            control=workspace/'.git/cf-fixture/uncertain-absent-control';control.mkdir(mode=0o700)
            process=self.start_controller(workspace,spec_path);end=time.monotonic()+180
            request_id='original-disposition-'+injury
            observed=self.dispatch(installed,workspace,request_id,'dk-issue-alternatives',end);root=observed.get('run_id');self.assertIsNotNone(root,observed)
            def wait(status,after_generation=None,after_reconciliations=None):
                while True:
                    self.assertLess(time.monotonic(),end,'same first original caller end')
                    retained=engine(workspace,end);selected=[row for row in retained['runs'] if row['id']==root];self.assertEqual(len(selected),1)
                    run=decoded(selected[0])
                    if run['status']==status and (after_generation is None or run['execution_generation']>after_generation):
                        if after_reconciliations is None or len(action(retained).get('reconciliations',[]))>after_reconciliations:return retained,run
                    if (after_generation is not None and run['execution_generation']>after_generation and
                        status=='succeeded' and run['status']=='needs_attention' and
                        len(action(retained).get('reconciliations',[]))>after_reconciliations):
                        self.fail('original disposition recovery refused: '+json.dumps(action(retained).get('reconciliations',[])))
                    self.assertNotIn(run['status'],('failed','canceled','succeeded') if status=='needs_attention' else ('failed','canceled'))
                    time.sleep(min(.01,max(0,end-time.monotonic())))
            first,old_run=wait('needs_attention')
            (self.base/'actual first attention.json').write_text(json.dumps({'root':old_run,
                'actions':[decoded(row) for row in first['action_attempts'] if decoded(row)['context']['run_id']==root]},sort_keys=True,indent=2)+'\n')
            key=admission.digest({'workspace':str(workspace),'request_id':request_id,'skill':'dk-issue-alternatives'})
            pointer_path=Path(self.environment['XDG_STATE_HOME'])/'cf-workflows/installed-sessions'/key/'workflows'/(key+'.json')
            pointer=json.loads(pointer_path.read_bytes());namespace=Path(pointer['namespace'])
            original_attempt=(namespace/pointer['attempt_ref']).read_bytes()
            def rows():
                import dk_pr_fix as helper_setup  # canonical observer path only
                from prfix.core import ledger_path
                with store_observer._read_store(ledger_path(namespace,'original_issue')) as (db,cut):
                    db.row_factory=sqlite3.Row;return [dict(row) for row in db.execute('SELECT * FROM operations ORDER BY rowid')]
            def action(retained):
                selected=[decoded(row) for row in retained['action_attempts'] if decoded(row)['context']['run_id']==root and
                    decoded(row)['context']['job_id']=='finalize_assessments' and decoded(row)['context']['step_id']=='dispose']
                self.assertEqual(len(selected),1);return selected[0]
            uncertain=action(first);self.assertEqual(uncertain['state'],'admitted');self.assertEqual(uncertain['context']['attempt'],1)
            original_id=uncertain['attempt']['id'];prior=rows();fences=[r for r in prior if r['kind']=='issue_assessment_disposition'];self.assertEqual(len(fences),1)
            self.assertEqual(fences[0]['state'],'uncertain')
            [ordinary]=[r for r in prior if r['kind']=='issue_alternatives_dispose_finalized'];self.assertEqual(ordinary['state'],fences[0]['state'])
            [finalized]=[r for r in prior if r['kind']=='issue_alternatives_finalize'];self.assertEqual(finalized['state'],'complete')
            final_output=json.loads((namespace/finalized['result']).read_bytes())['result']['output'];scope=final_output['native_handles']
            journal=json.loads(original_attempt);self.assertTrue(journal['attempted'])
            self.assertEqual(journal['workflow']['intent']['inputs']['settings']['alternatives']['requirements'],
                [{'source':'issue:27','text':'Values must stay bounded and observable.'}])
            terminal=json.loads((namespace/final_output['terminal']).read_bytes());self.assertEqual(len(terminal['attempts']),5)
            owner=json.loads((namespace/terminal['owner']).read_bytes())
            self.assertEqual(owner['root_run_id'],root);self.assertEqual(owner['native_plan_identity'],journal['workflow']['expected_identity'])
            self.assertEqual(owner['package'],journal['binding']['identity']);self.assertEqual(scope['native_plan_identity'],owner['native_plan_identity'])
            self.assertIsNone(json.loads((namespace/terminal['source']).read_bytes())['plan']['pr'])
            natives=[row for row in first['attempts'] if decoded(row).get('agent_task')];self.assertEqual(len(natives),5)
            self.assertEqual({h['attempt_id'] for h in scope['handles']},{row['id'] for row in natives})
            self.assertTrue(scope['finalized']);self.assertEqual(scope['root_run_id'],root)
            self.assertEqual(len(first['workers']),5);self.assertTrue(all(row['status']=='closed' for row in first['workers']))
            self.assertEqual(len(first['messages']),5);self.assertTrue(all(decoded(row)['status']=='succeeded' for row in first['messages']))
            actual_attempts={row['id']:row for row in natives};actual_messages={row['id']:decoded(row) for row in first['messages']}
            observed_messages=set()
            for handle in scope['handles']:
                attempt=actual_attempts[handle['attempt_id']];record=decoded(attempt)
                self.assertEqual(handle['attempt_status'],attempt['status']);self.assertEqual(handle['agent'],record['agent_task']['agent'])
                self.assertEqual(handle['message_owner_attempt_id'],record.get('task_attempt_id') or attempt['id'])
                if handle['message_owner_attempt_id']!=handle['attempt_id']:self.assertEqual(handle['messages'],[])
                for message in handle['messages']:
                    self.assertNotIn(message['message_id'],observed_messages);observed_messages.add(message['message_id'])
                    actual=actual_messages[message['message_id']];self.assertEqual(message['generation'],actual.get('execution_generation',0))
                    self.assertEqual(message['status'],actual['status']);self.assertTrue(message['terminal']);self.assertTrue(message['cleanup_confirmed'])
                    self.assertEqual(message['session_fingerprint'],hashlib.sha256(actual['result']['session_id'].encode()).hexdigest())
            self.assertEqual(observed_messages,set(actual_messages))
            sessions=sorted(decoded(row)['result']['session_id'] for row in first['messages']);self.assertEqual(len(set(sessions)),5);self.assertTrue(all(sessions))
            self.assertTrue(all(h['closed'] and all(m['terminal'] and m['cleanup_confirmed'] for m in h['messages']) for h in scope['handles']))
            self.assertEqual({r['worker_id'] for r in first['native_handle_workers'] if r['scope_id']==scope['scope_digest']},{r['id'] for r in first['workers']})
            persisted_end=json.loads(next(r for r in first['runs'] if r['id']==root)['snapshot'])['caller_deadline']['end_ns'];self.assertLessEqual(persisted_end,int(end*1e9))
            _write_original_injury_inventory(self.base/'actual original injury inventory.json',{'kind':'historical-observation-no-authority',
                'root':old_run,'dispose_action':uncertain,'native_handles':scope,'native_attempts':[decoded(r) for r in natives],
                'messages':[decoded(r) for r in first['messages']], 'workers':[{k:v for k,v in r.items() if k!='record'} for r in first['workers']],
                'scope_fences':first['native_handle_scopes'],'worker_fences':first['native_handle_workers']})
            marker=(control/'post-rmdir-fault.json').read_bytes();lost=json.loads(marker);self.assertEqual(lost['context']['attempt_id'],original_id)
            history={p.name:p.read_bytes() for p in (namespace/'artifacts').iterdir()};turns=(workspace/'.git/cf-fixture/native.jsonl').read_bytes()
            owned=namespace/'issue-assessments'/fences[0]['input']
            self.assertFalse(os.path.lexists(owned))
            self.assertEqual(lost['kind'],'post-body-fault')
            self.assertEqual({r['state'] for r in lost['provisional_rows']},{'complete'})
            self.assertEqual({r['result'] for r in (ordinary,fences[0])},{lost['intent']})
            self.assertLess(lost['time_ns']/1e9,lost['scope_end'])
            self.stop_controller(workspace,process)
            for cycle in (1,2):
                self.assertLess(time.monotonic(),end,'same first end before suite restore cycle')
                backup=self.base/('original uncertain absent backup '+str(cycle))
                recovery.backup(Path(self.environment['XDG_STATE_HOME']),backup,install=installed);recovery.verify(backup)
                shutil.rmtree(self.environment['XDG_STATE_HOME'])
                restored=recovery.restore(backup,Path(self.environment['XDG_STATE_HOME']),install=installed)
                self.assertEqual(restored['blocked'],[])
                self.assertEqual((namespace/pointer['attempt_ref']).read_bytes(),original_attempt)
                actual=rows();self.assertEqual([r for r in actual if r['kind']!='issue_assessment_absence_restore'],prior)
                proofs=[json.loads((namespace/r['result']).read_bytes()) for r in actual if r['kind']=='issue_assessment_absence_restore']
                self.assertEqual(len(proofs),cycle)
                self.assertTrue(all(p['version']==2 and p['geometry']=='uncertain-absent' and p['directory'] is None and
                    p['disposition_state']=='uncertain' and p['disposition_result'] is None for p in proofs))
                self.assertFalse(os.path.lexists(owned))
                self.assertTrue(all((namespace/'artifacts'/name).read_bytes()==raw for name,raw in history.items()))
                (self.base/('actual suite restore '+str(cycle)+'.json')).write_text(json.dumps({'report':restored,'proofs':proofs,
                    'original_rows':prior,'original_end_ns':int(end*1e9)},sort_keys=True,indent=2)+'\n')
            self.assertLess(time.monotonic(),end,'same first end after suite-only restore');process=self.start_controller(workspace,spec_path)
            remaining=end-time.monotonic();self.assertGreater(remaining,0)
            resumed=subprocess.run([self.cli,'resume','--detach','--request-id','fixed-original-disposition-recovery',root],cwd=workspace,
                env=self.environment,capture_output=True,text=True,timeout=min(30,remaining))
            (self.base/'actual original resume.json').write_text(json.dumps({'returncode':resumed.returncode,'stdout':resumed.stdout,'stderr':resumed.stderr},indent=2)+'\n')
            self.assertEqual(resumed.returncode,0,resumed.stdout+resumed.stderr);self.assertEqual(json.loads(resumed.stdout)['id'],root)
            after,run=wait('needs_attention',old_run['execution_generation'],len(uncertain.get('reconciliations',[])));current=action(after)
            self.assertEqual(current['attempt']['id'],original_id);self.assertEqual(current['context']['attempt'],1)
            self.assertEqual(current['input'],uncertain['input']);self.assertEqual(current['bindings'],uncertain['bindings'])
            self.assertEqual(current['state'],'admitted')
            self.assertEqual(current['result'],{});self.assertEqual(current['result'],uncertain['result'])
            self.assertTrue(any(v['outcome']=='unknown' for v in current['reconciliations']))
            recovered=current['reconciliations'][-1]
            intent_reference=fences[0]['result']
            self.assertEqual(recovered['proof'],{'operation':ordinary['id'],'intent':intent_reference})
            self.assertEqual(recovered.get('error'),'mutation outcome remains unknown')
            self.assertGreater(run['execution_generation'],old_run['execution_generation'])
            self.assertEqual(after['messages'],first['messages']);self.assertEqual(after['workers'],first['workers'])
            self.assertEqual([r for r in after['attempts'] if decoded(r).get('agent_task')],natives)
            self.assertEqual((workspace/'.git/cf-fixture/native.jsonl').read_bytes(),turns);self.assertEqual((control/'post-rmdir-fault.json').read_bytes(),marker)
            calls=[json.loads(line) for line in Path(spec['log']).read_text().splitlines()]
            counts=Counter(v['input']['operation'] for v in calls if v['phase']=='execute')
            self.assertEqual(counts,Counter(issue_alternatives_snapshot_request=1,prepare_issue=1,issue_alternatives_bind_owner=1,
                alternatives_next=6,alternatives_accept=5,alternatives_status=1,issue_alternatives_finalize=1,issue_alternatives_commit_finalization=1,issue_alternatives_dispose_finalized=1))
            self.assertTrue(all(v['caller_deadline']['end_ns']<=persisted_end for v in calls))
            events=[json.loads(line) for line in (control/'events.jsonl').read_text().splitlines()]
            for event in events:
                self.assertLessEqual(event['original_end_ns'],persisted_end)
                if event['kind']=='before-unlink':
                    audit=event['prior_audit'];self.assertTrue(audit['finalized']);self.assertEqual(audit['scope_digest'],scope['scope_digest'])
                    self.assertEqual(audit['current_action']['step_id'],'dispose');self.assertEqual(audit['finalizer_action']['step_id'],'finalize')
                    self.assertEqual(audit['runtime_owner'],event['runtime_owner']);self.assertLess(audit['time_ns'],event['time_ns'])
            self.assertEqual(sum(e['kind']=='after-rmdir' for e in events),1);self.assertTrue(any(e['kind']=='after-unlink' for e in events));self.assertTrue(any(e['kind']=='prior-audit' and e['phase']=='reconcile' for e in events))
            public=self.dispatch(installed,workspace,request_id,'dk-issue-alternatives',end);self.assertEqual(public.get('run_id'),root)
            self.assertEqual(public['engine_status']['workflow']['status'],'needs_attention')
            before_cold=Path(spec['log']).read_bytes();before_rows=rows()
            self.stop_controller(workspace,process);self.assertLess(time.monotonic(),end,'same original cold-reentry end')
            process=self.start_controller(workspace,spec_path)
            cold=self.dispatch(installed,workspace,request_id,'dk-issue-alternatives',end);self.assertEqual(cold.get('run_id'),root)
            self.assertEqual(cold['engine_status']['workflow']['status'],'needs_attention')
            self.assertEqual(Path(spec['log']).read_bytes(),before_cold);self.assertEqual(rows(),before_rows)
            self.assertEqual((workspace/'.git/cf-fixture/native.jsonl').read_bytes(),turns)
            self.stop_controller(workspace,process)
            self.assertEqual(snapshot(installed),before);self.assertFalse(self.forbidden.exists())
            final_state=engine(workspace,end);family={r['id'] for r in final_state['runs'] if r['id']==root or r.get('origin_id')==root}
            self.assertFalse([r for r in final_state['invocations'] if r['run_id'] in family and r['state']!='cleaned'])
            (self.base/'qualification.json').write_text(json.dumps({'injury':injury,'root':root,'original_action':original_id,'state':current['state'],
                'sessions':sessions,'ordinary_before_restore':prior,'sources':sources,'original_end_ns':int(end*1e9),'persisted_end_ns':persisted_end,
                'events':events,'helper_executions':dict(counts),'public_result':public,'runtime_public_disposal':'held','functional_release_qualified':False},sort_keys=True,indent=2)+'\n')
    def identity(cli,binary):
        if (hashlib.sha256(Path(cli).read_bytes()).hexdigest(),hashlib.sha256(Path(binary).read_bytes()).hexdigest())!=(common['cli']['sha256'],artifacts['controller']['sha256']):raise ValueError('fixed recovery execution artifacts differ')
        return {k:receipt[k] for k in ('commit','source_fingerprint','fixture_sources','cli_sha256','binary_sha256')}
    fixture=Fixture(methodName='runTest')
    with patch.object(original,'COMMIT',value['engine_commit']),patch.object(original,'FINGERPRINT',value['engine_source_fingerprint']),\
         patch.object(original,'FIXTURES',fixed.ROOT),patch.object(original,'identity',identity):
        result=unittest.TestResult();fixture.run(result)
    case.assertTrue(result.wasSuccessful(),repr(result.errors+result.failures))
