"""Checklist predecessor source/identity guards without admitted workflows."""
import copy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import tests.dk_pr_fix  # Import path only; no integration fixture ancestry.
from prfix import capture, core, ordinary_checklist as checklist, ordinary_checklist_source as source, runtime_controls as rc

ROOT=Path('/unit/checklist-join')


def join_values(round_number=1):
    plan={'logical_run':'run-original','fingerprint':'1'*64,'execution_fingerprint':'b'*64}
    action={'run_id':'a'*32,'job_id':'prepare','step_id':'check','iteration':0,'attempt_id':'check-original',
        'attempt':1,'generation':1,'operation_key':'check-original','execution_fingerprint':'b'*64}
    owner={'run_id':'c'*32,'generation':2}
    inputs={'plan':'artifacts/'+core.digest(plan)+'.json','claim':'claim-original',
        'agent':'agent_'+'d'*32,'round':round_number,'publication':''}
    envelope={'protocol':'action-v1','phase':'execute','context':action,'runtime_owner':owner,'input':inputs,
        'task_state':{'socket':'/engine-task-state/rpc.sock','token':'e'*64},
        'caller_deadline':{'version':1,'clock':'linux-clock-monotonic-v1','end_ns':2_000_000_000,
            'scope':{'phase':'execute','context':{k:v for k,v in action.items() if k!='execution_fingerprint'},
                'runtime_owner':copy.deepcopy(owner)}}}
    before={'version':1,'phase':'execute','original_action':{'workflow':'workflows/native.yml',
            **{k:v for k,v in action.items() if k not in ('execution_fingerprint','operation_key')}},
        'runtime_owner':owner,'root_run_id':'f'*32,'native_plan_identity':'2'*64,
        'package':{'name':'cf-workflows','version':'1.0'},'provenance':{'request_id':'original'}}
    capsule={'key':'3'*64,'input_identity':'4'*64,'base_manifest':'5'*64,'prepared_digest':'6'*64,
        'request_reference':'requests/'+'7'*64+'.json','provenance':{'request_id':'original'}}
    association={'capture_identity':'8'*64,'source_manifest_id':'9'*64,'native_plan_identity':'2'*64,'package_prefix':''}
    port=source.CheckPreparePort.from_original_envelope(envelope)
    context=source.CheckPrepareContext({}, {}, capsule, association, before, port, ROOT, 2, _seal=source._VALIDATED)
    return envelope,plan,context,before,capsule,association


class ChecklistJoinRules(unittest.TestCase):
    def setUp(self):
        self.clock=SimpleNamespace(monotonic=Mock(return_value=1),monotonic_ns=Mock(return_value=1_000_000_000))
        for module in (rc,core,capture):
            timer=patch.object(module,'time',self.clock);timer.start();self.addCleanup(timer.stop)
        self.envelope,self.plan,self.context,self.before,self.capsule,self.association=join_values()

    def test_original_envelope_input_is_detached_and_cannot_be_swapped_after_source_read(self):
        original=rc.strict_json(self.context.port._inputs_json)
        self.envelope['input']['agent']='foreign';self.envelope['input']['round']=3
        self.envelope['context']['operation_key']='foreign';self.envelope['runtime_owner']['generation']=99
        self.assertEqual(rc.strict_json(self.context.port._inputs_json),original)
        self.assertEqual(self.context.port._context['operation_key'],'check-original')
        self.assertEqual(self.context.port._owner['generation'],2)

    def test_original_scope_allows_only_monotonic_same_owner_and_identical_package_provenance(self):
        old=copy.deepcopy(self.before);old['runtime_owner']['generation']=1
        checklist._scope(old,self.before)
        for path,value in ((('root_run_id',),'0'*32),(('native_plan_identity',),'0'*64),
                (('package',),{'name':'foreign'}),(('provenance',),{'request_id':'foreign'}),
                (('runtime_owner','run_id'),'0'*32),(('runtime_owner','generation'),0),
                (('runtime_owner','generation'),3),(('runtime_owner','generation'),True)):
            changed=copy.deepcopy(old);target=changed
            for key in path[:-1]:target=target[key]
            target[path[-1]]=value
            with self.subTest(path=path),self.assertRaises(rc.RuntimeUnavailable):checklist._scope(changed,self.before)

    def test_controlled_and_baseline_source_bind_exact_capsule_capture_and_original_scope(self):
        for controlled in (True,False):
            record={'ordinary_inputs':copy.deepcopy(self.capsule)}
            if controlled:
                record.update(source={'authenticated_source':copy.deepcopy(self.association)},
                    inspection={'current_run':copy.deepcopy(self.before)})
            else:record.update(source=copy.deepcopy(self.association),native={'current_run':copy.deepcopy(self.before)})
            checklist._source_binding(record,self.context)
            for key in ('key','input_identity','base_manifest','prepared_digest','request_reference','provenance'):
                changed=copy.deepcopy(record);changed['ordinary_inputs'][key]='foreign'
                with self.subTest(controlled=controlled,capsule=key),self.assertRaises(rc.RuntimeUnavailable):
                    checklist._source_binding(changed,self.context)
            for key in ('capture_identity','source_manifest_id','native_plan_identity','package_prefix'):
                changed=copy.deepcopy(record)
                target=changed['source']['authenticated_source'] if controlled else changed['source']
                target[key]='foreign'
                with self.subTest(controlled=controlled,source=key),self.assertRaises(rc.RuntimeUnavailable):
                    checklist._source_binding(changed,self.context)

    def ledger_port(self):
        ledger=object.__new__(core.Ledger);ledger.logical_run='run-original';ledger._progress_end=None
        ledger.db=Mock(spec=['execute','set_progress_handler'])
        def execute(sql,parameters=()):
            if sql=='PRAGMA busy_timeout':return SimpleNamespace(fetchone=lambda:(431,))
            if sql.startswith('PRAGMA busy_timeout='):return None
            raise AssertionError('unexpected SQL: '+sql)
        ledger.db.execute.side_effect=execute
        return ledger

    def test_later_round_refuses_before_plan_artifact_or_claim_row_read(self):
        ledger=self.ledger_port()
        # Positive boundary: original round1 reaches its plan read.
        with patch.object(core,'read_artifact',side_effect=OSError('plan read boundary')) as reader:
            with self.assertRaisesRegex(OSError,'plan read boundary'):
                checklist._initial_predecessor(self.context,ROOT,ledger,self.plan)
            reader.assert_called_once_with(ROOT,rc.strict_json(self.context.port._inputs_json)['plan'])
        for round_number in (2,3):
            envelope,plan,context,*_=join_values(round_number)
            with patch.object(core,'read_artifact',side_effect=AssertionError('later round read artifact')) as reader:
                with self.subTest(round=round_number),self.assertRaises(rc.RuntimeUnavailable):
                    checklist.local_predecessor(context,ROOT,ledger,plan)
                reader.assert_not_called()
        self.assertFalse(any(call.args[0].startswith('SELECT ') for call in ledger.db.execute.call_args_list))

    def test_expired_predecessor_refuses_before_any_artifact_or_sql_read(self):
        ledger=self.ledger_port();self.clock.monotonic.return_value=3
        with patch.object(core,'read_artifact',side_effect=AssertionError('expired read artifact')) as reader:
            with self.assertRaises(rc.RuntimeUnavailable):checklist.local_predecessor(self.context,ROOT,ledger,self.plan)
            reader.assert_not_called()
        ledger.db.execute.assert_not_called()

    def test_predecessor_carrier_is_sealed_and_detaches_retained_facts_without_prompt_authority(self):
        facts={'claim':{'id':'original'}}
        with self.assertRaises(rc.RuntimeUnavailable):checklist.InitialPredecessor(self.context,ROOT,None,facts)
        value=checklist.InitialPredecessor(self.context,ROOT,None,facts,_seal=checklist._VALIDATED)
        facts['claim']['id']='foreign'
        self.assertEqual(rc.strict_json(value.facts_json),{'claim':{'id':'original'}})
        self.assertFalse(hasattr(value,'prompt'));self.assertFalse(hasattr(value,'continuation_allowed'))
