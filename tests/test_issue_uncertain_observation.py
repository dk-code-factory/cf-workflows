"""Fixture-only cut retries: real SQLite writes, no engine authority or work."""
from contextlib import contextmanager
from pathlib import Path
import hashlib
import json
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from cf_workflows import admission
from tests import issue_uncertain_absent_runtime as fixed

TABLES=('runs','attempts','action_attempts','workers','messages','invocations','native_handle_scopes','native_handle_workers')

class UncertainObservation(unittest.TestCase):
    def source(self,mode):
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup)
        workspace=Path(temporary.name);parent=workspace/'.agent-workflow';parent.mkdir()
        path=parent/'state.db';connection=sqlite3.connect(path);self.addCleanup(connection.close)
        connection.execute('PRAGMA journal_mode='+mode);connection.execute('PRAGMA wal_autocheckpoint=0')
        for table in TABLES:
            connection.execute('CREATE TABLE '+table+'(observation INTEGER)')
            connection.execute('INSERT INTO '+table+' VALUES(1)')
        connection.commit()
        return workspace,path,connection

    def versions(self,path):
        return {suffix:(p.stat().st_dev,p.stat().st_ino,p.stat().st_mode,p.stat().st_size,
            p.stat().st_mtime_ns,p.stat().st_ctime_ns,hashlib.sha256(p.read_bytes()).hexdigest())
            for suffix in ('','-wal','-shm') if (p:=Path(str(path)+suffix)).exists()}

    def change(self,connection):
        for table in TABLES:connection.execute('UPDATE '+table+' SET observation=2')
        connection.commit()

    def stable_after_exit_injury(self,mode):
        workspace,path,writer=self.source(mode);real=fixed.store_observer._read_store;cuts=[];after_write=[]
        @contextmanager
        def injury(original):
            with real(original) as pair:
                cuts.append(pair[0].execute('SELECT observation FROM runs').fetchone()[0])
                yield pair
                if len(cuts)==1:
                    # ACTUAL source write after the original consumer queries,
                    # before real _absence_copy's unchanged() EXIT proof.
                    self.change(writer);after_write.append(self.versions(path))
        connect=sqlite3.connect;seen=[]
        def private_only(name,*args,**kwargs):
            self.assertNotIn(str(workspace),str(name));seen.append(str(name))
            return connect(name,*args,**kwargs)
        end=time.monotonic()+2
        with patch.object(fixed.store_observer,'_read_store',side_effect=injury),\
             patch.object(fixed.store_observer.sqlite3,'connect',side_effect=private_only):
            rows=fixed.engine(workspace,end)
        self.assertEqual(cuts,[1,2]);self.assertEqual(len(seen),2)
        self.assertEqual(rows,{table:[{'observation':2}] for table in TABLES})
        self.assertEqual(self.versions(path),after_write[0])
        self.assertLess(time.monotonic(),end)

    def test_real_committed_wal_exit_change_discards_all_first_rows(self):
        self.stable_after_exit_injury('WAL')

    def test_real_database_exit_change_discards_all_first_rows(self):
        self.stable_after_exit_injury('DELETE')

    def test_actual_exit_injury_expired_original_end_never_requeries(self):
        workspace,path,writer=self.source('WAL');real=fixed.store_observer._read_store;cuts=[];clock=[100.0]
        @contextmanager
        def injury(original):
            with real(original) as pair:
                cuts.append(pair[0].execute('SELECT observation FROM runs').fetchone()[0])
                yield pair
                self.change(writer);clock[0]=102.0
        with patch.object(fixed.store_observer,'_read_store',side_effect=injury),\
             patch.object(fixed.time,'monotonic',side_effect=lambda:clock[0]),\
             patch.object(fixed.time,'sleep',side_effect=AssertionError('expired end must not sleep')),\
             self.assertRaisesRegex(admission.AdmissionError,'source changed'):
            fixed.engine(workspace,101.0)
        self.assertEqual(cuts,[1])
        with patch.object(fixed,'observed_store',side_effect=AssertionError('already expired must not copy')),\
             patch.object(fixed.time,'monotonic',return_value=102.0),\
             self.assertRaisesRegex(TimeoutError,'same original observer end'):
            fixed.engine(workspace,101.0)

    def test_foreign_or_non_cut_exit_refusals_are_never_retried(self):
        workspace,path,writer=self.source('WAL');real=fixed.store_observer._read_store
        for error in (admission.AdmissionError('foreign_owner','disposition discovery source changed'),
                      admission.AdmissionError('issue_assessment','foreign physical owner'),
                      admission.AdmissionError('issue_assessment','disposition discovery requires regular unlinked source files'),
                      OSError('actual query injury')):
            calls=[]
            @contextmanager
            def refusal(original):
                with real(original) as pair:
                    calls.append(1);yield pair;raise error
            with self.subTest(error=str(error)),patch.object(fixed.store_observer,'_read_store',side_effect=refusal),\
                 self.assertRaises(type(error)) as caught:
                fixed.engine(workspace,time.monotonic()+2)
            self.assertIs(caught.exception,error);self.assertEqual(calls,[1])

    def test_no_original_end_refuses_actual_cut_change_without_retry(self):
        workspace,path,writer=self.source('WAL');real=fixed.store_observer._read_store;calls=[]
        @contextmanager
        def injury(original):
            with real(original) as pair:
                calls.append(1);yield pair;self.change(writer)
        with patch.object(fixed.store_observer,'_read_store',side_effect=injury),\
             self.assertRaisesRegex(admission.AdmissionError,'source changed'):
            fixed.engine(workspace)
        self.assertEqual(calls,[1])

    def test_stable_actual_query_and_context_exit_past_same_end_never_returns_rows(self):
        workspace,path,writer=self.source('WAL');real=fixed.store_observer._read_store
        before=self.versions(path);clock=[100.0];queries=[];completed=[]
        @contextmanager
        def stable_but_late(original):
            with real(original) as pair:
                pair[0].set_trace_callback(queries.append)
                yield pair
            # Both real copied SQLite query and the production source byte/
            # version EXIT proof completed successfully. Only fixture clock
            # scheduling advances; no source mutation or new allowance.
            completed.append(True);clock[0]=100.002
        with patch.object(fixed.store_observer,'_read_store',side_effect=stable_but_late),\
             patch.object(fixed.time,'monotonic',side_effect=lambda:clock[0]),\
             patch.object(fixed.time,'sleep',side_effect=AssertionError('stable late cut must not retry')),\
             self.assertRaisesRegex(TimeoutError,'same original observer end'):
            fixed.engine(workspace,100.001)
        self.assertEqual(completed,[True])
        self.assertEqual(queries,['SELECT * FROM '+table for table in TABLES])
        self.assertEqual(self.versions(path),before)
