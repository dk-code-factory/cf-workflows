"""Original canonical332 journals; engine endpoints/carrier are SCRIPTED only."""
import ast
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import time
import unittest
from unittest.mock import patch

from cf_workflows import acceptance, admission, component_controls, installed_recovery, recovery, semantic
from cf_workflows import installed_selected_state as state, retained_selected_result as reader
from cf_workflows.installed_selected_semantics import SelectedSemanticTransport
from cf_workflows.installed_semantics import SemanticTransport
from cf_workflows.validator_binding import BindingError
import test_retained_sdk_epoch as epoch

FIXTURE = Path(__file__).parent/'fixtures/retained_selected_result'


class HistoricalResult(unittest.TestCase):
    def setUp(self):
        self.fixture=epoch.RetainedSDK('runTest');self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        self.f=self.fixture.f
        # A provided ephemeral SOURCE-port carrier, sampled before original work.
        # This is not engine-authenticated execution or physical deadline credit.
        f=self.f
        f.transport.context['package_digest']=f.transport.context['scope']['original_digest']
        f.transport.context['host_digest']=f.transport.context['scope']['host_digest']
        self.end=time.clock_gettime_ns(time.CLOCK_MONOTONIC)+15_000_000_000
        self.carrier={'version':1,'clock':'linux-clock-monotonic-v1','end_ns':self.end,
            'scope':copy.deepcopy(self.f.transport.context['scope'])}
        self.environment=patch.dict(os.environ,{'XDG_STATE_HOME':str(self.f.ledger_path.parent.parent)})
        self.environment.start();self.addCleanup(self.environment.stop)

    def produce(self, *, lost=False):
        value=self.fixture.produce(lost=lost)
        self.f.ledger_path.chmod(0o600);self.f.ledger_path.parent.chmod(0o700)
        self.reopen()
        return value

    def reopen(self):
        f=self.f
        context=copy.deepcopy(f.transport.context);context['caller_deadline']=copy.deepcopy(self.carrier)
        self.transport=SelectedSemanticTransport(context,f.engine,roots=f.roots,install=f.install,
            retained_root=f.transport.retained_root)

    def snapshot(self):
        return self.fixture.snapshot()

    def observe(self):
        f=self.f;before=self.snapshot();starts=len(f.engine.started)
        with patch.object(admission,'_finish',side_effect=AssertionError('historical admission forbidden')), \
             patch.object(SemanticTransport,'_send',side_effect=AssertionError('historical send forbidden')), \
             patch.object(f.engine,'inspect_plan',side_effect=AssertionError('historical configure forbidden')), \
             patch.object(f.engine,'inspect_plan_pure_v1',side_effect=AssertionError('historical inspect forbidden')), \
             patch.object(f.engine,'start_session',side_effect=AssertionError('historical start forbidden')):
            value=reader.observe(self.transport).document()
        self.assertEqual(self.snapshot(),before);self.assertEqual(len(f.engine.started),starts)
        self.assertEqual(self.transport.caller_end_ns(),self.end)
        self.assertEqual(value['execution_authority'],'none')
        self.assertEqual(value['claim_authority'],'not_granted')
        self.assertEqual(value['current_reuse_authority'],'not_granted')
        self.assertEqual(value['response_acknowledgement'],'not_attested')
        self.assertIsNone(self.transport._selected_structural)
        return value

    def test_original332_actual_committed_result_is_readonly_without_live_admission(self):
        value=self.produce();observed=self.observe()
        self.assertEqual(observed['status'],'committed');self.assertEqual(len(self.f.engine.looked),1)
        self.assertEqual(observed['result']['policy']['grant']['profile'],
            'claude-sdk@0.3.332/native-task-read-only-v1')
        self.assertEqual(observed['committed']['assessments'][0]['result_ref'],
            value['assessment']['validator']['result_ref'])
        self.assertNotIn('usage',observed['result'])  # Unknown is not inferred zero.

    def test_original332_backup_full_loss_restore_preserves_result_and_budget(self):
        self.produce();f=self.f;before=self.snapshot();original=self.observe()
        from cf_workflows import dk_pr_fix
        import dk_pr_fix as helper_paths
        from prfix.core import Ledger,state_directory
        namespace=dk_pr_fix.state_namespace(f.transport.retained_root.parents[2],f.repo)
        namespace.mkdir(parents=True,exist_ok=True)
        with patch.dict(os.environ,{'CF_WORKFLOWS_STATE':str(namespace)}):
            state_directory(f.repo,create=True)
            with Ledger(f.repo,'historical332-budget',f.request['pr']) as ledger:
                self.assertEqual(ledger.reserve('review_cycles','original',1),1)
                self.assertEqual(ledger.deadline('original',120,start=100),220)
        home=f.transport.retained_root.parents[2];backup=f.base/'historical332-backup'
        recovery.backup(home,backup);recovery.verify(backup)
        f.ledger.close();shutil.rmtree(home);recovery.restore(backup,home)
        f.ledger=acceptance.Ledger(f.ledger_path);self.addCleanup(f.ledger.close)
        self.reopen();self.assertEqual(self.snapshot(),before)
        after=self.observe();self.assertEqual(after['committed'],original['committed'])
        self.assertEqual(after['result'],original['result'])
        with patch.dict(os.environ,{'CF_WORKFLOWS_STATE':str(namespace)}):
            with Ledger(f.repo,'historical332-budget',f.request['pr']) as ledger:
                self.assertEqual(ledger.reserve('review_cycles','original',999),1)
                self.assertEqual(ledger.deadline('original',86400,start=999),220)

    def test_lost_ack_native_result_without_application_stays_unknown_without_repair(self):
        self.produce(lost=True);value=self.observe()
        self.assertEqual(value['status'],'unknown');self.assertEqual(value['reason'],'native-result-without-application')
        self.assertIsNone(value['original']['slot']['run_id']);self.assertEqual(value['run']['run_id'],'original-1')
        self.assertEqual(len(self.f.engine.started),1)

    def test_missing_original_session_stays_unknown_without_new_start(self):
        self.produce();self.f.engine.found=False
        self.assertEqual(self.observe()['reason'],'original-session-absent')

    def test_pending_original_result_stays_unknown_without_new_start(self):
        self.produce();port=self.f.engine;original=port.session_result
        def pending(**kwargs):
            value=original(**kwargs);value['ready']=False;value['session']['status']='running';return value
        with patch.object(port,'session_result',side_effect=pending):
            self.assertEqual(self.observe()['reason'],'original-result-pending')

    def test_foreign_build_lookup_refusal_is_unknown_and_never_bypassed(self):
        self.produce()
        with patch.object(self.f.engine,'lookup_session',side_effect=BindingError('foreign Build/source capture')), \
             patch.object(self.f.engine,'session_result',side_effect=AssertionError('no result after foreign Build')):
            self.assertEqual(self.observe()['reason'],'lookup-BindingError')

    def test_result_source_refusal_is_unknown_and_never_bypassed(self):
        self.produce()
        with patch.object(self.f.engine,'session_result',side_effect=BindingError('foreign source')):
            self.assertEqual(self.observe()['reason'],'result-BindingError')

    def test_mixed_original332_returned334_policy_refuses(self):
        self.produce();port=self.f.engine;original=port.session_result
        def mixed(**kwargs):
            value=original(**kwargs);value['policy']['grant']['profile']=semantic.VALIDATOR_POLICY_PROFILE;return value
        with patch.object(port,'session_result',side_effect=mixed),self.assertRaises(BindingError):self.observe()

    def test_actual_returned_attempt_injury_refuses(self):
        self.produce();port=self.f.engine;original=port.session_result
        def injured(**kwargs):
            value=original(**kwargs);value['task_attempt_id']='foreign';return value
        with patch.object(port,'session_result',side_effect=injured),self.assertRaises(BindingError):self.observe()

    def test_actual_committed_components_injury_refuses(self):
        self.produce();self.f.ledger.db.execute("UPDATE acceptances SET components='{}'")
        with self.assertRaises(BindingError):self.observe()

    def test_actual_committed_assessment_membership_injury_refuses(self):
        self.produce();self.f.ledger.db.execute("UPDATE assessments SET units='[]'")
        with self.assertRaises(BindingError):self.observe()

    def test_actual_partial_committed_rows_refuse(self):
        self.produce();self.f.ledger.db.execute('DELETE FROM acceptances WHERE seq=(SELECT min(seq) FROM acceptances)')
        with self.assertRaises(BindingError):self.observe()

    def test_changed_reference_never_becomes_committed_or_no_effect(self):
        self.produce();self.f.ledger.db.execute("UPDATE acceptances SET result_ref='foreign'")
        with self.assertRaises(BindingError):self.observe()

    def test_foreign_canonical_ledger_path_cannot_borrow_original_rows(self):
        self.produce();foreign=self.f.base/'foreign-state'
        with patch.dict(os.environ,{'XDG_STATE_HOME':str(foreign)}),self.assertRaises(BindingError):self.observe()
        self.assertFalse(foreign.exists())

    def test_actual_foreign_ledger_scope_refuses_without_repair(self):
        self.produce();self.f.ledger.db.execute("UPDATE meta SET value='foreign-suite' WHERE key='suite'")
        with self.assertRaises(BindingError):self.observe()

    def test_unknown_extra_result_facts_change_reference_without_invented_acceptance(self):
        self.produce();port=self.f.engine;original=port.session_result
        def unknown(**kwargs):
            value=original(**kwargs);value['usage']=None;return value
        with patch.object(port,'session_result',side_effect=unknown):
            value=self.observe()
        self.assertEqual(value['status'],'unknown')
        self.assertEqual(value['reason'],'native-result-without-application')
        self.assertIsNone(value['result']['usage']);self.assertIsNone(value['committed'])

    def test_changed_owned_source_refuses_before_lookup(self):
        self.produce();target=self.f.transport._selected_target
        path=Path(target['root'])/'workflows/native.yml';path.write_bytes(path.read_bytes()+b'\n# actual injury\n')
        with self.assertRaises((ValueError,BindingError)):self.observe()
        self.assertEqual(self.f.engine.looked,[])

    def change_slot(self,change):
        t=self.f.transport;_,path=t._index();index=t._load_index(path);change(index['slots'][0]);t._write_index(path,index)

    def test_original_configured_identity_injury_cannot_borrow_old_result(self):
        self.produce();self.change_slot(lambda slot:slot['session'].update(expected_identity='a'*64))
        value=self.observe();self.assertEqual(value['status'],'unknown');self.assertEqual(value['reason'],'lookup-BindingError')

    def test_unattempted_reservation_refuses_before_lookup(self):
        self.produce()
        def unattempt(slot):
            slot['attempted']=False;slot['run_id']=None;slot['session'].pop('expected_identity')
        self.change_slot(unattempt)
        with self.assertRaises(BindingError):self.observe()
        self.assertEqual(self.f.engine.looked,[])

    def test_rehashed_input_receipt_cannot_change_full_original_task(self):
        self.produce();t=self.f.transport;[slot]=t._selected_slots()
        path=next((t.retained_root/'selected-semantic').glob('*.json'));receipt=state.read(t.retained_root,path.relative_to(t.retained_root).as_posix())
        receipt['session']['intent']['inputs']['input']['assignment']['publication']=True
        receipt['inputs_digest']=component_controls.digest(receipt['session']['intent']['inputs'],'dispatcher-pure-v1')
        path.write_bytes(admission.canonical(receipt))
        self.change_slot(lambda slot:slot['session']['intent'].update(inputs=receipt['session']['intent']['inputs']))
        with self.assertRaises((ValueError,BindingError)):self.observe()
        self.assertEqual(self.f.engine.looked,[])

    def test_expired_original_end_refuses_before_lookup(self):
        self.produce();self.transport._caller_deadline['end_ns']=1
        with self.assertRaises(admission.AdmissionError):self.observe()
        self.assertEqual(self.f.engine.looked,[])

    def test_expiry_during_result_cannot_seal_a_historical_success(self):
        self.produce();port=self.f.engine;original=port.session_result;before=self.snapshot()
        def expired(**kwargs):
            value=original(**kwargs);self.transport._caller_deadline['end_ns']=1;return value
        with patch.object(port,'session_result',side_effect=expired),self.assertRaises(admission.AdmissionError):self.observe()
        self.assertEqual(self.snapshot(),before);self.assertEqual(len(port.started),1)

    def test_changed_raw_request_refuses_before_original_lookup(self):
        self.produce();self.transport.context['request']['inputs']['request']['instructions']+=' foreign'
        with self.assertRaises((ValueError,BindingError)):self.observe()
        self.assertEqual(self.f.engine.looked,[])

    def test_expiry_during_final_source_read_cannot_seal(self):
        self.produce();original=state._audit_structure;calls=[];before=self.snapshot()
        def expired(*args,**kwargs):
            value=original(*args,**kwargs);calls.append(True)
            if len(calls)==2:self.transport._caller_deadline['end_ns']=1
            return value
        with patch.object(state,'_audit_structure',side_effect=expired),self.assertRaises(admission.AdmissionError):self.observe()
        self.assertEqual(len(calls),2);self.assertEqual(self.snapshot(),before)

    def test_committed_rows_changed_after_first_read_refuse_final_seal(self):
        self.produce();original=reader._committed;calls=[]
        def changed(*args,**kwargs):
            value=original(*args,**kwargs);calls.append(True)
            if len(calls)==1:self.f.ledger.db.execute("UPDATE assessments SET units='[]'")
            return value
        with patch.object(reader,'_committed',side_effect=changed),self.assertRaises(BindingError):self.observe()
        self.assertEqual(len(calls),1)

    def test_current334_result_and_public_strict_policy_remain_current(self):
        f=self.f
        from test_installed_selected_recovery import OriginalPort
        f.engine=OriginalPort(f.install,f.repo)
        f.transport=SelectedSemanticTransport(copy.deepcopy(f.transport.context),f.engine,roots=f.roots,
            install=f.install,retained_root=f.transport.retained_root)
        value=semantic.admit(**f.arguments,transport=f.transport,ledger=f.ledger)
        self.assertEqual(value['preflight'],'admitted',value)
        f.ledger_path.chmod(0o600);f.ledger_path.parent.chmod(0o700);self.reopen()
        self.assertEqual(self.observe()['status'],'committed')
        [slot]=f.transport._selected_slots();receipt=f.transport._receipt(slot)
        task=slot['session']['intent']['inputs']['input']['assignment']
        with patch.object(self.transport,'_result_reference',return_value='original-dynamic-reference'):
            current=SemanticTransport._validator_result(self.transport,task,slot['session'],
                receipt['pure_report'],{'run_id':slot['run_id']})
        self.assertEqual(current['result_ref'],'original-dynamic-reference')
        self.assertEqual(semantic.VALIDATOR_POLICY_PROFILE,'claude-sdk@0.3.334/native-task-read-only-v1')


class PureFactors(unittest.TestCase):
    def test_seals_cannot_be_constructed_by_a_caller(self):
        with self.assertRaises(BindingError):reader.HistoricalSelectedResult({})
        with self.assertRaises(BindingError):reader._HistoricalView({})

    def test_complete_original_function_bodies_remain_in_the_pure_factors(self):
        assert_inverse(self)
        for name in ('admission','semantic','acceptance','installed_semantics'):
            assert_module_inverse(self,'cf_workflows/'+name+'.py')


def assert_inverse(case, original_semantic=None):
    from cf_workflows import installed_semantics
    modules={'admission':admission,'semantic':semantic,'acceptance':acceptance,'installed_semantics':installed_semantics}
    manifest=json.loads((FIXTURE/'sources.json').read_text())
    old={};new={}
    for name,module in modules.items():
        raw=(FIXTURE/(name+'.py.txt')).read_bytes();case.assertEqual(hashlib.sha256(raw).hexdigest(),manifest[name]['sha256'])
        old[name]={n.name:n for n in ast.walk(ast.parse(raw)) if isinstance(n,ast.FunctionDef)}
        new[name]={n.name:n for n in ast.walk(ast.parse(Path(module.__file__).read_bytes())) if isinstance(n,ast.FunctionDef)}
    def body(fn):
        out=copy.deepcopy(fn.body)
        return out[1:] if out and isinstance(out[0],ast.Expr) and isinstance(out[0].value,ast.Constant) and isinstance(out[0].value.value,str) else out
    def dump(nodes):return ast.dump(ast.Module(body=nodes,type_ignores=[]))
    def replaced(nodes,pairs):
        mapping={ast.dump(ast.parse(a,mode='eval').body):ast.parse(b,mode='eval').body for a,b in pairs}
        class Replace(ast.NodeTransformer):
            def visit(self,node):
                found=mapping.get(ast.dump(node));return copy.deepcopy(found) if found is not None else super().visit(node)
        return [Replace().visit(n) for n in copy.deepcopy(nodes)]
    a=body(old['admission']['_finish']);b=body(new['admission']['_preparation_data'])
    cut=next(i for i,n in enumerate(a) if isinstance(n,ast.Assign) and ast.unparse(n.targets[0])=='result')
    case.assertEqual(dump(a[:cut]),dump(b[:-1]))
    case.assertEqual(dump(a[cut:]),dump(body(new['admission']['_finish'])[3:]))
    for name,helper,start,pairs in (
        ('readable','_readable_data',0,[("admitted['snapshot']",'snapshot'),("admitted['admission_input']",'data')]),
        ('locations','_locations_data',1,[("admitted['snapshot']",'snapshot'),('readable(admitted)','_readable_data(snapshot, data)')]),
        ('validator_agent','_validator_agent_data',0,[("admitted['snapshot']",'snapshot')]),
        ('assignment','_assignment_data',0,[('evidence_id(admitted)',"'cfg_' + snapshot['admission_input_digest']"),
            ('validator_agent(admitted)','_validator_agent_data(snapshot)'),('readable(admitted)','_readable_data(snapshot, data)'),
            ('locations(admitted)','_locations_data(snapshot, data)'),("admitted['admission_input']",'data')])):
        case.assertEqual(dump(replaced(body(old['semantic'][name])[start:],pairs)),dump(body(new['semantic'][helper])))
    a=body(old['semantic']['check_tool_policy']);p=body(new['semantic']['check_tool_policy'])
    case.assertEqual(dump(a),dump(body(new['semantic']['_tool_policy_prefix'])[:-1]+[p[1]]+body(new['semantic']['_tool_policy_tail'])))
    a=body(old['semantic']['check_session']);b=body(new['semantic']['check_session'])
    expanded=body(new['semantic']['_session_observation'])[:-1]+b[1:]
    expanded[len(body(new['semantic']['_session_observation']))-1].body[-1:]=body(new['semantic']['_policy_verdict'])
    case.assertEqual(dump(a),dump(expanded))
    for name,helper,pairs in (
        ('context','_context_data',[("admitted['admission']['capability_digest']",'capability_digest')]),
        ('units','_units_data',[('context(admitted)','_context_data(data, snapshot, capability_digest)')])):
        case.assertEqual(dump(replaced(body(old['acceptance'][name])[1:],pairs)),dump(body(new['acceptance'][helper])))
    a=body(old['installed_semantics']['_validator_result']);b=body(new['installed_semantics']['_validator_result'])
    header=body(new['installed_semantics']['_validator_result_header'])[:-1]
    tail=body(new['installed_semantics']['_validator_result_attempt'])+replaced(
        body(new['installed_semantics']['_validator_result_observation']),
        [('reference','self._result_reference(session, result)')])
    case.assertEqual(dump(a),dump(b[:1]+header+[b[2]]+tail))

    if original_semantic is not None:
        original_tree=ast.parse(original_semantic)
        current_tree=ast.parse(Path(semantic.__file__).read_bytes())
        originals={n.name:n for n in original_tree.body if isinstance(n,ast.FunctionDef)}
        current={n.name:n for n in current_tree.body if isinstance(n,ast.FunctionDef)}
        from test_selected_current_capsule import restore_current_semantic_guards
        current=restore_current_semantic_guards(case,current)
        factored={'readable','locations','validator_agent','assignment','check_tool_policy','check_session'}
        for name in set(originals)-factored:case.assertEqual(ast.dump(originals[name]),ast.dump(current[name]),name)
        case.assertEqual(dump([n for n in original_tree.body if not isinstance(n,ast.FunctionDef)]),
            dump([n for n in current_tree.body if not isinstance(n,ast.FunctionDef)]))


def assert_module_inverse(case, name, expected_digest=None):
    module=Path(name).stem
    witness=json.loads((FIXTURE/'sources.json').read_text())[module]
    original={n.name:n for n in ast.parse((FIXTURE/(module+'.py.txt')).read_bytes()).body if isinstance(n,ast.FunctionDef)}
    current=ast.parse((Path(__file__).parents[1]/name).read_bytes())
    class Inverse(ast.NodeTransformer):
        def visit_FunctionDef(self,node):
            if node.name in witness['helpers']:return None
            if node.name in original:
                case.assertEqual(ast.dump(node),ast.dump(ast.parse(witness['wrappers'][node.name]).body[0]),node.name)
                return copy.deepcopy(original[node.name])
            return self.generic_visit(node)
    restored=Inverse().visit(current)
    if expected_digest is not None:case.assertEqual(witness['source_sha256'],expected_digest)
    original_raw=(FIXTURE/(module+'.module.py.txt')).read_bytes()
    case.assertEqual(hashlib.sha256(original_raw).hexdigest(),witness['source_sha256'])
    case.assertEqual(ast.dump(restored),ast.dump(ast.parse(original_raw)),name)
    assert_inverse(case)
