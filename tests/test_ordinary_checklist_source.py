"""Original formatter and checklist source prerequisites; SCRIPTED engine reads.

No current-worker continuation evidence or dispatch authority is fabricated.
"""
import ast
import copy
import hashlib
import importlib
import json
from pathlib import Path
import shutil
import time
import unittest
from unittest.mock import patch

import test_ordinary_baseline_applied as applied_fixture
import test_ordinary_input_capsule as capsule_fixture
import test_retained_source as source_fixture
import test_runtime_component_controls as wire


class OriginalChecklistFormatter(unittest.TestCase):
    def setUp(self):
        f=applied_fixture.OrdinaryBaselineApplied('runTest');f.setUp();self.addCleanup(f.doCleanups)
        self.f=f;self.module=importlib.import_module(f.module.__package__+'.checklist')
        f.report['complete']=False;f.accept()
        self.inputs={'plan':f.inputs['plan'],'claim':f.inputs['claim'],'agent':f.inputs['agent'],'round':1,'publication':''}

    def original(self,inputs=None):
        frozen=json.loads((Path(__file__).parent/'fixtures/ordinary_checklist_original.json').read_text())
        self.assertEqual(hashlib.sha256(frozen['body'].encode()).hexdigest(),frozen['body_sha256'])
        source='def original(root,provider,ledger,plan,inputs):\n'+''.join('    '+line for line in frozen['body'].splitlines(keepends=True))
        namespace={'app':self.f.module.app,'read_artifact':self.f.core.read_artifact}
        exec(compile(source,'frozen-original-check_prepare','exec'),namespace)
        return namespace['original'](self.f.h.repo,self.f.f.f.f.provider,self.f.ledger,self.f.plan,inputs or self.inputs)

    def actual(self,inputs=None):
        return self.module.prepare(self.f.h.repo,self.f.f.f.f.provider,self.f.ledger,self.f.plan,inputs or self.inputs)

    def test_actual_original_body_ast_and_output_are_exact_without_combining_large_documents(self):
        frozen=json.loads((Path(__file__).parent/'fixtures/ordinary_checklist_original.json').read_text())
        original=ast.parse('def original():\n'+''.join('    '+line for line in frozen['body'].splitlines(keepends=True))).body[0]
        actual=next(n for n in ast.parse(Path(self.module.__file__).read_text()).body if isinstance(n,ast.FunctionDef))
        self.assertEqual([ast.dump(n,include_attributes=False) for n in actual.body],
                         [ast.dump(n,include_attributes=False) for n in original.body])
        result=self.actual();self.assertEqual(result,self.original())
        self.assertEqual(set(result),{'prompt','task_input'})
        self.assertEqual(result['task_input'],{'claim':self.inputs['claim'],'assignment_reference':self.f.rows('claims')[0]['assignment'],
            'prior_report_reference':self.f.rows('claims')[0]['report'],'round':1,'contract_error':''})
        self.assertNotIn('assignment',result['task_input']);self.assertNotIn('prior_report',result['task_input'])

    def test_legacy_original_dispatch_uses_same_fixed_formatter_and_no_capsule_unhold(self):
        import action
        with patch.object(action,'app',self.f.module.app):
            value=action.dispatch('check_prepare',self.f.h.repo,self.f.f.f.f.provider,self.f.ledger,self.f.plan,self.inputs)
        self.assertEqual(value,self.original())
        self.assertIn('ordinary checklist continuation remains HOLD',Path(action.__file__).read_text())

    def test_original_session_round_prior_and_currency_guards_are_unchanged(self):
        for injury in ('agent','round-bool','round-jump','state','source'):
            inputs=copy.deepcopy(self.inputs)
            if injury=='agent':inputs['agent']='agent_'+'8'*32
            elif injury=='round-bool':inputs['round']=True
            elif injury=='round-jump':inputs['round']=3
            elif injury=='state':
                with self.f.ledger.transaction():self.f.ledger.db.execute("UPDATE claims SET state='complete'")
            else:(self.f.h.repo/'AGENTS.md').write_text('changed governing instructions\n')
            with self.subTest(injury=injury),self.assertRaises(ValueError):self.actual(inputs)
            if injury=='state':
                with self.f.ledger.transaction():self.f.ledger.db.execute("UPDATE claims SET state='incomplete'")


class OrdinaryChecklistSource(unittest.TestCase):
    def setUp(self):
        h=capsule_fixture.OrdinaryInputCapsule('runTest');h.setUp();self.addCleanup(h.doCleanups)
        self.h=h;self.module=importlib.import_module(h.module.__package__+'.ordinary_checklist_source');self.rc=h.rc
        # ACTUAL original prepare mounts only helpers+agents. native.yml must
        # come from the authenticated complement, never a fabricated mount.
        (h.actions/'native.yml').unlink()
        _,self.proof,_=source_fixture.RetainedReader.proof(h)
        self.proof['current_run']['provenance'].update(h.capsule['provenance'])
        self.proof['current_run']['original_action'].update(workflow='workflows/native.yml',job_id='prepare',step_id='check')
        self.proof['helper_capture']['workflow']='workflows/native.yml'
        self.end=time.monotonic_ns()+8_000_000_000

    def envelope(self,phase='execute'):
        value=wire.envelope();value['phase']=phase;value['context'].update(job_id='prepare',step_id='check')
        value['input']={'plan':'artifacts/'+'0'*64+'.json','claim':'claim_'+'1'*64,'agent':'agent_'+'9'*32,'round':1,'publication':''}
        value['caller_deadline']={'version':1,'clock':'linux-clock-monotonic-v1','end_ns':self.end,
            'scope':{'phase':phase,'context':{k:v for k,v in value['context'].items() if k not in ('execution_fingerprint','credential_refs')},
                'runtime_owner':copy.deepcopy(value['runtime_owner'])}}
        return value

    def read(self,phase='execute',rpc=None):
        envelope=self.envelope(phase)
        port=(self.module.CheckPreparePort.from_original_envelope(envelope) if phase=='execute' else
              self.module.CheckPreparePort.from_recovery_envelope(envelope))
        calls=[]
        def read(descriptor,query,end):
            calls.append((query['operation'],end))
            value=copy.deepcopy(self.proof if query['operation']=='get_current_source_closure_v1' else self.proof['current_run'])
            (value['current_run'] if 'current_run' in value else value)['phase']=phase
            return rpc(value,query,len(calls)) if rpc else value
        with patch.object(self.rc,'_rpc',side_effect=read):
            result=self.module.read(port,_actions_root=self.h.actions)
        return result,calls

    def test_three_original_phases_reconstruct_captured_source_without_worker_or_prompt_authority(self):
        shutil.rmtree(self.h.clean)
        for phase in ('execute','reconcile','validate_checkpoint'):
            context,calls=self.read(phase)
            self.assertEqual([c[0] for c in calls],['get_current_run','get_current_source_closure_v1','get_current_run'])
            self.assertEqual(len({c[1] for c in calls}),1);self.assertLessEqual(calls[0][1],self.end/1e9)
            self.assertFalse(any(p=='native.yml' for p,m,b in context.mounted))
            self.assertTrue(any(p=='workflows/native.yml' for p,m,b in context.files))
            self.assertFalse(hasattr(context,'prompt'));self.assertFalse(hasattr(context,'continuation_allowed'))

    def test_actual_flat_declaration_parser_rejects_wrappers_foreign_coordinates_and_allowances(self):
        for injury in ('wrapped','extra','plan','agent','round-bool','round-zero','round-over','publication','job','step','phase','deadline','token'):
            value=self.envelope()
            if injury=='wrapped':value['input']={'operation':'check_prepare','payload':value['input']}
            elif injury=='extra':value['input']['task']='foreign'
            elif injury=='plan':value['input']['plan']='mutable/plan.json'
            elif injury=='agent':value['input']['agent']='foreign'
            elif injury=='round-bool':value['input']['round']=True
            elif injury=='round-zero':value['input']['round']=0
            elif injury=='round-over':value['input']['round']=4
            elif injury=='publication':value['input']['publication']='public'
            elif injury=='job':value['context']['job_id']='accept'
            elif injury=='step':value['context']['step_id']='accepted'
            elif injury=='phase':value['phase']='reconcile'
            elif injury=='deadline':value['caller_deadline']['end_ns']=1
            else:value['task_state']['token']='foreign'
            with self.subTest(injury=injury),self.assertRaises(self.rc.RuntimeUnavailable):self.module.CheckPreparePort.from_original_envelope(value)

    def test_current_source_owner_mount_and_final_fence_injuries_refuse(self):
        for injury in ('source','owner','workflow','step','final-owner'):
            def rpc(value,query,number):
                current=value.get('current_run',value)
                if injury=='source' and query['operation']=='get_current_source_closure_v1':value['sources'][0]['data']=''
                elif injury=='owner':current['runtime_owner']['generation']+=1
                elif injury=='workflow':current['original_action']['workflow']='workflows/helper.yml'
                elif injury=='step':current['original_action']['step_id']='accepted'
                elif injury=='final-owner' and number==3:current['runtime_owner']['generation']+=1
                return value
            with self.subTest(injury=injury),self.assertRaises(self.rc.RuntimeUnavailable):self.read(rpc=rpc)

    def test_entire_original_prepare_and_checklist_declarations_are_bound(self):
        base=self.h.base_files
        self.module._declarations(base)
        for injury in ('argv','wire','job','branch','future'):
            changed=copy.deepcopy(base);native=self.rc.strict_json(changed['workflows/native.yml'][1])
            if injury=='argv':native['step-definitions']['retained-helper']['step']['argv'][-1]='invoke'
            elif injury=='wire':native['step-definitions']['retained-helper']['step']['input']={}
            elif injury=='job':native['jobs']['prepare']['needs']='initial'
            elif injury=='branch':native['jobs']['prepare']['if']='${{ false }}'
            else:native['jobs']['checklist']['steps'][0]['with']['agent']='agent_foreign'
            changed['workflows/native.yml']=(changed['workflows/native.yml'][0],self.rc.go_json(native))
            with self.subTest(injury=injury),self.assertRaises(self.rc.RuntimeUnavailable):self.module._declarations(changed)
