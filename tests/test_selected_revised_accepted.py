"""Actual original compiler/journal/Ledger writes; SCRIPTED engine and carrier."""
import ast
import copy
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import threading
import unittest
from unittest.mock import patch

import test_selected_original_ledger_inputs as original
from test_installed_caller_deadline import CallerDeadline
from cf_workflows import acceptance, admission, component_controls, semantic, skills
from cf_workflows import installed_selected_state as state
from cf_workflows import selected_claim_inputs as selected
from cf_workflows import selected_semantic_ledger as ledger_proof
from cf_workflows import selected_semantic_revision as revision
from cf_workflows import selected_semantic_revised as revised
from cf_workflows.installed_semantics import SemanticTransport
from cf_workflows.validator_binding import BindingError


class RevisedAccepted(unittest.TestCase):
    def setUp(self):
        self.f=original.OriginalLedger('test_canonical_codex_records_exact_actual_fresh_ledger_split')
        self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.clock=patch('cf_workflows.installed_sessions.time.clock_gettime_ns',return_value=1_000_000_000)
        self.clock.start();self.addCleanup(self.clock.stop)
        self.carrier()

    def carrier(self):
        transport=self.f.transport
        value=copy.deepcopy(CallerDeadline().port()._caller_deadline)
        value['scope']=copy.deepcopy(transport.context['scope'])
        transport.context.update(package_digest=value['scope']['original_digest'],host_digest=value['scope']['host_digest'])
        transport._caller_deadline=value

    def answered(self):
        f=self.f;port=f.transport.engine
        port.verdict.update(verdict='needs_clarification',uncertainties=[{'id':'u1',
            'paths':['invocation.skills[0]'],'question':'Is the exact selected skill intended?'}])
        # Results are associated with the actual original session, not a global
        # verdict switch that would rewrite the first needs_clarification run.
        result=port.session_result
        def observed(*,session,run_id):
            value=result(session=session,run_id=run_id)
            task=session['intent']['inputs']['input']['assignment']
            if task['clarifications']:
                value['structured']={'verdict':'accepted','summary':'Actual revised SCRIPTED session.',
                    'conflicts':[],'uncertainties':[],'resolved':[{'id':'resolved-u1','paths':['invocation.skills[0]'],
                    'detail':'The exact revised proposal is coherent.','answers':[task['clarifications'][0]['answer_id']]}]}
            return value
        port.session_result=observed
        value=f.preflight()
        self.assertEqual((value['preflight'],value['semantic']),('waiting','needs_clarification'),value)
        self.assertEqual(len(port.started),2)
        [gate]=port.gates.values()
        gate.update(state='accepted',answer={'answer_id':'answer-2','evidence_id':gate['evidence_id'],
            'value':{'action':'supplement','text':'Only review the original change.'}})
        return gate

    def accepted(self):
        self.answered();value=self.f.preflight()
        self.assertEqual(value['preflight'],'admitted',value)
        # preflight already executes the actual canonical observe() and stores
        # its sealed proof after three real journal-associated SCRIPTED runs and
        # the original Ledger commit. Do not repeat that complete uninjured
        # observation as setup for every separate injury. Dedicated reopened
        # getter positives and every post-injury refuses() still use the API.
        produced=self.f.transport._selected_revised_inputs
        self.assertIs(type(produced),revised.SelectedRevisedInputs)
        proof=produced.document()
        self.assertEqual(proof['original_outcome']['assessment'],value['assessment'])
        self.assertEqual(len(self.f.transport.engine.started),3)
        self.assertEqual([item['purpose'] for item in self.f.transport.engine.started],
                         ['validation','clarification','validation'])
        self.assertEqual(proof['q1_association']['previous_semantic']['observed_result']['output']['verdict'],
                         'needs_clarification')
        self.assertEqual(proof['semantic']['observed_result']['output']['verdict'],'accepted')
        self.assertEqual(proof['claim_authority'],'not_granted')
        self.assertEqual(proof['current_reuse_authority'],'not_granted')
        with self.assertRaises(BindingError):self.f.transport.native_session({})
        return proof

    def fresh(self):
        f=self.f;old=f.transport
        f.ledger.close();f.ledger=acceptance.Ledger(f.ledger.path,create=False);self.addCleanup(f.ledger.close)
        context={**copy.deepcopy(old.context),'caller_deadline':copy.deepcopy(old._caller_deadline)}
        f.transport=selected.SelectedClaimTransport(context,old.engine,roots=f.roots,install=f.install,
            retained_root=old.retained_root)
        ledger_proof.bind(f.transport,f.ledger)

    def paths(self):
        [path]=(self.f.transport.retained_root/'selected-revised-assessments').glob('*.json')
        return path,path.with_suffix('.reserved')

    def test_actual_codex_third_validator_accepts_original_revised_compiler_and_committed_rows(self):
        proof=self.accepted();plan=proof['planning']
        self.assertEqual(plan['split']['subjects'],plan['split']['units'])
        self.assertEqual(plan['split']['reused'],[])
        self.assertEqual(len(proof['semantic']['committed']['assessments']),1)
        self.assertTrue(all(row['requires']!='[]' and row['answers']!='[]'
            for row in proof['semantic']['committed']['acceptances']))
        self.assertNotEqual(plan['application_request'],plan['structural_request'])
        self.assertEqual(proof['original_outcome']['admission']['request_id'],plan['structural_request'])
        self.assertEqual(proof['original_outcome']['assessment']['request_id'],plan['application_request'])
        self.assertEqual(proof['semantic']['slot']['application_request'],plan['application_request'])
        self.assertEqual(plan['assignment']['request_id'],plan['application_request'])

    def test_actual_claude_local_revised_acceptance_remains_skill_free(self):
        self.f.transport,self.f.arguments=self.f.producer('claude',model='claude-sonnet-4-6',provider=admission.CLAUDE_PROVIDER)
        self.carrier();proof=self.accepted()
        self.assertEqual(proof['semantic']['observed_result']['observation']['skills_loaded'],[])
        self.assertEqual(proof['source_proposal']['prepared']['runtime']['providers'],{'task':admission.CLAUDE_PROVIDER})

    def refuses(self):
        changes=self.f.ledger.db.total_changes
        with self.assertRaises((BindingError,admission.AdmissionError,ValueError,KeyError,sqlite3.DatabaseError)):
            self.f.transport.original_revised_inputs()
        self.assertEqual(self.f.ledger.db.total_changes,changes)
        self.assertIsNone(self.f.transport._selected_revised_inputs)
        self.assertEqual(len(self.f.transport.engine.started),3)

    def rewrite_plan(self,mutate):
        path,reserved=self.paths();plan=admission.load_json(path.read_bytes());mutate(plan)
        plan['key']=admission.digest({k:v for k,v in plan.items() if k!='key'})
        witness=admission.load_json(reserved.read_bytes());witness['key']=plan['key']
        for target,value in ((path,plan),(reserved,witness)):
            target.chmod(0o600);target.write_bytes(admission.canonical(value))
        return plan

    def test_same_original_sibling_verifier_and_skill_free_third_validator_controls(self):
        proof=self.accepted();_,old,_,_,_=revision._previous(self.f.transport,proof['q1_association'])
        self.assertEqual(skills.prepared_session_plan(old),proof['sessions'])
        task=proof['planning']['assignment']
        self.assertEqual((task['skills'],task['tools'],task['publication']),([], 'read-only',False))
        self.assertEqual(len(task['clarifications']),1)
        self.assertEqual(proof['semantic']['observed_result']['observation']['tool_policy']['grant']['native_tools'],[])
        self.assertEqual(self.f.transport._validator_binding['occurrence']['effective_controls']['turn_ceiling'],8)
        self.assertEqual(proof['sessions']['verification']['skills'],[])

    def test_fresh_transport_and_reopened_real_ledger_read_exact_same_committed_history(self):
        proof=self.accepted();self.fresh();changes=self.f.ledger.db.total_changes
        self.assertEqual(self.f.transport.original_revised_inputs().document(),proof)
        self.assertEqual(self.f.ledger.db.total_changes,changes)
        self.assertEqual(len(self.f.transport.engine.started),3)

    def test_post_commit_lost_ack_preserves_real_rows_and_original_split(self):
        self.answered();accept=acceptance.Ledger.accept
        def lost(ledger,*args,**kwargs):
            result=accept(ledger,*args,**kwargs)
            if ledger is self.f.ledger:raise OSError('ACK lost AFTER actual clarified Ledger commit')
            return result
        with patch.object(acceptance.Ledger,'accept',lost):
            with self.assertRaisesRegex(OSError,'AFTER actual'):self.f.preflight()
        self.fresh();proof=self.f.transport.original_revised_inputs().document()
        self.assertEqual(proof['response_acknowledgement'],'not_attested')
        self.assertEqual(len(self.f.transport.engine.started),3)
        self.assertEqual(proof['planning']['application_request'],proof['original_outcome']['assessment']['request_id'])

    def test_before_commit_loss_has_no_accepted_proof_or_repair(self):
        self.answered()
        with patch.object(acceptance.Ledger,'accept',side_effect=OSError('before original accept')):
            with self.assertRaisesRegex(OSError,'before original'):self.f.preflight()
        self.assertEqual(self.f.ledger.db.execute('SELECT count(*) FROM acceptances').fetchone()[0],0)
        self.refuses()
        self.assertEqual(self.f.ledger.db.execute('SELECT count(*) FROM acceptances').fetchone()[0],0)

    def test_start_ack_loss_retains_attempt_without_inventing_accepted_rows(self):
        self.answered();self.f.transport.engine.lost=True
        value=self.f.preflight();self.assertEqual(value['preflight'],'waiting',value)
        self.assertEqual(len(self.f.transport.engine.started),3)
        self.refuses()
        self.assertEqual(self.f.ledger.db.execute('SELECT count(*) FROM assessments').fetchone()[0],0)

    def test_removed_external_skill_reads_only_original_owned_captures(self):
        proof=self.accepted();shutil.rmtree(self.f.skills_root);self.fresh()
        self.assertFalse(self.f.skills_root.exists())
        self.assertEqual(self.f.transport.original_revised_inputs().document(),proof)

    def test_old_q1_strict_two_slot_getter_still_refuses_third_validator(self):
        self.accepted()
        with self.assertRaises((BindingError,admission.AdmissionError)):
            self.f.transport.answered_supplement_preparation()
        self.assertEqual(len(self.f.transport.engine.started),3)

    def test_rehashed_actual_plan_invalidated_and_reservation_refuse_original_input_result_anchor(self):
        self.accepted();self.fresh()
        self.rewrite_plan(lambda plan:plan['split']['invalidated'].update({'skill:lint-skill':['fabricated historical reason']}))
        self.refuses()

    def test_rehashed_original_application_request_refuses_actual_original_pair(self):
        self.accepted();self.fresh()
        def change(plan):
            plan['application_request']='foreign-initial-request';plan['assignment']['request_id']='foreign-initial-request'
        self.rewrite_plan(change);self.refuses()

    def test_rehashed_revised_structural_request_refuses_actual_original_compiler(self):
        self.accepted();self.fresh()
        self.rewrite_plan(lambda plan:plan.update(structural_request=plan['application_request']))
        self.refuses()

    def test_stronger_rehashed_plan_actual_slot_receipt_and_input_digest_refuse_genuine_committed_result(self):
        proof=self.accepted()
        plan=self.rewrite_plan(lambda value:value['split']['invalidated'].update({'skill:lint-skill':['forged']}))
        [path]=[p for p in (self.f.transport.retained_root/'selected-semantic').glob('*.json')
            if admission.load_json(p.read_bytes())['correlation_key']==plan['correlation']]
        receipt=admission.load_json(path.read_bytes())
        _,dbpath=self.f.transport._index();index=self.f.transport._load_index(dbpath);slot=index['slots'][2]
        session=copy.deepcopy(slot['session'])
        session['intent']['inputs']['input']['original_revision_assessment']['planning_key']=plan['key']
        bare={k:v for k,v in session.items() if k not in ('expected_identity','expected_pure_identity')}
        scope={'original_package_digest':session['intent']['scope']['original_digest'],
            'derived_package_digest':session['intent']['derived_digest'],'host_digest':session['intent']['scope']['host_digest'],
            'request_digest':session['intent']['scope']['request_digest'],
            'workspace_digest':hashlib.sha256(session['intent']['scope']['workspace'].encode()).hexdigest()}
        report,binding=self.f.transport._inspect_semantic(bare,scope)
        session['expected_pure_identity']=report['identity'];slot['session']=session
        self.f.transport._write_index(dbpath,index)
        receipt.update(session={k:v for k,v in session.items() if k!='expected_identity'},pure_report=report,binding=binding,
            inputs_digest=component_controls.digest(session['intent']['inputs'],'dispatcher-pure-v1'))
        path.chmod(0o600);path.write_bytes(admission.canonical(receipt))
        self.assertEqual(self.f.transport._load_index(dbpath)['slots'][2]['session'],session)
        self.assertEqual(admission.load_json(path.read_bytes()),receipt)
        observed=SemanticTransport._validator_result(self.f.transport,plan['assignment'],session,report,{'run_id':slot['run_id']})
        self.assertNotEqual(observed['result_ref'],proof['original_outcome']['assessment']['validator']['result_ref'])
        self.assertEqual(self.f.transport.engine.started[2]['intent']['inputs'],
                         proof['semantic']['slot']['session']['intent']['inputs'])
        self.fresh();changes=self.f.ledger.db.total_changes
        with self.assertRaisesRegex(BindingError,'missing or duplicated'):self.f.transport.original_revised_inputs()
        self.assertEqual(self.f.ledger.db.total_changes,changes)
        self.assertEqual(len(self.f.transport.engine.started),3)
        self.assertEqual(self.f.ledger.db.execute('SELECT result_ref FROM assessments').fetchone()[0],
                         proof['original_outcome']['assessment']['validator']['result_ref'])

    def test_before_inspection_plan_tamper_has_zero_additional_starts(self):
        self.answered();typed=revised.assessment_inputs
        def changed(transport,task,legacy):
            self.rewrite_plan(lambda plan:plan['split']['invalidated'].update({'skill:lint-skill':['changed']}))
            return typed(transport,task,legacy)
        with patch.object(revised,'assessment_inputs',side_effect=changed):
            self.assertNotEqual(self.f.preflight()['preflight'],'admitted')
        self.assertEqual(len(self.f.transport.engine.started),2)

    def test_expiry_in_actual_before_send_receipt_publication_has_no_third_start(self):
        self.answered();publish=state.publish;expired=[]
        # The original receipt nests purpose in session, not a new public flag.
        def observed(root,name,value):
            result=publish(root,name,value)
            if name.startswith('selected-semantic/') and value['session']['purpose']=='validation':expired.append(True)
            return result
        with patch.object(state,'publish',side_effect=observed),patch(
            'cf_workflows.installed_sessions.time.clock_gettime_ns',side_effect=lambda clock:
                2_000_000_000 if expired else 1_000_000_000):
            self.assertNotEqual(self.f.preflight()['preflight'],'admitted')
        self.assertEqual(expired,[True]);self.assertEqual(len(self.f.transport.engine.started),2)
        self.assertEqual(self.f.ledger.db.execute('SELECT count(*) FROM assessments').fetchone()[0],0)

    def test_expiry_after_actual_plan_reservation_retains_partial_and_no_capture(self):
        self.answered();publish=state.publish;expired=[]
        def observed(root,name,value):
            result=publish(root,name,value)
            if name.startswith('selected-revised-assessments/') and name.endswith('.reserved'):expired.append(True)
            return result
        with patch.object(state,'publish',side_effect=observed),patch(
            'cf_workflows.installed_sessions.time.clock_gettime_ns',side_effect=lambda clock:
                2_000_000_000 if expired else 1_000_000_000):
            with self.assertRaises(admission.AdmissionError):self.f.preflight()
        parent=self.f.transport.retained_root/'selected-revised-assessments'
        self.assertEqual(len(list(parent.glob('*.reserved'))),1);self.assertEqual(list(parent.glob('*.json')),[])
        self.assertIsNone(self.f.transport._selected_revised_assessment)
        self.assertEqual(len(self.f.transport.engine.started),2)

    def test_expiry_after_final_actual_plan_read_has_no_capture_seal(self):
        self.answered();read=state.read;expired=[]
        def observed(root,name):
            value=read(root,name)
            if name.startswith('selected-revised-assessments/') and name.endswith('.json'):expired.append(True)
            return value
        with patch.object(state,'read',side_effect=observed),patch(
            'cf_workflows.installed_sessions.time.clock_gettime_ns',side_effect=lambda clock:
                2_000_000_000 if expired else 1_000_000_000):
            with self.assertRaises(admission.AdmissionError):self.f.preflight()
        self.assertTrue(expired);self.assertIsNone(self.f.transport._selected_revised_assessment)
        self.assertEqual(len(self.f.transport.engine.started),2)

    def test_missing_plan_never_recreates_attempted_original_history(self):
        self.accepted();path,_=self.paths();path.unlink();self.refuses();self.assertFalse(path.exists())

    def test_missing_reservation_never_recreates_original_witness(self):
        self.accepted();_,path=self.paths();path.unlink();self.refuses();self.assertFalse(path.exists())

    def test_changed_actual_original_answer_refuses_new_receipt_authority(self):
        self.accepted();[gate]=self.f.transport.engine.gates.values()
        gate['answer']['value']['text']+=' changed';self.refuses()

    def test_changed_original_needs_clarification_result_refuses_third_acceptance_alone(self):
        self.accepted();self.f.transport.engine.verdict.update(summary='changed original needs-clarification result')
        self.refuses()

    def test_missing_original_question_refuses_without_reopening_gate(self):
        self.accepted();self.f.transport.engine.gates.clear();self.refuses()

    def test_foreign_original_question_request_refuses(self):
        self.accepted();[gate]=self.f.transport.engine.gates.values()
        gate['payload']['request_id']='foreign';self.refuses()

    def test_foreign_original_slot_application_request_refuses(self):
        self.accepted()
        with sqlite3.connect(self.f.transport.retained_root/'semantic/sessions.sqlite3') as db:
            row=db.execute('SELECT content FROM session_slots WHERE sequence=0').fetchone()
            value=admission.load_json(row[0]);value['application_request']='foreign'
            db.execute('UPDATE session_slots SET content=? WHERE sequence=0',(admission.canonical(value).decode(),))
        self.refuses()

    def test_actual_retained_skill_bytes_are_mutated_and_refuse(self):
        proof=self.accepted();target=self.f.transport._selected_target
        [binding]=target['manifest']['bindings'].values()
        path=Path(target['root'])/'skill-inputs'/binding['input_name']/'SKILL.md'
        path.chmod(0o600);path.write_bytes(b'actual injured retained supplied bytes')
        self.assertEqual(path.read_bytes(),b'actual injured retained supplied bytes');self.refuses()

    def test_changed_current_configuration_refuses(self):
        self.accepted();path=self.f.repo/'agents.yml';path.write_bytes(path.read_bytes()+b' ');self.refuses()

    def test_changed_current_original_source_refuses(self):
        self.accepted();path=self.f.install/'workflows/native.yml';path.chmod(0o600)
        path.write_bytes(path.read_bytes()+b' ');self.refuses()

    def test_changed_original_full_request_values_refuse(self):
        self.accepted();self.f.transport.context['request']['inputs']['request']['instructions']+=' changed'
        self.refuses()

    def test_foreign_owner_refuses(self):
        self.accepted();self.f.transport.context['scope']['request_id']='foreign';self.refuses()

    def test_missing_real_committed_assessment_refuses_without_reacceptance(self):
        self.accepted()
        with self.f.ledger.transaction():self.f.ledger.db.execute('DELETE FROM assessments')
        self.refuses()

    def test_changed_real_acceptance_answers_refuse_original_rows(self):
        self.accepted()
        with self.f.ledger.transaction():self.f.ledger.db.execute("UPDATE acceptances SET answers='[]'")
        self.refuses()

    def test_changed_real_acceptance_requires_refuse_original_rows(self):
        self.accepted()
        with self.f.ledger.transaction():self.f.ledger.db.execute("UPDATE acceptances SET requires='[]'")
        self.refuses()

    def test_replaced_current_ledger_refuses_stale_original_handle(self):
        self.accepted();path=self.f.ledger.path;copy_path=path.with_name('replacement.sqlite3')
        self.f.ledger.backup(copy_path);copy_path.chmod(0o600)
        with sqlite3.connect(copy_path) as db:db.execute('DELETE FROM assessments')
        copy_path.replace(path);self.refuses()

    def test_expired_original_end_refuses_without_new_allowance(self):
        self.accepted()
        with patch('cf_workflows.installed_sessions.time.clock_gettime_ns',return_value=2_000_000_000):self.refuses()
        self.assertEqual(self.f.transport._caller_deadline['end_ns'],2_000_000_000)

    def test_expiry_during_final_actual_read_has_no_accepted_seal(self):
        self.accepted();read=state.read;expired=[]
        def observed(root,name):
            value=read(root,name)
            if name.startswith('selected-revised-assessments/') and name.endswith('.json'):expired.append(True)
            return value
        with patch.object(state,'read',side_effect=observed),patch(
            'cf_workflows.installed_sessions.time.clock_gettime_ns',side_effect=lambda clock:
                2_000_000_000 if expired else 1_000_000_000):self.refuses()
        self.assertTrue(expired)

    def test_unsealed_constructor_and_q1_preparation_are_not_accepted_proof(self):
        with self.assertRaises(BindingError):revised.SelectedRevisedInputs({'accepted':True})
        with self.assertRaises(BindingError):revised._CapturedRevisedAssessment({'accepted':True},2_000_000_000)
        with self.assertRaises((BindingError,admission.AdmissionError)):self.f.transport.original_revised_inputs()
        self.assertEqual(self.f.transport.engine.started,[])

    def test_actual_preflight_observer_runs_once_and_injured_getter_is_independent(self):
        with patch.object(revised,'observe',wraps=revised.observe) as observed:
            proof=self.accepted()
            self.assertEqual(observed.call_count,1)
            self.assertEqual(len(self.f.transport.engine.started),3)
            self.assertEqual(self.f.ledger.db.execute('SELECT count(*) FROM assessments').fetchone()[0],1)
            retained=self.f.transport._selected_revised_inputs
            proof['claim_authority']='injured detached copy'
            self.assertEqual(retained.document()['claim_authority'],'not_granted')
            [gate]=self.f.transport.engine.gates.values()
            gate['answer']['value']['text']+=' actual changed answer'
            self.refuses()
            self.assertEqual(observed.call_count,2)
            self.assertIsNone(self.f.transport._selected_revised_inputs)

    def test_boolean_marker_version_is_not_integer_version(self):
        proof=self.accepted();inputs=copy.deepcopy(proof['semantic']['slot']['session']['intent']['inputs'])
        inputs['input']['original_revision_assessment']['version']=True
        with self.assertRaises(BindingError):revised.check_inputs(self.f.transport,proof['planning']['assignment'],inputs)

    def test_extra_marker_field_refuses(self):
        proof=self.accepted();inputs=copy.deepcopy(proof['semantic']['slot']['session']['intent']['inputs'])
        inputs['input']['original_revision_assessment']['authority']='accepted'
        with self.assertRaises(admission.AdmissionError):revised.check_inputs(self.f.transport,proof['planning']['assignment'],inputs)

    def test_old_u0_parser_never_accepts_revised_typed_input(self):
        proof=self.accepted()
        with self.assertRaises((BindingError,admission.AdmissionError)):
            ledger_proof.check_inputs(self.f.transport,proof['planning']['assignment'],
                                     proof['semantic']['slot']['session']['intent']['inputs'])

    def test_revised_result_model_injury_refuses(self):
        self.accepted();port=self.f.transport.engine
        port.mutate_result=lambda result:result.update(model='foreign-model')
        self.refuses()

    def test_revised_result_policy_injury_refuses(self):
        self.accepted();port=self.f.transport.engine
        port.mutate_result=lambda result:result['policy']['grant'].update(native_tools=['Read'])
        self.refuses()

    def test_actual_retained_native_definition_is_mutated_and_refuses(self):
        self.accepted();target=self.f.transport._selected_target
        [binding]=target['manifest']['bindings'].values();path=Path(target['root'])/binding['role']
        path.chmod(0o600);path.write_bytes(b'injured selected native definition')
        self.assertEqual(path.read_bytes(),b'injured selected native definition');self.refuses()

    def refused_verdict(self,verdict):
        self.answered();port=self.f.transport.engine;result=port.session_result
        def observed(*,session,run_id):
            value=result(session=session,run_id=run_id)
            if session['intent']['inputs']['input']['assignment']['clarifications']:
                value['structured']=copy.deepcopy(verdict)
            return value
        port.session_result=observed;value=self.f.preflight()
        self.assertNotEqual(value['preflight'],'admitted',value)
        self.assertEqual(len(port.started),3)
        self.refuses()
        self.assertEqual(self.f.ledger.db.execute('SELECT count(*) FROM acceptances').fetchone()[0],0)

    def test_revised_rejected_result_cannot_create_accepted_proof(self):
        self.refused_verdict({'verdict':'rejected','summary':'Rejected revised input.',
            'conflicts':[{'id':'c1','paths':['invocation.skills[0]'],'detail':'Incompatible.'}],
            'uncertainties':[],'resolved':[]})

    def test_revised_blocked_result_cannot_create_accepted_proof(self):
        self.refused_verdict({'verdict':'blocked','summary':'Blocked revised input.',
            'conflicts':[],'uncertainties':[],'resolved':[]})

    def test_revised_unrecorded_answer_citation_cannot_create_accepted_proof(self):
        self.refused_verdict({'verdict':'accepted','summary':'Foreign answer.',
            'conflicts':[],'uncertainties':[],'resolved':[{'id':'r1','paths':['invocation.skills[0]'],
                'detail':'Wrong answer.','answers':['not-the-original-answer']}]})

    def prior_race(self,*,lost=False):
        self.answered();writer,args=self.f.producer('concurrent-original-prior')
        actual_plan=acceptance.plan;actual_accept=acceptance.Ledger.accept;captured={}
        def plan(admitted,ledger):
            split=actual_plan(admitted,ledger)
            if ledger is self.f.ledger and admitted['admission_input']['custom']['prompts']:
                self.assertFalse(captured);captured['original']=copy.deepcopy(split);errors=[]
                def write():
                    try:
                        other=acceptance.Ledger(self.f.ledger.path,create=False)
                        try:self.assertEqual(self.f.preflight(writer,args,other)['preflight'],'admitted')
                        finally:other.close()
                    except BaseException as failure:errors.append(failure)
                thread=threading.Thread(target=write);thread.start();thread.join(5)
                self.assertFalse(thread.is_alive())
                if errors:raise errors[0]
                captured['later']=actual_plan(admitted,ledger)
                self.assertNotEqual(split['invalidated'],captured['later']['invalidated'])
            return split
        def accept(ledger,*args,**kwargs):
            value=actual_accept(ledger,*args,**kwargs)
            if ledger is self.f.ledger and lost:raise OSError('lost ACK after original clarified commit')
            return value
        with patch.object(acceptance,'plan',side_effect=plan),patch.object(acceptance.Ledger,'accept',accept):
            if lost:
                with self.assertRaisesRegex(OSError,'after original clarified'):self.f.preflight()
            else:self.assertEqual(self.f.preflight()['preflight'],'admitted')
        # Successful preflight already ran the full observer after the writer.
        # Lost ACK interrupts before that observer, so preserve its actual
        # reopened recovery. The dedicated fresh-reader positive also remains.
        if lost:
            self.fresh()
            changes=self.f.ledger.db.total_changes
            produced=self.f.transport.original_revised_inputs()
        else:
            changes=self.f.ledger.db.total_changes
            produced=self.f.transport._selected_revised_inputs
        self.assertIs(type(produced),revised.SelectedRevisedInputs)
        proof=produced.document()
        self.assertEqual(proof['planning']['split'],captured['original'])
        self.assertNotEqual(proof['planning']['split']['invalidated'],captured['later']['invalidated'])
        self.assertEqual(self.f.ledger.db.total_changes,changes)
        self.assertEqual(len(self.f.transport.engine.started),3)
        self.assertEqual(len(writer.engine.started),1)
        return produced

    def test_legitimate_concurrent_prior_acceptance_preserves_actual_revised_original_split(self):
        self.prior_race()

    def test_postcommit_lost_ack_and_concurrent_prior_acceptance_preserve_actual_original_split(self):
        self.prior_race(lost=True)

    def test_actual_claude_read_child_declaration_is_semantic_data_only(self):
        self.f.transport,self.f.arguments=self.f.producer('claude-child',model='claude-sonnet-4-6',provider=admission.CLAUDE_PROVIDER,child=True)
        self.carrier();proof=self.accepted()
        [child]=proof['source_proposal']['prepared']['skills']['lint-skill']['children']
        self.assertEqual((child['tools'],child['max_turns'],child['max_calls']),(['Read'],2,1))
        self.assertEqual(proof['semantic']['observed_result']['observation']['skills_loaded'],[])

    def test_original_guards_have_exact_inverse_body_and_unchanged_core_bytes(self):
        root=Path(__file__).resolve().parents[1]
        witness=json.loads((root/'tests/fixtures/selected_revised_accepted/inverses.json').read_bytes())
        for name,digest in witness['unchanged'].items():
            if name in ('cf_workflows/admission.py','cf_workflows/semantic.py',
                        'cf_workflows/acceptance.py','cf_workflows/installed_semantics.py'):
                # The fixed historical raw hash is retained; exact pure-factor
                # inversion now proves this deliberately superseded file.
                from test_retained_selected_result import assert_module_inverse
                assert_module_inverse(self,name,digest)
            elif name == 'cf_workflows/installed_selected_state.py':
                from selected_session_verification_inverse import restore
                self.assertEqual(hashlib.sha256(restore((root/name).read_bytes())).hexdigest(),digest,name)
            else:
                self.assertEqual(hashlib.sha256((root/name).read_bytes()).hexdigest(),digest,name)
        def current(file,name):
            tree=ast.parse((root/'cf_workflows'/file).read_bytes())
            if file=='selected_claim_inputs.py':
                tree=next(node for node in tree.body if isinstance(node,ast.ClassDef) and node.name=='SelectedClaimTransport')
            return copy.deepcopy(next(node for node in ast.walk(tree)
                if isinstance(node,ast.FunctionDef) and node.name==name))
        def same(node,key):
            self.assertEqual(ast.dump(node,include_attributes=False),
                ast.dump(ast.parse(witness['functions'][key]).body[0],include_attributes=False),key)
        class OriginalInputChoice(ast.NodeTransformer):
            def visit_If(self,node):
                node=self.generic_visit(node)
                if ast.unparse(node.test) in ('transport._selected_supplement is not None','self._selected_supplement is not None'):
                    return node.orelse
                return node
        for file,name in (('semantic.py','assess'),('installed_semantics.py','validator_session')):
            same(OriginalInputChoice().visit(current(file,name)),file+':'+name)
        projection=current('installed_selected_semantics.py','_selected_specialization')
        start=current('installed_selected_semantics.py','_selected_projection_start')
        finish=current('installed_selected_semantics.py','_selected_projection_finish')
        projection.body=[projection.body[0],*start.body[:-1],*projection.body[2:-1],*finish.body]
        projection.body=[node for node in projection.body if not (
            isinstance(node,ast.Assign) and ast.unparse(node.targets[0])=='expected_request' or
            isinstance(node,ast.ImportFrom) and node.module=='selected_claim_inputs' or
            isinstance(node,ast.If) and ast.unparse(node.test)==
            'type(self) is SelectedClaimTransport and self._selected_supplement is not None')]
        class OriginalProjection(ast.NodeTransformer):
            def visit_Name(self,node):
                if node.id=='expected_request':return ast.parse("expected['request_id']",mode='eval').body
                return node
            def visit_Call(self,node):
                node=self.generic_visit(node)
                if ast.unparse(node.func)=='self._bind_selected_preparation':
                    report,target,config,role,record=node.args
                    return ast.Call(func=ast.Name(id='selected_binding',ctx=ast.Load()),args=[report],keywords=[
                        ast.keyword(arg='target',value=target),ast.keyword(arg='config',value=config),
                        ast.keyword(arg='selected_role',value=role),ast.keyword(arg='_prepared',value=record)])
                return node
        same(OriginalProjection().visit(projection),'installed_selected_semantics.py:_selected_specialization')
        pair=current('selected_semantic_revision.py','_observe_pair');pair.name='_observe_original';pair.body.pop(0)
        for node in ast.walk(pair):
            if isinstance(node,ast.Assign) and ast.unparse(node.targets[0])=='slots':
                node.value=ast.parse('transport._selected_slots()',mode='eval').body
        same(pair,'selected_semantic_revision.py:_observe_original')
        for name in ('__init__','_selected_original_preflight','validator_session','_check_original_task',
                     '_selected_before_send','_selected_specialization'):
            node=current('selected_claim_inputs.py',name)
            node.body=[item for item in node.body if not (isinstance(item,ast.Assign) and
                any(isinstance(target,ast.Attribute) and target.attr in
                    ('_selected_revised_assessment','_selected_revised_inputs') for target in item.targets))]
            if name=='validator_session':
                original_node=ast.parse(witness['functions']['selected_claim_inputs.py:'+name]).body[0]
                node.body[0].body=copy.deepcopy(original_node.body[0].body)
            elif name in ('_check_original_task','_selected_before_send'):node.body.pop(0)
            elif name=='_selected_specialization':
                node.body=[item for item in node.body if not (isinstance(item,ast.If) and ast.unparse(item.test)==
                    'type(self) is SelectedClaimTransport and self._selected_supplement is not None')]
            same(node,'selected_claim_inputs.py:'+name)
