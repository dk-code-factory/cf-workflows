"""Scripted preparation setup; real command clipping and cleanup bounds."""
import copy
import importlib
import json
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

import test_ordinary_input_capsule as capsule_fixture


class PreparationCommandClock:
    """Hold scripted setup steady, then advance with real command elapsed time."""
    def __init__(self):
        self.origin_ns=time.monotonic_ns()
        self.armed_ns=None

    def arm(self):
        if self.armed_ns is None:self.armed_ns=time.monotonic_ns()

    def monotonic_ns(self):
        return self.origin_ns+(0 if self.armed_ns is None else time.monotonic_ns()-self.armed_ns)

    def monotonic(self):
        return self.monotonic_ns()/1_000_000_000

    def __getattr__(self,name):
        return getattr(time,name)


class OrdinaryPreparationDeadline(unittest.TestCase):
    def setUp(self):
        f=capsule_fixture.OrdinaryInputCapsule('runTest');f.setUp();self.addCleanup(f.doCleanups)
        self.f=f
        self.preparation=importlib.import_module(f.module.__package__+'.preparation')
        self.capture=importlib.import_module(f.module.__package__+'.capture')
        self.core=importlib.import_module(f.module.__package__+'.core')
        self.state=f.base/'actual-preparation-deadline-state';self.state.mkdir(mode=0o700)
        environment=patch.dict(os.environ,CF_WORKFLOWS_STATE=str(self.state))
        environment.start();self.addCleanup(environment.stop)
        self.core.state_directory(f.repo,create=True)
        self.snapshot=self.core.artifact(f.repo,f.request)
        main=importlib.import_module(f.module.__package__+'.ordinary_main_controls')
        self.request={'phase':'execute','input':{'snapshot':self.snapshot,'controls':main.expand(f.base_files,f.capsule)},
            'context':{'operation_key':'original-prepare-deadline','execution_fingerprint':'f'*64}}
        self.receipt=self.state/'preparations'/(self.core.digest(['prepare','original-prepare-deadline'])+'.json')
        self.rpc_calls=[]

    def invoke(self,port,provider):
        def rpc(descriptor,query,end):
            self.rpc_calls.append((query['operation'],end))
            return copy.deepcopy(self.f.proof if query['operation']=='get_current_source_closure_v1'
                                 else self.f.proof['current_run'])
        # Mount layout and RPC responses are explicit pure fixtures. The real
        # mounted preparation dispatcher/compiler/run/cleanup paths are used.
        with patch.object(self.preparation,'__file__',str(self.f.actions/'helpers/prfix/preparation.py')), \
                patch.object(self.f.rc.RuntimeComponentPort,'from_engine_envelope',return_value=port), \
                patch.object(self.f.rc,'_rpc',side_effect=rpc):
            return self.preparation.handle('prepare',self.request,self.f.repo,provider,engine_envelope={})

    def test_actual_prepare_handle_clips_slow_command_and_retains_no_result(self):
        # Authenticated observations are scripted. Hold their setup clock steady
        # through the real compiler, then time the slow command from its arm. The
        # original caller end is fixed before handle() and is never renewed;
        # its 1.8s remains below the inspector's separate two-second ceiling.
        caller_ns=1_800_000_000;overall_seconds=2.8
        clock=PreparationCommandClock()
        port=self.f.port();port._caller_end_ns=clock.monotonic_ns()+caller_ns
        fixed_end=port._caller_end_ns
        issue_deadline=importlib.import_module(self.f.module.__package__+'.issue_deadline')
        for module in (self.f.rc,self.capture,self.core,issue_deadline):
            self.enterContext(patch.object(module,'time',clock))
        child_record=self.f.base/'actual-prepare-child.json';late=self.f.base/'late-command-effect'
        child_code=('import json,os,subprocess,sys,time;from pathlib import Path;'
            'child=subprocess.Popen([sys.executable,"-c",'+repr('import time;from pathlib import Path;time.sleep(10);Path('+repr(str(late))+').touch()')+']);'
            'Path(sys.argv[1]).write_text(json.dumps({"leader":os.getpid(),"descendant":child.pid,'
            '"end":os.environ["CF_WORKFLOWS_COMMAND_DEADLINE_NS"]}));time.sleep(10)')
        provider=self.capture.GitHub(self.f.repo);commands=[];children=[]
        real_start=self.capture.subprocess.Popen
        def start(argv,*args,**kwargs):
            commands.append(argv)
            child=real_start(argv,*args,**kwargs)
            if argv[0]==sys.executable:children.append(child)
            return child
        def remote(*args,**kwargs):
            clock.arm()
            return self.capture.run(self.f.repo,[sys.executable,'-c',child_code,str(child_record)],
                                    timeout=60,export_deadline=True)
        with patch.object(provider,'request',side_effect=remote), \
                patch.object(self.capture.subprocess,'Popen',side_effect=start):
            with self.assertRaisesRegex(TimeoutError,'command deadline exceeded'):
                self.invoke(port,provider)
        self.assertIsNotNone(clock.armed_ns)
        began=clock.armed_ns/1_000_000_000
        self.assertEqual(port._caller_end_ns,fixed_end)
        self.assertGreaterEqual(clock.monotonic_ns(),fixed_end)
        self.assertLess(time.monotonic()-began,overall_seconds)
        data=json.loads(child_record.read_bytes())
        self.assertLessEqual(int(data['end']),port._caller_end_ns)
        self.assertLess(port._caller_end_ns-int(data['end']),100)
        self.assertTrue(any(row[0]=='git' for row in commands))
        self.assertEqual(len(children),1);self.assertIsNotNone(children[0].returncode)
        with self.assertRaises(ChildProcessError):os.waitpid(data['leader'],os.WNOHANG)
        descendant=Path('/proc')/str(data['descendant'])/'stat'
        # SIGKILL is asynchronous. Reaping the direct leader does not wait for
        # the init-owned group descendant's kernel exit; R may be transient.
        # Observe it readonly inside the original caller-plus-cleanup window,
        # without signalling a numeric PID or renewing either end.
        observed=[]
        while True:
            try:state=descendant.read_text().split(') ',1)[1][0]
            except FileNotFoundError:break
            if state=='Z':break
            if len(observed)<8:observed.append(state)
            remaining=began+overall_seconds-time.monotonic()
            self.assertGreater(remaining,0,'owned descendant did not exit within original bound: '+repr(observed)+' last='+state)
            time.sleep(min(.001,remaining))
        self.assertLess(time.monotonic()-began,overall_seconds)
        self.assertFalse(late.exists());self.assertFalse(self.receipt.exists())
        self.assertEqual([name for name,end in self.rpc_calls],
                         ['get_current_run','get_current_source_closure_v1','get_current_run'])
        self.assertEqual(len({end for name,end in self.rpc_calls}),1)
        self.assertIsNone(self.capture._READ_END.get())
