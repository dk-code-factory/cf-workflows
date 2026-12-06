"""Closed source-reader controls; SCRIPTED RPC, actual original SQL history."""
import copy
import hashlib
import importlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import test_ordinary_checklist_join as predecessor_fixture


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
        path=Path(__file__).parent/'fixtures/ordinary_continuation_wire.json'
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),
            '09025e50325e6b2f900fb91f2cca67af7c689b6a67bb5c8fb9f348b85cafd602')
        wire=json.loads(path.read_bytes());f,h,module,prior,rpc,evidence=self.setup_fixture()
        declared=wire['go_struct_fields']
        self.assertEqual(set(module._FIELDS),{r['json'] for r in declared['HelperNativeContinuationEvidence'] if not r['optional']})
        self.assertEqual(set(module._MESSAGE),{r['json'] for r in declared['HelperNativeContinuationMessage']})
        self.assertEqual(wire['request'],{'operation':'get_current_native_continuation_v1'})
        self.assertEqual(wire['digest_domains']['output_sha256']['prefix'],'helper-native-dependency-output-contract-v2\0')
        self.assertEqual(module._validate(evidence,prior),evidence)

    def test_controlled_and_baseline_unknown_cost_and_authenticated_alias_keep_actual_remaining(self):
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
                for message in (evidence['original'],evidence['latest'],evidence['messages'][0]):
                    message['selected_attempt_id']='new-physical-recovery-alias'
                evidence['worker']['remaining_turns']=3
                alias=module.observe(prior,f.plan)
                self.assertEqual(f.rc.strict_json(alias.evidence_json)['worker']['remaining_turns'],3)
                self.assertIsNone(f.rc.strict_json(alias.evidence_json)['usage']['cost_usd'])
                self.assertEqual({end for query,end in calls},{prior.context.deadline})
                self.assertTrue(all(query=={'operation':'get_current_native_continuation_v1'} for query,end in calls
                    if query['operation']=='get_current_native_continuation_v1'))

    def test_exact_current_source_coordinates_message_controls_and_uncertainty_injuries_refuse(self):
        f,h,module,prior,rpc,evidence=self.setup_fixture()
        injuries=[(('current_run','runtime_owner','generation'),2),(('capture_identity',),'0'*64),
            (('parent','workflow'),'workflows/foreign.yml'),(('parent','job_id'),'retry'),(('parent','iteration'),2),
            (('producer','run_id'),'foreign'),(('producer','job_id'),'retry'),(('continuation','run_id'),'foreign'),
            (('continuation','job_id'),'initial'),(('continuation','iteration'),True),
            (('agent',),'agent_'+'0'*32),(('role',),'foreign'),(('definition_identity',),'0'*64),
            (('session_fingerprint',),'0'*64),(('delivery','effort'),'foreign'),(('delivery','turns'),True),
            (('output_contract_sha256',),'0'*64),(('native_effort_profile',),'foreign'),
            (('native_policy_identity',),'1'*64),(('worker','status'),'closed'),(('worker','remaining_turns'),0),
            (('worker','remaining_turns'),9),(('worker','task_turns'),True),
            (('uncertainty','active'),True),(('uncertainty','uncertain'),True),(('uncertainty','failure_class'),'unknown')]
        for path,replacement in injuries:
            changed=copy.deepcopy(evidence);target=changed
            for key in path[:-1]:target=target[key]
            target[path[-1]]=replacement
            with self.subTest(path=path),self.assertRaises(f.rc.RuntimeUnavailable):module._validate(changed,prior)
        for field in ('message_owner_attempt_id','invocation_id','sequence','generation','operation_digest',
                      'dispatch_input_digest','structured_sha256','prompt_sha256','input_sha256','output_sha256'):
            changed=copy.deepcopy(evidence)
            for row in (changed['original'],changed['latest'],changed['messages'][0]):
                row[field]=2 if field in ('sequence','generation') else 'foreign' if field.endswith('_id') else '0'*64
            with self.subTest(message=field),self.assertRaises(f.rc.RuntimeUnavailable):module._validate(changed,prior)
        for injury in ('extra','missing','duplicate-history','latest','bool-status'):
            changed=copy.deepcopy(evidence)
            if injury=='extra':changed['selector']='foreign'
            elif injury=='missing':del changed['usage']['cost_usd']
            elif injury=='duplicate-history':changed['messages'].append(copy.deepcopy(changed['original']))
            elif injury=='latest':changed['latest']['invocation_id']='foreign'
            else:changed['uncertainty']['active']=0
            with self.subTest(shape=injury),self.assertRaises(f.rc.RuntimeUnavailable):module._validate(changed,prior)

    def test_usage_unknown_is_preserved_but_corrupt_accounting_refuses(self):
        f,h,module,prior,rpc,evidence=self.setup_fixture()
        evidence['usage'].update(input_tokens=2,cached_input_tokens=0,output_tokens=3,cost_usd=f.rc._Number('0.0125'),
            known_cost_usd=f.rc._Number('0.0125'),complete=True,cost_complete=True,incomplete_invocations=0)
        self.assertEqual(module._validate(evidence,prior)['usage']['cost_usd'],f.rc._Number('0.0125'))
        for key,value in (('input_tokens',True),('input_tokens',-1),('cost_usd','0.1'),('cost_usd',float('inf')),
                          ('cost_usd',-1),('complete',1),('invocations',0),('incomplete_invocations',2),
                          ('overflow',1)):
            changed=copy.deepcopy(evidence);changed['usage'][key]=value
            with self.subTest(key=key,value=value),self.assertRaises(f.rc.RuntimeUnavailable):module._validate(changed,prior)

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

    def test_optional_typed_applied_receipts_bind_latest_message_and_exact_grant(self):
        f,h,module,prior,rpc,evidence=self.setup_fixture()
        # Pure typed-receipt contract controls, not another admitted profile or
        # original prepared-call positive. The full join above retains its own
        # exact original definition and inspection.
        evidence['delivery'].update(model='claude-sonnet-4-6',effort='high')
        profile='claude-sdk@0.3.332/cli-2.1.332/sonnet46-native-high-v1'
        evidence['native_effort_profile']=profile
        inspection={'effective_controls':{'effort_profile':profile,'native_tools':['Read','Glob']}}
        latest=evidence['latest']
        owner={'agent':evidence['agent'],'invocation_id':latest['invocation_id'],
            'task_attempt_id':latest['message_owner_attempt_id'],'session_fingerprint':evidence['session_fingerprint']}
        evidence['applied_effort']={**owner,'profile':profile,'model':'claude-sonnet-4-6','requested':'high',
            'applied':'high','definition_identity':evidence['definition_identity']}
        grant={'mode':'read-only','provider':'claude-sdk','profile':'fixture-closed-grant','native_tools':['Read','Glob']}
        raw=b'{'+b','.join(f.rc.go_json(k)+b':'+f.rc.go_json(grant[k]) for k in ('mode','provider','profile','native_tools'))+b'}'
        evidence['native_policy_identity']=hashlib.sha256(raw).hexdigest()
        evidence['applied_policy']={**owner,'native_role':evidence['role'],'grant':grant,'formatting_tool':True}
        module._receipts(evidence,inspection)
        for path,replacement in ((('applied_effort','task_attempt_id'),'foreign'),(('applied_effort','applied'),'low'),
                (('applied_effort','definition_identity'),'0'*64),(('applied_policy','invocation_id'),'foreign'),
                (('applied_policy','formatting_tool'),False),(('applied_policy','native_role'),'foreign'),
                (('applied_policy','grant','native_tools'),['Read','Write']),(('applied_policy','grant','mode'),'write'),
                (('native_policy_identity',),'0'*64),(('native_effort_profile',),'')):
            changed=copy.deepcopy(evidence);target=changed
            for k in path[:-1]:target=target[k]
            target[path[-1]]=replacement
            with self.subTest(path=path),self.assertRaises(f.rc.RuntimeUnavailable):module._receipts(changed,inspection)
