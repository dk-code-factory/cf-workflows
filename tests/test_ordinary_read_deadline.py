"""Real finite subprocess/fanout bounds; no provider/network/native execution."""
from concurrent.futures import ThreadPoolExecutor
import contextvars
import copy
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
    def test_expired_refuses_before_spawn_nested_min_and_exception_reset(self):
        with tempfile.TemporaryDirectory(prefix='ordinary-read-end-') as temp:
            marker=Path(temp)/'spawned'
            argv=[sys.executable,'-c',f'from pathlib import Path;Path({str(marker)!r}).touch()']
            with self.assertRaises(TimeoutError),patch.object(capture.subprocess,'Popen',side_effect=AssertionError('expired scope spawned')):
                with capture._read_deadline(time.monotonic()-1):capture.run(temp,argv)
            self.assertFalse(marker.exists())
            end=time.monotonic()+.5
            with capture._read_deadline(end):
                with capture._read_deadline(end+10):self.assertEqual(capture._READ_END.get(),end)
                with self.assertRaises(TimeoutError),patch.object(capture.subprocess,'Popen',side_effect=AssertionError('expired command spawned')):
                    with patch.object(capture.time,'monotonic',return_value=end+.01):capture.run(temp,argv)
                self.assertEqual(capture._READ_END.get(),end)
                with self.assertRaises(ValueError):
                    with capture._read_deadline(end):raise ValueError('body')
                self.assertEqual(capture._READ_END.get(),end)
            self.assertIsNone(capture._READ_END.get())
            capture.run(temp,argv,timeout=1);self.assertTrue(marker.exists())
            for end in (True,float('inf'),float('nan'),'future'):
                with self.subTest(end=end),self.assertRaises(ValueError):
                    with capture._read_deadline(end):pass

    def test_slow_child_and_descendant_terminate_and_export_same_original_end(self):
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
            if status.exists():self.assertEqual(status.read_text().split(') ',1)[1][0],'Z')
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
