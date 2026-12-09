"""Original real SQLite checkpoint/acceptance, current native ports SCRIPTED.

Actual source/current producer and original compiler are retained; these tests
supply neither physical engine evidence nor selected-FIX verification credit.
"""
import copy
import hashlib
import importlib
import unittest
from unittest.mock import patch

import dk_pr_fix
import action
import test_selected_current_continuation as worker_fixture


class CurrentSelectedChecklist(unittest.TestCase):
    def setUp(self):
        self.w=worker_fixture.CurrentSelectedContinuation('runTest');self.w.setUp();self.addCleanup(self.w.doCleanups)

    def setup(self):
        self.w.setup_inputs();self.f=self.w.f;self.a=self.f.a;self.rc=self.a.rc
        self.checkpoint=importlib.import_module(self.a.module.__package__+'.selected_checklist_checkpoint')
        self.phase='execute';self.mode='prepare';self.prepared=None

    def rpc(self,d,q,e):
        if q=={'operation':'get_current_selected_native_continuation_v1'}:
            value=self.native()if self.mode=='accept'else self.before_native()
            value['continuation']['current_run']['phase']=self.phase
            return value
        result=self.f.rpc(d,q,e)
        if q=={'operation':'get_current_run'}:result['phase']=self.phase
        else:result['current_run']['phase']=self.phase
        return result

    def execute(self,rpc=None):
        with self.a.observed(rpc or self.rpc):
            return self.checkpoint.execute(self.f.port,self.a.f.repo,self.a.c.provider,self.a.ledger,self.a.plan,
                _actions_root=self.a.f.actions)

    def prepare(self):
        self.prepared=self.execute()['result']
        return self.prepared

    def recovery(self,phase='reconcile',checkpoint=None,rpc=None):
        self.phase=phase;envelope=copy.deepcopy(self.f.envelope);envelope['phase']=phase
        envelope['caller_deadline']['scope']['phase']=phase
        if checkpoint is not None:envelope['checkpoint']={'result':checkpoint}
        port=self.f.source.native.CheckPreparePort.from_recovery_envelope(envelope)
        with self.a.core.Ledger(self.a.f.repo,self.a.plan['logical_run'],read_only=True)as reader,self.a.observed(rpc or self.rpc):
            return self.checkpoint.recover(port,self.a.f.repo,self.a.c.provider,reader,self.a.plan,
                checkpoint=checkpoint,_actions_root=self.a.f.actions)

    def ready_accept(self):
        self.applied=importlib.import_module(self.a.module.__package__+'.selected_checklist_applied')
        self.prepare();self.mode='accept';self.phase='execute'
        self.f.proof['current_run']['original_action'].update(job_id='accept',step_id='accepted')
        self.envelope=copy.deepcopy(self.a.envelope)
        self.envelope['input']=copy.deepcopy(self.a.wire)
        self.envelope['input'].update(mode='checklist',round=1)
        for row in self.envelope['input']['results'].values():row.update(status='skipped',output={})
        report=copy.deepcopy(self.a.c.claimed_report)if hasattr(self.a.c,'claimed_report')else {
            'complete':True,'checklist':[{'id':row['id'],'status':'completed','evidence':['source']}
                for row in self.a.record['result']['task_input']['task']['checklist']],
            'findings':[],'evidence':[{'id':'source','path':'AGENTS.md',
                'sha256':hashlib.sha256((self.a.f.repo/'AGENTS.md').read_bytes()).hexdigest()}],'blockers':[]}
        self.envelope['input']['results']['checklist']={'status':'succeeded','output':{'agent':self.a.agent,
            'report':report,'status':'succeeded','error':'','failure_class':'','unsafe_failure_class':''}}

    def before_native(self):
        # DATA-only SCRIPTED engine oracle from the actual initial receipt.
        # The product checkpoint independently reads source and all SQL rows;
        # no sealed context, cached authority or actual operation moves out of its end.
        number=self.f.envelope['input']['round']
        history=self.checkpoint.continuation.history
        records=[history._saved(self.a.f.repo,self.a.ledger,self.a.wire['claim'],i)[1]for i in range(number)]
        facts={'history':[{'record':record}for record in records],'claim_record':self.a.record}
        value=self.w._evidence(facts);base=value['continuation']
        base['parent']['iteration']=number
        for record in records[1:]:base['messages'].append(copy.deepcopy(record['native']['continuation']['latest']))
        base['latest']=copy.deepcopy(base['messages'][-1])
        prior=records[-1]['native']
        base['worker']=copy.deepcopy(prior['dependency']['worker']if number==1 else prior['continuation']['worker'])
        base['usage'].update(invocations=number,incomplete_invocations=number)
        return value

    def native(self):
        value=self.before_native();base=value['continuation'];number=self.envelope['input']['round']
        row=copy.deepcopy(base['latest']);row.update(selected_attempt_id='checklist-selected-'+str(number),
            message_owner_attempt_id='checklist-owner-'+str(number),invocation_id='checklist-message-'+str(number),
            sequence=number+1,operation_digest=hashlib.sha256(('operation'+str(number)).encode()).hexdigest(),
            dispatch_input_digest=hashlib.sha256(('dispatch'+str(number)).encode()).hexdigest())
        inputs=self.envelope['input'];report=inputs['results']['checklist']['output']['report']
        row['structured_sha256']=hashlib.sha256(self.rc.go_json(report)).hexdigest()
        files=self.a.c.base
        schema=self.applied.initial.native_controls._json(files['workflows/native.yml'][1])['schemas']['task-report']
        row.update(self.applied.ordinary_applied.delivery_digests(self.prepared['output'],schema))
        base['messages'].append(row);base['latest']=copy.deepcopy(row)
        base['worker'].update(remaining_turns=7-number,status='idle')
        base['usage'].update(invocations=number+1,incomplete_invocations=number+1)
        return value

    def accept(self,rpc=None):
        with self.a.observed(rpc or self.rpc):
            return self.a.module.accept(self.envelope,self.a.f.repo,self.a.ledger,self.a.plan,
                provider=self.a.c.provider,_actions_root=self.a.f.actions)

    def test_atomic_prepared_prompt_retains_original_assignment_and_remaining(self):
        self.setup();result=self.prepare()
        self.assertEqual(result['output']['task_input']['round'],1)
        self.assertEqual(result['output']['task_input']['prior_report_reference'],self.a.rows('claims')[0]['report'])
        self.assertEqual([r['kind']for r in self.a.rows('operations')].count('check_prepare'),1)
        self.assertEqual([r['kind']for r in self.a.rows('operations')].count(self.checkpoint._KIND),1)
        self.assertEqual(len(self.a.rows('claims')),1);self.assertEqual(len(self.a.rows('reservations')),1)
        self.assertEqual(self.before_native()['continuation']['worker']['remaining_turns'],7)

    def test_duplicate_prepared_prompt_has_no_extra_reservation_or_turn(self):
        self.setup();result=self.prepare();before=self.a.rows('operations')
        self.assertEqual(self.execute()['result'],result)
        self.assertEqual(self.a.rows('operations'),before);self.assertEqual(len(self.a.rows('reservations')),1)

    def test_lost_prepared_ack_is_read_only_reconcilable(self):
        self.setup();result=self.prepare();before=self.a.rows('operations')
        self.assertEqual(self.recovery()['result'],result);self.assertEqual(self.a.rows('operations'),before)

    def test_partial_prepared_checkpoint_is_invalid_without_repair(self):
        self.setup();result=self.prepare()
        self.a.ledger.db.execute('DELETE FROM operations WHERE kind=?',(self.checkpoint._KIND,))
        before=self.a.rows('operations')
        self.assertFalse(self.recovery('validate_checkpoint',result)['valid'])
        self.assertEqual(self.a.rows('operations'),before)

    def test_owner_change_inside_checkpoint_commit_rolls_back_prompt(self):
        self.setup();seen=[]
        def rpc(d,q,e):
            value=self.rpc(d,q,e)
            if q=={'operation':'get_current_run'}and self.a.ledger.db.in_transaction:
                value['runtime_owner']['generation']+=1;seen.append(True)
            return value
        with self.assertRaises(self.rc.RuntimeUnavailable):self.execute(rpc)
        self.assertTrue(seen);self.assertFalse(any(r['kind']==self.checkpoint._KIND for r in self.a.rows('operations')))
        self.assertEqual(len(self.a.rows('claims')),1)

    def test_selected_checklist_report_enters_original_acceptance_transaction(self):
        self.setup();self.ready_accept();actual=self.accept()
        result=self.rc.strict_json(actual.result_json)
        self.assertTrue(result['complete']);self.assertEqual(self.a.rows('claims')[0]['state'],'complete')
        self.assertEqual(len(self.a.rows('submissions')),1);self.assertEqual(len(self.a.rows('accepted_reports')),1)
        self.assertEqual(self.rc.strict_json(actual.record_json)['inputs']['skill_binding'],
            self.a.plan['tasks'][0]['supplied_skill']['binding'])

    def test_changed_selected_occurrence_refuses_before_original_acceptance(self):
        self.setup();self.ready_accept();native=self.native
        def changed():
            value=native();value['skill']['occurrence_sha256']='0'*64;return value
        with patch.object(self,'native',new=changed),self.assertRaises(self.rc.RuntimeUnavailable):self.accept()
        self.assertEqual(self.a.rows('submissions'),[]);self.assertEqual(self.a.rows('claims')[0]['state'],'incomplete')

    def test_final_report_callback_loss_rolls_back_current_report_receipt(self):
        self.setup();self.ready_accept();seen=[]
        def rpc(d,q,e):
            value=self.rpc(d,q,e)
            if q=={'operation':'get_current_run'}and self.a.ledger.db.in_transaction and self.a.rows('submissions'):
                self.a.ledger.db.execute('DELETE FROM submissions');seen.append(True)
            return value
        with self.assertRaises(self.rc.RuntimeUnavailable):self.accept(rpc)
        self.assertTrue(seen);self.assertEqual(self.a.rows('submissions'),[])
        self.assertEqual(self.a.rows('claims')[0]['state'],'incomplete')

    def test_lost_accepted_ack_reads_same_original_sql_without_repair(self):
        self.setup();self.ready_accept();actual=self.accept();before=self.a.rows('operations')
        again=self.accept()
        self.assertTrue(again.reentry);self.assertEqual(again.record_json,actual.record_json)
        self.assertEqual(self.a.rows('operations'),before);self.assertEqual(len(self.a.rows('reservations')),1)

    def public(self,phase='execute',checkpoint=None,rpc=None):
        envelope=copy.deepcopy(self.f.envelope);envelope['phase']=phase
        envelope['caller_deadline']['scope']['phase']=phase
        if checkpoint is not None:envelope['checkpoint']={'result':checkpoint}
        self.phase=phase
        with patch.object(action,'app',self.a.module.app),patch.object(action,'Ledger',self.a.core.Ledger),            patch.object(action,'__file__',str(self.a.f.actions/'helpers/action.py')),self.a.observed(rpc or self.rpc):
            return action._handle('check_prepare',envelope,self.a.f.repo,self.a.c.provider)

    def test_public_current_capsule_routes_to_exact_selected_checkpoint(self):
        self.setup();result=self.public()['result']
        self.assertEqual(result['output']['task_input']['round'],1)
        self.assertIn('selected_checklist',result['evidence'])
        self.assertEqual(len(self.a.rows('claims')),1);self.assertEqual(len(self.a.rows('reservations')),1)

    def test_public_current_capsule_cannot_dispatch_wrong_native_scope(self):
        self.setup();self.f.envelope['context'].update(job_id='accept',step_id='accepted')
        self.f.envelope['caller_deadline']['scope']['context']={k:v for k,v in self.f.envelope['context'].items()
            if k not in ('execution_fingerprint','credential_refs')}
        with self.assertRaises(self.rc.RuntimeUnavailable):self.public()
        self.assertFalse(any(r['kind']=='check_prepare'for r in self.a.rows('operations')))

    def test_final_prepared_replay_observation_cannot_lend_deleted_checkpoint(self):
        self.setup();result=self.prepare();seen=[];rechecking=[]
        current=self.checkpoint.continuation.CurrentSelectedContinuation;original=current.recheck
        def recheck(observed,plan):
            self.assertTrue(any(r['kind']==self.checkpoint._KIND for r in self.a.rows('operations')))
            rechecking.append(True)
            try:return original(observed,plan)
            finally:rechecking.pop()
        def rpc(d,q,e):
            value=self.rpc(d,q,e)
            if q=={'operation':'get_current_run'}and rechecking and not seen:
                self.a.ledger.db.execute('DELETE FROM operations WHERE kind=?',(self.checkpoint._KIND,));seen.append(True)
            return value
        with patch.object(current,'recheck',new=recheck):
            self.assertFalse(self.recovery('validate_checkpoint',result,rpc)['valid'])
        self.assertEqual(seen,[True]);self.assertFalse(any(r['kind']==self.checkpoint._KIND for r in self.a.rows('operations')))

    def test_current_capsule_public_parent_preserves_same_original_end_and_raw_envelope(self):
        self.setup();process=importlib.import_module(self.a.module.__package__+'.ordinary_process')
        envelope=copy.deepcopy(self.f.envelope);captured=[]
        def transport(root,operation,raw,end):
            captured.append((root,operation,raw,end));return self.a.core.canonical({'protocol':'action-v1','phase':'execute'})
        with patch.object(action,'app',self.a.module.app),patch.object(action,'__file__',str(self.a.f.actions/'helpers/action.py')),\
            patch.object(process,'__file__',str(self.a.f.actions/'helpers/prfix/ordinary_process.py')),\
            patch.object(process.capture,'_run_original_helper',new=transport),patch.object(process,'time',self.a.clock),self.a.observed(self.rpc):
            self.assertEqual(action.handle('check_prepare',envelope,self.a.f.repo,self.a.c.provider),
                {'protocol':'action-v1','phase':'execute'})
        self.assertEqual(len(captured),1);self.assertEqual(captured[0][:3],
            (self.a.f.repo,'check_prepare',self.a.core.canonical(envelope)))
        self.assertLessEqual(captured[0][3],self.f.port._caller_end_ns/1_000_000_000)
        self.assertFalse(any(r['kind']=='check_prepare'for r in self.a.rows('operations')))

    def test_readonly_native_checkpoint_preserves_accepted_report_and_reservation(self):
        self.setup();self.ready_accept();result=self.accept();before={k:self.a.rows(k)for k in
            ('claims','operations','reservations','submissions','report_rejections','accepted_reports')}
        envelope=copy.deepcopy(self.envelope);envelope['phase']='validate_checkpoint'
        envelope['caller_deadline']['scope']['phase']='validate_checkpoint';self.phase='validate_checkpoint'
        with self.a.observed(self.rpc):
            recovered=self.a.module.checkpoint(envelope,self.a.f.repo,self.a.plan,_actions_root=self.a.f.actions)
        self.assertTrue(recovered.reentry);self.assertEqual(recovered.record_json,result.record_json)
        self.assertEqual(before,{k:self.a.rows(k)for k in before})


class CurrentSelectedContinuationInverse(unittest.TestCase):
    def test_all_existing_product_bodies_restore_whole_original014(self):
        import json
        import selected_current_continuation_inverse as inverse
        rows=json.loads(inverse.MANIFEST.read_bytes())['files']
        self.assertEqual(len(rows),6)
        for path,row in rows.items():
            self.assertEqual(inverse.restore(path,(inverse.ROOT/path).read_bytes()),row['original'].encode())
        self.assertNotIn('cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix/app.py',rows)

    def test_whole_inverse_refuses_changed_guard_and_unrelated_statement(self):
        import selected_current_continuation_inverse as inverse
        path='cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix/selected_applied.py'
        raw=(inverse.ROOT/path).read_bytes()
        for changed in (raw.replace(b'type(intent) is _Intent',b'isinstance(intent,_Intent)',1),raw+b'\npass\n'):
            self.assertNotEqual(raw,changed)
            with self.assertRaises(ValueError):inverse.restore(path,changed)


class ChecklistTerminalSource(unittest.TestCase):
    def test_exact_history_source_factor_retains_original_guards_and_refuses_foreign_bytes(self):
        import hashlib
        import selected_current_continuation_inverse as factor
        raw=(factor.ROOT/factor.HISTORY).read_bytes()
        original=factor.restore_checklist_history(factor.HISTORY,raw)
        self.assertEqual(hashlib.sha256(original).hexdigest(),
                         '39e9f345cd2346bdcf2532bd56eb2e0439c4ee679edb9a9eef5a8c9ab5e36724')
        self.assertEqual(factor.restore_checklist_history(factor.HISTORY,original),original)
        for injured in (raw+b'\npass\n',raw.replace(b"number==3",b"number>=2",1)):
            with self.assertRaises(ValueError):factor.restore_checklist_history(factor.HISTORY,injured)
        with self.assertRaises(ValueError):factor.restore_checklist_history('foreign.py',raw)

        import json
        applied=(factor.ROOT/factor.APPLIED).read_bytes()
        target=factor._restore_terminal_source(factor.APPLIED,applied)
        frozen=json.loads(factor.MANIFEST.read_bytes())['files'][factor.APPLIED]
        self.assertEqual(hashlib.sha256(target).hexdigest(),frozen['current_sha256'])
        self.assertEqual(factor._restore_terminal_source(factor.APPLIED,target),target)
        for injured in (applied+b'\npass\n',applied.replace(b"task['required'] is False",b"task['required'] is True",1)):
            self.assertNotEqual(applied,injured)
            with self.assertRaises(ValueError):factor.restore(factor.APPLIED,injured)
