"""Direct fixture-only deadline handoff, no product or runtime clock change."""
import fcntl
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
import dk_pr_fix
from tests.test_ci_grant_fixture import FIXTURE, stub

COMMAND=['api','--hostname','github.com','--method','GET','user']


class DirectDeadline(unittest.TestCase):
    def setUp(self):
        storage=tempfile.TemporaryDirectory();self.addCleanup(storage.cleanup)
        self.root=Path(storage.name);self.root.chmod(0o700)
        self.descriptor=self.root/'scenario.json';self.descriptor.write_bytes((FIXTURE/'ci-success-v1.descriptor.json').read_bytes());self.descriptor.chmod(0o444)
        self.log=self.root/'gh.jsonl';self.log.write_bytes(b'');self.log.chmod(0o600)

    def execute(self,end=None):
        return stub.execute(COMMAND,b'',descriptor=self.descriptor,manifests=FIXTURE,log=self.log,command_deadline_ns=end)

    def test_two_actual_direct_writers_wait_same_end_and_keep_all_authenticated_rows(self):
        fd=os.open(self.log,os.O_RDWR);fcntl.flock(fd,fcntl.LOCK_EX)
        barrier=threading.Barrier(3,timeout=1);answers=[];errors=[];end=str(time.monotonic_ns()+500000000)
        def writer():
            try:barrier.wait();answers.append(self.execute(end))
            except BaseException as error:errors.append(error)
        threads=[threading.Thread(target=writer) for _ in range(2)]
        try:
            for t in threads:t.start()
            barrier.wait();time.sleep(.02);self.assertEqual(answers,[])
            fcntl.flock(fd,fcntl.LOCK_UN)
            for t in threads:t.join(1);self.assertFalse(t.is_alive())
        finally:os.close(fd)
        self.assertEqual(errors,[]);self.assertEqual(len(answers),2);self.assertEqual(answers[0],answers[1])
        rows=[stub.decode(r) for r in self.log.read_bytes().splitlines()]
        self.assertEqual(len(rows),2);self.assertTrue(all(r['accepted'] and r['case']=='ci-success-v1' for r in rows))
        self.assertEqual(rows[0],rows[1]);self.assertEqual(stub.journal_end(end),int(end))

    def test_explicit_finite_end_refuses_typed_foreign_expired_and_default_stays_original(self):
        for value in (False,True,0,1.0,'','x','-1',str(time.monotonic_ns()-1),str(time.monotonic_ns()+61000000000)):
            with self.subTest(value=value),self.assertRaises(stub.Refused):self.execute(value)
            self.assertEqual(self.log.read_bytes(),b'')
        fd=os.open(self.log,os.O_RDWR);fcntl.flock(fd,fcntl.LOCK_EX)
        try:
            with self.assertRaisesRegex(stub.Refused,'contended journal requires original command deadline'):self.execute()
            end=str(time.monotonic_ns()+20000000)
            with self.assertRaises(stub.Refused):self.execute(end)
            self.assertLess(int(end),time.monotonic_ns());self.assertEqual(self.log.read_bytes(),b'')
        finally:os.close(fd)
        self.assertTrue(self.execute())
        self.assertEqual(len(self.log.read_bytes().splitlines()),1)


if __name__=='__main__':unittest.main()
