"""Original authored render/compiler controls; all engine RPCs are scripted."""
import copy
import hashlib
import importlib
import os
import re
import unittest
from unittest.mock import patch

import yaml
import test_ordinary_input_capsule as fixture
from test_dk_pr_fix_runtime import git


class OrdinaryMainControls(unittest.TestCase):
    def setUp(self):
        f=fixture.OrdinaryInputCapsule('runTest');f.setUp();self.addCleanup(f.doCleanups)
        self.f=f;self.rc=f.rc
        self.module=importlib.import_module(f.module.__package__+'.ordinary_main_controls')

    def authored(self):
        # Independent test-side rendering of the ACTUAL YAML rather than the
        # producer's parsed graph/default constants. Only this fixed job runs.
        doc=yaml.safe_load(self.f.base_files['workflows/main.yml'][1])
        declarations=doc['on']['workflow_call']['inputs']
        inputs={name:copy.deepcopy(row['default']) for name,row in declarations.items() if 'default' in row}
        inputs.update(copy.deepcopy(self.f.controls));inputs['request']=self.f.capsule['request_reference']
        rendered={}
        for name,expression in doc['jobs']['prepare']['with']['payload']['controls'].items():
            match=re.fullmatch(r'\$\{\{ inputs\.([a-z_]+) \}\}',expression)
            self.assertIsNotNone(match);rendered[name]=copy.deepcopy(inputs[match[1]])
        return rendered

    def read(self,controls,*,old=False,proof=None,after=None):
        calls=[]
        def rpc(descriptor,query,end):
            calls.append((query['operation'],end))
            if query['operation']=='get_current_source_closure_v1':return copy.deepcopy(proof or self.f.proof)
            return copy.deepcopy(after if after is not None and len(calls)>=3 else self.f.proof['current_run'])
        reader=self.f.module.preparation if old else self.f.module.preparation_original_main
        with patch.object(self.rc,'_rpc',side_effect=rpc):
            result=reader(self.f.port(),self.f.request,controls,_actions_root=self.f.actions)
        return result,calls

    def test_actual_yaml_render_source_expansion_preserves_capsule_and_old_parser(self):
        before={name:(self.f.source/name).read_bytes() for name in
                (self.f.module.PATH,self.f.module.ORIGINAL_CLOSURE,'closure.json')}
        controls=self.authored()
        self.assertEqual(controls,self.module.expand(self.f.base_files,self.f.capsule))
        self.assertEqual(controls['assignment_contract'],'legacy');self.assertEqual(controls['mode'],'fix')
        self.assertEqual(set(controls)-set(self.f.controls),
                         {'assignment_contract','mode','validation_commands','entry','prompts','policy'})
        with self.assertRaises(self.rc.RuntimeUnavailable):self.read(controls,old=True)
        context,calls=self.read(controls)
        self.assertEqual(context.bound_inputs(),(self.f.request,self.f.controls))
        self.assertEqual(context.compiler_inputs(),(self.f.request,controls))
        self.assertEqual([x[0] for x in calls],['get_current_run','get_current_source_closure_v1','get_current_run'])
        self.assertEqual(len({x[1] for x in calls}),1)
        self.assertEqual(before,{name:(self.f.source/name).read_bytes() for name in before})
        with self.assertRaises(ValueError):self.f.module.native_controls._validate_v2(
            self.f.module.native_controls._files(self.f.source))

    def test_original_compiler_matches_authored_render_and_retains_actual_legacy_presence_difference(self):
        compiler=importlib.import_module(self.f.module.__package__+'.prepare')
        capture=importlib.import_module(self.f.module.__package__+'.capture')
        app=importlib.import_module(self.f.module.__package__+'.app')
        core=importlib.import_module(self.f.module.__package__+'.core')
        state=self.f.base/'main-defaults-state';state.mkdir(mode=0o700)
        snapshot={'head':git(self.f.repo,'rev-parse','HEAD'),
                  'local_tree':git(self.f.repo,'rev-parse','HEAD^{tree}'),'paths':['AGENTS.md']}
        with patch.dict(os.environ,CF_WORKFLOWS_STATE=str(state)),patch.object(capture,'capture',return_value=snapshot):
            context,_=self.read(self.authored())
            raw=compiler.prepare(self.f.repo,*context.bound_inputs(),'f'*64,object(),controlled_source=context.source)
            expanded=compiler.prepare(self.f.repo,*context.compiler_inputs(),'f'*64,object(),controlled_source=context.source)
            rendered=compiler.prepare(self.f.repo,self.f.request,self.authored(),'f'*64,object(),controlled_source=context.source)
            self.assertEqual(expanded,rendered)
            plan=app.load_plan(self.f.repo,expanded['plan']);old=app.load_plan(self.f.repo,raw['plan'])
            self.assertNotIn('assignment_contract',old);self.assertEqual(plan['assignment_contract'],'legacy')
            self.assertNotEqual(raw['plan'],expanded['plan'])
            self.assertEqual(old['tasks'],plan['tasks']);self.assertEqual(old['stages'],plan['stages'])
            self.assertEqual(plan['mode'],'fix');self.assertEqual(len(plan['tasks']),5)
            self.assertEqual([t['agent'] for t in plan['tasks'] if 'agent' in t],
                             [{'reasoning_effort':'high'},{'model':'gpt-5.4-mini','reasoning_effort':'low'}])
            self.assertEqual([t['id'] for t in plan['tasks'][-2:]],['finding_verification','finding_fix'])
            with core.Ledger(self.f.repo,plan['logical_run'],plan['pr']['url']) as ledger:
                self.assertEqual(ledger.db.execute('SELECT count(*) FROM claims').fetchone()[0],0)

    def test_actual_preparation_handler_and_saved_replay_use_original_rendered_controls(self):
        preparation=importlib.import_module(self.f.module.__package__+'.preparation')
        capture=importlib.import_module(self.f.module.__package__+'.capture')
        app=importlib.import_module(self.f.module.__package__+'.app')
        core=importlib.import_module(self.f.module.__package__+'.core')
        state=self.f.base/'original-main-handler-state';state.mkdir(mode=0o700)
        snapshot={'head':git(self.f.repo,'rev-parse','HEAD'),
                  'local_tree':git(self.f.repo,'rev-parse','HEAD^{tree}'),'paths':['AGENTS.md']}
        # This positive wiring case does not qualify physical handler latency.
        # Compute the genuine pure projection before creating any read end;
        # the other cases exercise its actual parser, compiler and source fences.
        prepared_controls=self.module.expand(self.f.base_files,self.f.capsule)
        self.assertEqual(prepared_controls,self.authored())
        expansions=[]
        def prepared_expand(files,capsule):
            self.assertEqual(files,self.f.base_files);self.assertEqual(capsule,self.f.capsule)
            expansions.append(True)
            return copy.deepcopy(prepared_controls)
        calls=[]
        def rpc(descriptor,query,end):
            calls.append((query['operation'],end))
            return copy.deepcopy(self.f.proof if query['operation']=='get_current_source_closure_v1'
                                 else self.f.proof['current_run'])
        with patch.object(self.module,'expand',new=prepared_expand), \
                patch.dict(os.environ,CF_WORKFLOWS_STATE=str(state)):
            core.state_directory(self.f.repo,create=True)
            request={'phase':'execute','input':{'snapshot':core.artifact(self.f.repo,self.f.request),'controls':self.authored()},
                'context':{'operation_key':'actual-original-main-defaults','execution_fingerprint':'f'*64}}
            with patch.object(self.rc.RuntimeComponentPort,'from_engine_envelope',return_value=self.f.port()), \
                    patch.object(preparation,'__file__',str(self.f.actions/'helpers/prfix/preparation.py')), \
                    patch.object(self.rc,'_rpc',side_effect=rpc),patch.object(capture,'capture',return_value=snapshot):
                result=preparation.handle('prepare',request,self.f.repo,object(),engine_envelope={})
            plan=app.load_plan(self.f.repo,result['result']['output']['plan'])
            self.assertEqual(plan['assignment_contract'],'legacy');self.assertEqual(len(plan['tasks']),5)
            self.assertEqual(result['result']['evidence']['ordinary_inputs']['key'],self.f.capsule['key'])
            self.assertEqual(len({end for _,end in calls}),1)
            self.assertEqual(len(expansions),2)
            first_calls=len(calls)
            original={p.name:p.read_bytes() for p in (state/'preparations').iterdir()}
            with patch.object(self.rc.RuntimeComponentPort,'from_engine_envelope',return_value=self.f.port()), \
                    patch.object(preparation,'__file__',str(self.f.actions/'helpers/prfix/preparation.py')), \
                    patch.object(self.rc,'_rpc',side_effect=rpc), \
                    patch.object(capture,'capture',side_effect=AssertionError('saved replay must not recompile')):
                replay=preparation.handle('prepare',request,self.f.repo,object(),engine_envelope={})
            self.assertEqual(replay,result)
            self.assertEqual(len(expansions),3)
            self.assertEqual(len({end for _,end in calls[first_calls:]}),1)
            self.assertEqual(original,{p.name:p.read_bytes() for p in (state/'preparations').iterdir()})

    def test_current_owner_source_expiry_and_source_removal_reentry_keep_original_end(self):
        controls=self.authored();context,_=self.read(controls)
        foreign=copy.deepcopy(self.f.proof['current_run']);foreign['runtime_owner']['generation']+=1
        with self.assertRaises(self.rc.RuntimeUnavailable):self.read(controls,after=foreign)
        proof=copy.deepcopy(self.f.proof);proof['sources'][0]['data']=''
        with self.assertRaises(self.rc.RuntimeUnavailable):self.read(controls,proof=proof)
        import shutil
        shutil.rmtree(self.f.clean)
        reopened,_=self.read(controls)
        self.assertEqual(context.compiler_inputs(),reopened.compiler_inputs())
