"""Checkpoint identity, journal rows and retained result guards in memory."""
import copy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import tests.dk_pr_fix  # Import path only; no workflow fixture ancestry.
from prfix import core, ordinary_checklist_checkpoint as checkpoint, ordinary_checklist_source as source, runtime_controls as rc

ROOT = Path('/unit/checklist-checkpoint')
INNER_REFERENCE = 'artifacts/' + '1'*64 + '.json'
OUTER_REFERENCE = 'artifacts/' + '2'*64 + '.json'


def checkpoint_values():
    plan={'logical_run':'run-original','fingerprint':'3'*64}
    action={'run_id':'a'*32,'job_id':'prepare','step_id':'check','iteration':0,
        'attempt_id':'original-check','attempt':1,'generation':1,'operation_key':'original-check',
        'execution_fingerprint':'b'*64}
    owner={'run_id':'c'*32,'generation':1}
    inputs={'plan':'artifacts/'+core.digest(plan)+'.json','claim':'original-claim',
        'agent':'agent_'+'d'*32,'round':1,'publication':''}
    envelope={'protocol':'action-v1','phase':'execute','context':action,'runtime_owner':owner,'input':inputs,
        'task_state':{'socket':'/engine-task-state/rpc.sock','token':'e'*64},
        'caller_deadline':{'version':1,'clock':'linux-clock-monotonic-v1','end_ns':2_000_000_000,
            'scope':{'phase':'execute','context':{k:v for k,v in action.items() if k!='execution_fingerprint'},
                'runtime_owner':copy.deepcopy(owner)}}}
    port=source.CheckPreparePort.from_original_envelope(envelope)
    before={'version':1,'phase':'execute','original_action':{'workflow':'workflows/native.yml',
            **{k:v for k,v in action.items() if k not in ('execution_fingerprint','operation_key')}},
        'runtime_owner':owner,'root_run_id':'f'*32,'native_plan_identity':'4'*64,
        'package':{'name':'cf-workflows','version':'1.0'},'provenance':{'request_id':'original'}}
    # _same_native compares already-validated observations; these are only its
    # relevant immutable projections, not a claimed full engine wire fixture.
    message={'selected_attempt_id':'selected-original','message_owner_attempt_id':'message-original',
        'invocation_id':'invocation-original','structured_sha256':'5'*64}
    native={'current_run':before,'original':copy.deepcopy(message),'latest':copy.deepcopy(message),
        'messages':[copy.deepcopy(message)],'worker':{'remaining_turns':7}}
    capsule={'key':'6'*64,'input_identity':'7'*64,'base_manifest':'8'*64,'prepared_digest':'9'*64,
        'request_reference':'requests/'+'a'*64+'.json','provenance':{'request_id':'original'}}
    association={'capture_identity':'b'*64,'package_prefix':''}
    context=source.CheckPrepareContext({}, {}, capsule, association, before, port, ROOT, 2, _seal=source._VALIDATED)
    return plan,context,native,capsule,association


class ChecklistCheckpointRules(unittest.TestCase):
    def setUp(self):
        clock=patch.object(rc,'time',SimpleNamespace(monotonic=lambda:1,monotonic_ns=lambda:1_000_000_000))
        clock.start();self.addCleanup(clock.stop)
        self.plan,self.context,self.native,self.capsule,self.association=checkpoint_values()
        self.inputs=rc.strict_json(self.context.port._inputs_json)
        self.ledger=object.__new__(core.Ledger);self.ledger.logical_run='run-original'
        self.ledger.db=Mock(spec=['execute'])
        self.rows={'outer':None,'inner':None}
        def execute(sql,parameters=()):
            self.assertEqual(sql,'SELECT kind,input,state,result FROM operations WHERE id=?')
            self.assertIn(parameters,(('outer',),('inner',)))
            return SimpleNamespace(fetchone=lambda:copy.deepcopy(self.rows[parameters[0]]))
        self.ledger.db.execute.side_effect=execute

    def test_checkpoint_identity_binds_original_plan_operation_and_wire(self):
        inputs,ident,fingerprint=checkpoint._identity(self.context.port,self.ledger,self.plan)
        self.assertEqual(inputs,self.inputs)
        self.assertEqual(ident,core.digest(['run-original','check_prepare','original-check']))
        self.assertEqual(fingerprint,core.digest(['3'*64,self.inputs]))
        self.ledger.logical_run='foreign'
        with self.assertRaises(rc.RuntimeUnavailable):checkpoint._identity(self.context.port,self.ledger,self.plan)
        self.ledger.logical_run='run-original'
        with self.assertRaises(rc.RuntimeUnavailable):checkpoint._identity(self.context.port,self.ledger,{**self.plan,'foreign':True})
        self.ledger.db.execute.assert_not_called()

    def test_outer_journal_row_allows_only_missing_or_original_uncertain_complete_states(self):
        self.assertEqual(checkpoint._rows(self.ledger,'outer','inner','fingerprint'),(None,None))
        for state,result in (('uncertain',''),('complete',OUTER_REFERENCE)):
            self.rows['outer']={'kind':'check_prepare','input':'fingerprint','state':state,'result':result}
            self.assertEqual(checkpoint._rows(self.ledger,'outer','inner','fingerprint')[0],self.rows['outer'])
        for key,value in (('kind','foreign'),('input','foreign'),('state','prepared'),('result',OUTER_REFERENCE)):
            self.rows['outer']={'kind':'check_prepare','input':'fingerprint','state':'uncertain','result':''}
            self.rows['outer'][key]=value
            with self.subTest(key=key),self.assertRaises(rc.RuntimeUnavailable):checkpoint._rows(self.ledger,'outer','inner','fingerprint')
        self.assertEqual([call.args[1] for call in self.ledger.db.execute.call_args_list[:2]],[('outer',),('inner',)])

    def test_retained_native_header_cannot_be_changed_even_with_new_artifact_hashes(self):
        checkpoint._same_native(self.native,self.native)
        for injury in ('phase','extra','version','owner-field','message'):
            old=copy.deepcopy(self.native)
            if injury=='phase':old['current_run']['phase']='foreign'
            elif injury=='extra':old['current_run']['foreign']='unbound'
            elif injury=='version':old['current_run']['version']=99
            elif injury=='owner-field':old['current_run']['runtime_owner']['foreign']='unbound'
            else:old['original']['structured_sha256']='0'*64
            with self.subTest(injury=injury),self.assertRaises(rc.RuntimeUnavailable):checkpoint._same_native(old,self.native)

    def test_current_owner_and_selected_alias_can_advance_while_message_and_remaining_stay_exact(self):
        new=copy.deepcopy(self.native);new['current_run']['phase']='reconcile'
        new['current_run']['runtime_owner']['generation']=2
        for message in (new['original'],new['latest'],*new['messages']):message['selected_attempt_id']='selected-restored'
        before=copy.deepcopy(new);checkpoint._same_native(self.native,new);self.assertEqual(new,before)
        for path,value in ((('worker','remaining_turns'),6),
                (('latest','message_owner_attempt_id'),'foreign'),(('current_run','runtime_owner','run_id'),'0'*32),
                (('current_run','runtime_owner','generation'),0)):
            injured=copy.deepcopy(new);target=injured
            for key in path[:-1]:target=target[key]
            target[path[-1]]=value
            with self.subTest(path=path),self.assertRaises(rc.RuntimeUnavailable):checkpoint._same_native(self.native,injured)

    def retained_values(self):
        facts={'kind':'retained-original-facts'};output={'prompt':'original prompt','task_input':{'claim':'original-claim'}}
        record={'version':1,'kind':checkpoint._RECORD,'execution_authority':'none','operation':'outer',
            'fingerprint':'fingerprint','inputs':self.inputs,'ordinary_inputs':self.capsule,
            'source':self.association,'predecessor':facts,'native':self.native,'output':output}
        evidence={'operation':'outer','input':'fingerprint','ordinary_checklist':{'version':1,'kind':checkpoint._RECORD,
            'reference':INNER_REFERENCE,'capsule_key':self.capsule['key'],'wire_inputs_sha256':core.digest(self.inputs)}}
        wrapper={'operation':'outer','input':'fingerprint','result':{'output':output,'evidence':evidence}}
        outer={'state':'complete','result':OUTER_REFERENCE}
        saved={'state':'complete','kind':checkpoint._KIND,'result':INNER_REFERENCE,'input':core.digest(record)}
        prior=SimpleNamespace(facts_json=rc.go_json(facts));current=SimpleNamespace(evidence_json=rc.go_json(self.native))
        return record,wrapper,outer,saved,prior,current

    def test_retained_result_binds_both_journal_rows_capsule_predecessor_wire_and_output(self):
        record,wrapper,outer,saved,prior,current=self.retained_values()
        def read(root,reference):
            self.assertEqual(root,ROOT)
            self.assertIn(reference,(INNER_REFERENCE,OUTER_REFERENCE))
            return copy.deepcopy(record if reference==INNER_REFERENCE else wrapper)
        with patch.object(core,'read_artifact',side_effect=read) as reader:
            result=checkpoint._retained(ROOT,self.ledger,self.plan,self.context,prior,current,
                'outer','fingerprint','inner',outer,saved)
            self.assertEqual(result['output'],record['output']);self.assertEqual(result['evidence']['artifact'],OUTER_REFERENCE)
            self.assertEqual([call.args[1] for call in reader.call_args_list],[INNER_REFERENCE,OUTER_REFERENCE])
            for key,value in (('version',True),('execution_authority','dispatch'),('operation','foreign'),
                    ('fingerprint','foreign'),('inputs',{}),('source',{}),('predecessor',{}),('ordinary_inputs',{})):
                old=copy.deepcopy(record);record[key]=value;saved['input']=core.digest(record)
                with self.subTest(key=key),self.assertRaises(rc.RuntimeUnavailable):
                    checkpoint._retained(ROOT,self.ledger,self.plan,self.context,prior,current,'outer','fingerprint','inner',outer,saved)
                record.clear();record.update(old);saved['input']=core.digest(record)
            wrapper['result']['output']={'prompt':'foreign','task_input':{}}
            with self.assertRaises(rc.RuntimeUnavailable):
                checkpoint._retained(ROOT,self.ledger,self.plan,self.context,prior,current,'outer','fingerprint','inner',outer,saved)

    def test_missing_partial_or_foreign_inner_proof_refuses_before_artifact_reads(self):
        record,wrapper,outer,saved,prior,current=self.retained_values()
        with patch.object(core,'read_artifact',side_effect=AssertionError('unexpected artifact read')) as reader:
            for changed_outer,changed_saved in ((None,saved),(outer,None),({**outer,'state':'uncertain'},saved),
                    (outer,{**saved,'state':'uncertain'}),(outer,{**saved,'kind':'foreign'})):
                with self.subTest(outer=changed_outer,saved=changed_saved),self.assertRaises(rc.RuntimeUnavailable):
                    checkpoint._retained(ROOT,self.ledger,self.plan,self.context,prior,current,
                        'outer','fingerprint','inner',changed_outer,changed_saved)
            reader.assert_not_called()

    def test_result_wrapper_is_closed_and_adds_reference_without_mutating_stored_evidence(self):
        record,wrapper,outer,saved,prior,current=self.retained_values();original=copy.deepcopy(wrapper)
        with patch.object(core,'read_artifact',return_value=wrapper):
            actual,result=checkpoint._result(ROOT,OUTER_REFERENCE)
            self.assertEqual(actual,original);self.assertEqual(wrapper,original)
            self.assertEqual(result['evidence']['artifact'],OUTER_REFERENCE)
            wrapper['result']['evidence']['extra']=True
            with self.assertRaises(rc.RuntimeUnavailable):checkpoint._result(ROOT,OUTER_REFERENCE)
