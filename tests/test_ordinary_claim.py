"""Actual original claim SQL; authenticated engine observations are scripted.

The injected Python provider exercises the unchanged private action body;
the separate guardian component qualifies the new public process boundary.
"""
import copy
import importlib
import shutil
import unittest
from unittest.mock import patch

import test_ordinary_preparation as preparation_fixture


class OrdinaryClaim(unittest.TestCase):
    def setUp(self):
        f=preparation_fixture.OrdinaryPreparation('runTest');f.setUp();self.addCleanup(f.doCleanups)
        self.f=f;self.module=importlib.import_module(f.f.module.__package__+'.ordinary_claim')
        self.rc=f.rc;self.core=f.core
        self.prepared=f.prepare();candidate=self.rc.strict_json(self.prepared.candidate_json)
        self.plan=candidate['plan'];self.inputs={**candidate['inputs'],
            '_operation':self.core.digest([candidate['plan']['logical_run'],'claim',f.f.port(operation='claim')._context['operation_key']])}
        self.ledger=self.core.Ledger(f.f.repo,self.plan['logical_run'],self.plan['pr']['url'])
        self.addCleanup(self.ledger.close)

    def claim(self,*,port=None,rpc=None,inputs=None):
        with patch.object(self.rc,'_rpc',side_effect=rpc or self.f.rpc):
            return self.module.claim(port or self.f.f.port(operation='claim'),self.f.f.repo,
                self.f.f.request,self.f.f.controls,self.ledger,self.plan,inputs or self.inputs,
                provider=self.f.provider,_actions_root=self.f.f.actions)

    def rows(self,table):
        return [dict(row) for row in self.ledger.db.execute('SELECT * FROM '+table+' ORDER BY rowid')]

    def test_original_sql_claim_projection_reentry_and_public_hold(self):
        self.f.calls.clear();value=self.claim();record=self.rc.strict_json(value.record_json)
        self.assertIs(type(value),self.module.OrdinaryClaim);self.assertFalse(value.reentry)
        self.assertEqual(record['execution_authority'],'none')
        self.assertEqual(record['applied_evidence'],'required-before-acceptance')
        self.assertEqual(len(self.rows('claims')),1);self.assertEqual(len(self.rows('review_rounds')),1)
        self.assertEqual(sum(r['amount'] for r in self.rows('reservations')),1)
        row=self.rows('claims')[0];assignment=self.core.read_artifact(self.f.f.repo,row['assignment'])
        self.assertEqual(record['projection']['original_call']['task_input'],assignment)
        self.assertEqual(record['result']['task_input'],assignment)
        self.assertNotEqual(record['result']['definition'],assignment['task']['definition'])
        self.assertEqual(record['projection']['delivery_call']['definition'],record['result']['definition'])
        self.assertEqual(record['projection']['requested_model'],'gpt-5.4-mini')
        before={t:self.rows(t) for t in ('claims','reservations','review_rounds','operations','accepted_reports')}
        replay=self.claim();self.assertTrue(replay.reentry);self.assertEqual(replay.record_json,value.record_json)
        self.assertEqual(before,{t:self.rows(t) for t in before})
        with self.assertRaises(ValueError):self.module.OrdinaryClaim({},False)
        with self.assertRaises(ValueError):self.module.app.prepare_claim(self.f.f.repo,self.f.provider,
            self.ledger,self.plan,self.inputs)
        with self.assertRaises(ValueError):self.module.app.prepare_claim(self.f.f.repo,self.f.provider,
            self.ledger,self.plan,self.inputs,_ordinary_claim=record)

    def test_source_input_owner_inspector_and_expiry_injuries_precede_reservation(self):
        for injury in ('changed-input','wrong-operation','expired','model','effort','definition','query','owner','source'):
            port=self.f.f.port(operation='prepare' if injury=='wrong-operation' else 'claim')
            if injury=='expired':port._caller_end_ns=1
            inputs=copy.deepcopy(self.inputs)
            if injury=='changed-input':inputs['turns']+=1
            def rpc(descriptor,query,end):
                result=self.f.rpc(descriptor,query,end)
                if query['operation']=='inspect_component_controls_v1':
                    if injury=='model':result['controls']['effective_controls']['model']='foreign'
                    elif injury=='effort':result['controls']['effective_controls']['effort']='high'
                    elif injury=='definition':result['controls']['definition_sha256']='0'*64
                    elif injury=='query':result['inputs_digest']='0'*64
                    elif injury=='owner':result['current_run']['runtime_owner']['generation']+=1
                elif injury=='source' and query['operation']=='get_current_source_closure_v1':result['sources'][0]['data']=''
                return result
            with self.subTest(injury=injury),self.assertRaises(self.rc.RuntimeUnavailable):
                self.claim(port=port,rpc=rpc,inputs=inputs)
            self.assertEqual(self.rows('claims'),[]);self.assertEqual(self.rows('reservations'),[])

    def test_stale_after_original_reservation_retains_stable_budget_and_reentry_reuses_it(self):
        # Fail through the actual RPC after the original reservation commits.
        original_reserve=self.ledger.reserve;reserved=[False]
        def reserve(*args,**kwargs):
            result=original_reserve(*args,**kwargs);reserved[0]=True;return result
        def rpc(descriptor,query,end):
            result=self.f.rpc(descriptor,query,end)
            if reserved[0] and query['operation']=='get_current_run':result['runtime_owner']['generation']+=1
            return result
        with patch.object(self.ledger,'reserve',side_effect=reserve),self.assertRaises(self.rc.RuntimeUnavailable):
            self.claim(rpc=rpc)
        self.assertEqual(self.rows('claims'),[]);self.assertEqual(self.rows('review_rounds'),[])
        reservations=self.rows('reservations');self.assertEqual(len(reservations),1)
        self.assertEqual(reservations[0]['amount'],1)
        self.claim();self.assertEqual(self.rows('reservations'),reservations)
        self.assertEqual(len(self.rows('claims')),1)

    def test_claim_without_original_receipt_refuses_partial_loss(self):
        self.claim()
        with self.ledger.transaction():
            self.ledger.db.execute("DELETE FROM operations WHERE kind='ordinary-claim-source-v1'")
        before={t:self.rows(t) for t in ('claims','reservations','review_rounds')}
        with self.assertRaises(self.rc.RuntimeUnavailable):self.claim()
        self.assertEqual(before,{t:self.rows(t) for t in before})

    def test_actual_competing_claim_between_inspection_and_insert_is_not_duplicated(self):
        entered=[False]
        def rpc(descriptor,query,end):
            result=self.f.rpc(descriptor,query,end)
            if query['operation']=='inspect_component_controls_v1' and not entered[0]:
                entered[0]=True;self.claim()
            return result
        with self.assertRaises(self.rc.RuntimeUnavailable):self.claim(rpc=rpc)
        self.assertEqual(len(self.rows('claims')),1);self.assertEqual(len(self.rows('review_rounds')),1)
        self.assertEqual(sum(r['amount'] for r in self.rows('reservations')),1)

    def test_full_rehashed_plan_changes_refuse_against_original_compiler(self):
        original=self.plan
        for injury in ('limits','settings','authority','sibling','instructions'):
            changed=copy.deepcopy(original)
            if injury=='limits':changed['limits']['review_cycles']+=1
            elif injury=='settings':changed['settings']['foreign']='value'
            elif injury=='authority':changed['authorizations']['foreign']={'request_id':'foreign','instruction':'foreign','source':'foreign'}
            elif injury=='sibling':changed['tasks'][2]['assignment']+=' foreign'
            else:changed['instructions']+=' foreign'
            inputs=copy.deepcopy(self.inputs);inputs['plan']=self.core.artifact(self.f.f.repo,changed)
            self.plan=changed
            try:
                with self.subTest(injury=injury),self.assertRaises(self.rc.RuntimeUnavailable):self.claim(inputs=inputs)
            finally:self.plan=original
            self.assertEqual(self.rows('claims'),[]);self.assertEqual(self.rows('reservations'),[])

    def test_requested_high_and_recovered_owner_keep_original_delivery_and_end(self):
        inputs={**self.inputs,'task':self.f.tasks[0]}
        port=self.f.f.port(operation='claim')
        original=self.claim(port=port,inputs=inputs)
        record=self.rc.strict_json(original.record_json)
        self.assertEqual(record['inspection']['controls']['effective_controls']['effort'],'high')
        original_rows={t:self.rows(t) for t in ('claims','reservations','review_rounds','operations')}
        recovered=self.f.f.port(operation='claim');recovered._caller_end_ns=port._caller_end_ns
        recovered._owner={**recovered._owner,'generation':recovered._owner['generation']+1}
        self.f.f.proof['current_run']['runtime_owner']=copy.deepcopy(recovered._owner)
        self.ledger.close()
        self.ledger=self.core.Ledger(self.f.f.repo,self.plan['logical_run'],self.plan['pr']['url'])
        self.addCleanup(self.ledger.close)
        shutil.rmtree(self.f.f.clean)
        replay=self.claim(port=recovered,inputs=inputs)
        self.assertTrue(replay.reentry);self.assertEqual(replay.record_json,original.record_json)
        self.assertEqual(original_rows,{t:self.rows(t) for t in original_rows})
        self.assertTrue(all(end<=port._caller_end_ns/1_000_000_000 for query,end in self.f.calls))

    def test_rehashed_retained_delivery_or_evidence_injuries_cannot_change_reentry(self):
        result=self.claim();record=self.rc.strict_json(result.record_json)
        operation=self.rows('operations')[0];original_reference=operation['result']
        for injury in ('delivery','model','effort','source','identity','authority','owner','result'):
            changed=copy.deepcopy(record)
            if injury=='delivery':changed['projection']['delivery_call']['prompt']+=' foreign'
            elif injury=='model':changed['inspection']['controls']['effective_controls']['model']='foreign'
            elif injury=='effort':changed['inspection']['controls']['effective_controls']['effort']='high'
            elif injury=='source':changed['source']['authenticated_source']['capture_identity']='0'*64
            elif injury=='identity':changed['input_identity']='0'*64
            elif injury=='authority':changed['execution_authority']='dispatch'
            elif injury=='owner':changed['inspection']['current_run']['runtime_owner']['run_id']='0'*32
            else:changed['result']['definition']='foreign'
            reference=self.core.artifact(self.f.f.repo,changed)
            with self.ledger.transaction():
                self.ledger.db.execute('UPDATE operations SET result=? WHERE id=?',(reference,operation['id']))
            before={t:self.rows(t) for t in ('claims','reservations','review_rounds')}
            try:
                with self.subTest(injury=injury),self.assertRaises(self.rc.RuntimeUnavailable):self.claim()
            finally:
                with self.ledger.transaction():
                    self.ledger.db.execute('UPDATE operations SET result=? WHERE id=?',(original_reference,operation['id']))
            self.assertEqual(before,{t:self.rows(t) for t in before})
        self.assertTrue(self.claim().reentry)

    def test_missing_original_assignment_is_not_recreated_from_receipt(self):
        self.claim();assignment=self.rows('claims')[0]['assignment']
        path=self.f.state/assignment;raw=path.read_bytes();path.unlink()
        try:
            with self.assertRaises(self.rc.RuntimeUnavailable):self.claim()
            self.assertFalse(path.exists())
        finally:path.write_bytes(raw)
        self.assertTrue(self.claim().reentry)

    def test_original_action_execute_supplies_the_same_logical_operation_identity(self):
        import action
        class ReachedOriginalClaim(Exception):pass
        seen=[];port=self.f.f.port(operation='claim')
        payload={k:self.inputs[k] for k in ('plan','task','turns')}
        payload.update(cycle=1,publication='')
        envelope={'protocol':'action-v1','phase':'execute','context':port._context,
            'runtime_owner':port._owner,'task_state':port._descriptor,
            'input':{'operation':'claim','payload':payload},
            'caller_deadline':{'version':1,'clock':'linux-clock-monotonic-v1','end_ns':port._caller_end_ns,
                'scope':{'phase':'execute','context':{k:v for k,v in port._context.items()
                    if k not in ('execution_fingerprint','credential_refs')},'runtime_owner':port._owner}}}
        def original_claim(port,root,request,controls,ledger,plan,inputs,**kwargs):
            seen.append(copy.deepcopy(inputs));raise ReachedOriginalClaim()
        with patch.object(action,'app',self.module.app),patch.object(action,'Ledger',self.core.Ledger), \
                patch.object(action,'__file__',str(self.f.f.actions/'helpers/action.py')), \
                patch.object(self.module,'claim',side_effect=original_claim):
            with self.assertRaises(ReachedOriginalClaim):
                action._handle('invoke',envelope,self.f.f.repo,self.f.provider)
        self.assertEqual(seen,[self.inputs])
        self.assertEqual(self.rows('claims'),[]);self.assertEqual(self.rows('reservations'),[])

    def test_interruption_inside_actual_claim_insert_rolls_back_claim_and_receipt(self):
        class InterruptedClaim(RuntimeError):pass
        observed=[]
        def interrupt(intent,assignment,key,invocation):
            self.assertTrue(self.ledger.db.in_transaction)
            observed.append(dict(self.ledger.db.execute('SELECT * FROM claims WHERE id=?',(key,)).fetchone()))
            self.assertEqual(len(self.rows('review_rounds')),1)
            self.assertEqual(self.rows('operations'),[])
            raise InterruptedClaim('after original claim INSERT, before original commit')
        with patch.object(self.module._Intent,'after_insert',new=interrupt),self.assertRaises(InterruptedClaim):
            self.claim()
        self.assertEqual(len(observed),1)
        self.assertEqual(self.rows('claims'),[]);self.assertEqual(self.rows('review_rounds'),[])
        self.assertEqual(self.rows('operations'),[])
        reservations=self.rows('reservations');self.assertEqual(len(reservations),1)
        completed=self.claim();self.assertFalse(completed.reentry)
        self.assertEqual(self.rows('reservations'),reservations)
        self.assertEqual(self.rows('claims')[0]['id'],observed[0]['id'])
        self.assertEqual(len(self.rows('operations')),1)

    def test_response_lost_after_actual_commit_reenters_exact_original_claim_and_receipt(self):
        class ResponseLost(RuntimeError):pass
        original=self.module.app.prepare_claim;committed=[]
        def lost(*args,**kwargs):
            result=original(*args,**kwargs)
            self.assertFalse(self.ledger.db.in_transaction)
            self.assertEqual(len(self.rows('claims')),1);self.assertEqual(len(self.rows('operations')),1)
            committed.append(copy.deepcopy(result));raise ResponseLost('original committed response lost')
        with patch.object(self.module.app,'prepare_claim',side_effect=lost),self.assertRaises(ResponseLost):self.claim()
        before={t:self.rows(t) for t in ('claims','reservations','review_rounds','operations','accepted_reports')}
        self.ledger.close();self.ledger=self.core.Ledger(self.f.f.repo,self.plan['logical_run'],self.plan['pr']['url'])
        self.addCleanup(self.ledger.close)
        replay=self.claim();self.assertTrue(replay.reentry)
        self.assertEqual(self.rc.strict_json(replay.record_json)['result'],committed[0])
        self.assertEqual(before,{t:self.rows(t) for t in before})

    def test_owner_revoked_after_receipt_insert_rolls_back_original_claim_and_receipt(self):
        saw_receipt=[]
        def rpc(descriptor,query,end):
            result=self.f.rpc(descriptor,query,end)
            if query['operation']=='get_current_run' and self.ledger.db.in_transaction and self.rows('operations'):
                saw_receipt.append(self.rows('claims')[0]['id'])
                result['runtime_owner']['generation']+=1
            return result
        with self.assertRaises(self.rc.RuntimeUnavailable):self.claim(rpc=rpc)
        self.assertEqual(len(saw_receipt),1)
        self.assertEqual(self.rows('claims'),[]);self.assertEqual(self.rows('review_rounds'),[])
        self.assertEqual(self.rows('operations'),[])
        reservations=self.rows('reservations');self.assertEqual(len(reservations),1)
        result=self.claim();self.assertEqual(self.rc.strict_json(result.record_json)['result']['claim'],saw_receipt[0])
        self.assertEqual(self.rows('reservations'),reservations)
