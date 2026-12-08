"""Settled Read lookup, cadence and carrier policies on literal owned ports."""
import copy
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cf_workflows import admission
from tests import public_read_codex_settled as driver
from tests.public_entry_read_component import ReadCodexTerminal

class _ObservationClock:
    def __init__(self):
        self.now=10.0;self.sleeps=[];self.early=False
    def monotonic(self):return self.now
    def sleep(self,seconds):
        self.sleeps.append(seconds)
        self.now+=seconds/2 if self.early else seconds
        self.early=False


class ReadSettledRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run','subprocess.Popen','sqlite3.connect',
                       'pathlib.Path.read_bytes','pathlib.Path.read_text','pathlib.Path.mkdir'):
            guard=patch(target,side_effect=AssertionError('settled Read rule attempted I/O: '+target))
            guard.start();self.addCleanup(guard.stop)

    def component(self, clock, latency=0):
        c=driver.CurrentReadCodexTerminal.__new__(driver.CurrentReadCodexTerminal)
        c.receipt={};c.deadline=55.0;c.case=self
        c.public_fixture=lambda:SimpleNamespace(WORKFLOW='workflows/feedback-read.yml')
        def budget(limit):
            remaining=c.deadline-clock.monotonic()
            if remaining<=0:raise TimeoutError('original work end')
            return min(limit,remaining)
        c.budget=budget
        starts=[]
        def get(path,expected,**kwargs):
            self.assertEqual(path,'/runs/'+'a'*32)
            self.assertEqual(expected,{'version':1,'id':'a'*32,'origin_run_id':'a'*32,
                'execution_generation':1,'workflow_ref':'workflows/feedback-read.yml','native_plan_sha':'b'*64})
            stamp=clock.monotonic();starts.append(stamp)
            clock.now+=latency
            c.receipt.setdefault('run_observations',[]).append({'path':path,'started_monotonic':stamp})
            return {'id':'a'*32,'status':'running','fresh_get':len(starts)}
        c.owned_get=get
        return c,starts


    def response(self):return {'run_id':'a'*32,'engine_status':{'plan_identity':'b'*64}}


    def test_first_immediate_and_identical_status_always_uses_fresh_original_get(self):
        clock=_ObservationClock();c,starts=self.component(clock)
        with patch.object(driver,'time',clock):
            results=[c.observe_root(self.response()) for _ in range(4)]
        self.assertEqual(starts,[10,11,12,13])
        self.assertEqual([x['fresh_get'] for x in results],[1,2,3,4])
        self.assertEqual(c.deadline,55);self.assertEqual(clock.sleeps,[1,1,1])


    def test_slow_owned_get_spends_entry_interval_without_extra_delay(self):
        for latency, expected_interval, expected_sleeps in ((.7, 1.0, [.25]), (1.2, 1.25, [])):
            clock=_ObservationClock();c,starts=self.component(clock,latency=latency)
            with self.subTest(latency=latency),patch.object(driver,'time',clock):
                c.observe_root(self.response());clock.now+=.05;c.observe_root(self.response())
            self.assertAlmostEqual(starts[1]-starts[0],expected_interval)
            self.assertEqual(len(clock.sleeps),len(expected_sleeps))
            for actual,expected in zip(clock.sleeps,expected_sleeps):self.assertAlmostEqual(actual,expected)


    def test_inherited_stamp_precedes_variable_connect_delay_without_send_spacing_claim(self):
        from tests import installed_feedback_component as boundary
        clock=_ObservationClock();clock.time=lambda:1700000000+clock.now
        c,unused_starts=self.component(clock)
        c.owned_get=boundary.FeedbackBoundary.owned_get.__get__(c)
        owner={'address':'fixed-owned-socket','pid':123,'uid':os.getuid()}
        c.observer_identity=lambda:owner
        raw=admission.canonical({'version':1,'id':'a'*32,'origin_run_id':'a'*32,
            'execution_generation':1,'workflow_ref':'workflows/feedback-read.yml',
            'native_plan_sha':'b'*64,'jobs':{},'status':'running'})
        delays=iter((.4,0));sends=[];events=[]
        def channel(*args):
            delay=next(delays)
            def connect(address):
                self.assertEqual(address,owner['address'])
                events.append(('connect',clock.monotonic()));clock.now+=delay
            def peer(*args):
                events.append(('peer',clock.monotonic()))
                return boundary.struct.pack('3i',owner['pid'],owner['uid'],0)
            return SimpleNamespace(dup=lambda:SimpleNamespace(close=lambda:None),
                connect=connect,getsockopt=peer,settimeout=lambda value:self.assertGreater(value,0),
                close=lambda:None)
        def connection(*args):
            consumed=[]
            def send(method,path):
                self.assertEqual((method,path),('GET','/runs/'+'a'*32))
                sends.append(clock.monotonic());events.append(('send',clock.monotonic()))
            def read1(limit):
                self.assertGreaterEqual(limit,len(raw));consumed.append(True);return raw
            response=SimpleNamespace(status=200,isclosed=lambda:bool(consumed),read1=read1,close=lambda:None)
            return SimpleNamespace(request=send,getresponse=lambda:response,close=lambda:None)
        def watchdog(**kwargs):
            # No real network or thread: exercise the actual inherited ordering,
            # response validation and diagnostic timestamp, not timer behavior.
            return SimpleNamespace(ident=None,start=lambda:None,is_alive=lambda:False)
        with patch.object(driver,'time',clock),patch.object(boundary,'time',clock), \
                patch.object(boundary.socket,'socket',channel), \
                patch.object(boundary.http.client,'HTTPConnection',connection), \
                patch.object(boundary.threading,'Thread',watchdog):
            first=c.observe_root(self.response());second=c.observe_root(self.response())
        entries=[x['started_monotonic'] for x in c.receipt['run_observations']]
        self.assertEqual(entries,[10,11]);self.assertEqual(sends,[10.4,11])
        self.assertAlmostEqual(sends[1]-sends[0],.6)
        self.assertEqual([x[0] for x in events],['connect','peer','send']*2)
        self.assertEqual(first,second);self.assertEqual(unused_starts,[])
        self.assertEqual(c.deadline,55);self.assertEqual(c._read_observation_started,11)


    def test_early_wake_rechecks_same_target_without_renewing_end(self):
        clock=_ObservationClock();c,starts=self.component(clock)
        with patch.object(driver,'time',clock):
            c.observe_root(self.response());clock.early=True;c.observe_root(self.response())
        self.assertEqual(starts,[10,11]);self.assertEqual(clock.sleeps,[1,.5])
        self.assertEqual(c.deadline,55)


    def test_wait_consumes_original_end_or_earlier_until_without_another_get(self):
        for earlier in (False,True):
            with self.subTest(earlier_until=earlier):
                clock=_ObservationClock();c,starts=self.component(clock)
                with patch.object(driver,'time',clock):
                    c.observe_root(self.response())
                    if not earlier:c.deadline=10.2
                    with self.assertRaises(TimeoutError):
                        c.observe_root(self.response(),**({'until':10.2} if earlier else {}))
                self.assertEqual(starts,[10]);self.assertAlmostEqual(clock.now,10.2)
                self.assertEqual(c.deadline,55 if earlier else 10.2)


    def test_foreign_failed_partial_late_and_canceled_gets_propagate_without_substitution(self):
        for error in (ValueError('foreign socket owner'),ValueError('foreign plan'),
                      ValueError('partial body'),TimeoutError('absolute GET end'),TimeoutError('caller canceled')):
            with self.subTest(error=str(error)):
                clock=_ObservationClock();c,starts=self.component(clock)
                with patch.object(driver,'time',clock):
                    c.observe_root(self.response())
                    def fail(*args,**kwargs):raise error
                    c.owned_get=fail
                    with self.assertRaises(type(error)) as caught:c.observe_root(self.response())
                self.assertIs(caught.exception,error);self.assertEqual(starts,[10])
                self.assertEqual(c._read_observation_started,10)


    def test_cancel_during_wait_never_calls_get_or_creates_a_new_end(self):
        clock=_ObservationClock();c,starts=self.component(clock)
        with patch.object(driver,'time',clock):
            c.observe_root(self.response())
            def cancel(seconds):raise TimeoutError('original caller canceled during wait')
            clock.sleep=cancel
            with self.assertRaisesRegex(TimeoutError,'caller canceled'):
                c.observe_root(self.response())
        self.assertEqual(starts,[10]);self.assertEqual(c.deadline,55)
        self.assertEqual(c._read_observation_started,10)


    def test_malformed_original_identity_and_missing_fresh_diagnostic_refuse(self):
        clock=_ObservationClock();c,starts=self.component(clock)
        with patch.object(driver,'time',clock),self.assertRaisesRegex(ValueError,'known original root'):
            c.observe_root({'run_id':'foreign'})
        self.assertEqual(starts,[])
        for injury in ('missing','other-path','future-start'):
            clock=_ObservationClock();c,starts=self.component(clock)
            original=c.owned_get
            def get(*args,**kwargs):
                value=original(*args,**kwargs)
                if injury=='missing':c.receipt['run_observations']=[]
                elif injury=='other-path':c.receipt['run_observations'][-1]['path']='/runs/'+'c'*32
                else:c.receipt['run_observations'][-1]['started_monotonic']=clock.now+1
                return value
            c.owned_get=get
            with self.subTest(injury=injury),patch.object(driver,'time',clock),self.assertRaises(ValueError):
                c.observe_root(self.response())


    def test_warm_and_cold_lookup_preserve_one_original_result_without_second_start(self):
        c = driver.CurrentReadCodexTerminal.__new__(driver.CurrentReadCodexTerminal)
        c.case = self;c.installed = Path('/unused');c.original = {'same':'installation'}
        c.forbidden = SimpleNamespace(exists=lambda:False);c.receipt = {};c.completed = False
        saved = {'workflow':{'expected_identity':'plan'}};result = {'run_id':'a'*32}
        events=[]
        def original_run(component):
            events.append('original-public-procedure')
            component.receipt.update(original_root='a'*32, result=result);component.completed=True
        c.require_materials=lambda:saved
        c.terminal_evidence=lambda label,root:(events.append((label,root)) or {'same':'execution-evidence'})
        c.stop_controller=lambda:events.append('stop-reap-original')
        c.start_controller=lambda:events.append('new-controller-same-state')
        c.dispatch_public=lambda label:(events.append(label) or result)
        def terminal(value,root,plan):
            self.assertEqual(value,result);self.assertEqual(root,'a'*32);self.assertEqual(plan,'plan')
            events.append(('independent-terminal',(value,root,plan)))
        c.terminal_result=terminal
        c.runtime_snapshot=lambda label:label
        c.require_one_root=lambda value,root:events.append(('one-root',root))
        with patch.object(ReadCodexTerminal, 'execute', original_run), \
                patch.object(driver, 'snapshot', return_value=c.original):c.execute()
        self.assertTrue(c.completed);self.assertTrue(c.receipt['cold_original_reentry'])
        self.assertEqual(events.count('original-public-procedure'),1)
        self.assertLess(events.index('stop-reap-original'),events.index('new-controller-same-state'))
        self.assertLess(events.index('new-controller-same-state'),events.index('cold-original-terminal-lookup'))
        # A failed cold read cannot inherit the warm completion marker.
        c.dispatch_public=lambda label:(_ for _ in ()).throw(ValueError('foreign cold result'))
        with patch.object(ReadCodexTerminal, 'execute', original_run), \
                patch.object(driver, 'snapshot', return_value=c.original):
            with self.assertRaisesRegex(ValueError,'foreign cold result'):c.execute()
        self.assertFalse(c.completed);self.assertTrue(c.work_failed)


    def test_raw_carrier_refuses_overrun_foreign_scope_and_changed_restart_end(self):
        end=100000000000
        cli=[{'end_ns':end,'foreground_end_ns':90000000000,'component_end_monotonic':100.0,
            'started_monotonic':60.0,'timeout_seconds':30,'monotonic_before_ns':1,
            'monotonic_after_ns':2,'boot_id':'original'}]
        snapshot={'version':1,'clock':'linux-clock-monotonic-v1','end_ns':end-1,'boot_id':'original'}
        request={'phase':'execute','context':{'workflow_run_id':'root','action_id':'action'},
            'runtime_owner':{'id':'owner'}}
        request['caller_deadline']={'version':1,'clock':'linux-clock-monotonic-v1','end_ns':end-2,
            'scope':{'phase':'execute','context':request['context'],'runtime_owner':request['runtime_owner']}}
        observation={'caller_deadline':copy.deepcopy(request['caller_deadline']),
            'monotonic_before_ns':3,'monotonic_after_ns':4}
        self.assertEqual(driver.verify_deadline_records(cli,[snapshot],[(request,observation)])['helpers'],1)
        for mutate in ('overrun','foreign-scope','changed-restart-end','changed-cli-end'):
            calls,states,raw,seen=copy.deepcopy((cli,[snapshot],request,observation))
            if mutate=='overrun':raw['caller_deadline']['end_ns']=end+1
            if mutate=='foreign-scope':raw['caller_deadline']['scope']['phase']='bindings'
            if mutate=='changed-restart-end':states.append({**states[0],'end_ns':end-2})
            if mutate=='changed-cli-end':calls.append({**calls[0],'end_ns':end-1})
            with self.subTest(mutate=mutate),self.assertRaises(ValueError):
                driver.verify_deadline_records(calls,states,[(raw,seen)])


    def test_dispatch_carries_same_original_work_end_with_separate_foreground_cap(self):
        from fractions import Fraction
        c=object.__new__(driver.CurrentReadCodexTerminal);c.deadline=55.0;c.receipt={}
        clock=SimpleNamespace(monotonic=lambda:10,clock_gettime_ns=lambda which:10000000000,
            CLOCK_MONOTONIC=1,get_clock_info=lambda name:SimpleNamespace(implementation='clock_gettime(CLOCK_MONOTONIC)'))
        def boot(path):
            self.assertEqual(path,Path('/proc/sys/kernel/random/boot_id'))
            return 'original-boot\n'
        with patch.object(driver,'time',clock),patch.object(driver,'clock_pair',return_value={
                'monotonic_before_ns':10000000000,'monotonic_after_ns':10000000001}), \
             patch.object(Path,'read_text',new=boot):
            first=c._dispatch_argv(('plugin','dispatch','--phase','run'),10,30)
            again=c._dispatch_argv(('plugin','dispatch','--phase','run'),11,29)
            self.assertEqual(first[3],again[3]);self.assertEqual(int(first[3]),55000000000)
            for item in c.receipt['caller_deadline_cli_ingresses']:
                self.assertEqual(item['foreground_end_ns'],40000000000)
                self.assertEqual(item['boot_id'],'original-boot')
            self.assertEqual(c._dispatch_argv(('version',),10,3),('version',))
            c.deadline=9
            with self.assertRaisesRegex(ValueError,'expired'):c._dispatch_argv(('plugin','dispatch'),10,30)
