"""Real preparation.handle command bounds; authenticated reads are scripted."""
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
        port=self.f.port();port._caller_end_ns=time.monotonic_ns()+800_000_000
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
            return self.capture.run(self.f.repo,[sys.executable,'-c',child_code,str(child_record)],
                                    timeout=60,export_deadline=True)
        began=time.monotonic()
        with patch.object(provider,'request',side_effect=remote), \
                patch.object(self.capture.subprocess,'Popen',side_effect=start):
            with self.assertRaisesRegex(TimeoutError,'command deadline exceeded'):
                self.invoke(port,provider)
        self.assertLess(time.monotonic()-began,1.8)
        data=json.loads(child_record.read_bytes())
        self.assertLessEqual(int(data['end']),port._caller_end_ns)
        self.assertLess(port._caller_end_ns-int(data['end']),100)
        self.assertTrue(any(row[0]=='git' for row in commands))
        self.assertEqual(len(children),1);self.assertIsNotNone(children[0].returncode)
        with self.assertRaises(ChildProcessError):os.waitpid(data['leader'],os.WNOHANG)
        descendant=Path('/proc')/str(data['descendant'])/'stat'
        # SIGKILL is asynchronous. Reaping the direct leader does not wait for
        # the init-owned group descendant's kernel exit; R may be transient.
        # Observe it readonly inside the ORIGINAL overall1.8s bound, without
        # signalling a numeric PID, renewing the800ms end or extending cleanup.
        observed=[]
        while True:
            try:state=descendant.read_text().split(') ',1)[1][0]
            except FileNotFoundError:break
            if state=='Z':break
            if len(observed)<8:observed.append(state)
            remaining=began+1.8-time.monotonic()
            self.assertGreater(remaining,0,'owned descendant did not exit within original bound: '+repr(observed)+' last='+state)
            time.sleep(min(.001,remaining))
        self.assertLess(time.monotonic()-began,1.8)
        self.assertFalse(late.exists());self.assertFalse(self.receipt.exists())
        self.assertEqual([name for name,end in self.rpc_calls],
                         ['get_current_run','get_current_source_closure_v1','get_current_run'])
        self.assertEqual(len({end for name,end in self.rpc_calls}),1)
        self.assertIsNone(self.capture._READ_END.get())

    def test_expired_actual_prepare_handle_never_launches_or_publishes(self):
        port=self.f.port();port._caller_end_ns=time.monotonic_ns()-1
        provider=self.capture.GitHub(self.f.repo)
        with patch.object(self.capture.subprocess,'Popen',side_effect=AssertionError('expired preparation spawned')):
            with self.assertRaises(self.f.rc.RuntimeUnavailable):self.invoke(port,provider)
        self.assertEqual(self.rpc_calls,[])
        self.assertFalse(self.receipt.exists());self.assertIsNone(self.capture._READ_END.get())
