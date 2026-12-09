"""Tests that require the real agent-workflow engine."""
from test_ordinary_process_mechanism import *
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import dk_pr_fix
from prfix import capture,ordinary_process as process
from test_ordinary_process_boundary import OrdinaryProcessSource
import test_ordinary_process_mechanism as _offline

class OrdinaryGuardianMechanism(unittest.TestCase):
    def setUp(self):
        raw=os.environ.get('CF_PLAN_ENGINE')
        if not raw:self.skipTest('explicit frozen guardian/CLI artifact prerequisite')
        self.engine=Path(raw).resolve(strict=True);self.guardian=self.engine.parent/'guardians/linux-amd64'
        self.assets=json.loads((FIXTURE/'guardian.json').read_bytes())
        self.assertEqual(hashlib.sha256(self.engine.read_bytes()).hexdigest(),self.assets['engine_sha256'])
        self.assertEqual(hashlib.sha256(self.guardian.read_bytes()).hexdigest(),self.assets['guardian_sha256'])
        self.assertEqual(self.guardian.stat().st_mode&0o777,self.assets['guardian_mode'])
        self.assertEqual(self.guardian.stat().st_size,self.assets['guardian_size'])
        self.temp=tempfile.TemporaryDirectory(prefix='ordinary-guardian-owned-');self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);(self.root/'prfix').mkdir()
        shutil.copyfile(FIXTURE/'worker.py',self.root/'ordinary_child.py')
        self.patch=patch.object(process,'_GUARDIAN',self.guardian);self.patch.start();self.addCleanup(self.patch.stop)
        self.record=self.root/'record.json';self.descendant=self.root/'descendant'
        self.original_file=capture.__file__

    def packet(self,mode):return {'mode':mode,'record':str(self.record),'descendant_record':str(self.descendant)}

    def run_worker(self,packet,seconds=.15):
        with patch.object(capture,'__file__',str(self.root/'prfix/capture.py')):
            return capture._run_original_helper(self.root,'invoke',json.dumps(packet).encode(),time.monotonic()+seconds)

    def absent(self,pid):self.assertFalse((Path('/proc')/str(pid)).exists(),'owned guardian did not reap PID '+str(pid))

    def test_fixed_actual_child_original_bindings_and_pinned_guardian(self):
        f=OrdinaryProcessSource();envelope=f.envelope(phase='bindings')
        # No SQL/provider capability is asserted: this is the unchanged authored
        # bindings response through the actual fixed fresh child body.
        with patch.dict(os.environ,CF_WORKFLOWS_STATE=''):
            value=process.invoke('invoke',envelope,root=self.root)
        self.assertEqual(value['phase'],'bindings');self.assertIn('bindings',value['capabilities'])
        self.assertEqual(value['bindings']['execution_fingerprint'],'f'*64)

    def test_real_wal_retry_stops_before_lock_release_and_inherits_no_sqlite_descriptor(self):
        path=self.root/'original.sqlite';db=sqlite3.connect(path,isolation_level=None);self.addCleanup(db.close)
        db.execute('PRAGMA journal_mode=WAL');db.execute('CREATE TABLE original(value)');db.execute('INSERT INTO original VALUES(1)')
        lock_code='import fcntl,sys,time;f=open(sys.argv[1],"r+b");fcntl.lockf(f,fcntl.LOCK_EX|fcntl.LOCK_NB,128,0);print("locked",flush=True);time.sleep(3)'
        lock=subprocess.Popen([sys.executable,'-I','-B','-c',lock_code,str(path)+'-shm'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            self.assertEqual(lock.stdout.readline(),'locked\n');packet=self.packet('wal');packet['database']=str(path);began=time.monotonic()
            with self.assertRaises(TimeoutError):self.run_worker(packet,.15)
            elapsed=time.monotonic()-began;self.assertLess(elapsed,.8);self.assertIsNone(lock.poll())
            record=json.loads(self.record.read_bytes());self.assertEqual(record['inherited_database_descriptors'],[])
            self.absent(record['worker']);self.absent(record['guardian'])
        finally:
            lock.kill();lock.wait(timeout=2);lock.stdout.close();lock.stderr.close()
        self.assertEqual(db.execute('SELECT value FROM original').fetchall(),[(1,)])

    def test_nested_sessions_cleanup_on_deadline_success_and_unrelated_inverse(self):
        unrelated=subprocess.Popen([sys.executable,'-I','-B','-c','import time;time.sleep(10)'])
        try:
            for mode in ('nested','nested-exit'):
                self.record.unlink(missing_ok=True);self.descendant.unlink(missing_ok=True)
                if mode=='nested':
                    with self.assertRaises(TimeoutError):self.run_worker(self.packet(mode),.2)
                else:self.assertEqual(json.loads(self.run_worker(self.packet(mode),1)),{'ok':True})
                record=json.loads(self.record.read_bytes())
                for name in ('worker','guardian','descendant'):self.absent(record[name])
                self.assertIsNone(unrelated.poll())
        finally:unrelated.kill();unrelated.wait(timeout=2)

    def test_commit_then_deadline_retains_actual_durable_effect_uncertainty(self):
        path=self.root/'commit.sqlite'
        with sqlite3.connect(path) as db:db.execute('CREATE TABLE original(value)')
        packet=self.packet('commit');packet['database']=str(path)
        with self.assertRaises(TimeoutError):self.run_worker(packet,.2)
        with sqlite3.connect(path) as db:self.assertEqual(db.execute('SELECT value FROM original').fetchall(),[(2,)])
        record=json.loads(self.record.read_bytes());self.absent(record['worker']);self.absent(record['guardian'])

    def test_nonzero_stdout_and_overflow_fail_with_all_owned_processes_joined(self):
        with self.assertRaises(capture.CommandFailed) as caught:self.run_worker(self.packet('nonzero'),1)
        self.assertEqual(caught.exception.code,7);self.assertEqual(caught.exception.stdout,b'exact\x00stdout')
        with self.assertRaisesRegex(ValueError,'output exceeds'):self.run_worker(self.packet('overflow'),1)

    def test_parent_loss_closes_lifetime_and_actual_subreaper_reaps_detached_session(self):
        # Isolated component process owns all these children. Restore the prior
        # subreaper setting; no connection or process is abandoned on failure.
        libc=ctypes.CDLL(None,use_errno=True);prior=ctypes.c_int()
        self.assertEqual(libc.prctl(37,ctypes.byref(prior),0,0,0),0)
        self.assertEqual(libc.prctl(36,1,0,0,0),0)
        packet=self.packet('parent-loss');spec=self.root/'packet.json';spec.write_text(json.dumps(packet))
        parent=subprocess.Popen([sys.executable,'-I','-B',str(FIXTURE/'parent.py'),str(Path(self.original_file).parent.parent),str(self.guardian),str(self.root),str(spec)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
        guardian=None
        try:
            end=time.monotonic()+1.5
            while not self.record.exists():
                if parent.poll() is not None:raise AssertionError(parent.stderr.read().decode())
                self.assertLess(time.monotonic(),end);time.sleep(.005)
            record=json.loads(self.record.read_bytes());guardian=record['guardian']
            parent.kill();parent.wait(timeout=2)
            end=time.monotonic()+2
            while True:
                pid,status=os.waitpid(guardian,os.WNOHANG)
                if pid:break
                self.assertLess(time.monotonic(),end);time.sleep(.005)
            guardian=None
            for name in ('worker','guardian','descendant'):self.absent(record[name])
        finally:
            if parent.poll() is None:parent.kill();parent.wait(timeout=2)
            parent.stdout.close();parent.stderr.close()
            if guardian is not None:
                # Parent loss already requests guardian-owned cleanup. Join it;
                # never kill the guardian before its owned descendants stop.
                os.waitpid(guardian,0)
            self.assertEqual(libc.prctl(36,prior.value,0,0,0),0)
