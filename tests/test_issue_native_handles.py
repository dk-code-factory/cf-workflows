"""Closed consumer controls only; no runtime finalization/disposal is qualified."""
import copy
import time
import unittest
from unittest.mock import patch

import dk_pr_fix  # Installed helper import setup.
from prfix import issue_native_handles as handles, runtime_controls as runtime


class NativeHandleDecoder(unittest.TestCase):
    def setUp(self):
        context={'run_id':'a'*32,'job_id':handles.JOB,'step_id':handles.STEP,'iteration':1,
            'attempt_id':'b'*32,'attempt':1,'generation':2,'operation_key':'actual-operation'}
        owner={'run_id':'a'*32,'generation':2}
        self.envelope={'protocol':'action-v1','phase':'execute','context':context,'runtime_owner':owner,
            'task_state':{'socket':'/engine-task-state/rpc.sock','token':'f'*64},'input':{}}
        self.end=time.monotonic_ns()+1_000_000_000
        self.envelope['caller_deadline']={'version':1,'clock':'linux-clock-monotonic-v1','end_ns':self.end,
            'scope':{'phase':'execute','context':copy.deepcopy(context),'runtime_owner':copy.deepcopy(owner)}}
        self.original={'root_run_id':'a'*32,'native_plan_identity':'1'*64,
            'package':{'workflow':handles.ROOT},'provenance':{'request_id':'original'}}
        current={'version':1,'phase':'execute','runtime_owner':owner,
            'original_action':{'workflow':handles.ROOT,**{k:v for k,v in context.items() if k!='operation_key'}},**self.original}
        message={'message_id':'c'*32,'sequence':1,'generation':1,'status':'succeeded',
            'session_fingerprint':'2'*64,'result_sha256':'3'*64,'terminal':True,'cleanup_confirmed':True}
        handle={'run_id':'d'*32,'workflow':handles.STAGE,'job':'native','step':'stage','iteration':1,
            'attempt_id':'e'*32,'attempt_status':'succeeded','message_owner_attempt_id':'e'*32,'attempt':1,'agent':'agent_'+'4'*32,'worker_present':True,'closed':True,'messages':[message]}
        self.value={'version':1,'kind':'helper-native-handles-v1','execution_authority':'none','current_run':current,
            'scope_digest':'5'*64,'capture_identity':'6'*64,'finalized':True,'handles':[handle]}

    def decode(self,value=None):
        return handles.decode(self.value if value is None else value,self.envelope,self.original)

    def test_operation_only_read_uses_original_carrier_and_retains_failed_history(self):
        message=self.value['handles'][0]['messages'][0]
        historical={**message,'message_id':'9'*32,'status':'canceled','sequence':2,'generation':0,'result_sha256':'8'*64,'session_fingerprint':''}
        self.value['handles'][0]['messages'].append(historical)
        def read(descriptor,query,deadline):
            self.assertEqual(query,{'operation':'get_current_native_handles_v1'})
            self.assertEqual(descriptor,self.envelope['task_state']);self.assertLessEqual(deadline*1e9,self.end)
            return self.value
        with patch.object(runtime,'_rpc',side_effect=read):evidence=handles.inspect(self.envelope,self.original)
        handles.require_finalized(evidence,['agent_'+'4'*32])
        self.assertEqual(evidence.handles[0].messages[1].status,'canceled')
        self.assertEqual(evidence.handles[0].messages[1].session_fingerprint,'')
        with self.assertRaisesRegex(runtime.RuntimeUnavailable,'unavailable'):
            handles.require_finalized(evidence,['agent_'+'7'*32])

    def test_false_finalized_idle_closed_and_cleanup_are_independent(self):
        for field,value in (('closed',False),('worker_present',False)):
            edited=copy.deepcopy(self.value);edited['handles'][0][field]=value
            with self.subTest(field=field),self.assertRaises(runtime.RuntimeUnavailable):self.decode(edited)
        for field,value in (('terminal',False),('cleanup_confirmed',False),('status','running')):
            edited=copy.deepcopy(self.value);edited['handles'][0]['messages'][0][field]=value
            with self.subTest(field=field),self.assertRaises(runtime.RuntimeUnavailable):self.decode(edited)
        self.value['finalized']=False;self.value['handles'][0]['closed']=False
        self.value['handles'][0]['messages'][0].update(status='uncertain',terminal=False,cleanup_confirmed=False)
        evidence=self.decode();self.assertEqual(evidence.handles[0].messages[0].status,'uncertain')
        with self.assertRaises(runtime.RuntimeUnavailable):handles.require_finalized(evidence,['agent_'+'4'*32])

    def test_missing_worker_failure_is_retained_without_becoming_an_accepted_session(self):
        self.value['handles'][0].update(worker_present=False,attempt_status='failed',messages=[])
        evidence=self.decode();self.assertFalse(evidence.handles[0].worker_present)
        with self.assertRaises(runtime.RuntimeUnavailable):handles.require_finalized(evidence,['agent_'+'4'*32])
        self.value['handles'][0]['attempt_status']='succeeded'
        with self.assertRaises(runtime.RuntimeUnavailable):self.decode()

    def test_recovered_physical_alias_retains_one_original_message_owner(self):
        original=self.value['handles'][0]
        alias={**copy.deepcopy(original),'run_id':'f'*32,'attempt_id':'8'*32,'attempt':2,'messages':[]}
        self.value['handles'].append(alias)
        self.value['handles'][0]['attempt_status']='running'
        evidence=self.decode();self.assertEqual(len(evidence.handles),2)
        self.assertEqual(evidence.handles[1].message_owner_attempt_id,'e'*32)
        self.assertEqual(evidence.handles[0].attempt_status,'running')
        handles.require_finalized(evidence,['agent_'+'4'*32])
        self.assertEqual(sum(len(handle.messages) for handle in evidence.handles),1)
        for change in ({'message_owner_attempt_id':'7'*32},{'agent':'agent_'+'7'*32},
                       {'workflow':'workflows/native.yml'},{'iteration':2},
                       {'worker_present':False},{'attempt_status':'running'},{'messages':copy.deepcopy(original['messages'])}):
            edited=copy.deepcopy(self.value);edited['handles'][1].update(change)
            with self.subTest(change=change),self.assertRaises(runtime.RuntimeUnavailable):self.decode(edited)
        edited=copy.deepcopy(self.value)
        edited['handles'][0]['message_owner_attempt_id']='8'*32
        with self.assertRaises(runtime.RuntimeUnavailable):self.decode(edited)

    def test_closed_types_duplicates_foreign_coordinates_and_owners_refuse(self):
        mutations=[lambda v:v.update(version=True),lambda v:v.update(execution_authority='dispose'),
            lambda v:v.update(extra='selector'),lambda v:v.update(finalized=1),
            lambda v:v['current_run']['runtime_owner'].update(generation=True),
            lambda v:v['current_run']['original_action'].update(workflow='workflows/helper.yml'),
            lambda v:v['current_run']['original_action'].update(job_id='caller-selected'),
            lambda v:v['current_run'].update(root_run_id='f'*32),
            lambda v:v['current_run'].update(native_plan_identity='f'*64),
            lambda v:v['handles'].append(copy.deepcopy(v['handles'][0])),
            lambda v:v['handles'][0].update(worker_present=1),
            lambda v:v['handles'][0].update(workflow='workflows/native.yml'),
            lambda v:v['handles'][0].update(attempt=True),
            lambda v:v['handles'][0]['messages'].append(copy.deepcopy(v['handles'][0]['messages'][0])),
            lambda v:v['handles'][0]['messages'][0].update(terminal=1),
            lambda v:v['handles'][0]['messages'][0].update(result_sha256=''),
            lambda v:v['handles'][0]['messages'][0].update(generation=0),
            lambda v:v['current_run'].pop('package'),
            lambda v:v['handles'][0]['messages'][0].update(status='uncertain')]
        for index,mutate in enumerate(mutations):
            edited=copy.deepcopy(self.value);mutate(edited)
            with self.subTest(index=index),self.assertRaises(runtime.RuntimeUnavailable):self.decode(edited)

    def test_expired_missing_and_payload_deadline_never_supply_the_original_end(self):
        for mutation in (lambda e:e.pop('caller_deadline'),lambda e:e['caller_deadline'].update(end_ns=1),
                         lambda e:e['caller_deadline']['scope']['runtime_owner'].update(generation=3)):
            envelope=copy.deepcopy(self.envelope);mutation(envelope)
            envelope['input']['caller_deadline']=self.envelope['caller_deadline']
            with self.assertRaises(runtime.RuntimeUnavailable),patch.object(runtime,'_rpc',side_effect=AssertionError('no read')):
                handles.inspect(envelope,self.original)
