from tests.issue_historical_source import unregistered_disposal
"""Unwired disposal continuation: real ledgers/restore/fork; SCRIPTED engine proof."""
import copy
import json
import multiprocessing
from pathlib import Path
import shutil
from unittest.mock import patch
from collections import Counter

import test_issue_finalization as finalization_fixture
import action
from cf_workflows import recovery
from prfix import issue_disposition as disposal, runtime_controls as runtime
from prfix.core import Ledger, read_artifact


class FinalizedDisposition(finalization_fixture.IssueFinalization):
    test_fixed_inline_graph_has_literal_hold_no_input_activation_or_generic_privilege=None
    test_success_exact_reentry_checkpoint_and_future_disposition_still_hold_public_disposal=None
    test_lost_response_keeps_intent_history_and_reconciles_read_only_before_capturing=None
    test_failed_close_retains_scratch_and_writer_fence_and_owner_change_refuses=None
    test_new_writer_is_excluded_during_engine_close_and_readonly_hooks_never_mutate=None
    test_uncertain_intent_survives_authorized_restore_without_rebinding_original_marker=None
    test_success_label_cannot_replace_joined_cleanup_or_an_actual_accepted_session=None
    test_generic_helper_context_and_caller_selected_handle_inputs_refuse_before_rpc=None
    test_preadmission_bindings_needs_only_original_current_identity_and_stable_contract=None
    test_actual_execute_requires_physical_handle_journal_and_positive_original_coordinate=None
    test_authored_two_step_wire_executes_then_readonly_reentry_joins_committed_receipt=None

    def setUp(self):
        # This case constructs its own original request with six actual stages.
        # Avoid an unused five-stage outer request before that separate fixture.
        if self._testMethodName == 'test_rejected_partial_result_remains_historical_after_safe_disposition':
            return
        super().setUp();self.finalize()

    def disposition_envelope(self):
        envelope=self.envelope()
        envelope['context'].update(step_id='dispose',attempt_id='7'*32,operation_key='original-dispose')
        envelope['input']['operation']='issue_alternatives_dispose_finalized'
        envelope['caller_deadline']['scope']['context']={k:v for k,v in envelope['context'].items() if k!='execution_fingerprint'}
        return envelope

    def rpc(self,envelope):
        original=super().rpc(envelope)
        def read(descriptor,query,deadline):
            if query!={'operation':'get_current_prior_finalizer_v1'}:return original(descriptor,query,deadline)
            native=original(descriptor,{'operation':'get_current_native_handles_v1'},deadline)
            current=copy.deepcopy(native['current_run'])
            action=copy.deepcopy(current['original_action']);action.update(step_id='finalize',attempt_id='9'*32)
            native['current_run']['original_action']=action
            return {'version':1,'kind':'helper-prior-finalizer-v1','execution_authority':'none',
                'current_run':current,'finalizer_action':action,'native_handles':native}
        return read

    def dispose(self):
        envelope=self.disposition_envelope()
        with patch.object(runtime,'_rpc',side_effect=self.rpc(envelope)):
            return disposal.dispose_finalized(self.repo,self.plan,envelope['input']['payload'],envelope)

    def test_closed_private_authority_and_unregistered_public_operation(self):
        envelope=self.envelope();envelope['input']['operation']='issue_alternatives_dispose_finalized'
        # The old unregistered route is exercised on its exact whole-source factor.
        with unregistered_disposal(), self.assertRaisesRegex(ValueError,'does not permit'):
            action.handle('invoke',envelope,self.repo)
        import tempfile
        from prfix import issue_alternatives as routed
        with tempfile.TemporaryDirectory() as temporary:
            foreign = Path(temporary) / 'issue_alternatives.py'
            foreign.write_bytes(Path(routed.__file__).read_bytes() + b'# foreign\n')
            with patch.object(routed, '__file__', str(foreign)), \
                    self.assertRaisesRegex(ValueError, '^whole current Issue routing source differs$'), unregistered_disposal():
                self.fail('foreign routing source cannot become an old unregistered route')
        # The current typed route still rejects this ordinary finalizer coordinate.
        with self.assertRaisesRegex(runtime.RuntimeUnavailable,'runtime component evidence unavailable'):
            action.handle('invoke',envelope,self.repo)
        self.preserved()

    def test_success_removes_only_owned_scratch_and_reentry_rechecks_terminal_evidence(self):
        result=self.dispose();self.assertTrue(result['output']['disposed'])
        self.assertFalse(list(self.scratch.glob('*/issue.alignment.sqlite')))
        self.assertEqual(self.dispose(),result);self.assertEqual(self.mutations,1)
        terminal=read_artifact(self.repo,self.terminal)
        self.assertEqual(len(terminal['attempts']),5)
        self.assertTrue(all(read_artifact(self.repo,ref)['result'] is not None for ref in terminal['attempts']))
        self.finalized=False
        with self.assertRaises(runtime.RuntimeUnavailable):self.dispose()

    def test_uncertain_terminal_or_lost_authenticated_read_never_prepares_or_unlinks(self):
        self.finalized=False
        with self.assertRaises(runtime.RuntimeUnavailable):self.dispose()
        self.finalized=True;envelope=self.disposition_envelope()
        with patch.object(runtime,'_rpc',side_effect=OSError('lost authenticated proof')),self.assertRaisesRegex(OSError,'lost authenticated'):
            disposal.dispose_finalized(self.repo,self.plan,envelope['input']['payload'],envelope)
        with Ledger(self.repo,self.plan['logical_run'],None,read_only=True) as ledger:
            self.assertEqual(ledger.db.execute("SELECT count(*) FROM operations WHERE kind='issue_assessment_disposition'").fetchone()[0],0)
        self.preserved();self.assertEqual(self.mutations,1)

    def test_pending_intent_restores_under_append_only_authority_then_disposes_without_reminting(self):
        original=disposal.os.unlink
        def fail_owned(name,**kwargs):
            if 'dir_fd' in kwargs:raise OSError('before first unlink')
            return original(name,**kwargs)
        with patch.object(disposal.os,'unlink',side_effect=fail_owned),self.assertRaisesRegex(OSError,'first unlink'):
            self.dispose()
        self.preserved()
        with Ledger(self.repo,self.plan['logical_run'],None,read_only=True) as ledger:
            before=[tuple(row) for row in ledger.db.execute('SELECT * FROM operations ORDER BY rowid')]
            self.assertTrue(any(row[1]=='issue_assessment_disposition' and row[3]=='uncertain' for row in before))
            [marker]=ledger.db.execute("SELECT result FROM operations WHERE kind='issue_assessment_owner'").fetchall()
        original_marker=read_artifact(self.repo,marker['result'])
        backup=self.base/'pending-disposition-backup'
        recovery.backup(self.state,backup,install=self.install);recovery.verify(backup)
        shutil.rmtree(self.state);report=recovery.restore(backup,self.state,install=self.install)
        self.assertEqual(report['blocked'],[]);self.restored=True;self.preserved()
        with Ledger(self.repo,self.plan['logical_run'],None,read_only=True) as ledger:
            after=[tuple(row) for row in ledger.db.execute("SELECT * FROM operations WHERE kind!='issue_assessment_restore' ORDER BY rowid")]
            self.assertEqual(after,before)
        result=self.dispose();self.assertTrue(result['output']['disposed']);self.assertEqual(self.dispose(),result)
        self.assertEqual(read_artifact(self.repo,marker['result']),original_marker);self.assertEqual(self.mutations,1)

    def test_partial_unlink_lost_response_reconciles_absence_and_fork_writer_is_excluded(self):
        original=disposal.os.unlink;seen=[]
        def lost(name,**kwargs):
            original(name,**kwargs);seen.append(name)
            if name=='issue.alignment.sqlite':raise OSError('lost unlink acknowledgement')
        with patch.object(disposal.os,'unlink',side_effect=lost),self.assertRaisesRegex(OSError,'lost unlink'):
            self.dispose()
        self.assertIn('issue.alignment.sqlite',seen)
        context=multiprocessing.get_context('fork');queue=context.Queue()
        def writer():
            try:self.invoke('alternatives_next',key='writer-after-pending-disposal')
            except ValueError as error:queue.put(str(error))
            else:queue.put('UNEXPECTED WRITE')
        process=context.Process(target=writer);process.start();process.join(1)
        if process.is_alive():process.terminate();process.join();self.fail('writer exceeded bound')
        self.assertEqual(process.exitcode,0);self.assertIn('disposition',queue.get(timeout=.2))
        queue.close();queue.join_thread()
        result=self.dispose();self.assertTrue(result['output']['disposed']);self.assertEqual(self.dispose(),result)
        self.assertEqual(self.mutations,1)

    def test_owner_change_after_prepared_intent_preserves_all_remaining_original_files(self):
        envelope=self.disposition_envelope();rpc=self.rpc(envelope);count=Counter()
        def changed(descriptor,query,deadline):
            value=rpc(descriptor,query,deadline);count['reads']+=1
            if count['reads']>1:value['current_run']['native_plan_identity']='8'*64
            return value
        with patch.object(runtime,'_rpc',side_effect=changed),self.assertRaises(runtime.RuntimeUnavailable):
            disposal.dispose_finalized(self.repo,self.plan,envelope['input']['payload'],envelope)
        with Ledger(self.repo,self.plan['logical_run'],None,read_only=True) as ledger:
            [row]=ledger.db.execute("SELECT state FROM operations WHERE kind='issue_assessment_disposition'").fetchall()
            self.assertEqual(row['state'],'uncertain')
        self.preserved();self.assertEqual(self.mutations,1)

    def test_prior_reader_never_closes_and_rechecks_before_each_unlink(self):
        envelope=self.disposition_envelope();rpc=self.rpc(envelope);events=[]
        unlink=disposal.os.unlink
        def read(descriptor,query,deadline):
            self.assertEqual(query,{'operation':'get_current_prior_finalizer_v1'})
            events.append('audit')
            return rpc(descriptor,query,deadline)
        def remove(name,**kwargs):
            if 'dir_fd' in kwargs:
                self.assertEqual(events[-1],'audit')
                events.append('unlink:'+name)
            return unlink(name,**kwargs)
        with patch.object(runtime,'_rpc',side_effect=read),patch.object(disposal.os,'unlink',side_effect=remove):
            self.assertTrue(disposal.dispose_finalized(self.repo,self.plan,envelope['input']['payload'],envelope)['output']['disposed'])
        self.assertGreaterEqual(events.count('audit'),4)
        self.assertTrue(any(event.startswith('unlink:') for event in events))
        self.assertEqual(self.mutations,1)

    def test_unknown_ordinary_receipt_refuses_before_disposition_intent_or_unlink(self):
        with Ledger(self.repo,self.plan['logical_run'],None) as ledger:
            with ledger.transaction():
                ledger.db.execute("UPDATE operations SET state='uncertain' WHERE kind='issue_assessment_finalization'")
        with patch.object(disposal.os,'unlink',side_effect=AssertionError('no unlink')),self.assertRaises(runtime.RuntimeUnavailable):
            self.dispose()
        with Ledger(self.repo,self.plan['logical_run'],None,read_only=True) as ledger:
            self.assertFalse(ledger.db.execute("SELECT 1 FROM operations WHERE kind='issue_assessment_disposition'").fetchone())
        self.preserved();self.assertEqual(self.mutations,1)

    def test_rejected_partial_result_remains_historical_after_safe_disposition(self):
        # A separate original public request admits a genuine failed helper
        # result before the bounded retry; no assessment rows are fabricated.
        case=FinalizedDisposition('test_closed_private_authority_and_unregistered_public_operation')
        original_drive=case.drive
        def partial_then_original():
            step=case.invoke('alternatives_next')['result']['output'];case.native+=1
            accepted=case.invoke('alternatives_accept',claim=step['claim'],status='succeeded',
                agent='agent_'+format(6,'032x'),report={'stage':'inventory','result':'{}'})
            case.assertTrue(accepted['result']['output']['accepted'])
            return original_drive()
        case.drive=partial_then_original
        original_rpc=case.rpc
        def six_handles(envelope):
            rpc=original_rpc(envelope)
            def read(*args):
                value=rpc(*args)
                native=value['native_handles'] if value.get('kind')=='helper-prior-finalizer-v1' else value
                if native.get('kind')=='helper-native-handles-v1':
                    handle=copy.deepcopy(native['handles'][-1])
                    handle.update(run_id=format(206,'032x'),attempt_id=format(106,'032x'),
                        message_owner_attempt_id=format(106,'032x'),agent='agent_'+format(6,'032x'))
                    handle['messages'][0]['message_id']=format(306,'032x');native['handles'].append(handle)
                return value
            return read
        case.rpc=six_handles
        try:
            case.setUp()
            terminal=read_artifact(case.repo,case.terminal)
            rows=[read_artifact(case.repo,ref) for ref in terminal['attempts']]
            self.assertEqual(len(rows),6);self.assertTrue(any(row['state']=='superseded' for row in rows))
            self.assertTrue(case.dispose()['output']['disposed'])
            self.assertEqual([read_artifact(case.repo,ref) for ref in terminal['attempts']],rows)
        finally:case.doCleanups()
