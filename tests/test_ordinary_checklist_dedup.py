"""Exact D1 endpoint count; SCRIPTED frames, actual original SQL/formatter."""
import copy
import importlib
import unittest
from unittest.mock import patch

import test_ordinary_checklist_checkpoint as fixture


class OriginalChecklistBoundedObservations(unittest.TestCase):
    def setup_fixture(self):
        f=fixture.OriginalChecklistCheckpoint('runTest');self.addCleanup(f.doCleanups)
        return f.fixture()

    def test_initial_four_and_readonly_three_authenticated_endpoints_share_original_end(self):
        f,h,module,port,provider,rpc,phase,calls,evidence=self.setup_fixture()
        with patch.object(f.rc,'_rpc',side_effect=rpc):
            result=module.execute(port,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)['result']
        self.assertEqual([op for op,end in calls],['get_current_source_closure_v1']+['get_current_native_continuation_v1']*3)
        self.assertEqual(len({end for op,end in calls}),1)
        self.assertTrue(all(end<=port._caller_end_ns/1e9 for op,end in calls))
        before={t:f.rows(t) for t in ('claims','operations','reservations','submissions','report_rejections')}
        for current in ('reconcile','validate_checkpoint'):
            calls.clear();phase[0]=current;envelope=copy.deepcopy(f.original_checklist_envelope)
            envelope['phase']=current;envelope['caller_deadline']['scope']['phase']=current
            recovery=module.source.CheckPreparePort.from_recovery_envelope(envelope)
            with patch.object(f.rc,'_rpc',side_effect=rpc),f.core.Ledger(
                    h.repo,f.plan['logical_run'],f.plan['pr']['url'],read_only=True) as db:
                value=module.recover(recovery,h.repo,provider,db,f.plan,checkpoint=result,_actions_root=h.actions)
            self.assertEqual(value['outcome'],'completed') if current=='reconcile' else self.assertTrue(value['valid'])
            self.assertEqual([op for op,end in calls],['get_current_source_closure_v1']+['get_current_native_continuation_v1']*2)
            self.assertEqual(len({end for op,end in calls}),1)
            self.assertEqual(recovery._caller_end_ns,port._caller_end_ns)
            self.assertEqual(before,{t:f.rows(t) for t in before})

    def test_original_standalone_source_and_observer_apis_keep_their_own_remote_guards(self):
        f,h,module,port,provider,rpc,phase,calls,evidence=self.setup_fixture()
        with patch.object(f.rc,'_rpc',side_effect=rpc):
            context=module.source.read(port,_actions_root=h.actions)
            self.assertEqual([op for op,end in calls],['get_current_run','get_current_source_closure_v1','get_current_run'])
            prior=module.predecessor_source.initial_predecessor(context,h.repo,f.ledger,f.plan)
            calls.clear();module.continuation.observe(prior,f.plan)
            self.assertEqual([op for op,end in calls],['get_current_run','get_current_native_continuation_v1','get_current_run'])

    def test_local_sql_checks_never_claim_remote_freshness_and_detect_in_transaction_change(self):
        f,h,module,port,provider,rpc,phase,calls,evidence=self.setup_fixture()
        with patch.object(f.rc,'_rpc',side_effect=rpc):
            context=module.source.read_for_checkpoint(port,_actions_root=h.actions)
            prior=module.predecessor_source.local_predecessor(context,h.repo,f.ledger,f.plan)
            calls.clear()
            with f.ledger.transaction():prior.recheck_sql(f.plan)
            self.assertEqual(calls,[])
            self.assertFalse(hasattr(prior,'prompt'));self.assertFalse(hasattr(context,'continuation_allowed'))
            with self.assertRaises(f.rc.RuntimeUnavailable),f.ledger.transaction():
                f.ledger.db.execute("UPDATE claims SET state='superseded' WHERE id=?",(f.inputs['claim'],))
                prior.recheck_sql(f.plan)
            self.assertEqual(f.rows('claims')[0]['state'],'incomplete');self.assertEqual(calls,[])

    def test_foreign_source_or_first_worker_frame_refuses_before_original_formatter(self):
        for injury in ('source-owner','worker-owner','worker-capture','source-bytes'):
            f,h,module,port,provider,rpc,phase,calls,evidence=self.setup_fixture()
            def read(descriptor,query,end):
                value=rpc(descriptor,query,end)
                if injury=='source-owner' and query['operation']=='get_current_source_closure_v1':value['current_run']['runtime_owner']['generation']+=1
                elif injury=='worker-owner' and query['operation']=='get_current_native_continuation_v1':value['current_run']['runtime_owner']['generation']+=1
                elif injury=='worker-capture' and query['operation']=='get_current_native_continuation_v1':value['capture_identity']='0'*64
                elif injury=='source-bytes' and query['operation']=='get_current_source_closure_v1':value['sources'][0]['data']=''
                return value
            before={t:f.rows(t) for t in ('claims','operations','reservations')}
            with self.subTest(injury=injury),patch.object(f.rc,'_rpc',side_effect=read),patch.object(module.checklist,'prepare') as formatter:
                with self.assertRaises(f.rc.RuntimeUnavailable):module.execute(port,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)
                formatter.assert_not_called()
            self.assertEqual(before,{t:f.rows(t) for t in before})

    def test_before_and_final_transaction_worker_owner_mount_claim_revocation_rolls_back(self):
        for injury in ('before-owner','final-revoked','final-mount','before-claim'):
            f,h,module,port,provider,rpc,phase,calls,evidence=self.setup_fixture()
            def read(descriptor,query,end):
                value=rpc(descriptor,query,end);number=sum(op=='get_current_native_continuation_v1' for op,stop in calls)
                if query['operation']=='get_current_native_continuation_v1':
                    if injury=='before-owner' and number==2:value['current_run']['runtime_owner']['generation']+=1
                    elif injury=='final-revoked' and number==3:raise f.rc.RuntimeUnavailable('actual final capability refused')
                    elif injury=='before-claim' and number==2:
                        f.ledger.db.execute("UPDATE claims SET state='superseded' WHERE id=?",(f.inputs['claim'],))
                    elif injury=='final-mount' and number==3:
                        p=h.actions/'helpers/prfix/checklist.py';p.chmod(0o600);p.write_bytes(p.read_bytes()+b'\n# swapped\n')
                return value
            before={t:f.rows(t) for t in ('claims','reservations','submissions','report_rejections')}
            with self.subTest(injury=injury),patch.object(f.rc,'_rpc',side_effect=read),self.assertRaises(f.rc.RuntimeUnavailable):
                module.execute(port,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)
            self.assertEqual(before,{t:f.rows(t) for t in before})
            self.assertFalse(any(r['kind']==module._KIND for r in f.rows('operations')))
            self.assertEqual([r['state'] for r in f.rows('operations') if r['kind']=='check_prepare'],['uncertain'])

    def test_expired_seed_refuses_before_any_remote_query_or_sql_effect(self):
        f,h,module,port,provider,rpc,phase,calls,evidence=self.setup_fixture()
        before=f.rows('operations')
        with patch.object(f.rc.time,'monotonic_ns',return_value=port._caller_end_ns+1),patch.object(f.rc,'_rpc',side_effect=rpc):
            with self.assertRaises(f.rc.RuntimeUnavailable):module.execute(port,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)
        self.assertEqual(calls,[]);self.assertEqual(before,f.rows('operations'))
