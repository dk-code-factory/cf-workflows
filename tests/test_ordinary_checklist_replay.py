"""Fresh readonly original round1 acceptance replay; SCRIPTED authenticated RPCs."""
import copy
import importlib
import unittest
import time
from unittest.mock import patch

import test_ordinary_checklist_applied as fixture
import test_ordinary_checklist_report_decoding as strict_fixture


class OriginalChecklistReplay(unittest.TestCase):
    def fixture(self,controlled=True,rejected=False,incomplete=False,strict=False):
        helper=(strict_fixture.OriginalChecklistReportDecoding if strict else fixture.OriginalChecklistApplied)('runTest')
        self.addCleanup(helper.doCleanups)
        f,h,applied,provider,envelope,rpc,calls,native,prepared=(helper.fixture('{}',['{}'],incomplete) if strict else helper.fixture(controlled,rejected,incomplete))
        with patch.object(f.rc,'_rpc',side_effect=rpc):
            result=applied.accept(envelope,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)['result']
        proof=rpc(None,{'operation':'get_current_source_closure_v1'},0)
        module=importlib.import_module(applied.__package__+'.ordinary_checklist_replay')
        envelope=copy.deepcopy(envelope);envelope['phase']='reconcile';envelope['caller_deadline']['scope']['phase']='reconcile'
        owner=proof['current_run']['runtime_owner'];owner['generation']+=1
        envelope['runtime_owner']=copy.deepcopy(owner);envelope['caller_deadline']['scope']['runtime_owner']=copy.deepcopy(owner)
        proof['current_run']['phase']='reconcile';native=copy.deepcopy(native);native['current_run']=copy.deepcopy(proof['current_run'])
        native['attempt_id']=native['selected_attempt_id']='authentic-restored-selected-alias'
        native['worker']['remaining_turns']=5
        calls=[]
        def read(descriptor,query,end):
            calls.append((query['operation'],end))
            if query['operation']=='get_current_native_dependency_v2':return copy.deepcopy(native)
            if query['operation']=='get_current_source_closure_v1':return copy.deepcopy(proof)
            self.fail('unexpected endpoint '+query['operation'])
        return f,h,module,envelope,read,calls,native,proof,result

    def snapshot(self,f):
        return {t:f.rows(t) for t in ('claims','operations','reservations','submissions','report_rejections','accepted_reports')}

    def test_completed_controlled_baseline_incomplete_and_rejected_round1_replay_without_any_writes(self):
        for controlled,rejected,incomplete in ((True,False,False),(False,False,False),(True,False,True),(False,True,False)):
            f,h,module,envelope,rpc,calls,native,proof,expected=self.fixture(controlled,rejected,incomplete)
            before=self.snapshot(f)
            with self.subTest(controlled=controlled,rejected=rejected,incomplete=incomplete),patch.object(f.rc,'_rpc',side_effect=rpc):
                with f.core.Ledger(h.repo,f.plan['logical_run'],f.plan['pr']['url'],read_only=True) as ledger:
                    result=module.recover(envelope,h.repo,ledger,f.plan,_actions_root=h.actions)
            self.assertEqual(result['outcome'],'completed');self.assertEqual(result['result'],expected)
            self.assertEqual([op for op,end in calls],['get_current_source_closure_v1']+['get_current_native_dependency_v2']*2)
            self.assertEqual(len({end for op,end in calls}),1)
            self.assertEqual(before,self.snapshot(f))

    def test_original_checkpoint_phase_compares_exact_retained_result_and_keeps_original_message_generation(self):
        f,h,module,envelope,rpc,calls,native,proof,expected=self.fixture()
        envelope['phase']='validate_checkpoint';envelope['caller_deadline']['scope']['phase']='validate_checkpoint'
        proof['current_run']['phase']='validate_checkpoint';native['current_run']['phase']='validate_checkpoint'
        before=self.snapshot(f)
        with patch.object(f.rc,'_rpc',side_effect=rpc),f.core.Ledger(h.repo,f.plan['logical_run'],f.plan['pr']['url'],read_only=True) as ledger:
            good=module.recover(envelope,h.repo,ledger,f.plan,checkpoint=expected,_actions_root=h.actions)
            changed=copy.deepcopy(expected);changed['output']['complete']=not changed['output']['complete']
            bad=module.recover(envelope,h.repo,ledger,f.plan,checkpoint=changed,_actions_root=h.actions)
        self.assertEqual(good,{'valid':True});self.assertEqual(bad,{'valid':False})
        self.assertLess(native['message']['generation'],native['current_run']['runtime_owner']['generation'])
        self.assertEqual(before,self.snapshot(f))

    def test_full_strict_native_report_replays_original_decoded_storage_without_reacceptance(self):
        f,h,module,envelope,rpc,calls,native,proof,expected=self.fixture(strict=True)
        before=self.snapshot(f)
        with patch.object(f.rc,'_rpc',side_effect=rpc),f.core.Ledger(h.repo,f.plan['logical_run'],f.plan['pr']['url'],read_only=True) as ledger:
            with patch.object(ledger,'transaction',side_effect=AssertionError('readonly replay must never begin a transaction')),\
                    patch.object(f.core,'artifact',side_effect=AssertionError('readonly replay must never create an artifact')):
                actual=module.recover(envelope,h.repo,ledger,f.plan,_actions_root=h.actions)
            self.assertEqual(ledger.db.total_changes,0);self.assertFalse(ledger.db.in_transaction)
        self.assertEqual(actual['outcome'],'completed');self.assertEqual(actual['result'],expected)
        self.assertEqual(before,self.snapshot(f))

    def assert_receipt_injury_unknown_without_repair(self,injury):
        f,h,module,envelope,rpc,calls,native,proof,expected=self.fixture()
        inner=next(r for r in f.rows('operations') if r['kind']==module.applied._KIND)
        outer=next(r for r in f.rows('operations') if r['kind']=='native_accept')
        with f.ledger.transaction():
            if injury.endswith('-missing'):
                f.ledger.db.execute('DELETE FROM operations WHERE id=?',((outer if injury.startswith('outer') else inner)['id'],))
            elif injury.endswith('-uncertain'):
                f.ledger.db.execute("UPDATE operations SET state='uncertain' WHERE id=?",((outer if injury.startswith('outer') else inner)['id'],))
            elif injury.endswith('-input'):
                f.ledger.db.execute("UPDATE operations SET input='foreign' WHERE id=?",((outer if injury.startswith('outer') else inner)['id'],))
            elif injury=='inner-artifact':
                f.ledger.db.execute('UPDATE operations SET result=? WHERE id=?',(f.core.artifact(h.repo,{'version':1}),inner['id']))
            elif injury=='claim-state':f.ledger.db.execute("UPDATE claims SET state='superseded' WHERE id=?",(envelope['input']['claim'],))
            elif injury=='claim-report':f.ledger.db.execute("UPDATE claims SET report='artifacts/foreign.json' WHERE id=?",(envelope['input']['claim'],))
            else:
                row=next(r for r in f.rows('submissions') if r['round']==1);row['round']=2
                f.ledger.db.execute('INSERT INTO submissions('+','.join(row)+') VALUES('+','.join('?' for k in row)+')',tuple(row.values()))
        before=self.snapshot(f)
        with self.subTest(injury=injury),patch.object(f.rc,'_rpc',side_effect=rpc),\
                f.core.Ledger(h.repo,f.plan['logical_run'],f.plan['pr']['url'],read_only=True) as ledger:
            actual=module.recover(envelope,h.repo,ledger,f.plan,_actions_root=h.actions)
            self.assertEqual(actual['outcome'],'unknown');self.assertNotEqual(actual['outcome'],'no_effect')
            self.assertEqual(ledger.db.total_changes,0)
        self.assertEqual(before,self.snapshot(f))


    def test_missing_partial_changed_receipts_claim_and_later_history_are_unknown_without_repair(self):
        self.assert_receipt_injury_unknown_without_repair('outer-missing')

    def test_replay_inner_missing_is_unknown_without_repair(self):
        self.assert_receipt_injury_unknown_without_repair('inner-missing')

    def test_replay_outer_uncertain_is_unknown_without_repair(self):
        self.assert_receipt_injury_unknown_without_repair('outer-uncertain')

    def test_replay_inner_uncertain_is_unknown_without_repair(self):
        self.assert_receipt_injury_unknown_without_repair('inner-uncertain')

    def test_replay_outer_input_is_unknown_without_repair(self):
        self.assert_receipt_injury_unknown_without_repair('outer-input')

    def test_replay_inner_input_is_unknown_without_repair(self):
        self.assert_receipt_injury_unknown_without_repair('inner-input')

    def test_replay_inner_artifact_is_unknown_without_repair(self):
        self.assert_receipt_injury_unknown_without_repair('inner-artifact')

    def test_replay_claim_state_is_unknown_without_repair(self):
        self.assert_receipt_injury_unknown_without_repair('claim-state')

    def test_replay_claim_report_is_unknown_without_repair(self):
        self.assert_receipt_injury_unknown_without_repair('claim-report')

    def test_replay_later_history_is_unknown_without_repair(self):
        self.assert_receipt_injury_unknown_without_repair('later-history')

    def test_actual_message_identity_and_current_worker_injuries_never_replay_another_result(self):
        f,h,module,envelope,rpc,calls,native,proof,expected=self.fixture()
        before=self.snapshot(f)
        for path,value in ((('message_owner_attempt_id',),'foreign-owner'),(('task_attempt_id',),'foreign-owner'),
                (('invocation_id',),'foreign-message'),(('message','sequence'),3),(('message','generation'),99),
                (('dispatch_input_digest',),'0'*64),(('structured_sha256',),'0'*64),(('session_fingerprint',),'0'*64),
                (('definition_identity',),'0'*64),(('worker','status'),'closed'),(('worker','remaining_turns'),9),
                (('worker','remaining_turns'),True),(('prompt_sha256',),'0'*64)):
            injured=copy.deepcopy(native);target=injured
            for key in path[:-1]:target=target[key]
            target[path[-1]]=value
            def read(descriptor,query,end):
                return copy.deepcopy(injured) if query['operation']=='get_current_native_dependency_v2' else rpc(descriptor,query,end)
            with self.subTest(path=path),patch.object(f.rc,'_rpc',side_effect=read),\
                    f.core.Ledger(h.repo,f.plan['logical_run'],f.plan['pr']['url'],read_only=True) as ledger:
                self.assertEqual(module.recover(envelope,h.repo,ledger,f.plan,_actions_root=h.actions)['outcome'],'unknown')
        self.assertEqual(before,self.snapshot(f))

    def test_source_final_owner_claim_mount_and_independently_current_remaining_change_refuse(self):
        for injury in ('source','final-owner','final-remaining','final-claim','final-mount'):
            f,h,module,envelope,rpc,calls,native,proof,expected=self.fixture()
            if injury=='source':proof['capture_identity']='0'*64
            def read(descriptor,query,end):
                value=rpc(descriptor,query,end)
                if query['operation']=='get_current_native_dependency_v2' and sum(op=='get_current_native_dependency_v2' for op,stop in calls)==2:
                    if injury=='final-owner':value['current_run']['runtime_owner']['generation']+=1
                    elif injury=='final-remaining':value['worker']['remaining_turns']=4
                    elif injury=='final-claim':
                        with f.ledger.transaction():f.ledger.db.execute("UPDATE claims SET state='superseded' WHERE id=?",(envelope['input']['claim'],))
                    elif injury=='final-mount':
                        path=h.actions/'native.yml';path.chmod(0o600);path.write_bytes(path.read_bytes()+b'\n')
                return value
            with self.subTest(injury=injury),patch.object(f.rc,'_rpc',side_effect=read),\
                    f.core.Ledger(h.repo,f.plan['logical_run'],f.plan['pr']['url'],read_only=True) as ledger:
                actual=module.recover(envelope,h.repo,ledger,f.plan,_actions_root=h.actions)
                self.assertEqual(actual['outcome'],'unknown');self.assertEqual(ledger.db.total_changes,0)

    def test_original_phase_scope_and_expiry_refuse_before_any_endpoint_and_legacy_execute_parser_stays_strict(self):
        f,h,module,envelope,rpc,calls,native,proof,expected=self.fixture()
        for injury in ('phase','wrapped','job','scope','expiry'):
            changed=copy.deepcopy(envelope)
            if injury=='phase':changed['phase']='execute'
            elif injury=='wrapped':changed['input']={'operation':'native_accept','payload':changed['input']}
            elif injury=='job':changed['context']['job_id']='foreign'
            elif injury=='scope':changed['caller_deadline']['scope']['runtime_owner']['generation']+=1
            else:changed['caller_deadline']['end_ns']=time.monotonic_ns()-1
            with self.subTest(injury=injury),patch.object(f.rc,'_rpc',side_effect=rpc),\
                    f.core.Ledger(h.repo,f.plan['logical_run'],f.plan['pr']['url'],read_only=True) as ledger:
                self.assertEqual(module.recover(changed,h.repo,ledger,f.plan,_actions_root=h.actions)['outcome'],'unknown')
        self.assertEqual(calls,[])
        with self.assertRaises(f.rc.RuntimeUnavailable):module.source.NativeAcceptPort.from_original_envelope(envelope)
