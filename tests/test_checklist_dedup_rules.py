"""Checklist seed deadline and current-owner decisions without SQL or packages."""
import copy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import tests.dk_pr_fix  # Import path only; no external fixture ancestry.
from prfix import core, ordinary_checklist_checkpoint as checkpoint, ordinary_checklist_source as source, runtime_controls as rc

ROOT=Path('/unit/checklist-seed')


def seed_values():
    action={'run_id':'a'*32,'job_id':'prepare','step_id':'check','iteration':0,'attempt_id':'check-original',
        'attempt':1,'generation':1,'operation_key':'check-original','execution_fingerprint':'b'*64}
    owner={'run_id':'c'*32,'generation':2}
    envelope={'protocol':'action-v1','phase':'execute','context':action,'runtime_owner':owner,
        'input':{'plan':'artifacts/'+'1'*64+'.json','claim':'claim-original','agent':'agent_'+'d'*32,'round':1,'publication':''},
        'task_state':{'socket':'/engine-task-state/rpc.sock','token':'e'*64},
        'caller_deadline':{'version':1,'clock':'linux-clock-monotonic-v1','end_ns':2_000_000_000,
            'scope':{'phase':'execute','context':{k:v for k,v in action.items() if k!='execution_fingerprint'},
                'runtime_owner':copy.deepcopy(owner)}}}
    before={'version':1,'phase':'execute','original_action':{'workflow':'workflows/native.yml',
            **{k:v for k,v in action.items() if k not in ('execution_fingerprint','operation_key')}},
        'runtime_owner':owner,'root_run_id':'f'*32,'native_plan_identity':'2'*64,
        'package':{'name':'cf-workflows','version':'1.0','engine_version':'unit-version','skill':'dk-pr-fix',
            'workflow':'workflows/main.yml','digest':'3'*64,'host_digest':'4'*64},
        'provenance':{'version':1,'purpose':'workflow','request_id':'request-original','request_digest':'5'*64,
            'workspace_digest':'6'*64,'source_digest':'7'*64,'host_digest':'4'*64,'skill':'dk-pr-fix'}}
    return envelope,before


class ChecklistSeedRules(unittest.TestCase):
    def setUp(self):
        self.clock=SimpleNamespace(monotonic=Mock(return_value=1),monotonic_ns=Mock(return_value=1_000_000_000))
        clock=patch.object(rc,'time',self.clock);clock.start();self.addCleanup(clock.stop)
        self.envelope,self.before=seed_values()
        self.port=source.CheckPreparePort.from_original_envelope(self.envelope)

    def test_expired_seed_refuses_before_any_remote_query_or_sql_effect(self):
        ledger=object.__new__(core.Ledger);ledger.read_only=False
        ledger.db=Mock(spec=['execute','in_transaction']);ledger.db.in_transaction=False
        self.clock.monotonic_ns.return_value=2_000_000_001
        with patch.object(rc,'_rpc',side_effect=AssertionError('expired seed queried engine')) as rpc:
            with self.assertRaises(rc.RuntimeUnavailable):checkpoint.execute(self.port,ROOT,None,ledger,{})
        rpc.assert_not_called();ledger.db.execute.assert_not_called()

    def test_source_current_owner_is_exact_before_source_inventory_is_read(self):
        self.assertEqual(source.current(copy.deepcopy(self.before),self.port),'')
        for field,value in (('generation',3),('run_id','0'*32)):
            before=copy.deepcopy(self.before);before['runtime_owner'][field]=value
            with patch.object(rc,'_rpc',return_value={'current_run':before}) as rpc, \
                    patch.object(source.native_controls,'_files',side_effect=AssertionError('foreign source read mount')) as mounted:
                with self.subTest(field=field),self.assertRaises(rc.RuntimeUnavailable):
                    source.read_for_checkpoint(self.port,_actions_root=ROOT)
                rpc.assert_called_once()
                self.assertEqual(rpc.call_args.args[:2],(self.port._descriptor,{'operation':'get_current_source_closure_v1'}))
                self.assertLessEqual(rpc.call_args.args[2],2.0)
                self.assertAlmostEqual(rpc.call_args.args[2],2.0)
                mounted.assert_not_called()

    def test_read_seed_end_uses_original_carrier_without_renewal(self):
        end=rc._read_deadline(self.port._caller_end_ns,2,required=True)
        self.assertLessEqual(end,2);self.assertAlmostEqual(end,2)
        self.clock.monotonic_ns.return_value=1_500_000_000;self.clock.monotonic.return_value=1.5
        end=rc._read_deadline(self.port._caller_end_ns,2,required=True)
        self.assertLessEqual(end,2);self.assertAlmostEqual(end,2)
        self.clock.monotonic_ns.return_value=2_000_000_000;self.clock.monotonic.return_value=2
        with self.assertRaises(rc.RuntimeUnavailable):rc._read_deadline(self.port._caller_end_ns,2,required=True)

    def test_current_source_coordinates_and_original_action_context_are_closed(self):
        self.assertEqual(source.current(copy.deepcopy(self.before),self.port),'')
        for key,value in (('workflow','workflows/foreign.yml'),('job_id','accept'),('step_id','accepted'),
                ('attempt_id','foreign'),('generation',True)):
            before=copy.deepcopy(self.before);before['original_action'][key]=value
            with self.subTest(key=key),self.assertRaises(rc.RuntimeUnavailable):source.current(before,self.port)
