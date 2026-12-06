"""Real post-rmdir rollback and suite restore; native ports are SCRIPTED only."""
import copy
import inspect
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import sqlite3
from unittest.mock import patch

from test_issue_absence_restore import AbsenceRestore
from cf_workflows import issue_assessment_recovery as host, recovery
from prfix import core, issue_alternatives as issue, issue_disposition as disposal, issue_restore as codec, runtime_controls as runtime
from prfix.core import Ledger, read_artifact


class UnknownAbsentRestore(AbsenceRestore):
    test_completed_restore_preserves_originals_and_rechecks_actual_authenticated_absence=None
    test_pending_empty_restore_keeps_unknown_original_intent_without_resend=None
    test_missing_completed_parent_refuses_backup_before_publication=None
    test_live_foreign_parent_and_unbound_empty_directory_cannot_be_backed_up=None
    test_missing_committed_receipt_or_wrong_canonical_state_never_grants_restore_authority=None
    test_closed_absence_chain_rejects_foreign_state_owner_geometry_and_forks=None
    test_restored_proof_never_supplies_an_expired_original_caller_end=None
    test_restore_failure_before_absence_row_commit_publishes_no_partial_authority=None

    def rollback_after_rmdir(self):
        original_rmdir=disposal.os.rmdir;original_wait=core._issue_wait;removed=[];checked=[]
        def remove(name,**kwargs):
            result=original_rmdir(name,**kwargs)
            if 'dir_fd' in kwargs:removed.append(name)
            return result
        def remaining(limit):
            if removed:
                # SCRIPTED scheduling at the real transaction's post-body
                # cancellation check. Real SQL updates and filesystem removals
                # occurred; rollback is performed by the original Ledger.
                checked.append(limit)
                raise TimeoutError('post-rmdir transaction boundary expired')
            return original_wait(limit)
        with patch.object(disposal.os,'rmdir',side_effect=remove),patch.object(core,'_issue_wait',side_effect=remaining),\
             self.assertRaisesRegex(TimeoutError,'post-rmdir transaction boundary'):
            self.call('execute')
        self.assertEqual(len(removed),1);self.assertEqual(checked,[15])
        self.assertFalse(list(self.scratch.iterdir()))
        rows=self.rows();pair=[r for r in rows if r['kind'] in ('issue_assessment_disposition','issue_alternatives_dispose_finalized')]
        self.assertEqual(len(pair),2);self.assertEqual({r['state'] for r in pair},{'uncertain'})
        self.assertEqual(len({r['result'] for r in pair}),1)
        return rows

    def unknown(self):
        with patch.object(disposal,'dispose_finalized',side_effect=AssertionError('unknown cannot execute again')),\
             patch.object(disposal.os,'unlink',side_effect=AssertionError('unknown cannot unlink again')),\
             patch.object(disposal.os,'rmdir',side_effect=AssertionError('unknown cannot rmdir again')):
            observed=self.call('reconcile');self.assertEqual(observed['outcome'],'unknown');self.assertNotIn('result',observed)
            self.assertFalse(self.call('validate_checkpoint',{'disposed':True})['valid'])

    def test_post_rmdir_rollback_twice_suite_restore_stays_unknown_and_preserves_history(self):
        before=self.rollback_after_rmdir()
        artifacts={p.name:p.read_bytes() for p in (self.scratch.parent/'artifacts').iterdir()}
        # Holding the deleted parent prevents legitimate inode-number reuse
        # from masquerading as reuse of the original physical directory.
        original_parent_fd=os.open(self.scratch,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            held=os.fstat(original_parent_fd)
            self.assertTrue(os.path.samestat(held,self.scratch.stat()))
            original_parent=(held.st_dev,held.st_ino)
            for number in (1,2):
                self.restore('unknown-absent-backup-'+str(number))
                self.assertFalse(list(self.scratch.iterdir()))
                self.assertNotEqual((self.scratch.stat().st_dev,self.scratch.stat().st_ino),original_parent)
                rows=self.rows();self.assertEqual([r for r in rows if r['kind']!=codec.ABSENCE_KIND],before)
                self.assertTrue(all((self.scratch.parent/'artifacts'/n).read_bytes()==raw for n,raw in artifacts.items()))
                proofs=[read_artifact(self.repo,r['result']) for r in rows if r['kind']==codec.ABSENCE_KIND]
                self.assertEqual(len(proofs),number)
                self.assertTrue(all(p['version']==2 and p['kind']==codec.UNKNOWN_ABSENCE_PROOF and
                    p['geometry']=='uncertain-absent' and p['directory'] is None and
                    p['disposition_state']=='uncertain' and p['disposition_result'] is None for p in proofs))
                self.unknown()
        finally:
            os.close(original_parent_fd)
        with patch.object(issue,'_scratch',side_effect=AssertionError('writer cannot recreate scratch')),\
             self.assertRaisesRegex(ValueError,'finalization'):
            self.invoke('alternatives_next',key='writer-after-unknown-absent-restore')
        self.assertFalse(list(self.scratch.iterdir()));self.assertEqual(self.mutations,1)
        self.finalized=False
        with self.assertRaises(runtime.RuntimeUnavailable):self.call('reconcile')

    def test_closed_v2_manifest_and_linear_chain_never_infer_completion(self):
        self.rollback_after_rmdir();self.restore('unknown-v2-codec')
        key=next(r['input'] for r in self.rows() if r['kind']=='issue_assessment_disposition')
        bound=host.disposition_binding(self.scratch.parent,key,recovery._issue_plan,recovery._issue_identity)
        rows=[r for r in self.rows() if r['kind']==codec.ABSENCE_KIND];original=read_artifact(self.repo,rows[0]['result'])
        def decode(value,*,manifest=None,history=None):
            row={**rows[0],'id':codec.absence_operation(key,value),'input':codec.digest(value)}
            def read(ref):
                if ref==row['result']:return value
                if manifest is not None and ref==value['backup']:return manifest
                return read_artifact(self.repo,ref)
            return codec.absence_chain(history or [row],owner=bound['owner'],marker=bound['marker'],
                marker_reference=bound['marker_reference'],namespace=bound['original']['issue']['namespace'],
                binding=bound['disposition'],read=read)
        self.assertEqual(decode(original)[1],original)
        for invalid in (None,[],True):
            with self.assertRaises(ValueError):
                codec.absence_chain(rows,owner=bound['owner'],marker=bound['marker'],
                    marker_reference=bound['marker_reference'],namespace=bound['original']['issue']['namespace'],
                    binding=bound['disposition'],read=lambda ref:invalid if ref==rows[0]['result'] else read_artifact(self.repo,ref))
        for change in (lambda p:p.update(version=True),lambda p:p.update(version=1),lambda p:p.update(version=3),
                       lambda p:p.update(geometry='complete'),lambda p:p.update(kind=codec.ABSENCE_PROOF),
                       lambda p:p.update(directory=[0,0,0,0o700]),lambda p:p.update(disposition_state='complete'),
                       lambda p:p.update(disposition_result=p['disposition_intent']),lambda p:p.update(extra=True),
                       lambda p:p.update(namespace='/foreign'),lambda p:p.update(previous=rows[0]['result'])):
            value=copy.deepcopy(original);change(value)
            with self.assertRaises(ValueError):decode(value)
        manifest=read_artifact(self.repo,original['backup']);prefix='mounted/'+bound['owner']['provenance']['workspace_digest']+'/'
        for group in ('files','stores','directories'):
            for suffix in ('','/unexpected'):
                wrong=copy.deepcopy(manifest);wrong[group][prefix+bound['marker']['path']+suffix]=0o700
                with self.assertRaises(ValueError):decode(original,manifest=wrong)
        with self.assertRaisesRegex(ValueError,'bounded'):decode(original,history=rows*129)
        wrong=copy.deepcopy(original);wrong['parent'][1]+=1
        ref='artifacts/'+codec.digest(wrong)+'.json';fork={**rows[0],'id':codec.absence_operation(key,wrong),'input':codec.digest(wrong),'result':ref}
        with self.assertRaisesRegex(ValueError,'forks'):
            codec.absence_chain([*rows,fork],owner=bound['owner'],marker=bound['marker'],marker_reference=bound['marker_reference'],
                namespace=bound['original']['issue']['namespace'],binding=bound['disposition'],
                read=lambda path:wrong if path==ref else read_artifact(self.repo,path))
        with Ledger(self.repo,self.plan['logical_run'],None,read_only=True) as ledger,\
             self.assertRaises(ValueError):
            disposal._absent(self.repo,ledger,bound['owner'],bound['marker']['owner'],bound['marker_reference'],bound['marker'])

    def test_unknown_absence_preserves_parent_and_intent_refusals_before_backup_publication(self):
        self.rollback_after_rmdir();before=self.rows();parent=self.scratch;key=next(r['input'] for r in before if r['kind']=='issue_assessment_disposition')
        def refuses(name):
            target=self.base/name
            with self.assertRaises(recovery.RecoveryError):recovery.backup(self.state,target,install=self.install)
            self.assertFalse(target.exists())
        saved=self.base/'held-original-parent';parent.rename(saved)
        refuses('missing-unknown-parent');parent.mkdir(mode=0o700)
        refuses('foreign-unknown-parent');parent.rmdir();saved.rename(parent)
        (parent/key).symlink_to(self.base/'missing-key')
        refuses('unknown-symlink');(parent/key).unlink()
        (parent/key).mkdir(mode=0o700);(parent/key/'unexpected').write_bytes(b'remnant')
        refuses('unknown-nonempty');(parent/key/'unexpected').unlink();(parent/key).rmdir()
        self.assertEqual(self.rows(),before)
        with Ledger(self.repo,self.plan['logical_run'],None) as ledger,ledger.transaction():
            ledger.db.execute("DELETE FROM operations WHERE kind='issue_alternatives_finalize'")
        refuses('unknown-missing-finalization-receipt')
        self.assertFalse(any(r['kind']==codec.ABSENCE_KIND for r in self.rows()))

    def test_private_owner_and_disposition_reads_see_committed_wal_without_source_sqlite(self):
        namespace=self.scratch.parent;connect=sqlite3.connect;seen=[]
        with Ledger(self.repo,self.plan['logical_run'],None) as ledger:
            # Keep a real connection open before disposal. Its actual TXA
            # uncertain pair commits only into WAL; TXB then really rolls back.
            ledger.db.execute('PRAGMA wal_autocheckpoint=0')
            runs=namespace/'runs';[database]=list(runs.glob('*.sqlite'));main_before=database.read_bytes()
            rows=self.rollback_after_rmdir();key=next(r['input'] for r in rows if r['kind']=='issue_assessment_disposition')
            self.assertEqual(database.read_bytes(),main_before)
            before={p.name:(p.stat().st_mode,p.read_bytes()) for p in runs.iterdir()}
            self.assertTrue(any(n.endswith('-wal') and raw for n,(_,raw) in before.items()))
            def private(path,*args,**kwargs):
                self.assertNotIn(str(namespace),str(path));seen.append(path)
                return connect(path,*args,**kwargs)
            with patch.object(host.sqlite3,'connect',side_effect=private):
                self.assertEqual(host.audit_absences(namespace,recovery._issue_plan,recovery._issue_identity),{key})
            self.assertGreaterEqual(len(seen),3)
            self.assertEqual({p.name:(p.stat().st_mode,p.read_bytes()) for p in runs.iterdir()},before)

    def test_unknown_restore_journal_injury_never_publishes_and_expired_reentry_never_sends(self):
        self.rollback_after_rmdir();backup=self.base/'unknown-stage-injury'
        recovery.backup(self.state,backup,install=self.install);recovery.verify(backup)
        shutil.rmtree(self.state);connect=host.sqlite3.connect;injured=[]
        def changed(path,*args,**kwargs):
            if str(path).endswith('?mode=rw') and not injured and any(f.function=='_restore_absences' for f in inspect.stack()):
                injured.append(path);db=connect(path,*args,**kwargs)
                try:
                    change=db.execute("UPDATE operations SET input=? WHERE kind='issue_alternatives_dispose_finalized'",('0'*64,))
                    self.assertEqual(change.rowcount,1);db.commit()
                finally:db.close()
            return connect(path,*args,**kwargs)
        with patch.object(host.sqlite3,'connect',side_effect=changed),self.assertRaisesRegex(ValueError,'journal changed'):
            recovery.restore(backup,self.state,install=self.install)
        self.assertEqual(len(injured),1);self.assertFalse(self.scratch.parent.exists());recovery.verify(backup)
        recovery.restore(backup,self.state,install=self.install)
        before=self.rows();envelope=self.disposition_envelope();envelope['phase']='reconcile'
        envelope['caller_deadline']['scope']['phase']='reconcile';envelope['caller_deadline']['end_ns']=1
        with patch.object(runtime,'_rpc',side_effect=AssertionError('expired cannot send RPC')),self.assertRaises(ValueError):
            disposal.handle(self.repo,self.plan,envelope['input']['payload'],envelope)
        self.assertEqual(self.rows(),before);self.assertFalse(list(self.scratch.iterdir()))

    def test_owner_and_disposition_must_share_exact_journal_and_db_wal_cut(self):
        self.rollback_after_rmdir();before=self.rows();key=next(r['input'] for r in before if r['kind']=='issue_assessment_disposition')
        read_store=host._read_store;observed=[]
        @contextmanager
        def change_between(path):
            with read_store(path) as value:yield value
            observed.append(path)
            if len(observed)==1:
                # A real independent SQLite writer changes another canonical
                # table while the disposition journal itself stays identical.
                with Ledger(self.repo,self.plan['logical_run'],None) as ledger,ledger.transaction():
                    ledger.db.execute('INSERT INTO groups VALUES(?,?,?)',('parallel-cut','source-only-injury',0))
        with patch.object(host,'_read_store',side_effect=change_between),self.assertRaisesRegex(ValueError,'cuts differ'):
            host.physical_absence(self.scratch.parent,key,recovery._issue_plan,recovery._issue_identity)
        self.assertEqual(len(observed),2);self.assertEqual(self.rows(),before)
        self.assertFalse(list(self.scratch.iterdir()))

    def test_v1_pending_predecessor_keeps_own_geometry_before_v2_absence(self):
        self.pending_unlink();before=self.rows();self.restore('mixed-v1-empty')
        [directory]=list(self.scratch.iterdir());directory.rmdir()
        # Real external removal of an already-empty owned directory is retained
        # as UNKNOWN; no successful-disposal or engine-effect claim is made.
        self.restore('mixed-v2-absent');rows=self.rows()
        self.assertEqual([r for r in rows if r['kind']!=codec.ABSENCE_KIND],before)
        proofs=[read_artifact(self.repo,r['result']) for r in rows if r['kind']==codec.ABSENCE_KIND]
        self.assertEqual([p['version'] for p in proofs],[1,2])
        self.assertIsNotNone(proofs[0]['directory']);self.assertIsNone(proofs[1]['directory'])
        self.assertNotIn('geometry',proofs[0]);self.assertEqual(proofs[1]['geometry'],'uncertain-absent')
        self.unknown();self.assertEqual(self.mutations,1);self.assertFalse(list(self.scratch.iterdir()))

    def test_byte_equal_canonical_replacement_between_owner_and_disposition_refuses(self):
        self.rollback_after_rmdir();before=self.rows();key=next(r['input'] for r in before if r['kind']=='issue_assessment_disposition')
        read_store=host._read_store;observed=[]
        @contextmanager
        def replace_between(path):
            with read_store(path) as value:yield value
            observed.append(path)
            if len(observed)==1:
                original=Path(path);saved=self.base/'original-canonical.sqlite';raw=original.read_bytes()
                original.rename(saved);original.write_bytes(raw);original.chmod(0o600)
                self.assertEqual(original.read_bytes(),saved.read_bytes())
                self.assertNotEqual(original.stat().st_ino,saved.stat().st_ino)
        with patch.object(host,'_read_store',side_effect=replace_between),self.assertRaisesRegex(ValueError,'cuts differ'):
            host.physical_absence(self.scratch.parent,key,recovery._issue_plan,recovery._issue_identity)
        self.assertEqual(len(observed),2);self.assertEqual(self.rows(),before)
