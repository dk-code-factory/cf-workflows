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

    def dispose(self,value):
        path=value.short_tmp;before=os.fstat(value.short_tmp_fd)
        named=path.lstat()
        self.assertEqual((before.st_dev,before.st_ino),(named.st_dev,named.st_ino))
        self.assertEqual(named.st_uid,os.getuid());self.assertEqual(stat.S_IMODE(named.st_mode),0o700)
        for name in ('proof.db-wal','proof.db-shm','proof.db','aw-task-state-4294967295/rpc.sock'):
            target=path/name
            if target.exists():target.unlink()
        task=path/'aw-task-state-4294967295'
        if task.exists():task.rmdir()
        os.close(value.short_tmp_fd);path.rmdir()

    def test_real_projected_long_parent_refuses_but_private_allocator_keeps_107_socket_and_sqlite(self):
        with tempfile.TemporaryDirectory(prefix='ci52-control-',dir=Path(__file__).resolve().parents[3])as name:
            projected=Path(name)/('nested-piece-'+ 'x'*60);projected.mkdir()
            old=self.value()
            with patch.dict(os.environ,{'TMPDIR':str(projected)}):
                with self.assertRaises(AssertionError):FeedbackBoundary.configure_short_tmp(old)
            self.assertGreater(old.receipt['short_tmp']['max_task_state_socket_bytes'],107)
            self.dispose(old)
            new=self.value()
            with patch.dict(os.environ,{'TMPDIR':str(projected)}):
                new.configure_short_tmp()
                self.assertEqual(os.environ['TMPDIR'],str(projected))
            self.addCleanup(self.dispose,new)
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

    def test_actual_private_constructor_dispatches_once_to_real_allocator_after_scripted_admission(self):
        calls=[]
        def parent(value,case,name='success',host='codex'):
            calls.append(('parent',name,host));value.case=case;value.receipt={};value.environment={}
            value.configure_short_tmp();self.addCleanup(self.dispose,value)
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
