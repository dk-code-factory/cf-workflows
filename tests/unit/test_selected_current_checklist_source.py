"""Current producer/mounted bytes are real; RPC and kernel mapping SCRIPTED.

These controls qualify the fixed source context, never a worker or prompt grant.
Original paired5s caller/min2s reader and real15s piece limits are retained.
"""
import copy
import importlib
import unittest

import test_selected_current_claim as current_claim
import test_runtime_component_controls as wire
from test_selected_current_inputs import admission


class CurrentChecklistSource(unittest.TestCase):
    def setUp(self):
        self.c=current_claim.CurrentClaim('runTest');self.c.setUp();self.addCleanup(self.c.doCleanups)

    def setup(self,child=False):
        c=self.c;c.setup_current(admission.CLAUDE_PROVIDER if child else None,child)
        self.module=importlib.import_module(c.module.__package__+'.selected_checklist_source')
        self.proof=copy.deepcopy(c.f.proof_v2)
        self.proof['current_run']['original_action'].update(workflow='workflows/native.yml',job_id='prepare',step_id='check')
        self.proof['helper_capture']['workflow']='workflows/native.yml'
        self.envelope=wire.envelope();self.envelope['input']={'plan':c.inputs['plan'],'claim':'claim_'+'a'*64,
            'agent':'agent_'+'9'*32,'round':1,'publication':''}
        self.envelope['context']=copy.deepcopy(c.port._context)
        self.envelope['context'].update(job_id='prepare',step_id='check')
        self.envelope['runtime_owner']=copy.deepcopy(c.port._owner)
        self.envelope['task_state']=copy.deepcopy(c.port._descriptor)
        self.envelope['caller_deadline']={'version':1,'clock':'linux-clock-monotonic-v1','end_ns':c.port._caller_end_ns,
            'scope':{'phase':'execute','context':{k:v for k,v in self.envelope['context'].items()
                if k not in ('execution_fingerprint','credential_refs')},'runtime_owner':copy.deepcopy(c.port._owner)}}
        self.port=self.module.native.CheckPreparePort.from_original_envelope(self.envelope)
        self.calls=[]

    def rpc(self,descriptor,query,end):
        self.calls.append((copy.deepcopy(query),end))
        if query=={'operation':'get_current_run'}:return copy.deepcopy(self.proof['current_run'])
        self.assertEqual(query,{'operation':'get_current_source_mount_v2'})
        return copy.deepcopy(self.proof)

    def read(self,rpc=None):
        with self.c.observed(rpc or self.rpc):return self.module.read(self.port,_actions_root=self.c.f.actions)

    def positive(self):
        result=self.read();self.assertIs(type(result),self.module.CurrentSelectedCheckPrepareContext)
        self.assertEqual(result.caller_end_ns,self.c.port._caller_end_ns)
        self.assertEqual(result.deadline,self.c.clock.now+2)
        self.assertEqual([q['operation']for q,_ in self.calls],['get_current_run','get_current_source_mount_v2',
            'get_current_source_mount_v2','get_current_run'])
        self.assertEqual({end for _,end in self.calls},{result.deadline})
        self.assertEqual(result.original_inputs(),self.c.capsule['original'])
        self.assertEqual(self.c.rows('claims'),[]);self.assertEqual(self.c.rows('operations'),[])
        self.assertEqual(self.c.rows('reservations'),[])
        self.assertFalse(hasattr(result,'prompt'));self.assertFalse(hasattr(result,'evidence_json'))
        return result

    def test_current_codex_source_context_retains_original_caller_and_four_reads(self):
        self.setup();self.positive()

    def test_current_required_read_child_remains_source_only_without_worker_grant(self):
        self.setup(True);result=self.positive()
        self.assertTrue(self.c.selected[0]['selection']['children'])
        self.assertEqual(result.port._inputs_json,self.c.rc.go_json(self.envelope['input']))

    def test_final_owner_change_refuses_without_prompt_or_sql_effect(self):
        self.setup()
        def changed(d,q,e):
            value=self.rpc(d,q,e)
            if len(self.calls)==4:value['runtime_owner']['generation']+=1
            return value
        with self.assertRaises(self.c.rc.RuntimeUnavailable):self.read(changed)
        self.assertEqual(self.c.rows('claims'),[]);self.assertEqual(self.c.rows('operations'),[])

    def test_original_expiry_and_native_accept_port_refuse_before_source_read(self):
        self.setup();now=self.c.clock.now
        self.c.clock.now=self.port._caller_end_ns/1_000_000_000+1
        with self.assertRaises(self.c.rc.RuntimeUnavailable):self.read()
        self.assertEqual(self.calls,[])
        self.c.clock.now=now
        value=copy.deepcopy(self.envelope)
        self.module.native.CheckPreparePort.from_original_envelope(value)
        value['context'].update(job_id='accept',step_id='accepted')
        value['caller_deadline']['scope']['context']={k:v for k,v in value['context'].items()
            if k not in ('execution_fingerprint','credential_refs')}
        self.assertEqual(self.c.rc._caller_deadline_end(value,required=True),self.port._caller_end_ns)
        with self.assertRaises(self.c.rc.RuntimeUnavailable):self.module.native.CheckPreparePort.from_original_envelope(value)
        with self.assertRaises(self.c.rc.RuntimeUnavailable):self.module.CurrentSelectedCheckPrepareContext(
            {},{},{},{},{},{},self.port,self.c.f.actions,0)
