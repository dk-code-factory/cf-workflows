"""Finite real thread/subprocess capture scheduling; no network or engine."""
from concurrent.futures import ThreadPoolExecutor as RealPool
from copy import deepcopy
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
import dk_pr_fix
from prfix import capture

PR = capture.identity('https://github.com/owner/repo/pull/17')
METADATA = {'html_url':PR['url'], 'number':17, 'state':'open', 'merged':False,
    'draft':False, 'updated_at':'fixed',
    'head':{'sha':'a'*40,'ref':'head','repo':{'id':1,'full_name':'owner/repo'}},
    'base':{'sha':'b'*40,'ref':'main','repo':{'id':1,'full_name':'owner/repo'}}}
ROUTE='repos/owner/repo/pulls/17'


def thread_result(nodes=(),total=0,next_page=False,cursor=None):
    return {'data':{'repository':{'pullRequest':{'reviewThreads':{
        'nodes':list(nodes),'totalCount':total,'pageInfo':{
        'hasNextPage':next_page,'endCursor':cursor}}}}}}


class ParallelCapture(unittest.TestCase):
    def test_same_real_four_branch_barrier_requires_overlap_and_preserves_exact_seven_calls(self):
        barrier=threading.Barrier(4,timeout=1);lock=threading.Lock();calls=[]
        class Port(capture.GitHub):
            def request(self,method,path,payload=None):
                with lock:calls.append((method,path,deepcopy(payload)))
                if path==ROUTE:return deepcopy(METADATA)
                if path=='user':return {'id':1,'login':'owner'}
                barrier.wait()
                return thread_result() if path=='graphql' else []
        port=Port(Path('.'));result=port.capture(PR)
        self.assertEqual(result,{'metadata':METADATA,'viewer':{'id':1,'login':'owner'},
            'comments':[],'reviews':[],'inline':[],'threads':[]})
        self.assertIs(port.last_capture,result);self.assertEqual(len(calls),7)
        self.assertEqual(calls[:2],[('GET',ROUTE,None),('GET','user',None)])
        self.assertEqual(calls[-1],('GET',ROUTE,None))
        self.assertEqual({(m,p) for m,p,_ in calls[2:-1]},{
            ('GET','repos/owner/repo/issues/17/comments?per_page=100&page=1'),
            ('GET',ROUTE+'/reviews?per_page=100&page=1'),
            ('GET',ROUTE+'/comments?per_page=100&page=1'),('POST','graphql')})
        query,=[payload for _,path,payload in calls if path=='graphql']
        self.assertEqual(query['variables'],{'owner':'owner','name':'repo','number':17,'cursor':None})

    def test_actual_pagination_chains_keep_complete_typed_results_and_query_cursor(self):
        calls=[];lock=threading.Lock();barrier=threading.Barrier(4,timeout=1)
        comments=[{'id':i} for i in range(101)];reviews=[{'id':200+i} for i in range(101)]
        inline=[{'id':400+i} for i in range(101)];threads=[{'id':'t0'},{'id':'t1'}]
        routes={'repos/owner/repo/issues/17/comments':comments,ROUTE+'/reviews':reviews,ROUTE+'/comments':inline}
        class Port(capture.GitHub):
            def request(self,method,path,payload=None):
                with lock:calls.append((method,path,deepcopy(payload)))
                if path==ROUTE:return deepcopy(METADATA)
                if path=='user':return {'id':1,'login':'owner'}
                if path=='graphql':
                    cursor=payload['variables']['cursor']
                    if cursor is None:barrier.wait();return thread_result(threads[:1],2,True,'cursor-1')
                    if cursor!='cursor-1':raise AssertionError('foreign cursor')
                    return thread_result(threads[1:],2)
                parsed=urlsplit(path);page=int(parse_qs(parsed.query)['page'][0])
                if page==1:barrier.wait()
                return deepcopy(routes[parsed.path][(page-1)*100:page*100])
        result=Port(Path('.')).capture(PR)
        self.assertEqual(result,{'metadata':METADATA,'viewer':{'id':1,'login':'owner'},
            'comments':comments,'reviews':reviews,'inline':inline,'threads':threads})
        self.assertEqual(len(calls),11);self.assertEqual(calls[:2],[('GET',ROUTE,None),('GET','user',None)])
        self.assertEqual(calls[-1],('GET',ROUTE,None))
        for route in routes:
            self.assertEqual([path for _,path,_ in calls if path.startswith(route+'?')],
                             [route+'?per_page=100&page=1',route+'?per_page=100&page=2'])
        queries=[payload for _,path,payload in calls if path=='graphql']
        self.assertEqual([q['variables']['cursor'] for q in queries],[None,'cursor-1'])
        self.assertEqual(queries[0]['query'],queries[1]['query'])
        self.assertEqual([{**q['variables'],'cursor':None} for q in queries],
                         [{'owner':'owner','name':'repo','number':17,'cursor':None}]*2)

    def test_canonical_failure_order_joins_all_started_branches_without_final_capture(self):
        barrier=threading.Barrier(4,timeout=1);reviews_failed=threading.Event();finished=[];calls=[];lock=threading.Lock()
        class Port(capture.GitHub):
            def request(self,method,path,payload=None):
                with lock:calls.append(path)
                if path==ROUTE:return deepcopy(METADATA)
                if path=='user':return {'id':1,'login':'owner'}
                try:
                    barrier.wait()
                    if path.startswith(ROUTE+'/reviews?'):
                        reviews_failed.set();raise ValueError('reviews sentinel')
                    if path.startswith('repos/owner/repo/issues/'):
                        if not reviews_failed.wait(1):raise AssertionError('reviews did not fail first')
                        raise ValueError('comments sentinel')
                    return thread_result() if path=='graphql' else []
                finally:
                    with lock:finished.append(path)
        port=Port(Path('.'));old={'old':'retained'};port.last_capture=old
        with self.assertRaisesRegex(ValueError,'^comments sentinel$'):port.capture(PR)
        self.assertEqual(len(finished),4);self.assertEqual(calls.count(ROUTE),1)
        self.assertIs(port.last_capture,old)

    def test_actual_post_enqueue_submit_failure_cancels_returned_and_unreturned_queued_work_and_joins(self):
        started=threading.Event();release=threading.Event();shutdown_entered=threading.Event()
        queued_ran=[];pools=[];errors=[];finished=threading.Event();deadline=time.monotonic()+5
        def remaining():return max(.001,deadline-time.monotonic())
        class InjuredPool(RealPool):
            def __init__(inner,*,max_workers):
                self.assertEqual(max_workers,4);super().__init__(max_workers=1)
                inner.submissions=0;inner.returned=[];inner.cancelled_shutdown=[];pools.append(inner)
            def submit(inner,*args,**kwargs):
                inner.submissions+=1
                if inner.submissions==3:
                    # Real submit queues a WorkItem then calls this real seam.
                    with patch.object(inner,'_adjust_thread_count',side_effect=RuntimeError('post-enqueue sentinel')):
                        return super().submit(*args,**kwargs)
                future=super().submit(*args,**kwargs);inner.returned.append(future)
                if inner.submissions==1:self.assertTrue(started.wait(remaining()))
                return future
            def shutdown(inner,wait=True,*,cancel_futures=False):
                inner.cancelled_shutdown.append(cancel_futures)
                if cancel_futures:super().shutdown(wait=False,cancel_futures=True)
                shutdown_entered.set()
                return super().shutdown(wait=wait,cancel_futures=cancel_futures)
        class Port(capture.GitHub):
            def request(self,method,path,payload=None):
                if path==ROUTE:return deepcopy(METADATA)
                if path=='user':return {'id':1,'login':'owner'}
                if path.startswith('repos/owner/repo/issues/'):
                    started.set()
                    if not release.wait(remaining()):raise AssertionError('test owned blocker expired')
                    return []
                queued_ran.append(path)
                return thread_result() if path=='graphql' else []
        port=Port(Path('.'))
        def invoke():
            try:port.capture(PR)
            except BaseException as error:errors.append(error)
            finally:finished.set()
        with patch.object(capture,'ThreadPoolExecutor',InjuredPool):
            caller=threading.Thread(target=invoke);caller.start()
            try:
                self.assertTrue(shutdown_entered.wait(remaining()))
                self.assertFalse(finished.is_set(),'started worker was not joined')
                self.assertEqual(len(pools[0].returned),2)
                self.assertTrue(pools[0].returned[1].cancelled(),'returned queued work not canceled')
            finally:release.set();caller.join(remaining())
        self.assertFalse(caller.is_alive());self.assertTrue(finished.is_set())
        self.assertEqual(queued_ran,[],'unreturned queued work executed after submit failure')
        self.assertEqual(len(errors),1);self.assertEqual(str(errors[0]),'post-enqueue sentinel')
        self.assertIsInstance(errors[0],RuntimeError);self.assertIsNone(port.last_capture)
        self.assertIn(True,pools[0].cancelled_shutdown)
        self.assertTrue(all(not t.is_alive() for t in pools[0]._threads))  # actual owned pool only

    def test_final_pin_refusal_occurs_after_branches_without_changing_previous_capture(self):
        for field in ['head','base','updated_at','state','draft','merged']:
            calls=[];done=[];lock=threading.Lock()
            class Port(capture.GitHub):
                def request(self,method,path,payload=None):
                    with lock:calls.append(path)
                    if path==ROUTE:
                        value=deepcopy(METADATA)
                        if calls.count(ROUTE)==2:
                            if field in ('head','base'):value[field]['sha']='c'*40
                            elif field=='draft':value[field]=True
                            elif field=='merged':value[field]=True
                            else:value[field]='changed'
                        return value
                    if path=='user':return {'id':1,'login':'owner'}
                    with lock:done.append(path)
                    return thread_result() if path=='graphql' else []
            port=Port(Path('.'));old=object();port.last_capture=old
            with self.subTest(field=field),self.assertRaisesRegex(ValueError,'PR changed during capture'):
                port.capture(PR)
            self.assertIs(port.last_capture,old);self.assertEqual(len(done),4);self.assertEqual(len(calls),7)

    def test_four_real_command_timeouts_stop_owned_groups_reap_and_join_before_error(self):
        barrier=threading.Barrier(4,timeout=2);children=[];kills=[];lock=threading.Lock();calls=[]
        original_start=capture.subprocess.Popen;original_kill=capture.os.killpg
        def start(*args,**kwargs):
            child=original_start(*args,**kwargs)
            with lock:children.append(child)
            return child
        def kill(group,signal):
            with lock:kills.append((group,signal))
            return original_kill(group,signal)
        with tempfile.TemporaryDirectory(prefix='parallel-capture-owned-') as tmp:
            class Port(capture.GitHub):
                def request(self,method,path,payload=None):
                    with lock:calls.append(path)
                    if path==ROUTE:return deepcopy(METADATA)
                    if path=='user':return {'id':1,'login':'owner'}
                    barrier.wait()
                    capture.run(Path(tmp),[sys.executable,'-c',
                        'import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(10)'],timeout=1)
                    raise AssertionError('blocked command unexpectedly returned')
            port=Port(Path(tmp))
            with patch.object(capture.subprocess,'Popen',side_effect=start),patch.object(capture.os,'killpg',side_effect=kill):
                with self.assertRaises(TimeoutError):port.capture(PR)
            self.assertEqual(len(children),4);self.assertIsNone(port.last_capture)
            self.assertEqual(calls.count(ROUTE),1)
            self.assertEqual({p.pid for p in children},{pid for pid,_ in kills})
            for child in children:
                self.assertIsNotNone(child.returncode)
                with self.assertRaises(ChildProcessError):os.waitpid(child.pid,os.WNOHANG)


if __name__=='__main__':unittest.main()
