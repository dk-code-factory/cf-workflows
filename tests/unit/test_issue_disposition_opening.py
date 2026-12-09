"""Real owned ledgers and transactions; engine handle replies are SCRIPTED.

These controls grant no engine/runtime disposal credit.
"""
import copy
import os
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

import test_issue_disposition as original_fixture
from prfix import issue_disposition as disposal, issue_prior_finalizer as prior
from prfix import runtime_controls as runtime
from prfix.core import Ledger


class OpeningAudit(unittest.TestCase):
    def setUp(self):
        self.case=original_fixture.FinalizedDisposition('test_closed_private_authority_and_unregistered_public_operation')
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.unlink=disposal.os.unlink

    def run_dispose(self,injury=None):
        case=self.case;envelope=case.disposition_envelope();rpc=case.rpc(envelope);calls=[]
        def read(descriptor,query,deadline):
            calls.append(query)
            value=rpc(descriptor,query,deadline)
            if injury is not None:injury(len(calls),value)
            return value
        with patch.object(runtime,'_rpc',side_effect=read):
            result=disposal.dispose_finalized(case.repo,case.plan,envelope['input']['payload'],envelope)
        return result,calls

    def db_path(self):
        with Ledger(self.case.repo,self.case.plan['logical_run'],None,read_only=True) as ledger:
            return Path(ledger.db.execute('PRAGMA database_list').fetchone()[2])

    def refuse_effect(self,name,**kwargs):
        if 'dir_fd' in kwargs:raise AssertionError('no owned unlink')
        return self.unlink(name,**kwargs)

    def pending(self):
        with Ledger(self.case.repo,self.case.plan['logical_run'],None,read_only=True) as ledger:
            rows=ledger.db.execute("SELECT kind,state FROM operations WHERE kind IN (?,?) ORDER BY kind",
                (disposal._OPERATION,'issue_assessment_disposition')).fetchall()
            self.assertEqual([tuple(row) for row in rows],
                [('issue_alternatives_dispose_finalized','uncertain'),('issue_assessment_disposition','uncertain')])

    def test_rollback_only_real_writer_acquires_between_a_and_b_and_original_fence_rejects(self):
        events=[];transactions=[];opened=[];original=disposal.Ledger
        def ledger(*args,**kwargs):
            value=original(*args,**kwargs);opened.append(value);return value
        def contender(number,value):
            transactions.append(opened[0].db.in_transaction)
            if number!=2:return
            # This is the actual writer operation, not a synthetic lock label.
            with self.assertRaisesRegex(ValueError,'disposition'):
                self.case.invoke('alternatives_next',key='writer-between-original-a-and-b')
            # Independent real BEGIN confirms the opening engine read owns no
            # application write transaction. No checkpoint/source is changed.
            with sqlite3.connect(self.db_path(),isolation_level=None,timeout=0) as db:
                db.execute('BEGIN IMMEDIATE')
                self.assertEqual(db.execute("SELECT state FROM operations WHERE kind='issue_assessment_disposition'").fetchone(),('uncertain',))
                db.rollback();events.append('actual BEGIN/ROLLBACK')
        with patch.object(disposal,'Ledger',side_effect=ledger):
            result,calls=self.run_dispose(contender)
        self.assertTrue(result['output']['disposed']);self.assertEqual(len(calls),5)
        self.assertEqual(events,['actual BEGIN/ROLLBACK']);self.assertEqual(self.case.mutations,1)
        self.assertEqual(transactions,[True,False,True,True,True])

    def test_committed_writer_during_opening_read_invalidates_before_any_unlink(self):
        path=self.db_path()
        with sqlite3.connect(path) as db:db.execute('CREATE TABLE scripted_commit_probe(value INTEGER)')
        def committed(number,value):
            if number==2:
                with sqlite3.connect(path) as db:db.execute('INSERT INTO scripted_commit_probe VALUES(1)')
        with patch.object(disposal.os,'unlink',side_effect=self.refuse_effect),self.assertRaises(runtime.RuntimeUnavailable):
            self.run_dispose(committed)
        self.pending();self.case.preserved()

    def test_named_db_replacement_refuses_before_any_unlink(self):
        path=self.db_path();saved=path.with_name(path.name+'.held-original')
        def replaced(number,value):
            if number==2:
                os.rename(path,saved)
                # Foreign complete bytes/mode cannot replace the held inode.
                path.write_bytes(saved.read_bytes());path.chmod(0o600)
        try:
            with patch.object(disposal.os,'unlink',side_effect=self.refuse_effect),self.assertRaises(runtime.RuntimeUnavailable):
                self.run_dispose(replaced)
        finally:
            if saved.exists():os.replace(saved,path)
        self.pending();self.case.preserved()

    def test_same_connection_write_during_opening_read_also_invalidates(self):
        path=self.db_path()
        with sqlite3.connect(path) as db:db.execute('CREATE TABLE scripted_commit_probe(value INTEGER)')
        original=disposal.Ledger;opened=[]
        def ledger(*args,**kwargs):
            value=original(*args,**kwargs);opened.append(value);return value
        def changed(number,value):
            if number==2:opened[0].db.execute('INSERT INTO scripted_commit_probe VALUES(1)')
        with patch.object(disposal,'Ledger',side_effect=ledger),patch.object(disposal.os,'unlink',side_effect=self.refuse_effect),self.assertRaises(runtime.RuntimeUnavailable):
            self.run_dispose(changed)
        self.pending();self.case.preserved()

    def test_commit_between_unlocked_revision_and_begin_is_rechecked_inside_b(self):
        path=self.db_path()
        with sqlite3.connect(path) as db:db.execute('CREATE TABLE scripted_commit_probe(value INTEGER)')
        original=Ledger.transaction;count=[];opening=[];committed=[]
        from contextlib import contextmanager
        @contextmanager
        def transaction(ledger):
            count.append(ledger)
            # Arm this boundary only after the opening RPC. The real commit
            # occurs after observed()'s unlocked revision check, before BEGIN.
            if opening and not committed:
                with sqlite3.connect(path) as db:db.execute('INSERT INTO scripted_commit_probe VALUES(1)')
                committed.append(True)
            with original(ledger) as value:yield value
        with patch.object(Ledger,'transaction',transaction),patch.object(disposal.os,'unlink',side_effect=self.refuse_effect),self.assertRaises(runtime.RuntimeUnavailable):
            self.run_dispose(lambda number,value:opening.append(True) if number==2 else None)
        self.assertEqual(committed,[True]);self.assertEqual(len(count),2);self.pending();self.case.preserved()

    def test_connection_retarget_during_opening_read_refuses_before_effects(self):
        original=disposal.Ledger;opened=[];connections=[]
        def ledger(*args,**kwargs):
            value=original(*args,**kwargs);opened.append(value);connections.append(value.db);return value
        def changed(number,value):
            if number==2:opened[0].db=sqlite3.connect(':memory:',isolation_level=None)
        try:
            with patch.object(disposal,'Ledger',side_effect=ledger),patch.object(disposal.os,'unlink',side_effect=self.refuse_effect),self.assertRaises(runtime.RuntimeUnavailable):
                self.run_dispose(changed)
        finally:
            for connection in connections:connection.close()
        self.pending();self.case.preserved()

    def test_owner_retarget_after_opening_read_refuses_under_original_b(self):
        binding=prior._binding;calls=[]
        def bound(*args):
            owner,reference=binding(*args);calls.append(owner)
            if len(calls)==3:
                owner=copy.deepcopy(owner);owner['plan']='8'*64
            return owner,reference
        with patch.object(prior,'_binding',side_effect=bound),patch.object(disposal.os,'unlink',side_effect=self.refuse_effect),self.assertRaises(runtime.RuntimeUnavailable):
            self.run_dispose()
        self.assertEqual(len(calls),3);self.pending();self.case.preserved()

    def failed_read(self,number):
        def lost(index,value):
            if index==number:raise OSError('SCRIPTED original fresh RPC loss '+str(number))
        with self.assertRaisesRegex(OSError,'original fresh RPC loss'):
            self.run_dispose(lost)
        self.pending();self.assertEqual(self.case.mutations,1)

    def test_before_unlink_failed_fresh_rpc_preserves_original_files_and_unknown_pair(self):
        self.failed_read(3);self.case.preserved()

    def test_before_rmdir_failed_fresh_rpc_preserves_partial_unlink_and_unknown_pair(self):
        self.failed_read(4)
        self.assertFalse(list(self.case.scratch.glob('*/issue.alignment.sqlite')))
        self.assertTrue(list(self.case.scratch.iterdir()))

    def test_after_rmdir_failed_final_rpc_rolls_back_complete_pair_without_recreating_key(self):
        self.failed_read(5)
        self.assertEqual(list(self.case.scratch.iterdir()),[])
