"""Closed source-reader controls; SCRIPTED RPC, actual original SQL history."""
import copy
import hashlib
import importlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import test_ordinary_checklist_join as predecessor_fixture
from prfix import ordinary_continuation as continuation

class CurrentChecklistWorker(unittest.TestCase):
    def setup_fixture(self,controlled=True):
        helper=predecessor_fixture.InitialChecklistPredecessor('runTest')
        f,h,module,port,rpc,_=helper.setup_fixture(controlled)
        self.addCleanup(helper.doCleanups)
        continuation=importlib.import_module(module.__package__+'.ordinary_continuation')
        with patch.object(f.rc,'_rpc',side_effect=rpc):
            context=module.source.read(port,_actions_root=h.actions)
            prior=module.initial_predecessor(context,h.repo,f.ledger,f.plan)
        facts=f.rc.strict_json(prior.facts_json);native=facts['initial_native']
        record=f.core.read_artifact(h.repo,facts['claim_operation']['result'])
        message={k:native[k] for k in continuation._MESSAGE if k not in ('sequence','generation','status')}
        message.update(native['message'])
        workflow,job=native['coordinate'].split('/jobs/',1);job,step=job.split('/steps/',1)
        original=f.rc.strict_json(context.before_json)['original_action']
        prefix=f.rc.strict_json(context.association_json)['package_prefix']
        evidence={'version':1,'kind':'helper-native-continuation-v1','execution_authority':'none',
            'current_run':f.rc.strict_json(context.before_json),'capture_identity':f.rc.strict_json(context.association_json)['capture_identity'],
            'parent':{'workflow':prefix+'workflows/task.yml','run_id':'task-parent','job_id':'checklist','iteration':1},
            'producer':{'workflow':workflow,'run_id':native['current_run']['original_action']['run_id'],'job_id':job,'step_id':step,'iteration':1},
            'continuation':{'workflow':original['workflow'],'run_id':original['run_id'],'job_id':'checklist','step_id':'task','iteration':1},
            'original':copy.deepcopy(message),'latest':copy.deepcopy(message),'messages':[copy.deepcopy(message)],
            'agent':native['agent'],'role':record['inspection']['controls']['selected_role'],
            **{k:native[k] for k in ('session_fingerprint','definition_sha256','definition_identity','delivery')},
            'output_contract_sha256':native['output_sha256'],'native_effort_profile':'','native_policy_identity':'',
            'worker':{'task_turns':native['delivery']['turns'],'remaining_turns':7,'status':'idle'},
            'usage':{'input_tokens':None,'cached_input_tokens':None,'output_tokens':None,'cost_usd':None,
                'known_cost_usd':None,'cost_complete':False,'complete':False,'invocations':1,'incomplete_invocations':1},
            'uncertainty':{'active':False,'uncertain':False,'failure_class':''}}
        return f,h,continuation,prior,rpc,evidence

    def test_exact_frozen_engine_closed_fields_and_digest_domains_are_preserved(self):
        path=Path(__file__).parents[1]/'fixtures/ordinary_continuation_wire.json'
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),
            '09025e50325e6b2f900fb91f2cca67af7c689b6a67bb5c8fb9f348b85cafd602')
        wire=json.loads(path.read_bytes());module=continuation
        declared=wire['go_struct_fields']
        self.assertEqual(set(module._FIELDS),{r['json'] for r in declared['HelperNativeContinuationEvidence'] if not r['optional']})
        self.assertEqual(set(module._MESSAGE),{r['json'] for r in declared['HelperNativeContinuationMessage']})
        self.assertEqual(wire['request'],{'operation':'get_current_native_continuation_v1'})
        self.assertEqual(wire['digest_domains']['output_sha256']['prefix'],'helper-native-dependency-output-contract-v2\0')

    def test_controlled_and_baseline_observation_preserves_evidence_and_sql(self):
        for controlled in (True,False):
            f,h,module,prior,rpc,evidence=self.setup_fixture(controlled)
            original=copy.deepcopy(evidence);calls=[]
            def read(descriptor,query,end):
                calls.append((copy.deepcopy(query),end))
                return copy.deepcopy(evidence) if query['operation']=='get_current_native_continuation_v1' else rpc(descriptor,query,end)
            with self.subTest(controlled=controlled),patch.object(f.rc,'_rpc',side_effect=read):
                rows={t:f.rows(t) for t in ('claims','operations','submissions','report_rejections','reservations')}
                value=module.observe(prior,f.plan)
                self.assertEqual(f.rc.strict_json(value.evidence_json),original)
                self.assertFalse(hasattr(value,'prompt'));self.assertFalse(hasattr(value,'continuation_allowed'))
                with f.ledger.transaction():value.recheck(f.plan)
                self.assertEqual(rows,{t:f.rows(t) for t in rows})
                self.assertEqual({end for query,end in calls},{prior.context.deadline})
                self.assertTrue(all(query=={'operation':'get_current_native_continuation_v1'} for query,end in calls
                    if query['operation']=='get_current_native_continuation_v1'))

    def test_changed_after_rpc_or_same_tx_fence_refuses_without_sql_mutation(self):
        f,h,module,prior,rpc,evidence=self.setup_fixture()
        calls=[]
        def read(descriptor,query,end):
            calls.append(query['operation'])
            if query['operation']=='get_current_native_continuation_v1':return copy.deepcopy(evidence)
            value=rpc(descriptor,query,end)
            if 'get_current_native_continuation_v1' in calls:value['runtime_owner']['generation']+=1
            return value
        before={t:f.rows(t) for t in ('claims','operations','reservations')}
        def malformed(descriptor,query,end):
            if query['operation']!='get_current_native_continuation_v1':return rpc(descriptor,query,end)
            changed=copy.deepcopy(evidence);changed['usage']['invocations']=0
            return changed
        with patch.object(f.rc,'_rpc',side_effect=malformed),self.assertRaises(f.rc.RuntimeUnavailable):
            module.observe(prior,f.plan)
        self.assertEqual(before,{t:f.rows(t) for t in before})
        with patch.object(f.rc,'_rpc',side_effect=read),self.assertRaises(f.rc.RuntimeUnavailable):module.observe(prior,f.plan)
        self.assertEqual(before,{t:f.rows(t) for t in before})
        def stable(descriptor,query,end):
            return copy.deepcopy(evidence) if query['operation']=='get_current_native_continuation_v1' else rpc(descriptor,query,end)
        with patch.object(f.rc,'_rpc',side_effect=stable):
            value=module.observe(prior,f.plan)
            with self.assertRaises(f.rc.RuntimeUnavailable),f.ledger.transaction():
                evidence['worker']['remaining_turns']=6
                value.recheck(f.plan)
        self.assertEqual(before,{t:f.rows(t) for t in before})
