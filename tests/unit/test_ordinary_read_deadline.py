"""Real finite subprocess/fanout bounds; no provider/network/native execution."""
from concurrent.futures import ThreadPoolExecutor
import contextvars
import copy
import errno
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import dk_pr_fix
from prfix import capture
import test_parallel_capture as parallel


class OriginalReadDeadline(unittest.TestCase):
    def test_unscoped_original_command_still_runs_and_preserves_filesystem_effect(self):
        with tempfile.TemporaryDirectory(prefix='ordinary-read-unscoped-') as temp:
            marker=Path(temp)/'spawned'
            argv=[sys.executable,'-c',f'from pathlib import Path;Path({str(marker)!r}).touch()']
            self.assertIsNone(capture._READ_END.get())
            capture.run(temp,argv,timeout=1)
            self.assertTrue(marker.exists())

    def test_slow_child_and_descendant_terminate_and_export_same_original_end(self):
        self._assert_slow_child_and_descendant_terminate()

    def test_descendant_status_disappearance_still_verifies_termination(self):
        self._assert_descendant_status_error(ProcessLookupError(errno.ESRCH,'descendant disappeared'))

    def test_descendant_status_unrelated_errors_propagate(self):
        error=PermissionError(errno.EACCES,'descendant status denied')
        with self.assertRaises(PermissionError) as raised:
            self._assert_descendant_status_error(error)
        self.assertIs(raised.exception,error)

    def _assert_descendant_status_error(self,error):
        read_text=Path.read_text;observed=[]
        def read(path,*args,**kwargs):
            if path.name=='stat' and path.parent.parent==Path('/proc'):
                observed.append(path);raise error
            return read_text(path,*args,**kwargs)
        with patch.object(Path,'read_text',read):
            self._assert_slow_child_and_descendant_terminate()
        self.assertEqual(len(observed),1)

    def _assert_slow_child_and_descendant_terminate(self):
        children=[];start_process=capture.subprocess.Popen
        def start(*args,**kwargs):
            child=start_process(*args,**kwargs);children.append(child);return child
        with tempfile.TemporaryDirectory(prefix='ordinary-read-owned-') as temp:
            record=Path(temp)/'child.json';late=Path(temp)/'late'
            code='import json,os,subprocess,sys,time;from pathlib import Path;child=subprocess.Popen([sys.executable,"-c",'+repr('import time;from pathlib import Path;time.sleep(2);Path('+repr(str(late))+').touch()')+']);Path(sys.argv[1]).write_text(json.dumps({"leader":os.getpid(),"descendant":child.pid,"end":os.environ["CF_WORKFLOWS_COMMAND_DEADLINE_NS"]}));time.sleep(10)'
            end=time.monotonic()+.35;began=time.monotonic()
            with patch.object(capture.subprocess,'Popen',side_effect=start):
                with self.assertRaises(TimeoutError),capture._read_deadline(end):
                    capture.run(temp,[sys.executable,'-c',code,str(record)],timeout=60,export_deadline=True)
            self.assertLess(time.monotonic()-began,1.5)
            data=json.loads(record.read_bytes());self.assertEqual(int(data['end']),int(end*1_000_000_000))
            self.assertEqual(len(children),1);self.assertIsNotNone(children[0].returncode)
            with self.assertRaises(ChildProcessError):os.waitpid(data['leader'],os.WNOHANG)
            # The parent process is reaped; its group descendant is terminated
            # (a transient init-owned zombie is not a runnable process).
            status=Path('/proc')/str(data['descendant'])/'stat'
            # SIGKILL delivery is asynchronous. Observe exit inside the same
            # original 1.5-second assertion bound without renewing the end.
            while True:
                try:state=status.read_text().split(') ',1)[1][0]
                except OSError as exc:
                    if exc.errno not in (errno.ENOENT,errno.ESRCH):raise
                    break
                if state=='Z':break
                remaining=began+1.5-time.monotonic()
                self.assertGreater(remaining,0,'owned descendant did not exit: '+state)
                time.sleep(min(.001,remaining))
            self.assertLess(time.monotonic()-began,1.5)
            self.assertFalse(late.exists())

    def test_four_real_transport_branch_commands_inherit_one_end_and_all_join(self):
        barrier=threading.Barrier(4,timeout=1);children=[];ends=[];lock=threading.Lock();start_process=capture.subprocess.Popen
        def start(*args,**kwargs):
            child=start_process(*args,**kwargs)
            with lock:children.append(child);ends.append(kwargs['env']['CF_WORKFLOWS_COMMAND_DEADLINE_NS'])
            return child
        with tempfile.TemporaryDirectory(prefix='ordinary-read-fanout-') as temp:
            port=capture.GitHub(temp)
            def request(method,path,payload=None):
                if path==parallel.ROUTE:return copy.deepcopy(parallel.METADATA)
                if path=='user':return {'id':1,'login':'owner'}
                barrier.wait()
                capture.run(temp,[sys.executable,'-c','import time;time.sleep(10)'],timeout=60,export_deadline=True)
                raise AssertionError('slow branch returned')
            end=time.monotonic()+.4;started=time.monotonic()
            with patch.object(port,'request',side_effect=request),patch.object(capture.subprocess,'Popen',side_effect=start):
                with self.assertRaises(TimeoutError),capture._read_deadline(end):port.capture(parallel.PR)
            self.assertLess(time.monotonic()-started,1.5)
            self.assertEqual(len(children),4);self.assertEqual(set(ends),{str(int(end*1_000_000_000))})
            self.assertIsNone(port.last_capture);self.assertIsNone(capture._READ_END.get())
            for child in children:
                self.assertIsNotNone(child.returncode)
                with self.assertRaises(ChildProcessError):os.waitpid(child.pid,os.WNOHANG)

    def test_concurrent_scopes_and_foreign_context_do_not_share_or_extend_ends(self):
        barrier=threading.Barrier(2,timeout=1)
        with tempfile.TemporaryDirectory(prefix='ordinary-read-separate-') as temp:
            def owned(delta):
                end=time.monotonic()+delta
                with capture._read_deadline(end):
                    barrier.wait()
                    raw=capture.run(temp,[sys.executable,'-c','import os;print(os.environ["CF_WORKFLOWS_COMMAND_DEADLINE_NS"])'],export_deadline=True)
                    self.assertEqual(int(raw),int(end*1_000_000_000))
                    self.assertIsNone(contextvars.Context().run(capture._READ_END.get))
                    return end
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures=[pool.submit(owned,delta) for delta in (.5,.8)]
                ends=[f.result(timeout=2) for f in futures]
            self.assertNotEqual(*ends);self.assertIsNone(capture._READ_END.get())
