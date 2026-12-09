"""Baseline task, projection and finite claim-hook rules on memory ports."""
from contextlib import contextmanager
import copy
import hashlib
import importlib
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest
import sys
from unittest.mock import Mock, patch

# A private package keeps these sealed context/exception identities together
# even after another fixture restores sys.modules but leaves package attributes.
_helpers = Path(__file__).resolve().parents[2] / 'cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix'
_name = '_ordinary_baseline_rules_helpers'
_spec = importlib.util.spec_from_file_location(_name, _helpers / '__init__.py',
    submodule_search_locations=[str(_helpers)])
_package = importlib.util.module_from_spec(_spec)
sys.modules[_name] = _package
_spec.loader.exec_module(_package)
baseline = importlib.import_module(_name + '.ordinary_baseline')
core, ordinary_inputs, rc = baseline.core, baseline.ordinary_inputs, baseline.rc
retained_source = ordinary_inputs.retained_source

ROOT=Path('/unit/ordinary-baseline')
DEFINITION=b'name: "reviewer"\ndescription: "Review."\ninstructions: "Read."\n'


def baseline_values():
    task={'id':'review-original','kind':'review','definition':'reviewer','writes':False,'assignment':'Review original.'}
    plan={'logical_run':'run-original','format':'unit-format','instructions':'original instructions',
        'settings':{},'authorizations':{},'turns':8,'tasks':[task]}
    assignment={'format':'unit-format','claim':'claim-original','task':copy.deepcopy(task),'snapshot':{'head':'original'},
        'instructions':'original instructions','settings':{},'findings':[],'verified_existing_fixes':{},'payload':{},
        'invocation':0,'authorization':{},'report_contract':{}}
    inputs={'plan':'artifacts/'+core.digest(plan)+'.json','task':task['id'],'turns':8,'payload':{}}
    call={'plan':inputs['plan'],'claim':'claim-original','mode':'initial','definition':'reviewer','agent':'',
        'prompt':'Review original.\nReturn the exact structured report contract and checklist.',
        'task_input':copy.deepcopy(assignment),'round':0,'publication':'','turns':8}
    files={'workflows/agents/reviewer.yaml':(0o644,DEFINITION)}
    action={'run_id':'a'*32,'job_id':'action','step_id':'action','iteration':0,'attempt_id':'claim-original',
        'attempt':1,'generation':1,'operation_key':'claim-original','execution_fingerprint':'b'*64}
    owner={'run_id':'c'*32,'generation':2}
    envelope={'protocol':'action-v1','phase':'execute','context':action,'runtime_owner':owner,
        'input':{'operation':'claim','payload':{}},'task_state':{'socket':'/engine-task-state/rpc.sock','token':'d'*64},
        'caller_deadline':{'version':1,'clock':'linux-clock-monotonic-v1','end_ns':102_000_000_000,
            'scope':{'phase':'execute','context':{k:v for k,v in action.items() if k!='execution_fingerprint'},
                'runtime_owner':copy.deepcopy(owner)}}}
    before={'version':1,'phase':'execute','original_action':{'workflow':'workflows/helper.yml',
            **{k:v for k,v in action.items() if k not in ('execution_fingerprint','operation_key')}},
        'runtime_owner':owner,'root_run_id':'e'*32,'native_plan_identity':'f'*64,
        'package':{'name':'cf-workflows','version':'1.0','engine_version':'unit-version','skill':'dk-pr-fix',
            'workflow':'workflows/main.yml','digest':'1'*64,'host_digest':'2'*64},
        'provenance':{'version':1,'purpose':'workflow','request_id':'original-request','request_digest':'3'*64,
            'workspace_digest':'4'*64,'source_digest':'5'*64,'host_digest':'2'*64,'skill':'dk-pr-fix'}}
    port=rc.RuntimeComponentPort.from_engine_envelope(envelope)
    retained=retained_source.ControlledSourceContext(files,{},102,_seal=retained_source._VALIDATED)
    context=ordinary_inputs.OrdinaryInputContext(retained,{},before,{},port,ROOT,102,_seal=ordinary_inputs._VALIDATED)
    return plan,task,assignment,inputs,call,files,context


class OrdinaryBaselineRules(unittest.TestCase):
    def setUp(self):
        timer=patch.object(rc,'time',SimpleNamespace(monotonic=lambda:100,monotonic_ns=lambda:100_000_000_000))
        timer.start();self.addCleanup(timer.stop)
        self.plan,self.task,self.assignment,self.inputs,self.call,self.files,self.context=baseline_values()
        self.current=rc.strict_json(self.context.before_json)
        def rpc(descriptor,query,end):
            self.assertEqual((descriptor,query,end),(self.context.port._descriptor,{'operation':'get_current_run'},102))
            return copy.deepcopy(self.current)
        query=patch.object(rc,'_rpc',side_effect=rpc);self.rpc=query.start();self.addCleanup(query.stop)
        mounted=patch.object(ordinary_inputs.native_controls,'_files',return_value={})
        mounted.start();self.addCleanup(mounted.stop)
        self.count=0;self.saved=None
        self.row={'id':'claim-original','state':'claimed','assignment':'artifacts/'+core.digest(self.assignment)+'.json'}
        db=Mock(spec=['execute','in_transaction']);db.in_transaction=False
        def execute(sql,parameters=()):
            if sql=='SELECT count(*) FROM claims WHERE task=?':
                self.assertEqual(parameters,('review-original',));result=(self.count,)
            elif sql=='SELECT * FROM claims WHERE id=?':
                self.assertEqual(parameters,('claim-original',));result=copy.deepcopy(self.row)
            elif sql=='SELECT 1 FROM operations WHERE id=?':
                self.assertEqual(parameters,('baseline-claim-operation',));result=self.saved
            elif sql=='INSERT INTO operations(id,kind,input,state,result) VALUES(?,?,?,?,?)':return None
            else:raise AssertionError('unexpected SQL: '+sql)
            return SimpleNamespace(fetchone=lambda:result)
        db.execute.side_effect=execute
        self.ledger=SimpleNamespace(db=db)
        @contextmanager
        def transaction():
            self.assertFalse(db.in_transaction);db.in_transaction=True
            try:yield db
            finally:db.in_transaction=False
        self.ledger.transaction=transaction
        self.result={'claim':'claim-original','invoke':True}
        self.record={'input_identity':'a'*64,'result':copy.deepcopy(self.result),'cached_claim':None}
        self.intent=baseline._Intent(self.context,ROOT,self.ledger,self.plan,self.task,self.inputs,
            self.assignment['snapshot'],self.assignment,self.record,'baseline-claim-operation','artifacts/'+'b'*64+'.json',
            None,_seal=baseline._SEAL)
        def read(root,reference):
            self.assertEqual((root,reference),(ROOT,self.row['assignment']));return copy.deepcopy(self.assignment)
        reader=patch.object(core,'read_artifact',side_effect=read)
        reader.start();self.addCleanup(reader.stop)

    def test_baseline_task_only_accepts_original_uncontrolled_review_verifier_and_empty_fixer(self):
        for task in (self.task,{'id':'finding_verification','kind':'verification','definition':'verifier','writes':False},
                {'id':'finding_fix','kind':'fix','definition':'fixer','writes':True,'required':True}):baseline._task(task)
        for key,value in (('agent',{}),('native_control',{}),('supplied_skill',{}),('kind','fix'),
                ('definition','verifier'),('writes',0)):
            task={**self.task,key:value}
            with self.subTest(key=key),self.assertRaises(rc.RuntimeUnavailable):baseline._task(task)

    def test_baseline_projection_preserves_full_original_assignment_call_and_definition(self):
        projection=baseline.project(self.plan,self.task,self.assignment,self.call,self.inputs,self.files)
        self.assertEqual(projection['original_call'],self.call);self.assertEqual(projection['delivery_call'],self.call)
        self.assertIsNone(projection['requested_model']);self.assertEqual(projection['base_role'],'reviewer')
        self.assertEqual(projection['definition_sha256'],hashlib.sha256(DEFINITION).hexdigest())
        self.assertEqual(projection['original_assignment_sha256'],core.digest(self.assignment))
        projection['delivery_call']['task_input']['claim']='foreign'
        self.assertEqual(self.assignment['claim'],'claim-original')
        self.assertEqual(projection['original_call']['task_input'],self.assignment)
        for key,value in (('prompt','foreign'),('definition','verifier'),('task_input',{}),('turns',True),('agent','foreign')):
            call={**self.call,key:value}
            with self.subTest(key=key),self.assertRaises(ValueError):baseline.project(self.plan,self.task,self.assignment,call,self.inputs,self.files)

    def test_restored_owner_keeps_exact_inspection_controls_and_original_frame(self):
        original={'current_run':copy.deepcopy(self.current),'controls':{'model':'original','effort':'high'}}
        fresh=copy.deepcopy(original);fresh['current_run']['runtime_owner']['generation']=3
        baseline._same_inspection(original,fresh)
        for path,value in ((('controls','model'),'foreign'),(('controls','effort'),'low'),
                (('current_run','runtime_owner','run_id'),'0'*32),(('current_run','runtime_owner','generation'),1),
                (('current_run','native_plan_identity'),'0'*64)):
            changed=copy.deepcopy(fresh);target=changed
            for key in path[:-1]:target=target[key]
            target[path[-1]]=value
            with self.subTest(path=path),self.assertRaises(rc.RuntimeUnavailable):baseline._same_inspection(original,changed)

    def test_permit_binds_exact_snapshot_assignment_invocation_and_preinsert_claim_count(self):
        self.intent.check_snapshot(self.assignment['snapshot'])
        self.intent.before_reserve(self.assignment,'claim-original',0)
        self.intent.before_insert(self.assignment,'claim-original',0)
        with self.assertRaises(rc.RuntimeUnavailable):self.intent.check_snapshot({'head':'foreign'})
        for assignment,key,invocation in (({**self.assignment,'foreign':True},'claim-original',0),
                (self.assignment,'foreign',0),(self.assignment,'claim-original',1)):
            with self.subTest(key=key,invocation=invocation),self.assertRaises(rc.RuntimeUnavailable):
                self.intent.before_reserve(assignment,key,invocation)
        self.count=1
        with self.assertRaises(rc.RuntimeUnavailable):self.intent.before_reserve(self.assignment,'claim-original',0)

    def test_private_permit_requires_original_binding_and_unopened_transaction(self):
        self.assertIs(baseline._validate(self.intent,ROOT,self.ledger,self.plan,self.task,self.inputs),self.intent)
        with self.assertRaises(rc.RuntimeUnavailable):baseline.BaselineClaim({},False)
        result=baseline.BaselineClaim(self.record,True,_seal=baseline._SEAL)
        self.record['result']['claim']='foreign'
        self.assertEqual(rc.strict_json(result.record_json)['result']['claim'],'claim-original')
        for args in ((Path('/unit/foreign'),self.ledger,self.plan,self.task,self.inputs),
                (ROOT,object(),self.plan,self.task,self.inputs),
                (ROOT,self.ledger,self.plan,self.task,{**self.inputs,'task':'foreign'})):
            with self.subTest(args=args),self.assertRaises(rc.RuntimeUnavailable):baseline._validate(self.intent,*args)
        self.ledger.db.in_transaction=True
        with self.assertRaises(rc.RuntimeUnavailable):baseline._validate(self.intent,ROOT,self.ledger,self.plan,self.task,self.inputs)

    def test_after_insert_requires_exact_claim_artifact_count_and_transaction_before_saving_receipt(self):
        self.count=1;self.ledger.db.in_transaction=True
        self.intent.after_insert(self.assignment,'claim-original',0)
        self.ledger.db.execute.assert_any_call('INSERT INTO operations(id,kind,input,state,result) VALUES(?,?,?,?,?)',
            ('baseline-claim-operation',baseline._KIND,'a'*64,'complete','artifacts/'+'b'*64+'.json'))
        self.ledger.db.execute.reset_mock();self.row['state']='complete'
        with self.assertRaises(rc.RuntimeUnavailable):self.intent.after_insert(self.assignment,'claim-original',0)
        self.assertFalse(any(call.args[0].startswith('INSERT') for call in self.ledger.db.execute.call_args_list))

    def test_save_refuses_foreign_result_duplicate_operation_and_unowned_transaction(self):
        with self.assertRaises(rc.RuntimeUnavailable):self.intent._save(self.result)
        self.ledger.db.in_transaction=True
        with self.assertRaises(rc.RuntimeUnavailable):self.intent._save({'claim':'foreign'})
        self.saved=(1,)
        with self.assertRaises(rc.RuntimeUnavailable):self.intent._save(self.result)
        self.assertFalse(any(call.args[0].startswith('INSERT') for call in self.ledger.db.execute.call_args_list))

    def test_expired_claim_port_refuses_before_any_source_query(self):
        self.context.port._caller_end_ns=1
        with self.assertRaises(rc.RuntimeUnavailable):ordinary_inputs.claim(self.context.port,{}, {},_actions_root=ROOT)
        self.rpc.assert_not_called();self.ledger.db.execute.assert_not_called()
