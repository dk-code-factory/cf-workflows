"""Closed wire SOURCE controls only; engine/source order is not synthesized proof."""
import copy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import tests.dk_pr_fix
from prfix import capture, issue_prior_finalizer as prior, issue_native_handles as handles, runtime_controls as runtime


class PriorFinalizerDecoder(unittest.TestCase):
    def setUp(self):
        clock=patch.object(runtime,'time',SimpleNamespace(monotonic=lambda:10.,monotonic_ns=lambda:10_000_000_000))
        clock.start();self.addCleanup(clock.stop)
        context={'run_id':'a'*32,'job_id':handles.JOB,'step_id':handles.DISPOSE_STEP,'iteration':1,
            'attempt_id':'7'*32,'attempt':1,'generation':2,'operation_key':'dispose-original'}
        owner={'run_id':'a'*32,'generation':2}
        self.envelope={'protocol':'action-v1','phase':'execute','context':context,'runtime_owner':owner,
            'task_state':{'socket':'/engine-task-state/rpc.sock','token':'f'*64},'input':{}}
        self.end=11_000_000_000
        self.envelope['caller_deadline']={'version':1,'clock':'linux-clock-monotonic-v1','end_ns':self.end,
            'scope':{'phase':'execute','context':copy.deepcopy(context),'runtime_owner':copy.deepcopy(owner)}}
        self.original={'root_run_id':'a'*32,'native_plan_identity':'1'*64,
            'package':{'workflow':handles.ROOT},'provenance':{'request_id':'original'}}
        current={'version':1,'phase':'execute','runtime_owner':owner,
            'original_action':{'workflow':handles.ROOT,**{k:v for k,v in context.items() if k!='operation_key'}},
            **self.original}
        self.action={'workflow':handles.ROOT,'run_id':'a'*32,'job_id':handles.JOB,'step_id':handles.STEP,
            'iteration':1,'attempt_id':'b'*32,'attempt':1,'generation':2}
        historical={**copy.deepcopy(current),'original_action':self.action}
        message={'message_id':'c'*32,'sequence':1,'generation':1,'status':'succeeded',
            'session_fingerprint':'2'*64,'result_sha256':'3'*64,'terminal':True,'cleanup_confirmed':True}
        handle={'run_id':'d'*32,'workflow':handles.STAGE,'job':'native','step':'stage','iteration':1,
            'attempt_id':'e'*32,'attempt_status':'succeeded','message_owner_attempt_id':'e'*32,'attempt':1,
            'agent':'agent_'+'4'*32,'worker_present':True,'closed':True,'messages':[message]}
        self.value={'version':1,'kind':'helper-native-handles-v1','execution_authority':'none','current_run':historical,
            'scope_digest':'5'*64,'capture_identity':'6'*64,'finalized':True,'handles':[handle]}
        self.prior={'version':1,'kind':'helper-prior-finalizer-v1','execution_authority':'none',
            'current_run':copy.deepcopy(current),'finalizer_action':copy.deepcopy(self.action),'native_handles':self.value}

    def read(self,value=None):
        return prior.decode(self.prior if value is None else value,self.envelope,self.original)

    def test_current_disposal_and_historical_finalizer_are_separate_operation_only_read(self):
        before=copy.deepcopy(self.envelope)
        def rpc(descriptor,query,deadline):
            self.assertEqual(descriptor,self.envelope['task_state'])
            self.assertEqual(query,{'operation':'get_current_prior_finalizer_v1'})
            self.assertLessEqual(deadline*1e9,self.end)
            return self.prior
        with patch.object(runtime,'_rpc',side_effect=rpc):value=prior.inspect(self.envelope,self.original)
        self.assertEqual(dict(value.finalizer_action),self.action)
        handles.require_finalized(value.native_handles,['agent_'+'4'*32])
        self.assertEqual(self.envelope,before)
        self.assertNotEqual(self.prior['current_run']['original_action'],self.action)

    def test_unknown_scope_action_authority_owner_cleanup_and_alias_refuse(self):
        self.read()
        changes=[lambda v:v.update(version=True),lambda v:v.update(root='caller'),
            lambda v:v.update(execution_authority='close'),lambda v:v['current_run']['original_action'].update(step_id=handles.STEP),
            lambda v:v['finalizer_action'].update(iteration=2),lambda v:v['finalizer_action'].update(generation=3),
            lambda v:v['finalizer_action'].update(attempt=True),lambda v:v['finalizer_action'].update(extra='selector'),
            lambda v:v['native_handles']['current_run']['runtime_owner'].update(generation=1),
            lambda v:v['native_handles']['current_run']['original_action'].update(attempt_id='1'*32),
            lambda v:v['native_handles'].update(finalized=False),
            lambda v:v['native_handles']['handles'][0]['messages'][0].update(cleanup_confirmed=False),
            lambda v:v['native_handles']['handles'][0].update(message_owner_attempt_id='9'*32)]
        for i,change in enumerate(changes):
            value=copy.deepcopy(self.prior);change(value)
            with self.subTest(i=i),self.assertRaises(runtime.RuntimeUnavailable):self.read(value)

    def test_expired_original_carrier_refuses_before_rpc(self):
        self.envelope['caller_deadline']['end_ns']=1
        with patch.object(runtime,'_rpc',side_effect=AssertionError('no read')),self.assertRaises(runtime.RuntimeUnavailable):
            prior.inspect(self.envelope,self.original)
