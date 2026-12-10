"""Real socket/SQLite allocator checks; constructor engine/image/parent ports are SCRIPTED."""
import os
from pathlib import Path
import socket
import sqlite3
import stat
import tempfile
import unittest
from unittest.mock import patch

from tests import current_ci_5522_component as component
from tests import current_ci_5522_owned_wait as wait
from tests.installed_feedback_component import FeedbackBoundary


class ShortCarrier(unittest.TestCase):
    def value(self):
        value=wait.CurrentCIWaitBoundary.__new__(wait.CurrentCIWaitBoundary)
        value.case=self;value.receipt={};value.environment={}
        return value

    def allocate(self,value,allocator):
        self.addCleanup(self.dispose,value)
        return allocator(value)

    def dispose(self,value):
        if not hasattr(value,'short_tmp_fd'):return
        path=value.short_tmp;before=os.fstat(value.short_tmp_fd)
        try:
            named=path.lstat()
            self.assertEqual((before.st_dev,before.st_ino),(named.st_dev,named.st_ino))
            self.assertEqual(named.st_uid,os.getuid());self.assertEqual(stat.S_IMODE(named.st_mode),0o700)
            for name in ('proof.db-wal','proof.db-shm','proof.db','aw-task-state-4294967295/rpc.sock'):
                target=path/name
                if target.exists():target.unlink()
            task=path/'aw-task-state-4294967295'
            if task.exists():task.rmdir()
            path.rmdir()
        finally:
            os.close(value.short_tmp_fd);del value.short_tmp_fd

    def test_real_projected_long_parent_refuses_but_private_allocator_keeps_107_socket_and_sqlite(self):
        with tempfile.TemporaryDirectory(prefix='ci52-control-',dir=Path(__file__).resolve().parents[3])as name:
            projected=Path(name)/('nested-piece-'+ 'x'*60);projected.mkdir()
            old=self.value()
            try:
                with patch.dict(os.environ,{'TMPDIR':str(projected)}):
                    with self.assertRaises(AssertionError):self.allocate(old,FeedbackBoundary.configure_short_tmp)
                self.assertGreater(old.receipt['short_tmp']['max_task_state_socket_bytes'],107)
            finally:self.dispose(old)
            new=self.value()
            with patch.dict(os.environ,{'TMPDIR':str(projected)}):
                self.allocate(new,wait.CurrentCIWaitBoundary.configure_short_tmp)
                self.assertEqual(os.environ['TMPDIR'],str(projected))
            self.assertEqual(new.short_tmp.parent,Path(wait.__file__).resolve().parents[2])
            self.assertLessEqual(new.receipt['short_tmp']['max_task_state_socket_bytes'],107)
            self.assertEqual(new.environment['TMPDIR'],str(new.short_tmp))
            task=new.short_tmp/'aw-task-state-4294967295';task.mkdir()
            with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)as channel:
                channel.bind(str(task/'rpc.sock'));channel.listen()
            db=sqlite3.connect(new.short_tmp/'proof.db')
            try:
                db.execute('PRAGMA journal_mode=WAL');db.execute('CREATE TABLE proof(value TEXT)')
                db.execute('INSERT INTO proof VALUES(?)',('actual-owned-write',));db.commit()
                self.assertEqual(db.execute('SELECT value FROM proof').fetchall(),[('actual-owned-write',)])
            finally:db.close()
            with (new.short_tmp/'proof.db').open('rb')as stream:os.fsync(stream.fileno())

    def test_previous_or_absent_tmpdir_is_restored_after_original_allocator_error(self):
        value=self.value();parent=str(Path(wait.__file__).resolve().parents[2]);seen=[]
        sentinel=RuntimeError('SCRIPTED inherited allocator refusal')
        def refuse(_value):seen.append(os.environ.get('TMPDIR'));raise sentinel
        for previous in ('/SCRIPTED-projected',None):
            with self.subTest(previous=previous),patch.dict(os.environ,{},clear=False):
                if previous is None:os.environ.pop('TMPDIR',None)
                else:os.environ['TMPDIR']=previous
                with patch.object(FeedbackBoundary,'configure_short_tmp',refuse):
                    with self.assertRaises(RuntimeError)as caught:value.configure_short_tmp()
                self.assertIs(caught.exception,sentinel)
                self.assertEqual(os.environ.get('TMPDIR'),previous)
        self.assertEqual(seen,[parent,parent])
        allocated=self.value();released=[]
        class AllocationFailure(ShortCarrier):
            def runTest(inner):
                allocated.case=inner
                with patch.object(inner,'assertLessEqual',side_effect=AssertionError('SCRIPTED post-allocation bound failure')):
                    inner.allocate(allocated,wait.CurrentCIWaitBoundary.configure_short_tmp)
            def dispose(inner,value):
                released.append((value.short_tmp,value.short_tmp_fd))
                super().dispose(value)
        previous=os.environ.get('TMPDIR');result=unittest.TestResult();AllocationFailure().run(result)
        self.assertEqual(len(result.failures),1);self.assertEqual(result.errors,[])
        self.assertIn('SCRIPTED post-allocation bound failure',result.failures[0][1])
        self.assertEqual(os.environ.get('TMPDIR'),previous);self.assertEqual(len(released),1)
        path,descriptor=released[0];self.assertFalse(path.exists())
        with self.assertRaises(OSError):os.fstat(descriptor)

    def test_actual_private_constructor_dispatches_once_to_real_allocator_after_scripted_admission(self):
        calls=[]
        def parent(value,case,name='success',host='codex'):
            calls.append(('parent',name,host));value.case=case;value.receipt={};value.environment={}
            self.allocate(value,wait.CurrentCIWaitBoundary.configure_short_tmp)
        engine=component.engine_binding();image=component.binding()
        with patch.dict(os.environ,{'TMPDIR':'/SCRIPTED-generic-runner-projected'}), \
                patch.object(component,'current_engine',side_effect=lambda:(calls.append('artifact-admission')or engine)), \
                patch.object(component,'current_receipt',return_value=image), \
                patch.object(component.CIRuntimeBoundary,'__init__',parent):
            value=wait.CurrentCIWaitBoundary(self,'success')
            self.assertEqual(os.environ['TMPDIR'],'/SCRIPTED-generic-runner-projected')
        self.assertEqual(calls,['artifact-admission',('parent','success','codex')])
        self.assertLessEqual(value.receipt['short_tmp']['max_task_state_socket_bytes'],107)
        self.assertEqual(value.environment['TMPDIR'],str(value.short_tmp))
        self.assertEqual(value.receipt['current_engine_component'],engine)
        self.assertIs(wait.CurrentCIWaitBoundary.execute,component.CurrentCIRuntimeBoundary.execute)
