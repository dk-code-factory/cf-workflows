"""Original round2 history; actual D2a SQL, SCRIPTED continuation/source frames."""
import copy
import importlib
import unittest
import time
from unittest.mock import patch

import test_ordinary_checklist_applied as applied_fixture
import test_retained_source as source_fixture


class OriginalChecklistHistory(unittest.TestCase):
    @classmethod
    def native_fixture(cls):
        """One genuine predecessor chain for the read-only field-validation cases.

        Keep SQL, source-fence and formatter scenarios on their own fresh
        fixtures. These cases only copy a native observation and call its
        validator; they never share a mutable ledger with integration cases.
        """
        if not hasattr(cls, '_native_fixture'):
            helper = cls('runTest')
            cls.addClassCleanup(helper.doCleanups)
            f,h,module,provider,envelope,rpc,calls,evidence,proof = helper.fixture()
            port = module.source.CheckPreparePort.from_original_envelope(envelope)
            with patch.object(f.rc, '_rpc', side_effect=rpc):
                history = module.observe(port,h.repo,f.ledger,f.plan,_actions_root=h.actions)
            facts = f.rc.strict_json(history.facts_json)
            cls._native_fixture = (module, history.context, facts, h.repo, evidence)
            cls.addClassCleanup(delattr, cls, '_native_fixture')
        return cls._native_fixture

    def fixture(self,controlled=True,rejected=False):
        helper=applied_fixture.OriginalChecklistApplied('runTest');self.addCleanup(helper.doCleanups)
        f,h,applied,provider,envelope,rpc,calls,native,prepared=helper.fixture(controlled,rejected,True)
        with patch.object(f.rc,'_rpc',side_effect=rpc):applied.accept(envelope,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)
        module=importlib.import_module(applied.__package__+'.ordinary_checklist_history')
        (h.actions/'native.yml').unlink()  # Actual ORIGINAL prepare mounts helpers+agents only.
        _,proof,_=source_fixture.RetainedReader.proof(h)
        original=copy.deepcopy(f.original_checklist_envelope)
        original['input']['round']=2;original['context'].update(run_id='f'*32,attempt_id='round2-check-physical',operation_key='round2-check-operation')
        original['caller_deadline']['scope']['context']={k:v for k,v in original['context'].items() if k not in ('execution_fingerprint','credential_refs')}
        before=copy.deepcopy(native['current_run']);before['original_action'].update(workflow='workflows/native.yml',
            run_id='f'*32,job_id='prepare',step_id='check',attempt_id='round2-check-physical')
        proof['current_run']=before;proof['helper_capture']['workflow']='workflows/native.yml'
        inner=next(r for r in f.rows('operations') if r['kind']==applied._KIND)
        record=f.core.read_artifact(h.repo,inner['result']);d1=f.core.read_artifact(h.repo,record['prepared_reference'])
        evidence=copy.deepcopy(d1['native']);evidence['current_run']=copy.deepcopy(before)
        evidence['parent']['iteration']=2;evidence['continuation']['run_id']='f'*32
        latest={k:native[k] for k in module.continuation._MESSAGE if k not in ('sequence','generation','status')};latest.update(native['message'])
        latest['selected_attempt_id']='actual-selected-round1-alias'
        evidence['messages'].append(latest);evidence['latest']=copy.deepcopy(latest)
        evidence['worker']['remaining_turns']=3  # Independently current, not8-minus-sequence.
        evidence['usage'].update(invocations=2,incomplete_invocations=2)
        calls=[]
        def read(descriptor,query,end):
            calls.append((query['operation'],end))
            if query['operation']=='get_current_source_closure_v1':return copy.deepcopy(proof)
            if query['operation']=='get_current_native_continuation_v1':return copy.deepcopy(evidence)
            self.fail('unexpected endpoint '+query['operation'])
        return f,h,module,provider,original,read,calls,evidence,proof

    def snapshot(self,f):return {t:f.rows(t) for t in ('claims','operations','reservations','submissions','report_rejections','accepted_reports')}

    def _formatter_case(self,controlled,rejected):
        f,h,module,provider,envelope,rpc,calls,evidence,proof=self.fixture(controlled,rejected)
        port=module.source.CheckPreparePort.from_original_envelope(envelope);before=self.snapshot(f)
        with self.subTest(controlled=controlled,rejected=rejected),patch.object(f.rc,'_rpc',side_effect=rpc):
            history=module.observe(port,h.repo,f.ledger,f.plan,_actions_root=h.actions)
            facts=f.rc.strict_json(history.facts_json);native=f.rc.strict_json(history.evidence_json)
            with module.capture._read_deadline(history.context.deadline),f.ledger._read_before_end():
                # Real ORIGINAL formatter and provider checks against the
                # CURRENT Ledger. No historical proxy/overridden claim.
                from importlib import import_module
                formatter=import_module(module.__package__+'.checklist')
                output=formatter.prepare(h.repo,provider,f.ledger,f.plan,envelope['input'])
            with f.ledger.transaction():history.recheck_sql(f.plan)
        self.assertEqual(output['task_input']['round'],2)
        self.assertEqual(output['task_input']['prior_report_reference'],facts['claim']['report'])
        self.assertEqual(native['worker']['remaining_turns'],3);self.assertIsNone(native['usage']['cost_usd'])
        self.assertEqual([m['sequence'] for m in native['messages']],[1,2])
        self.assertFalse(hasattr(history,'prompt'));self.assertFalse(hasattr(history,'continuation_allowed'))
        self.assertEqual([op for op,end in calls],['get_current_source_closure_v1']+['get_current_native_continuation_v1']*2)
        self.assertEqual(len({end for op,end in calls}),1)
        self.assertEqual(before,self.snapshot(f))

    def test_actual_controlled_baseline_and_rejected_prior_history_keep_original_round2_formatter_and_remaining(self):
        self._formatter_case(True,False)

    def test_round2_baseline_prior_history_formatter_and_remaining(self):
        self._formatter_case(False,False)

    def test_round2_rejected_prior_history_formatter_and_remaining(self):
        self._formatter_case(False,True)

    def _historical_case(self,path,value):
        module,context,facts,root,evidence = self.native_fixture()
        injured=copy.deepcopy(evidence);target=injured
        for key in path[:-1]:target=target[key]
        target[path[-1]]=value
        # Keep explicit original/latest equality so a message injury really
        # reaches the ALL historical message-owner/digest comparison.
        injured['original']=copy.deepcopy(injured['messages'][0]);injured['latest']=copy.deepcopy(injured['messages'][-1])
        # The unmodified observation must pass the same validator. No RPC,
        # transaction or predecessor reconstruction belongs to a field check.
        self.assertEqual(module._native(copy.deepcopy(evidence),context,facts,root),evidence)
        with self.subTest(path=path), self.assertRaises(ValueError):
            module._native(injured,context,facts,root)

    def test_all_historical_messages_parent_child_controls_usage_and_uncertainty_injuries_refuse(self):
        self._historical_case(('messages', 0, 'invocation_id'),'foreign-original')

    def test_historical_messages_1_message_owner_attempt_id_2_refuses(self):
        self._historical_case(('messages', 1, 'message_owner_attempt_id'),'foreign-owner')

    def test_historical_messages_0_operation_digest_3_refuses(self):
        self._historical_case(('messages', 0, 'operation_digest'),'0000000000000000000000000000000000000000000000000000000000000000')

    def test_historical_messages_1_dispatch_input_digest_4_refuses(self):
        self._historical_case(('messages', 1, 'dispatch_input_digest'),'0000000000000000000000000000000000000000000000000000000000000000')

    def test_historical_messages_0_prompt_sha256_5_refuses(self):
        self._historical_case(('messages', 0, 'prompt_sha256'),'0000000000000000000000000000000000000000000000000000000000000000')

    def test_historical_messages_1_structured_sha256_6_refuses(self):
        self._historical_case(('messages', 1, 'structured_sha256'),'0000000000000000000000000000000000000000000000000000000000000000')

    def test_historical_messages_1_generation_7_refuses(self):
        self._historical_case(('messages', 1, 'generation'),99)

    def test_historical_messages_1_selected_attempt_id_8_refuses(self):
        self._historical_case(('messages', 1, 'selected_attempt_id'),'')

    def test_historical_parent_iteration_9_refuses(self):
        self._historical_case(('parent', 'iteration'),3)

    def test_historical_parent_run_id_10_refuses(self):
        self._historical_case(('parent', 'run_id'),'foreign-parent')

    def test_historical_producer_run_id_11_refuses(self):
        self._historical_case(('producer', 'run_id'),'foreign-producer')

    def test_historical_continuation_run_id_12_refuses(self):
        self._historical_case(('continuation', 'run_id'),'foreign-child')

    def test_historical_continuation_iteration_13_refuses(self):
        self._historical_case(('continuation', 'iteration'),True)

    def test_historical_role_14_refuses(self):
        self._historical_case(('role',),'foreign')

    def test_historical_definition_identity_15_refuses(self):
        self._historical_case(('definition_identity',),'0000000000000000000000000000000000000000000000000000000000000000')

    def test_historical_delivery_effort_16_refuses(self):
        self._historical_case(('delivery', 'effort'),'foreign')

    def test_historical_worker_remaining_turns_17_refuses(self):
        self._historical_case(('worker', 'remaining_turns'),0)

    def test_historical_worker_remaining_turns_18_refuses(self):
        self._historical_case(('worker', 'remaining_turns'),9)

    def test_historical_worker_status_19_refuses(self):
        self._historical_case(('worker', 'status'),'closed')

    def test_historical_uncertainty_uncertain_20_refuses(self):
        self._historical_case(('uncertainty', 'uncertain'),True)

    def test_historical_usage_invocations_21_refuses(self):
        self._historical_case(('usage', 'invocations'),1)

    def test_historical_usage_incomplete_invocations_22_refuses(self):
        self._historical_case(('usage', 'incomplete_invocations'),3)

    def test_historical_capture_identity_23_refuses(self):
        self._historical_case(('capture_identity',),'0000000000000000000000000000000000000000000000000000000000000000')

    def _receipt_case(self,injury):
        f,h,module,provider,envelope,rpc,calls,evidence,proof=self.fixture()
        with f.ledger.transaction():
            if injury=='applied-missing':f.ledger.db.execute('DELETE FROM operations WHERE kind=?',(module.applied._KIND,))
            elif injury=='applied-partial':f.ledger.db.execute("UPDATE operations SET state='uncertain' WHERE kind=?",(module.applied._KIND,))
            elif injury=='prepare-missing':f.ledger.db.execute('DELETE FROM operations WHERE kind=?',(module.applied.checkpoint._KIND,))
            elif injury=='outer-missing':f.ledger.db.execute("DELETE FROM operations WHERE kind='native_accept'")
            elif injury=='applied-input':f.ledger.db.execute("UPDATE operations SET input='foreign' WHERE kind=?",(module.applied._KIND,))
            elif injury=='claim':f.ledger.db.execute("UPDATE claims SET state='superseded' WHERE id=?",(envelope['input']['claim'],))
            else:f.ledger.db.execute('DELETE FROM submissions WHERE round=0')
        before=self.snapshot(f);port=module.source.CheckPreparePort.from_original_envelope(envelope)
        with self.subTest(injury=injury),patch.object(f.rc,'_rpc',side_effect=rpc),self.assertRaises(f.rc.RuntimeUnavailable):
            module.observe(port,h.repo,f.ledger,f.plan,_actions_root=h.actions)
        self.assertEqual(before,self.snapshot(f))
        self.assertNotIn('get_current_native_continuation_v1',[op for op,end in calls])

    def test_missing_partial_receipts_round_gap_and_original_claim_changes_never_create_history(self):
        self._receipt_case('applied-missing')

    def test_round2_receipt_applied_partial_refuses(self):
        self._receipt_case('applied-partial')

    def test_round2_receipt_prepare_missing_refuses(self):
        self._receipt_case('prepare-missing')

    def test_round2_receipt_outer_missing_refuses(self):
        self._receipt_case('outer-missing')

    def test_round2_receipt_applied_input_refuses(self):
        self._receipt_case('applied-input')

    def test_round2_receipt_claim_refuses(self):
        self._receipt_case('claim')

    def test_round2_receipt_round_gap_refuses(self):
        self._receipt_case('round-gap')

    def _round_case(self,injury):
        f,h,module,provider,envelope,rpc,calls,evidence,proof=self.fixture()
        changed=copy.deepcopy(envelope)
        if injury=='round3':changed['input']['round']=3
        elif injury=='round1':changed['input']['round']=1
        else:changed['caller_deadline']['end_ns']=time.monotonic_ns()-1
        with self.subTest(injury=injury),patch.object(f.rc,'_rpc',side_effect=rpc),self.assertRaises(f.rc.RuntimeUnavailable):
            port=module.source.CheckPreparePort.from_original_envelope(changed)
            module.observe(port,h.repo,f.ledger,f.plan,_actions_root=h.actions)
        self.assertEqual(calls,[])

    def test_round3_without_genuine_previous_producer_round1_and_expired_carrier_refuse_before_source(self):
        self._round_case('round3')

    def test_round2_round1_refuses_before_source(self):
        self._round_case('round1')

    def test_round2_expired_refuses_before_source(self):
        self._round_case('expired')

    def _final_case(self,injury):
        f,h,module,provider,envelope,rpc,calls,evidence,proof=self.fixture()
        if injury=='source':proof['capture_identity']='0'*64
        def read(descriptor,query,end):
            value=rpc(descriptor,query,end)
            if query['operation']=='get_current_native_continuation_v1' and sum(op=='get_current_native_continuation_v1' for op,stop in calls)==2:
                if injury=='owner':value['current_run']['runtime_owner']['generation']+=1
                elif injury=='mount':
                    p=h.actions/'helpers/prfix/app.py';p.chmod(0o600);p.write_bytes(p.read_bytes()+b'\n')
                elif injury=='claim':
                    with f.ledger.transaction():f.ledger.db.execute("UPDATE claims SET state='superseded' WHERE id=?",(envelope['input']['claim'],))
            return value
        port=module.source.CheckPreparePort.from_original_envelope(envelope)
        before={t:f.rows(t) for t in ('reservations','submissions','report_rejections')}
        with self.subTest(injury=injury),patch.object(f.rc,'_rpc',side_effect=read),self.assertRaises(f.rc.RuntimeUnavailable):
            module.observe(port,h.repo,f.ledger,f.plan,_actions_root=h.actions)
        self.assertEqual(before,{t:f.rows(t) for t in before})

    def test_final_owner_source_local_mount_and_claim_change_refuse_without_report_or_budget_writes(self):
        self._final_case('owner')

    def test_round2_final_source_change_refuses(self):
        self._final_case('source')

    def test_round2_final_mount_change_refuses(self):
        self._final_case('mount')

    def test_round2_final_claim_change_refuses(self):
        self._final_case('claim')

    def test_fresh_readonly_history_and_local_same_transaction_recheck_have_no_authority_or_remote_skip(self):
        f,h,module,provider,envelope,rpc,calls,evidence,proof=self.fixture()
        port=module.source.CheckPreparePort.from_original_envelope(envelope);before=self.snapshot(f)
        with patch.object(f.rc,'_rpc',side_effect=rpc),f.core.Ledger(h.repo,f.plan['logical_run'],f.plan['pr']['url'],read_only=True) as ledger:
            with patch.object(ledger,'transaction',side_effect=AssertionError('readonly history must not create TX')),\
                    patch.object(f.core,'artifact',side_effect=AssertionError('history must not create artifacts')):
                history=module.observe(port,h.repo,ledger,f.plan,_actions_root=h.actions)
                observed=len(calls);history.recheck_sql(f.plan);self.assertEqual(len(calls),observed)
                self.assertFalse(hasattr(history,'prompt'));self.assertEqual(ledger.db.total_changes,0)
        self.assertEqual(before,self.snapshot(f))
        with patch.object(f.rc,'_rpc',side_effect=rpc):history=module.observe(port,h.repo,f.ledger,f.plan,_actions_root=h.actions)
        observed=len(calls)
        with f.ledger.transaction():
            history.recheck_sql(f.plan)
            f.ledger.db.execute("UPDATE claims SET state='superseded' WHERE id=?",(envelope['input']['claim'],))
            with self.assertRaises(f.rc.RuntimeUnavailable):history.recheck_sql(f.plan)
        self.assertEqual(len(calls),observed)
