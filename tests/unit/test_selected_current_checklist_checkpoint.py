"""Original SQLite checkpoint controls with SCRIPTED native ports.

These tests preserve source/current producer and compiler checks. They do
not provide physical engine evidence or selected-FIX verification credit.
"""
import copy
import importlib
import unittest
from unittest.mock import patch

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
            value=self.before_native()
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


    def before_native(self):
        # DATA-only SCRIPTED engine oracle from the actual initial receipt.
        # The product checkpoint independently reads source and all SQL rows;
        # no sealed context, cached authority or actual operation moves out of its end.
        facts={'history':[{'record':self.rc.strict_json(self.f.initial.record_json)}],
            'claim_record':self.a.record}
        return self.w._evidence(facts)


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


