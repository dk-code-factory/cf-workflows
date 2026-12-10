"""Fixed receipt continuation: real O1/O2/ledgers, SCRIPTED authenticated ports."""
from tests.issue_historical_source import authored_two_step
import base64
import copy
import hashlib
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import test_issue_finalization as finalization_fixture
import test_issue_finalization_commit_rules as rule_values
import action
from cf_workflows import dk_pr_fix
from prfix import issue_finalization as final, issue_finalization_commit as commit, runtime_controls as runtime
from prfix.core import Ledger


class FinalizationCommit(finalization_fixture.IssueFinalization):
    test_actual_execute_requires_physical_handle_journal_and_positive_original_coordinate=None
    test_authored_two_step_wire_executes_then_readonly_reentry_joins_committed_receipt=None
    test_failed_close_retains_scratch_and_writer_fence_and_owner_change_refuses=None
    test_fixed_inline_graph_has_literal_hold_no_input_activation_or_generic_privilege=None
    test_generic_helper_context_and_caller_selected_handle_inputs_refuse_before_rpc=None
    test_lost_response_keeps_intent_history_and_reconciles_read_only_before_capturing=None
    test_new_writer_is_excluded_during_engine_close_and_readonly_hooks_never_mutate=None
    test_preadmission_bindings_needs_only_original_current_identity_and_stable_contract=None
    test_success_exact_reentry_checkpoint_and_future_disposition_still_hold_public_disposal=None
    test_success_label_cannot_replace_joined_cleanup_or_an_actual_accepted_session=None
    test_uncertain_intent_survives_authorized_restore_without_rebinding_original_marker=None

    def observe(self):
        envelope=self.envelope()
        with patch.object(runtime,'_rpc',side_effect=self.rpc(envelope)):
            return action.handle('invoke',envelope,self.repo)['result']

    def rows(self):
        with Ledger(self.repo,self.plan['logical_run'],None,read_only=True) as ledger:
            return list(ledger.db.iterdump())

    def test_readonly_completed_recovery_keeps_original_uncertainty_until_fixed_commit_and_no_resend(self):
        def lost():
            self.finalized=True
            raise OSError('real effect succeeded, acknowledgement lost')
        self.injury=lost
        with self.assertRaisesRegex(OSError,'acknowledgement'):self.observe()
        self.injury=None;before=self.rows()
        recovered=self.finalize('reconcile');self.assertEqual(recovered['outcome'],'completed')
        closure=recovered['result']['output'];self.assertEqual(self.rows(),before)
        self.assertTrue(self.finalize('validate_checkpoint',recovered['result'])['valid'])
        self.assertEqual(self.rows(),before);self.assertEqual(self.mutations,1)
        with self.assertRaises(runtime.RuntimeUnavailable):
            envelope=self.envelope()
            with Ledger(self.repo,self.plan['logical_run'],None) as ledger,patch.object(runtime,'_rpc',side_effect=self.rpc(envelope)):
                with ledger.transaction():final.require_disposition(self.repo,ledger,self.plan,envelope['input']['payload'],envelope)
        initial=self.commit_receipt(closure,'bindings');self.assertEqual(self.rows(),before)
        result=self.commit_receipt(closure)['result']
        self.assertEqual(self.commit_receipt(closure,'bindings'),initial)
        committed=self.rows();self.assertEqual(self.commit_receipt(closure,'reconcile')['result'],result)
        self.assertTrue(self.commit_receipt(closure,'validate_checkpoint',result)['valid'])
        self.assertEqual(self.rows(),committed);self.assertEqual(self.mutations,1);self.preserved()

    @authored_two_step
    def test_exact_projection_source_hashes_and_foreign_source_or_owner_cannot_commit(self):
        raw=(dk_pr_fix.INSTALL/final.handles.ROOT).read_bytes()
        variants=(raw.replace(b'    if: ${{ true }}\n',b'    if: ${{ false }}\n'),raw)
        self.assertEqual(tuple(hashlib.sha256(value).hexdigest() for value in variants) +
            ('ecaa12f01ef89006e824ad9b4ad3a56c45a2f229d740797fd7b00412ed761d86',),
            commit.ROOT_SOURCE_HASHES)
        closure=self.observe()['output'];before=self.rows();original=self.rpc
        def faulty(envelope):
            rpc=original(envelope)
            def response(descriptor,query,deadline):
                value=rpc(descriptor,query,deadline)
                self.assertEqual(query,{'operation':'get_current_original_root_source_v1'})
                modified=raw.replace(b'${{ steps.finalize.outputs }}',b'${{ inputs.closure }}')
                value['root']['data']=base64.b64encode(modified).decode()
                value['root'].update(sha256=hashlib.sha256(modified).hexdigest(),size=len(modified))
                return value
            return response
        with patch.object(self,'rpc',side_effect=faulty),self.assertRaises(runtime.RuntimeUnavailable):
            self.commit_receipt(closure)
        self.assertEqual(self.rows(),before)
        self.assertEqual(self.mutations,1);self.preserved()

    def test_unknown_original_proof_tampered_receipt_and_nonterminal_handles_preserve_uncertainty(self):
        closure=self.observe()['output'];before=self.rows()
        for mutate in (lambda value:value['receipt'].update(intent='artifacts/'+'0'*64+'.json'),
                       lambda value:value['receipt'].update(operation='f'*64)):
            damaged=copy.deepcopy(closure);mutate(damaged)
            with self.assertRaises((ValueError,FileNotFoundError)):self.commit_receipt(damaged)
            self.assertEqual(self.rows(),before)
        self.assertEqual(self.mutations,1);self.preserved()

    def test_commit_lost_response_reconciles_committed_receipt_without_any_additional_close(self):
        closure=self.observe()['output'];original=commit.handle
        def lose(*args,**kwargs):
            value=original(*args,**kwargs)
            raise OSError('lost local receipt acknowledgement')
        with patch.object(commit,'handle',side_effect=lose),self.assertRaisesRegex(OSError,'local receipt'):
            self.commit_receipt(closure)
        committed=self.rows();observed=self.commit_receipt(closure,'reconcile')
        self.assertEqual(observed['outcome'],'completed');self.assertEqual(self.rows(),committed)
        self.assertEqual(self.commit_receipt(closure)['result'],observed['result'])
        self.assertEqual(self.mutations,1);self.preserved()


class SourceProjection(unittest.TestCase):
    def test_closed_current_root_source_refuses_foreign_path_types_and_unbounded_or_unknown_fields(self):
        _, owner, inputs, envelope, current = rule_values.values()
        evidence = final.handles.decode_observation(inputs['closure']['native_handles'], owner, 2)
        raw = (dk_pr_fix.INSTALL / final.handles.ROOT).read_bytes()
        original = {'version': 1, 'kind': 'helper-original-root-source-v1', 'execution_authority': 'none',
            'current_run': current, 'capture_identity': evidence.capture_identity,
            'root': {'workflow': final.handles.ROOT, 'mode': 0o644, 'size': len(raw),
                'sha256': hashlib.sha256(raw).hexdigest(), 'data': base64.b64encode(raw).decode()}}
        value = copy.deepcopy(original)
        def rpc(descriptor, query, deadline):
            self.assertEqual(descriptor, envelope['task_state'])
            self.assertEqual(query, {'operation': 'get_current_original_root_source_v1'})
            self.assertLessEqual(deadline, 12.); return copy.deepcopy(value)
        with patch.object(runtime, 'time', SimpleNamespace(monotonic=lambda: 10., monotonic_ns=lambda: 10_000_000_000)), \
                patch.object(runtime, '_rpc', side_effect=rpc):
            self.assertEqual(commit._source(envelope, owner, evidence), current)
            for mutate in (lambda v: v['root'].update(workflow='workflows/foreign.yml'),
                    lambda v: v['root'].update(mode=True), lambda v: v['root'].update(size=True),
                    lambda v: v['root'].update(size=(256 << 10) + 1), lambda v: v.update(sources=[]),
                    lambda v: v.update(capture_identity='0' * 64)):
                value = copy.deepcopy(original); mutate(value)
                with self.subTest(value=value), self.assertRaises(runtime.RuntimeUnavailable):
                    commit._source(envelope, owner, evidence)
