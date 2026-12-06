"""Original SQL checkpoint transactions; source/current worker RPC SCRIPTED."""
import copy
import importlib
import unittest
from unittest.mock import patch

import test_ordinary_continuation_worker as worker_fixture


class OriginalChecklistCheckpoint(unittest.TestCase):
    def fixture(self,controlled=True):
        helper=worker_fixture.CurrentChecklistWorker('runTest')
        f,h,worker,prior,original_rpc,evidence=helper.setup_fixture(controlled)
        self.addCleanup(helper.doCleanups)
        module=importlib.import_module(worker.__package__+'.ordinary_checklist_checkpoint')
        provider=f
        while not hasattr(provider,'provider'):provider=provider.f
        provider=provider.provider
        phase=['execute'];calls=[]
        def rpc(descriptor,query,end):
            calls.append((query['operation'],end))
            value=copy.deepcopy(evidence) if query['operation']=='get_current_native_continuation_v1' else original_rpc(descriptor,query,end)
            value.get('current_run',value)['phase']=phase[0]
            return value
        return f,h,module,prior.context.port,provider,rpc,phase,calls,evidence

    def test_actual_original_formatter_claim_round_and_outer_checkpoint_same_sql_commit(self):
        for controlled in (True,False):
            f,h,module,port,provider,rpc,phase,calls,evidence=self.fixture(controlled)
            before={t:f.rows(t) for t in ('claims','reservations','submissions','report_rejections')}
            with self.subTest(controlled=controlled),patch.object(f.rc,'_rpc',side_effect=rpc):
                result=module.execute(port,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)
                inputs=f.rc.strict_json(port._inputs_json)
                expected=module.checklist.prepare(h.repo,provider,f.ledger,f.plan,inputs)
                self.assertEqual(result['result']['output'],expected)
                inner=next(r for r in f.rows('operations') if r['kind']==module._KIND)
                outer=next(r for r in f.rows('operations') if r['kind']=='check_prepare')
                self.assertEqual((inner['state'],outer['state']),('complete','complete'))
                proof=f.core.read_artifact(h.repo,inner['result'])
                self.assertEqual(proof['native'],evidence)
                self.assertEqual(proof['output'],expected)
                original=f.core.read_artifact(h.repo,outer['result'])
                self.assertEqual(original['result']['evidence']['ordinary_checklist']['reference'],inner['result'])
                self.assertEqual(result,module.execute(port,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions))
                self.assertEqual(before,{t:f.rows(t) for t in before})
                self.assertEqual(len({end for op,end in calls}),2) # one 2s end per independent call
                self.assertTrue(all(end<=port._caller_end_ns/1e9 for op,end in calls))

    def test_real_insert_interruption_rolls_back_both_receipts_and_retains_original_uncertain_key(self):
        f,h,module,port,provider,rpc,phase,calls,evidence=self.fixture()
        before={t:f.rows(t) for t in ('claims','reservations','submissions','report_rejections')}
        f.ledger.db.execute("CREATE TEMP TRIGGER fail_check_prepare BEFORE UPDATE ON operations WHEN NEW.kind='check_prepare' BEGIN SELECT RAISE(ABORT,'fixture after inner insert'); END")
        with patch.object(f.rc,'_rpc',side_effect=rpc):
            with self.assertRaises(f.rc.RuntimeUnavailable):module.execute(port,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)
            self.assertFalse(any(r['kind']==module._KIND for r in f.rows('operations')))
            outer=next(r for r in f.rows('operations') if r['kind']=='check_prepare')
            self.assertEqual((outer['state'],outer['result']),('uncertain',''))
            self.assertEqual(before,{t:f.rows(t) for t in before})
            f.ledger.db.execute('DROP TRIGGER fail_check_prepare')
            module.execute(port,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)
            self.assertEqual([r['id'] for r in f.rows('operations') if r['kind']=='check_prepare'],[outer['id']])

    def test_lost_response_after_commit_reenters_original_without_reservation_or_report_replay(self):
        f,h,module,port,provider,rpc,phase,calls,evidence=self.fixture()
        with patch.object(f.rc,'_rpc',side_effect=rpc):
            with patch.object(module,'_result',side_effect=OSError('response lost after original SQL commit')):
                with self.assertRaises(f.rc.RuntimeUnavailable):module.execute(port,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)
            before={t:f.rows(t) for t in ('claims','operations','reservations','submissions','report_rejections')}
            self.assertEqual([r['state'] for r in before['operations'] if r['kind'] in (module._KIND,'check_prepare')],['complete','complete'])
            replay=module.execute(port,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)
            self.assertEqual(before,{t:f.rows(t) for t in before})
            self.assertEqual(replay['result']['evidence']['artifact'],next(r['result'] for r in before['operations'] if r['kind']=='check_prepare'))

    def test_fresh_readonly_reconcile_and_checkpoint_never_repair_missing_or_changed_proof(self):
        f,h,module,port,provider,rpc,phase,calls,evidence=self.fixture(False)
        with patch.object(f.rc,'_rpc',side_effect=rpc):
            result=module.execute(port,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)['result']
            before={t:f.rows(t) for t in ('claims','operations','reservations','submissions','report_rejections')}
            for current in ('reconcile','validate_checkpoint'):
                phase[0]=current
                envelope=copy.deepcopy(f.original_checklist_envelope);envelope['phase']=current
                envelope['caller_deadline']['scope']['phase']=current
                recovery=module.source.CheckPreparePort.from_recovery_envelope(envelope)
                with f.core.Ledger(h.repo,f.plan['logical_run'],f.plan['pr']['url'],read_only=True) as readonly:
                    value=module.recover(recovery,h.repo,provider,readonly,f.plan,checkpoint=result,_actions_root=h.actions)
                    if current=='reconcile':self.assertEqual((value['outcome'],value['result']),('completed',result))
                    else:
                        self.assertTrue(value['valid']);bad=copy.deepcopy(result);bad['output']['prompt']='foreign'
                        self.assertFalse(module.recover(recovery,h.repo,provider,readonly,f.plan,checkpoint=bad,_actions_root=h.actions)['valid'])
                self.assertEqual(before,{t:f.rows(t) for t in before})
            phase[0]='reconcile';envelope['phase']='reconcile';envelope['caller_deadline']['scope']['phase']='reconcile'
            recovery=module.source.CheckPreparePort.from_recovery_envelope(envelope)
            with f.ledger.transaction():f.ledger.db.execute('DELETE FROM operations WHERE kind=?',(module._KIND,))
            partial=f.rows('operations')
            with f.core.Ledger(h.repo,f.plan['logical_run'],f.plan['pr']['url'],read_only=True) as readonly:
                value=module.recover(recovery,h.repo,provider,readonly,f.plan,_actions_root=h.actions)
                self.assertEqual(value['outcome'],'unknown');self.assertNotEqual(value['outcome'],'no_effect')
            self.assertEqual(partial,f.rows('operations'))

    def test_final_fence_revocation_rolls_back_and_default_capsule_route_still_holds(self):
        f,h,module,port,provider,rpc,phase,calls,evidence=self.fixture()
        def current(descriptor,query,end):
            value=rpc(descriptor,query,end)
            if query['operation']=='get_current_native_continuation_v1' and any(r['kind']==module._KIND for r in f.rows('operations')):
                value['worker']['remaining_turns']=6
            return value
        with patch.object(f.rc,'_rpc',side_effect=current),self.assertRaises(f.rc.RuntimeUnavailable):
            module.execute(port,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)
        self.assertFalse(any(r['kind']==module._KIND for r in f.rows('operations')))
        self.assertEqual([r['state'] for r in f.rows('operations') if r['kind']=='check_prepare'],['uncertain'])
        import action
        self.assertIn('ordinary checklist continuation remains HOLD',__import__('pathlib').Path(action.__file__).read_text())
        process=importlib.import_module(module.__package__+'.ordinary_process')
        self.assertFalse(process._selected('check_prepare',f.original_checklist_envelope))

    def test_initial_readonly_fresh_owner_retains_old_message_and_caller_end_without_reopening(self):
        f,h,module,port,provider,rpc,phase,calls,evidence=self.fixture()
        with patch.object(f.rc,'_rpc',side_effect=rpc):
            result=module.execute(port,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)['result']
        original_end=port._caller_end_ns
        envelope=copy.deepcopy(f.original_checklist_envelope);envelope['phase']='reconcile'
        generation=envelope['runtime_owner']['generation']+1
        envelope['runtime_owner']['generation']=generation
        envelope['caller_deadline']['scope']['phase']='reconcile'
        envelope['caller_deadline']['scope']['runtime_owner']=copy.deepcopy(envelope['runtime_owner'])
        recovery=module.source.CheckPreparePort.from_recovery_envelope(envelope)
        phase[0]='reconcile';before={t:f.rows(t) for t in ('claims','operations','reservations','submissions')}
        def fresh(descriptor,query,end):
            value=rpc(descriptor,query,end)
            value.get('current_run',value)['runtime_owner']['generation']=generation
            return value
        with patch.object(f.rc,'_rpc',side_effect=fresh),f.core.Ledger(
                h.repo,f.plan['logical_run'],f.plan['pr']['url'],read_only=True) as readonly:
            value=module.recover(recovery,h.repo,provider,readonly,f.plan,_actions_root=h.actions)
        self.assertEqual(value['outcome'],'completed');self.assertEqual(value['result'],result)
        self.assertEqual(before,{t:f.rows(t) for t in before})
        self.assertEqual(recovery._caller_end_ns,original_end)
        self.assertTrue(all(end<=original_end/1e9 for op,end in calls))
        # SCRIPTED idle ownership change only. Real canonical closed-after-root
        # recovery remains refused by the engine and is not reopened here.

    def test_retained_native_header_cannot_be_changed_even_with_new_artifact_hashes(self):
        f,h,module,port,provider,rpc,phase,calls,evidence=self.fixture()
        for injury in ('phase','extra','version','owner-field','message'):
            old=copy.deepcopy(evidence)
            if injury=='phase':old['current_run']['phase']='foreign'
            elif injury=='extra':old['current_run']['foreign']='unbound'
            elif injury=='version':old['current_run']['version']=99
            elif injury=='owner-field':old['current_run']['runtime_owner']['foreign']='unbound'
            else:old['original']['structured_sha256']='0'*64
            with self.subTest(injury=injury),self.assertRaises(f.rc.RuntimeUnavailable):module._same_native(old,evidence)
