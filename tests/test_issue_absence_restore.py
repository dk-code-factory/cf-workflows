"""Real SQLite/files/restore; native audit is SCRIPTED, never engine credit."""
import copy
import inspect
import os
from pathlib import Path
import shutil
from unittest.mock import patch

from test_issue_disposition import FinalizedDisposition
from cf_workflows import issue_assessment_recovery as host, recovery
from prfix import issue_disposition as disposal, issue_restore as codec, runtime_controls as runtime
from prfix.core import Ledger, read_artifact


class AbsenceRestore(FinalizedDisposition):
    test_closed_private_authority_and_unregistered_public_operation=None
    test_owner_change_after_prepared_intent_preserves_all_remaining_original_files=None
    test_partial_unlink_lost_response_reconciles_absence_and_fork_writer_is_excluded=None
    test_pending_intent_restores_under_append_only_authority_then_disposes_without_reminting=None
    test_prior_reader_never_closes_and_rechecks_before_each_unlink=None
    test_rejected_partial_result_remains_historical_after_safe_disposition=None
    test_success_removes_only_owned_scratch_and_reentry_rechecks_terminal_evidence=None
    test_uncertain_terminal_or_lost_authenticated_read_never_prepares_or_unlinks=None
    test_unknown_ordinary_receipt_refuses_before_disposition_intent_or_unlink=None

    def rows(self):
        with Ledger(self.repo,self.plan['logical_run'],None,read_only=True) as ledger:
            return [dict(row) for row in ledger.db.execute('SELECT * FROM operations ORDER BY rowid')]

    def call(self,phase,checkpoint=None):
        envelope=self.disposition_envelope();envelope['phase']=phase
        envelope['caller_deadline']['scope']['phase']=phase
        if checkpoint is not None:envelope['checkpoint']={'result':checkpoint}
        with patch.object(runtime,'_rpc',side_effect=self.rpc(envelope)):
            return disposal.handle(self.repo,self.plan,envelope['input']['payload'],envelope)

    def restore(self,name):
        backup=self.base/name
        recovery.backup(self.state,backup,install=self.install);recovery.verify(backup)
        shutil.rmtree(self.state)
        report=recovery.restore(backup,self.state,install=self.install)
        self.assertEqual(report['blocked'],[])
        return backup

    def pending_unlink(self):
        original=disposal.os.unlink;seen=[]
        def lose(name,**kwargs):
            result=original(name,**kwargs);seen.append(name)
            if name=='issue.alignment.sqlite':raise OSError('actual DB unlink acknowledgement lost')
            return result
        with patch.object(disposal.os,'unlink',side_effect=lose),self.assertRaisesRegex(OSError,'acknowledgement'):
            self.call('execute')
        self.assertIn('issue.alignment.sqlite',seen)
        [directory]=list(self.scratch.iterdir());self.assertEqual(list(directory.iterdir()),[])

    def test_completed_restore_preserves_originals_and_rechecks_actual_authenticated_absence(self):
        result=self.call('execute')['result'];before=self.rows()
        artifacts={p.name:p.read_bytes() for p in (self.scratch.parent/'artifacts').iterdir()}
        # Keep the deleted original inode alive while comparing both restored
        # parents. Without this reference the filesystem may reuse its number.
        original_parent=os.open(self.scratch,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            held=os.fstat(original_parent)
            self.assertTrue(os.path.samestat(held,self.scratch.stat()))
            parent=(held.st_dev,held.st_ino)
            for name in ('first-completed-backup','second-completed-backup'):
                self.restore(name)
                self.assertNotEqual((self.scratch.stat().st_dev,self.scratch.stat().st_ino),parent)
                self.assertEqual([r for r in self.rows() if r['kind']!=codec.ABSENCE_KIND],before)
                self.assertTrue(all((self.scratch.parent/'artifacts'/n).read_bytes()==raw for n,raw in artifacts.items()))
                with patch.object(disposal.os,'unlink',side_effect=AssertionError('no repeated unlink')):
                    observed=self.call('reconcile')
                    self.assertEqual((observed['outcome'],observed['result']),('completed',result))
                    self.assertTrue(self.call('validate_checkpoint',result)['valid'])
        finally:
            os.close(original_parent)
        self.assertEqual(len([r for r in self.rows() if r['kind']==codec.ABSENCE_KIND]),2)
        self.assertEqual(self.mutations,1)
        self.finalized=False
        with self.assertRaises(runtime.RuntimeUnavailable):self.call('reconcile')

    def test_pending_empty_restore_keeps_unknown_original_intent_without_resend(self):
        self.pending_unlink();before=self.rows()
        for name in ('first-pending-backup','second-pending-backup'):
            self.restore(name)
            self.assertEqual([r for r in self.rows() if r['kind']!=codec.ABSENCE_KIND],before)
            with patch.object(disposal.os,'unlink',side_effect=AssertionError('unknown never resends')):
                result=self.call('reconcile');self.assertEqual(result['outcome'],'unknown')
                self.assertNotIn('result',result);self.assertFalse(self.call('validate_checkpoint',{'disposed':True})['valid'])
            [directory]=list(self.scratch.iterdir());self.assertEqual(list(directory.iterdir()),[])
        with self.assertRaisesRegex(ValueError,'finalization'):
            self.invoke('alternatives_next',key='writer-after-empty-restore')
        self.assertEqual(self.mutations,1)
        self.assertTrue(all(r['state']=='uncertain' for r in self.rows() if r['kind'] in
            ('issue_assessment_disposition','issue_alternatives_dispose_finalized')))

    def test_missing_completed_parent_refuses_backup_before_publication(self):
        self.call('execute');before=self.rows()
        self.assertEqual(list(self.scratch.iterdir()),[])
        self.scratch.rmdir()
        backup=self.base/'missing-parent-backup'
        with self.assertRaisesRegex(recovery.RecoveryError,'invalid retained issue disposition absence'):
            recovery.backup(self.state,backup,install=self.install)
        self.assertFalse(backup.exists())
        self.assertEqual(self.rows(),before)
        self.assertFalse(self.scratch.exists())

    def test_live_foreign_parent_and_unbound_empty_directory_cannot_be_backed_up(self):
        self.call('execute');saved=self.base/'original-parent';self.scratch.rename(saved)
        self.scratch.mkdir(mode=0o700)
        with self.assertRaisesRegex(recovery.RecoveryError,'physical absence'):
            recovery.backup(self.state,self.base/'foreign-parent',install=self.install)
        self.scratch.rmdir();saved.rename(self.scratch)
        (self.scratch/('f'*64)).mkdir(mode=0o700)
        with self.assertRaisesRegex(recovery.RecoveryError,'lacks its original record'):
            recovery.backup(self.state,self.base/'unbound-empty',install=self.install)

    def test_missing_committed_receipt_or_wrong_canonical_state_never_grants_restore_authority(self):
        self.call('execute')
        with Ledger(self.repo,self.plan['logical_run'],None) as ledger:
            with ledger.transaction():
                ledger.db.execute("DELETE FROM operations WHERE kind='issue_alternatives_finalize'")
        with self.assertRaisesRegex(recovery.RecoveryError,'finalization receipt missing'):
            recovery.backup(self.state,self.base/'missing-final-receipt',install=self.install)
        self.assertFalse(any(r['kind']==codec.ABSENCE_KIND for r in self.rows()))

    def test_closed_absence_chain_rejects_foreign_state_owner_geometry_and_forks(self):
        self.call('execute');self.restore('chain-source')
        namespace=self.scratch.parent;key=next(r['input'] for r in self.rows() if r['kind']=='issue_assessment_disposition')
        bound=host.disposition_binding(namespace,key,recovery._issue_plan,recovery._issue_identity)
        rows=[r for r in self.rows() if r['kind']==codec.ABSENCE_KIND];self.assertEqual(len(rows),1)
        original=read_artifact(self.repo,rows[0]['result'])
        for change in (lambda p:p.update(version=True),lambda p:p.update(namespace='/foreign'),
                       lambda p:p.update(owner='artifacts/'+'0'*64+'.json'),lambda p:p.update(directory=[0,0,0,0o700]),
                       lambda p:p.update(disposition_state='uncertain'),lambda p:p.update(run_sha256='0'*64),
                       lambda p:p.update(previous=rows[0]['result'])):
            value=copy.deepcopy(original);change(value);row={**rows[0],'id':codec.absence_operation(key,value),'input':codec.digest(value)}
            read=lambda ref:value if ref==row['result'] else read_artifact(self.repo,ref)
            with self.assertRaises(ValueError):
                codec.absence_chain([row],owner=bound['owner'],marker=bound['marker'],marker_reference=bound['marker_reference'],
                    namespace=bound['original']['issue']['namespace'],binding=bound['disposition'],read=read)
        with self.assertRaisesRegex(ValueError,'128|bounded'):
            codec.absence_chain(rows*129,owner=bound['owner'],marker=bound['marker'],marker_reference=bound['marker_reference'],
                namespace=bound['original']['issue']['namespace'],binding=bound['disposition'],read=lambda ref:read_artifact(self.repo,ref))
        fork=copy.deepcopy(original);fork['parent'][1]+=1
        ref='artifacts/'+codec.digest(fork)+'.json'
        row={**rows[0],'id':codec.absence_operation(key,fork),'input':codec.digest(fork),'result':ref}
        with self.assertRaisesRegex(ValueError,'forks'):
            codec.absence_chain([*rows,row],owner=bound['owner'],marker=bound['marker'],marker_reference=bound['marker_reference'],
                namespace=bound['original']['issue']['namespace'],binding=bound['disposition'],
                read=lambda path:fork if path==ref else read_artifact(self.repo,path))

    def test_restored_proof_never_supplies_an_expired_original_caller_end(self):
        self.call('execute');self.restore('expired-source');before=self.rows()
        envelope=self.disposition_envelope();envelope['phase']='reconcile'
        envelope['caller_deadline']['scope']['phase']='reconcile';envelope['caller_deadline']['end_ns']=1
        with patch.object(runtime,'_rpc',side_effect=AssertionError('no expired RPC')),\
             patch.object(disposal.os,'unlink',side_effect=AssertionError('no expired unlink')),\
             self.assertRaises(ValueError):
            disposal.handle(self.repo,self.plan,envelope['input']['payload'],envelope)
        self.assertEqual(self.rows(),before)

    def test_restore_failure_before_absence_row_commit_publishes_no_partial_authority(self):
        self.call('execute');backup=self.base/'restore-injury'
        recovery.backup(self.state,backup,install=self.install);recovery.verify(backup)
        shutil.rmtree(self.state);original=host.sqlite3.connect;injured=[]
        def fail(path,*args,**kwargs):
            if str(path).endswith('?mode=rw') and not injured and any(frame.function=='_restore_absences' for frame in inspect.stack()):
                injured.append(str(path))
                connection=original(path,*args,**kwargs)
                try:
                    connection.execute('BEGIN IMMEDIATE')
                    changed=connection.execute("UPDATE operations SET input=? WHERE kind='issue_alternatives_dispose_finalized'",('0'*64,))
                    self.assertEqual(changed.rowcount,1)
                    connection.commit()
                finally:connection.close()
            return original(path,*args,**kwargs)
        with patch.object(host.sqlite3,'connect',side_effect=fail),self.assertRaisesRegex(ValueError,'journal changed'):
            recovery.restore(backup,self.state,install=self.install)
        self.assertEqual(len(injured),1)
        self.assertFalse(self.scratch.parent.exists())
        recovery.verify(backup)
