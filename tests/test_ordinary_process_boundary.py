"""Pure closed IPC/source controls; no guardian or provider is run here."""
import ast
import copy
import json
from pathlib import Path
import subprocess
import time
import unittest
from unittest.mock import patch

import dk_pr_fix
import action
from prfix import capture, core, ordinary_process as process, runtime_controls as rc
import test_runtime_component_controls as wire


class OrdinaryProcessSource(unittest.TestCase):
    def envelope(self,operation='prepare',phase='execute'):
        value=wire.envelope();value['phase']=phase
        value['input']={'operation':operation,'payload':{}}
        value['caller_deadline']={'version':1,'clock':'linux-clock-monotonic-v1','end_ns':time.monotonic_ns()+4_000_000_000,
            'scope':{'phase':phase,'context':{k:v for k,v in value['context'].items() if k not in ('execution_fingerprint','credential_refs')},'runtime_owner':value['runtime_owner']}}
        return value

    def test_three_original_wires_four_phases_route_before_any_original_body(self):
        for operation in ('prepare','claim','native_accept'):
            for phase in ('bindings','execute','validate_checkpoint','reconcile'):
                envelope=self.envelope(operation,phase);command='invoke'
                if operation=='native_accept':command=operation;envelope['input']={}
                response={'protocol':'action-v1','phase':phase}
                with self.subTest(operation=operation,phase=phase),patch.object(Path,'exists',return_value=True), \
                        patch.object(process,'invoke',return_value=response) as invoke, \
                        patch.object(action,'_handle',side_effect=AssertionError('parent original body opened')):
                    self.assertEqual(action.handle(command,envelope),response)
                self.assertIs(invoke.call_args.args[1],envelope)
        envelope=self.envelope('check_prepare')
        with patch.object(Path,'exists',return_value=True),patch.object(action,'_handle',return_value='original') as original:
            self.assertEqual(action.handle('check_prepare',envelope),'original');original.assert_called_once()

    def test_no_capsule_keeps_original_body_and_body_is_not_copied(self):
        with patch.object(Path,'exists',return_value=False),patch.object(action,'_handle',return_value='legacy') as body, \
                patch.object(process,'invoke',side_effect=AssertionError('legacy process optin')):
            self.assertEqual(action.handle('invoke',self.envelope()),'legacy');body.assert_called_once()
        root=Path(__file__).resolve().parents[1]
        old=subprocess.run(['git','show','fd690847f57bf35c548f2f21f53f971a70fee243:cf_workflows/workflows/dk-pr-fix/workflows/helpers/action.py'],cwd=root,capture_output=True,check=True).stdout
        before=next(n for n in ast.parse(old).body if isinstance(n,ast.FunctionDef) and n.name=='handle')
        after=next(n for n in ast.parse(Path(action.__file__).read_bytes()).body if isinstance(n,ast.FunctionDef) and n.name=='_handle')
        self.assertEqual([ast.dump(x) for x in before.body],[ast.dump(x) for x in after.body])

    def test_same_original_end_bounds_parent_pipe_child_and_nested_readers(self):
        envelope=self.envelope();seen=[];original=core.canonical(envelope)
        def run(root,operation,request,end):
            seen.append((operation,request,end,capture._READ_END.get()))
            self.assertLessEqual(rc._read_deadline(envelope['caller_deadline']['end_ns'],2),end)
            self.assertLessEqual(process.worker_end(operation,envelope,str(int(end*1e9))),end)
            return core.canonical({'protocol':'action-v1','phase':'execute'})
        end=time.monotonic()+.6
        with capture._read_deadline(end),patch.object(capture,'_run_original_helper',side_effect=run):
            result=process.invoke('invoke',envelope)
        self.assertEqual(result,{'protocol':'action-v1','phase':'execute'})
        self.assertEqual(seen,[('invoke',original,end,end)]);self.assertIsNone(capture._READ_END.get())

    def test_missing_expired_foreign_carrier_and_changed_worker_end_refuse_before_spawn(self):
        for injury in ('missing','expired','owner','context','phase','clock'):
            envelope=self.envelope()
            if injury=='missing':del envelope['caller_deadline']
            elif injury=='expired':envelope['caller_deadline']['end_ns']=1
            elif injury=='owner':envelope['caller_deadline']['scope']['runtime_owner']={**envelope['runtime_owner'],'generation':999}
            elif injury=='context':envelope['caller_deadline']['scope']['context']['operation_key']='foreign'
            elif injury=='phase':envelope['caller_deadline']['scope']['phase']='bindings'
            else:envelope['caller_deadline']['clock']='wall-clock'
            with self.subTest(injury=injury),patch.object(capture,'_run_original_helper',side_effect=AssertionError('bad carrier spawned')),self.assertRaises((ValueError,TimeoutError)):
                process.invoke('invoke',envelope)
        envelope=self.envelope()
        for end in ('0','-1','01','1.0','9'*20,str(envelope['caller_deadline']['end_ns']+1)):
            with self.subTest(end=end),self.assertRaises((ValueError,TimeoutError)):process.worker_end('invoke',envelope,end)

    def test_custom_provider_bad_output_and_original_frame_limit_refuse(self):
        envelope=self.envelope()
        with self.assertRaisesRegex(ValueError,'original GitHub'),patch.object(capture,'_run_original_helper',side_effect=AssertionError('injected provider spawned')):
            process.invoke('invoke',envelope,provider=object())
        for output in (b'{',b'{"protocol":"foreign","phase":"execute"}',b'{"protocol":"action-v1","phase":"reconcile"}',b'{"protocol":"action-v1","phase":"execute","phase":"execute"}'):
            with self.subTest(output=output),patch.object(capture,'_run_original_helper',return_value=output),self.assertRaises(ValueError):process.invoke('invoke',envelope)
        envelope['input']['payload']['large']='x'*(1<<20)
        with patch.object(capture,'_run_original_helper',side_effect=AssertionError('oversize frame spawned')),self.assertRaisesRegex(ValueError,'1 MiB'):process.invoke('invoke',envelope)

    def test_child_is_fixed_isolated_entry_without_recursion_or_environment_bypass(self):
        root=Path(action.__file__).parent;tree=ast.parse((root/'ordinary_child.py').read_bytes())
        self.assertEqual(sum(isinstance(n,ast.Call) and ast.unparse(n.func)=='action._handle' for n in ast.walk(tree)),1)
        self.assertFalse(any(isinstance(n,ast.Call) and ast.unparse(n.func) in ('action.handle','action.main','eval','exec') for n in ast.walk(tree)))
        self.assertNotIn('getenv',(root/'ordinary_child.py').read_text());self.assertNotIn('os.environ',(root/'ordinary_child.py').read_text())
        with patch.object(capture,'_guardian',create=True),self.assertRaises(ValueError):capture._run_original_helper(root,'foreign',b'{}',time.monotonic()+1)
        with patch.object(process,'_guardian',side_effect=AssertionError('expired guardian consulted')),self.assertRaises(TimeoutError):capture._run_original_helper(root,'invoke',b'{}',time.monotonic()-1)
