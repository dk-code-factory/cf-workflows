"""Closed wire SOURCE controls only; engine/source order is not synthesized proof."""
import copy
from unittest.mock import patch

from test_issue_native_handles import NativeHandleDecoder
from prfix import issue_prior_finalizer as prior, issue_native_handles as handles, runtime_controls as runtime


class PriorFinalizerDecoder(NativeHandleDecoder):
    # Reuse only fixture setup, not inherited native finalizer tests.
    test_operation_only_read_uses_original_carrier_and_retains_failed_history=None
    test_false_finalized_idle_closed_and_cleanup_are_independent=None
    test_missing_worker_failure_is_retained_without_becoming_an_accepted_session=None
    test_recovered_physical_alias_retains_one_original_message_owner=None
    test_closed_types_duplicates_foreign_coordinates_and_owners_refuse=None
    test_expired_missing_and_payload_deadline_never_supply_the_original_end=None

    def setUp(self):
        super().setUp()
        self.action=copy.deepcopy(self.value['current_run']['original_action'])
        self.envelope['context'].update(step_id=handles.DISPOSE_STEP,attempt_id='7'*32,operation_key='dispose-original')
        self.envelope['caller_deadline']['scope']['context']=copy.deepcopy(self.envelope['context'])
        current=copy.deepcopy(self.value['current_run']);current['original_action'].update(
            step_id=handles.DISPOSE_STEP,attempt_id='7'*32)
        self.prior={'version':1,'kind':'helper-prior-finalizer-v1','execution_authority':'none',
            'current_run':current,'finalizer_action':self.action,'native_handles':self.value}

    def read(self,value=None):
        return prior.decode(self.prior if value is None else value,self.envelope,self.original)

    def test_current_disposal_and_historical_finalizer_are_separate_operation_only_read(self):
        before=copy.deepcopy(self.envelope)
        def rpc(descriptor,query,deadline):
            self.assertEqual(query,{'operation':'get_current_prior_finalizer_v1'})
            self.assertLessEqual(deadline*1e9,self.end)
            return self.prior
        with patch.object(runtime,'_rpc',side_effect=rpc):value=prior.inspect(self.envelope,self.original)
        self.assertEqual(dict(value.finalizer_action),self.action)
        handles.require_finalized(value.native_handles,['agent_'+'4'*32])
        self.assertEqual(self.envelope,before)
        self.assertNotEqual(self.prior['current_run']['original_action'],self.action)

    def test_unknown_scope_action_authority_owner_cleanup_and_alias_refuse(self):
        changes=[lambda v:v.update(version=True),lambda v:v.update(root='caller'),
            lambda v:v.update(execution_authority='close'),lambda v:v['current_run']['original_action'].update(step_id=handles.STEP),
            lambda v:v['finalizer_action'].update(iteration=2),lambda v:v['finalizer_action'].update(generation=3),
            lambda v:v['finalizer_action'].update(attempt=True),lambda v:v['finalizer_action'].update(extra='selector'),
            lambda v:v['native_handles']['current_run']['runtime_owner'].update(generation=1),
            lambda v:v['native_handles']['current_run']['original_action'].update(attempt_id='1'*32),
            lambda v:v['native_handles'].update(finalized=False),
            lambda v:v['native_handles']['handles'][0]['messages'][0].update(cleanup_confirmed=False),
            lambda v:v['native_handles']['handles'][0].update(message_owner_attempt_id='9'*32)]
        for i,change in enumerate(changes):
            value=copy.deepcopy(self.prior);change(value)
            with self.subTest(i=i),self.assertRaises(runtime.RuntimeUnavailable):self.read(value)

    def test_expired_original_carrier_refuses_before_rpc(self):
        self.envelope['caller_deadline']['end_ns']=1
        with patch.object(runtime,'_rpc',side_effect=AssertionError('no read')),self.assertRaises(runtime.RuntimeUnavailable):
            prior.inspect(self.envelope,self.original)
