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
from test_dk_pr_fix import git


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
        detached=context.compiler_inputs();detached[1]['mode']='review'
        self.assertEqual(context.compiler_inputs()[1]['mode'],'fix')
        self.assertEqual(before,{name:(self.f.source/name).read_bytes() for name in before})
        with self.assertRaises(ValueError):self.f.module.native_controls._validate_v2(
            self.f.module.native_controls._files(self.f.source))

    def test_original_compiler_matches_authored_render_and_retains_actual_legacy_presence_difference(self):
        context,_=self.read(self.authored())
        compiler=importlib.import_module(self.f.module.__package__+'.prepare')
        capture=importlib.import_module(self.f.module.__package__+'.capture')
        app=importlib.import_module(self.f.module.__package__+'.app')
        core=importlib.import_module(self.f.module.__package__+'.core')
        state=self.f.base/'main-defaults-state';state.mkdir(mode=0o700)
        snapshot={'head':git(self.f.repo,'rev-parse','HEAD'),
                  'local_tree':git(self.f.repo,'rev-parse','HEAD^{tree}'),'paths':['AGENTS.md']}
        with patch.dict(os.environ,CF_WORKFLOWS_STATE=str(state)),patch.object(capture,'capture',return_value=snapshot):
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

    def test_actual_payload_missing_extra_value_and_source_declaration_injuries_refuse(self):
        for injury in ('missing','extra','mode','contract','entry','commands','prompts','turns','low-model','sibling'):
            controls=self.authored()
            if injury=='missing':del controls['policy']
            elif injury=='extra':controls['foreign']=[]
            elif injury=='mode':controls['mode']='review'
            elif injury=='contract':controls['assignment_contract']='foreign'
            elif injury=='entry':controls['entry']='dk-pr-review'
            elif injury=='commands':controls['validation_commands']=[['false']]
            elif injury=='prompts':controls['prompts']=[{'text':'foreign'}]
            elif injury=='turns':controls['turns']=True
            elif injury=='low-model':controls['reviewers'][1]['agent']['model']='foreign'
            else:controls['reviewers'][2]={'task':'review','agent':{'reasoning_effort':'low'}}
            with self.subTest(injury=injury),self.assertRaises(self.rc.RuntimeUnavailable):self.read(controls)
        for injury in ('bytes','graph-sha','default','type','forwarding','snapshot','secret','need','schema','request'):
            files=copy.deepcopy(self.f.base_files);graph=self.rc.strict_json(files['skill-graph.json'][1])
            doc=graph['workflows/main.yml']['document']
            if injury=='bytes':files['workflows/main.yml']=(0o644,files['workflows/main.yml'][1]+b'\n')
            elif injury=='graph-sha':graph['workflows/main.yml']['sha256']='0'*64
            elif injury=='default':doc['on']['workflow_call']['inputs']['mode']['default']='review'
            elif injury=='type':doc['on']['workflow_call']['inputs']['turns']['type']='boolean'
            elif injury=='forwarding':doc['jobs']['prepare']['with']['payload']['controls']['turns']='${{ inputs.accounts }}'
            elif injury=='snapshot':doc['jobs']['prepare']['with']['payload']['snapshot']='foreign'
            elif injury=='secret':doc['jobs']['prepare']['secrets']['github_token']='foreign'
            elif injury=='need':doc['jobs']['prepare']['needs']=[]
            elif injury=='schema':doc['on']['workflow_call']['inputs']['foreign']={'type':'string','default':''}
            else:doc['jobs']['request']['with']['operation']='foreign'
            files['skill-graph.json']=(files['skill-graph.json'][0],self.rc.go_json(graph))
            with self.subTest(source=injury),self.assertRaises(ValueError):self.module.expand(files,self.f.capsule)

    def test_explicit_original_values_retain_exact_fields_and_foreign_projected_controls_refuse(self):
        capsule=copy.deepcopy(self.f.capsule)
        capsule['controls'].update(assignment_contract='initial-v1',prompts=[{'id':'original','text':'exact'}],
                                   policy={'requirements':['exact original requirement']})
        result=self.module.expand(self.f.base_files,capsule)
        for key in capsule['controls']:self.assertEqual(result[key],capsule['controls'][key])
        for name in ('mode','validation_commands','entry','request','supplied_bindings'):
            changed=copy.deepcopy(capsule);changed['controls'][name]='foreign'
            with self.subTest(extra=name),self.assertRaises(ValueError):self.module.expand(self.f.base_files,changed)

    def test_actual_preparation_handler_and_saved_replay_use_original_rendered_controls(self):
        preparation=importlib.import_module(self.f.module.__package__+'.preparation')
        capture=importlib.import_module(self.f.module.__package__+'.capture')
        app=importlib.import_module(self.f.module.__package__+'.app')
        core=importlib.import_module(self.f.module.__package__+'.core')
        state=self.f.base/'original-main-handler-state';state.mkdir(mode=0o700)
        snapshot={'head':git(self.f.repo,'rev-parse','HEAD'),
                  'local_tree':git(self.f.repo,'rev-parse','HEAD^{tree}'),'paths':['AGENTS.md']}
        calls=[]
        def rpc(descriptor,query,end):
            calls.append((query['operation'],end))
            return copy.deepcopy(self.f.proof if query['operation']=='get_current_source_closure_v1'
                                 else self.f.proof['current_run'])
        with patch.dict(os.environ,CF_WORKFLOWS_STATE=str(state)):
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
            original={p.name:p.read_bytes() for p in (state/'preparations').iterdir()}
            with patch.object(self.rc.RuntimeComponentPort,'from_engine_envelope',return_value=self.f.port()), \
                    patch.object(preparation,'__file__',str(self.f.actions/'helpers/prfix/preparation.py')), \
                    patch.object(self.rc,'_rpc',side_effect=rpc), \
                    patch.object(capture,'capture',side_effect=AssertionError('saved replay must not recompile')):
                replay=preparation.handle('prepare',request,self.f.repo,object(),engine_envelope={})
            self.assertEqual(replay,result)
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
        with patch.object(self.rc.time,'monotonic',return_value=reopened.deadline+0.01),self.assertRaises(ValueError):
            reopened.compiler_inputs()
