"""Private protocol SOURCE controls with scripted engine wire and real journal."""
from unittest.mock import patch

from test_issue_disposition import FinalizedDisposition
from prfix import issue_disposition as disposal, runtime_controls as runtime
from prfix.core import Ledger


class DispositionProtocol(FinalizedDisposition):
    test_closed_private_authority_and_unregistered_public_operation=None
    test_owner_change_after_prepared_intent_preserves_all_remaining_original_files=None
    test_partial_unlink_lost_response_reconciles_absence_and_fork_writer_is_excluded=None
    test_pending_intent_restores_under_append_only_authority_then_disposes_without_reminting=None
    test_prior_reader_never_closes_and_rechecks_before_each_unlink=None
    test_rejected_partial_result_remains_historical_after_safe_disposition=None
    test_success_removes_only_owned_scratch_and_reentry_rechecks_terminal_evidence=None
    test_uncertain_terminal_or_lost_authenticated_read_never_prepares_or_unlinks=None
    test_unknown_ordinary_receipt_refuses_before_disposition_intent_or_unlink=None

    def call(self,phase,checkpoint=None):
        envelope=self.disposition_envelope();envelope['phase']=phase
        envelope['caller_deadline']['scope']['phase']=phase
        if checkpoint is not None:envelope['checkpoint']={'result':checkpoint}
        rpc=self.rpc(envelope)
        def read(descriptor,query,deadline):
            self.queries.append(query['operation'])
            return rpc(descriptor,query,deadline)
        with patch.object(runtime,'_rpc',side_effect=read):
            return disposal.handle(self.repo,self.plan,envelope['input']['payload'],envelope)

    def rows(self):
        with Ledger(self.repo,self.plan['logical_run'],None,read_only=True) as ledger:
            return [tuple(row) for row in ledger.db.execute('SELECT * FROM operations ORDER BY rowid')]

    def setUp(self):
        super().setUp();self.queries=[]

    def test_actual_bindings_checks_source_and_retained_owner_without_mutating_journal(self):
        before=self.rows();result=self.call('bindings')
        self.assertEqual(self.queries,['get_current_run'])
        self.assertEqual(result['read_only_phases'],['bindings','reconcile','validate_checkpoint'])
        self.assertEqual(self.rows(),before);self.preserved()

    def test_no_effect_and_pending_intent_remain_readonly_without_resend(self):
        before=self.rows();self.assertEqual(self.call('reconcile')['outcome'],'no_effect')
        self.assertEqual(self.rows(),before)
        original=disposal.os.unlink
        def fail_owned(name,**kwargs):
            if 'dir_fd' in kwargs:raise OSError('before unlink')
            return original(name,**kwargs)
        with patch.object(disposal.os,'unlink',side_effect=fail_owned),self.assertRaisesRegex(OSError,'before unlink'):
            self.call('execute')
        pending=self.rows()
        self.assertTrue(any(row[1]=='issue_assessment_disposition' and row[3]=='uncertain' for row in pending))
        with patch.object(disposal.os,'unlink',side_effect=AssertionError('readonly never unlinks')):
            result=self.call('reconcile')
            self.assertEqual(result['outcome'],'unknown');self.assertNotIn('result',result)
            self.assertFalse(self.call('validate_checkpoint',{'fabricated':True})['valid'])
        self.assertEqual(self.rows(),pending);self.preserved();self.assertEqual(self.mutations,1)
        self.assertNotIn('finalize_current_native_handles_v1',self.queries)

    def test_lost_execute_response_completes_only_from_committed_receipt_and_absence(self):
        completed=self.call('execute')['result'];before=self.rows()
        with patch.object(disposal.os,'unlink',side_effect=AssertionError('no resend')):
            reconciled=self.call('reconcile')
            self.assertEqual((reconciled['outcome'],reconciled['result']),('completed',completed))
            self.assertTrue(self.call('validate_checkpoint',completed)['valid'])
            self.assertFalse(self.call('validate_checkpoint',{'output':{'disposed':True}})['valid'])
        self.assertEqual(self.rows(),before);self.assertEqual(self.mutations,1)
        self.assertTrue(all(operation in ('get_current_run','get_current_prior_finalizer_v1') for operation in self.queries))

    def test_committed_artifact_cannot_replace_fresh_authenticated_prior_proof(self):
        self.call('execute');before=self.rows();self.finalized=False
        with self.assertRaises(runtime.RuntimeUnavailable):self.call('reconcile')
        self.assertEqual(self.rows(),before);self.assertEqual(self.mutations,1)
