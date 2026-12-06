"""Genuine native scope assessment, original input gate and local approved split.

The human answer is sent through the supported engine CLI using the observed
original gate/evidence identity. Provider and GitHub remain closed fixtures.
"""
from collections import Counter
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import time
import unittest

from cf_workflows import recovery
from tests import test_installed_main_engine as main
from tests.test_installed_dispatch_engine import snapshot
from tests.test_installed_splitting_rewrite_engine import InstalledSplittingRewriteEngine

INSTRUCTION = 'Assess scope and ask before moving unrelated notes into a local split. Do not publish or push.'
REPORT = '''
base_report = report
def report(assignment, workspace):
    ctx=assignment['splitting']
    assert ctx['entry']=='dk-pr-split' and ctx['writes'] is False and ctx['publication'] is False
    assert ctx['skills']==[] and set(ctx['context']['changes'])=={'value.py','notes.md'}
    assert all(item['owned'] for item in ctx['context']['commits'])
    result={'outcome':'split','assessments':[{'path':path,
        'scope':'unrelated' if path=='notes.md' else 'core',
        'reason':'Independent notes are unrelated to the value correction.'} for path in ctx['context']['changes']],
        'splits':[{'id':'notes','kind':'unrelated','paths':['notes.md'],'branch':'split/notes',
            'title':'Add independent notes','body':'Moved from https://github.com/fixture/repository/pull/7.\\n',
            'message':'Add independent notes\\n','reason':'The notes are independent of the core change.'}],
        'source_message':'Move independent notes into their own split\\n',
        'summary':'Keep the value change and move independent notes only after approval.','questions':[]}
    output=base_report(assignment,workspace)
    output['deliverables']=json.dumps({'split':result})
    return output
'''

@unittest.skipUnless(os.environ.get('CF_MAIN_CONTROLLER') and os.environ.get('CF_PLAN_ENGINE'),
                     'set CF_MAIN_CONTROLLER and CF_PLAN_ENGINE to the source-bound fixture build')
class InstalledManualSplitEngine(InstalledSplittingRewriteEngine):
    public_skill = 'dk-pr-split'
    instruction = INSTRUCTION
    local_grant = {'request_id':'original-approved-local-split','instruction':INSTRUCTION,'source':'fixture-user:original'}
    test_codex_native_rewrite_reassesses_preserved_tree_and_restores_original_handles = None
    test_claude_native_rewrite_reassesses_preserved_tree_and_restores_original_handles = None

    def entry_inputs(self):
        return {**super().entry_inputs(), 'options': {'evacuate_unrelated':'manual'}}

    def workspace(self, host, installed):
        workspace,spec=super().workspace(host,installed)
        reports=workspace/'.git/cf-fixture/reports.py'
        reports.write_text((main.FIXTURES/'reports.py').read_text()+'\n'+REPORT)
        return workspace,spec

    def observations(self, workspace, spec, *, complete):
        config=json.loads(spec.read_text())
        calls=[json.loads(line) for line in Path(config['log']).read_text().splitlines()]
        executed=[call for call in calls if call['phase']=='execute']
        keys=[call['context']['operation_key'] for call in executed]
        self.assertEqual(len(keys),len(set(keys)),'helper execution replayed')
        operations=Counter(call['input']['operation'] if call['operation']=='invoke'
                           else call['operation'] for call in executed)
        [prepared]=[call['input']['payload'] for call in executed
                    if call['operation']=='invoke' and call['input']['operation']=='prepare']
        self.assertFalse(any(prepared['controls']['permissions'].values()))
        settings=prepared['controls']['settings']['splitting'][self.public_skill]
        self.assertEqual(settings['rewrite'],self.local_grant)
        self.assertEqual(settings['evacuate_unrelated'],'manual')
        state=Path(config['state'])
        [ledger]=[path for path in (state/'runs').glob('*.sqlite') if len(path.stem)==64]
        with closing(sqlite3.connect(ledger.as_uri()+'?mode=ro',uri=True)) as db:
            claims=list(db.execute('SELECT id,task,state,agent,report,assignment FROM claims'))
            self.assertEqual(len(claims),1)
            self.assertEqual(claims[0][2],'complete')
            self.assertEqual(db.execute('SELECT count(*) FROM publication_effects').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT count(*) FROM report_rejections').fetchone()[0],0)
        native=[json.loads(line) for line in (workspace/'.git/cf-fixture/native.jsonl').read_text().splitlines()]
        self.assertEqual(sum(frame['method']=='turn/start' for frame in native),1)
        self.assertEqual(operations['native_accept'],1)
        self.assertEqual(operations['claim'],1)
        self.assertEqual(operations['split_validate'],2 if complete else 0)
        self.assertEqual(operations['split_apply'],1 if complete else 0)
        return {'claims':claims,'native_turns':1,'helper_executions':len(executed),'helper_operations':dict(operations)}

    def pending(self, installed, workspace, request_id, deadline):
        binding,root=None,None
        while True:
            result=self.dispatch(installed,workspace,request_id,deadline=deadline)
            self.assertEqual(result['status'],'waiting',result)
            self.assertNotIn(result.get('engine_status',{}).get('workflow',{}).get('status'),
                             ('needs_attention','failed','canceled'),result)
            if root is None:
                root,binding=result['run_id'],self.original_binding(installed,workspace,request_id)
            self.assertEqual(result['run_id'],root)
            self.assertEqual(self.original_binding(installed,workspace,request_id),binding)
            gates=[gate for gate in result.get('gates',{}).get('gates',[]) if gate['state']=='pending']
            if gates and result['engine_status']['workflow']['status'] == 'waiting':
                self.assertEqual(len(gates),1)
                return result,gates[0]
            self.assertLess(time.monotonic(),deadline,result)
            time.sleep(.1)

    def answer(self, workspace, root, gate, *, evidence_id):
        answer=self.base/'manual answer.json'
        value={'decision':'approve','plan_digest':gate['payload']['plan_digest']}
        answer.write_text(json.dumps(value))
        child=subprocess.run([self.cli,'answer','--workspace',str(workspace),'--gate',gate['gate_id'],
            '--evidence-id',evidence_id,'--answer-id','original-manual-answer','--answer-file',str(answer),root],
            cwd=workspace,env=self.environment,capture_output=True,text=True,timeout=15)
        return child,value

    def exercise_manual(self, host):
        installed=self.installed(host)
        original=snapshot(installed)
        workspace,spec=self.workspace(host,installed)
        old_head=self.git(workspace,'rev-parse','HEAD')
        old_refs=self.git(workspace,'for-each-ref','--format=%(objectname) %(refname)')
        controller=self.start_controller(workspace,spec)
        request_id='original-manual-split-'+host
        started=time.monotonic()
        deadline=started+240
        result,gate=self.pending(installed,workspace,request_id,deadline)
        pending=self.observations(workspace,spec,complete=False)
        self.assertEqual(gate['origin_run_id'],result['run_id'])
        self.assertEqual(gate['payload']['kind'],'manual_split_proposal')
        self.assertEqual(gate['payload']['value']['splits'][0]['paths'],['notes.md'])
        self.assertEqual(self.git(workspace,'rev-parse','HEAD'),old_head)
        self.assertEqual(self.git(workspace,'for-each-ref','--format=%(objectname) %(refname)'),old_refs)
        self.stop_controller(workspace,controller)
        state_home=Path(self.environment['XDG_STATE_HOME'])
        backup=self.base/'pending manual backup'
        recovery.backup(state_home,backup)
        shutil.rmtree(state_home)
        recovery.restore(backup,state_home)
        controller=self.start_controller(workspace,spec)
        again,retained=self.pending(installed,workspace,request_id,deadline)
        for name in ('gate_id','origin_run_id','run_id','evidence_id','fingerprint','payload'):
            self.assertEqual(retained[name],gate[name])
        self.assertEqual(self.observations(workspace,spec,complete=False),pending)
        rejected,_=self.answer(workspace,result['run_id'],retained,evidence_id='foreign-original-evidence')
        self.assertNotEqual(rejected.returncode,0)
        self.assertEqual(self.git(workspace,'rev-parse','HEAD'),old_head)
        accepted,value=self.answer(workspace,result['run_id'],retained,evidence_id=retained['evidence_id'])
        self.assertEqual(accepted.returncode,0,accepted.stdout+accepted.stderr)
        accepted_gate=json.loads(accepted.stdout)
        self.assertEqual(accepted_gate['state'],'accepted')
        self.assertEqual(accepted_gate['answer']['value'],value)
        finished=self.completed(installed,workspace,request_id,deadline=deadline)
        completion_elapsed=time.monotonic()-started
        self.assertEqual(finished['run_id'],result['run_id'])
        observed=self.observations(workspace,spec,complete=True)
        new_head=self.git(workspace,'rev-parse','HEAD')
        self.assertNotEqual(new_head,old_head)
        self.assertEqual(self.git(workspace,'rev-parse','HEAD~1'),old_head)
        self.assertEqual(self.git(workspace,'diff','--name-only',old_head,'HEAD'),'notes.md')
        self.assertFalse((workspace/'notes.md').exists())
        self.assertEqual((workspace/'value.py').read_text(),'value = 2\n')
        self.assertEqual(self.git(workspace,'show','split/notes:notes.md'),'Independent notes.')
        self.assertEqual(self.git(workspace,'show','split/notes:value.py'),'value = 1')
        self.assertEqual(self.git(workspace,'status','--porcelain'),'')
        self.assertEqual(self.dispatch(installed,workspace,request_id),finished)
        self.assertEqual(self.observations(workspace,spec,complete=True),observed)
        self.assertEqual(snapshot(installed),original)
        self.assertFalse(self.forbidden.exists())
        self.stop_controller(workspace,controller)
        evidence={'host':host,'skill':self.public_skill,'root':finished['run_id'],
            'original_gate':gate,'accepted_gate':accepted_gate,'original_head':old_head,'source_head':new_head,
            'split_head':self.git(workspace,'rev-parse','split/notes'),'original_root_bound_seconds':240,
            'component_tuple':self.component_tuple,'original_end_monotonic_ns':int(deadline*1e9),
            'completion_elapsed_seconds':completion_elapsed,
            'engine_sha256':hashlib.sha256(Path(self.cli).read_bytes()).hexdigest(),
            'controller_sha256':hashlib.sha256(self.controller.read_bytes()).hexdigest(),
            'outputs':finished['workflow_result']['outputs'],**observed,'cleanup':'owned_controller_stopped',
            'release_qualification':False,'boundaries':'scripted provider, GitHub and local helper/container boundary'}
        (self.base/('manual qualification '+host+'.json')).write_text(json.dumps(evidence,indent=2))
        print('splitting_manual_evidence '+json.dumps(evidence,sort_keys=True))

    def test_codex_original_gate_restore_and_exact_approval_apply_local_split(self):
        self.exercise_manual('codex')

    def test_claude_original_gate_restore_and_exact_approval_apply_local_split(self):
        self.exercise_manual('claude')
