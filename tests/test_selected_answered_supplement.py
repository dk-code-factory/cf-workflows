"""Original semantic journal/compiler with SCRIPTED ports/carrier; no runtime."""
import ast
import copy
import json
import hashlib
from pathlib import Path
import shutil
import sqlite3
import threading
import unittest
from unittest.mock import patch

import test_selected_original_ledger_inputs as original
from test_installed_caller_deadline import CallerDeadline
from cf_workflows import acceptance, admission, derived_package, semantic, skill_installation
from cf_workflows import selected_claim_inputs as selected, selected_semantic_ledger as ledger_proof
from cf_workflows import installed_selected_state as state
from cf_workflows.validator_binding import BindingError
from cf_workflows import selected_semantic_revision as revision


class AnsweredSupplement(unittest.TestCase):
    def setUp(self):
        self.f=original.OriginalLedger('test_canonical_codex_records_exact_actual_fresh_ledger_split')
        self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.clock=patch('cf_workflows.installed_sessions.time.clock_gettime_ns',return_value=1_000_000_000)
        self.clock.start();self.addCleanup(self.clock.stop)
        self.carrier(self.f.transport)
        # These existing controls qualify Q1 preparation only. The separately
        # catalogued Q2 component owns the new third-validator acceptance.
        boundary=patch('cf_workflows.selected_semantic_revised.assessment_inputs',
            side_effect=BindingError('Q1 preparation fixture holds the separate Q2 boundary'))
        boundary.start();self.addCleanup(boundary.stop)

    def carrier(self,transport):
        value=copy.deepcopy(CallerDeadline().port()._caller_deadline)
        value['scope']=copy.deepcopy(transport.context['scope'])
        transport.context.update(package_digest=value['scope']['original_digest'],host_digest=value['scope']['host_digest'])
        transport._caller_deadline=value

    def answered(self):
        f=self.f
        f.transport.engine.verdict.update(verdict='needs_clarification',uncertainties=[{'id':'u1',
            'paths':['invocation.skills[0]'],'question':'Is the exact selected skill intended?'}])
        value=f.preflight();self.assertEqual((value['preflight'],value['semantic']),('waiting','needs_clarification'),value)
        self.assertEqual(len(f.transport.engine.started),2)
        [gate]=f.transport.engine.gates.values()
        gate.update(state='accepted',answer={'answer_id':'answer-2','evidence_id':gate['evidence_id'],
            'value':{'action':'supplement','text':'Only review the original change.'}})
        return gate

    def prepared(self, *, answered=False):
        if not answered:self.answered()
        value=self.f.preflight()
        self.assertEqual(value['preflight'],'blocked',value)
        proof=self.f.transport.answered_supplement_preparation().document()
        self.assertEqual(proof['semantic_status'],'revised-assessment-required')
        self.assertEqual(len(self.f.transport.engine.started),2)
        return proof

    def test_actual_codex_answer_compiles_retained_preparation_without_revised_validator(self):
        proof=self.prepared()
        self.assertEqual(proof['execution_authority'],'none')
        self.assertEqual(proof['revision']['answer_id'],'answer-2')
        self.assertEqual(proof['key'],admission.digest({k:v for k,v in proof.items() if k!='key'}))

    def fresh(self):
        f=self.f;old=f.transport
        f.ledger.close();f.ledger=acceptance.Ledger(f.ledger.path,create=False);self.addCleanup(f.ledger.close)
        context={**copy.deepcopy(old.context),'caller_deadline':copy.deepcopy(old._caller_deadline)}
        f.transport=selected.SelectedClaimTransport(context,old.engine,roots=f.roots,
            install=f.install,retained_root=old.retained_root)
        ledger_proof.bind(f.transport,f.ledger)

    def paths(self):
        [path]=(self.f.transport.retained_root/'selected-answered-supplement').glob('*.json')
        return path,path.with_suffix('.reserved')

    def no_new_session(self):
        self.assertEqual(len(self.f.transport.engine.started),2)
        self.assertEqual([row['purpose'] for row in self.f.transport.engine.started],['validation','clarification'])
        self.assertIsNone(self.f.transport._selected_claim_inputs)
        self.assertIsNone(self.f.transport._selected_ledger_inputs)
        self.assertIsNone(self.f.transport._selected_reuse_inputs)
        with self.assertRaises(BindingError):self.f.transport.native_session({})

    def test_claude_local_actual_original_answer_keeps_resolved_profile(self):
        self.f.transport,self.f.arguments=self.f.producer('claude',model='claude-sonnet-4-6',provider=admission.CLAUDE_PROVIDER)
        self.carrier(self.f.transport);proof=self.prepared()
        self.assertEqual(proof['previous_semantic']['observed_result']['observation']['skills_loaded'],[])
        self.assertEqual(self.f.transport._selected_prepared['prepared']['runtime']['providers'],{'task':admission.CLAUDE_PROVIDER})
        self.no_new_session()

    def test_claude_declared_read_child_keeps_exact_original_controls_semantic_only(self):
        self.f.transport,self.f.arguments=self.f.producer('claude-child',model='claude-sonnet-4-6',provider=admission.CLAUDE_PROVIDER,child=True)
        self.carrier(self.f.transport);self.prepared()
        [child]=self.f.transport._selected_prepared['prepared']['skills']['lint-skill']['children']
        self.assertEqual((child['max_turns'],child['max_calls'],child['tools']),(2,1,['Read']))
        self.no_new_session()

    def test_actual_original_compiler_is_used_without_mutable_preparation_or_external_capture(self):
        self.answered()
        with patch.object(admission,'_prepare_with_facts',side_effect=AssertionError('mutable preparation')),patch.object(
                skill_installation,'_capture',side_effect=AssertionError('external capture')):
            proof=self.prepared(answered=True)
        self.assertNotEqual(proof['prepared_digest'],self.f.transport._selected_supplement and
            state.read(self.f.transport.retained_root,'selected-proposals/'+proof['previous_proposal_key']+'.json')['prepared_digest'])
        self.no_new_session()

    def test_removed_external_skill_before_first_revision_uses_only_original_retained_bytes(self):
        self.answered();shutil.rmtree(self.f.skills_root)
        self.assertFalse(self.f.skills_root.exists());proof=self.prepared(answered=True)
        self.fresh();self.assertEqual(self.f.transport.answered_supplement_preparation().document(),proof)
        self.no_new_session()

    def test_actual_after_publication_lost_ack_reentry_restores_same_preparation(self):
        self.answered();publish=state.publish
        def lost(root,relative,value):
            result=publish(root,relative,value)
            if relative.startswith('selected-answered-supplement/') and relative.endswith('.json'):
                raise OSError('actual completed supplement publication ACK lost')
            return result
        with patch.object(state,'publish',side_effect=lost):
            self.assertEqual(self.f.preflight()['preflight'],'blocked')
        [path]=(self.f.transport.retained_root/'selected-answered-supplement').glob('*.json')
        original=admission.load_json(path.read_bytes());self.fresh()
        with patch.object(revision,'observe',wraps=revision.observe) as observed:
            self.assertEqual(self.f.transport.answered_supplement_preparation().document(),original)
            self.assertEqual(observed.call_count,1)
            self.assertEqual(self.f.preflight()['preflight'],'blocked')
            # The actual warm prepare() already revalidated original history,
            # compiler, source and publication and produced this sealed value.
            # Preserve cold getter recovery above; avoid a duplicate full warm
            # getter immediately after that genuine preflight observation.
            produced=self.f.transport._selected_supplement_preparation
            self.assertIs(type(produced),revision.SelectedSupplementPreparation)
            self.assertEqual(produced.document(),original)
            self.assertEqual(observed.call_count,1)
        self.no_new_session()

    def test_real_fresh_transport_and_reopened_ledger_keep_exact_gate_and_preparation(self):
        proof=self.prepared();self.fresh()
        self.assertEqual(self.f.transport.answered_supplement_preparation().document(),proof)
        self.assertEqual(self.f.transport._caller_deadline['end_ns'],2_000_000_000)
        self.no_new_session()

    def test_missing_receipt_refuses_orphan_before_any_mutable_source_read(self):
        self.prepared();path,reserved=self.paths();path.unlink()
        with patch.object(self.f.transport,'verify_installation',side_effect=AssertionError('mutable source read')):
            self.assertEqual(self.f.preflight()['preflight'],'blocked')
            with self.assertRaisesRegex(BindingError,'partial'):self.f.transport.answered_supplement_preparation()
        self.assertFalse(path.exists());self.assertTrue(reserved.exists())
        self.no_new_session()

    def test_missing_reservation_never_recreates_witness(self):
        self.prepared();path,reserved=self.paths();reserved.unlink()
        with self.assertRaisesRegex(BindingError,'partial'):self.f.transport.answered_supplement_preparation()
        self.assertFalse(reserved.exists());self.assertTrue(path.exists());self.no_new_session()

    def test_partial_target_publication_refuses_without_repair(self):
        self.answered()
        with patch.object(revision,'stage',side_effect=OSError('before target publication')):
            self.assertEqual(self.f.preflight()['preflight'],'blocked')
        root=self.f.transport.retained_root/'selected-answered-supplement'
        self.assertEqual(len(list(root.glob('*.reserved'))),1);self.assertEqual(list(root.glob('*.json')),[])
        with self.assertRaisesRegex(BindingError,'partial'):self.f.transport.answered_supplement_preparation()
        self.no_new_session()

    def test_actual_retained_old_skill_mutation_refuses_external_fallback(self):
        self.answered();target=self.f.transport._selected_target
        [binding]=target['manifest']['bindings'].values()
        path=Path(target['root'])/'skill-inputs'/binding['input_name']/'SKILL.md'
        path.chmod(0o600);path.write_bytes(b'real injured original retained skill')
        self.assertEqual(path.read_bytes(),b'real injured original retained skill')
        self.assertEqual(self.f.preflight()['preflight'],'blocked')
        with self.assertRaises((BindingError,admission.AdmissionError)):self.f.transport.answered_supplement_preparation()
        self.no_new_session()

    def test_actual_retained_new_target_mutation_refuses(self):
        proof=self.prepared();target=self.f.transport._selected_target
        path=Path(target['root'])/'workflows/native.yml';path.chmod(0o600);path.write_bytes(b'injured native graph')
        self.assertEqual(path.read_bytes(),b'injured native graph')
        with self.assertRaises((BindingError,admission.AdmissionError,ValueError)):self.f.transport.answered_supplement_preparation()
        self.assertEqual(self.paths()[0].read_bytes(),admission.canonical(proof));self.no_new_session()

    def test_changed_actual_answer_refuses_existing_receipt(self):
        self.prepared();[gate]=self.f.transport.engine.gates.values()
        gate['answer']['value']['text']+=' another current answer'
        with self.assertRaises((BindingError,admission.AdmissionError)):self.f.transport.answered_supplement_preparation()
        self.no_new_session()

    def test_lost_actual_gate_refuses_without_new_question(self):
        self.prepared();self.f.transport.engine.gates.clear()
        with self.assertRaises((BindingError,admission.AdmissionError,KeyError)):self.f.transport.answered_supplement_preparation()
        self.no_new_session()

    def test_changed_actual_original_validator_refuses_gate_payload_substitute(self):
        self.prepared();self.f.transport.engine.verdict.update(verdict='accepted',uncertainties=[])
        with self.assertRaises((BindingError,admission.AdmissionError)):self.f.transport.answered_supplement_preparation()
        self.no_new_session()

    def test_missing_actual_semantic_slot_refuses_receipt_alone(self):
        self.prepared()
        with sqlite3.connect(self.f.transport.retained_root/'semantic/sessions.sqlite3') as db:
            db.execute('DELETE FROM session_slots WHERE sequence=0')
        with self.assertRaises((BindingError,admission.AdmissionError)):self.f.transport.answered_supplement_preparation()
        self.no_new_session()

    def test_foreign_actual_question_run_refuses(self):
        self.prepared()
        with sqlite3.connect(self.f.transport.retained_root/'semantic/sessions.sqlite3') as db:
            row=db.execute('SELECT content FROM session_slots WHERE sequence=1').fetchone()
            value=admission.load_json(row[0]);value['run_id']='foreign-question-run'
            db.execute('UPDATE session_slots SET content=? WHERE sequence=1',(admission.canonical(value).decode(),))
        with self.assertRaises((BindingError,admission.AdmissionError,KeyError)):self.f.transport.answered_supplement_preparation()
        self.no_new_session()

    def test_changed_raw_original_request_values_refuse(self):
        self.prepared();self.f.transport.context['request']['inputs']['request']['instructions']+='changed'
        with self.assertRaises((BindingError,admission.AdmissionError)):self.f.transport.answered_supplement_preparation()
        self.no_new_session()

    def test_changed_current_configuration_refuses_even_with_complete_retained_bytes(self):
        self.prepared();path=self.f.repo/'agents.yml';path.write_bytes(path.read_bytes()+b' ')
        with self.assertRaises((BindingError,admission.AdmissionError)):self.f.transport.answered_supplement_preparation()
        self.no_new_session()

    def test_changed_current_source_refuses_even_with_complete_retained_bytes(self):
        self.prepared();path=self.f.install/'workflows/native.yml';path.chmod(0o600);path.write_bytes(path.read_bytes()+b' ')
        with self.assertRaises((BindingError,admission.AdmissionError,ValueError)):self.f.transport.answered_supplement_preparation()
        self.no_new_session()

    def test_wrong_owner_scope_refuses(self):
        self.prepared();self.f.transport.context['scope']['request_id']='foreign-owner'
        with self.assertRaises((BindingError,admission.AdmissionError)):self.f.transport.answered_supplement_preparation()
        self.no_new_session()

    def test_expired_original_carrier_refuses_without_new_end(self):
        self.prepared()
        with patch('cf_workflows.installed_sessions.time.clock_gettime_ns',return_value=2_000_000_000):
            with self.assertRaises(admission.AdmissionError):self.f.transport.answered_supplement_preparation()
        self.assertEqual(self.f.transport._caller_deadline['end_ns'],2_000_000_000);self.no_new_session()

    def test_expiry_after_real_final_receipt_read_has_no_preparation_seal(self):
        self.prepared();read=state.read;expired=[]
        def observed(root,relative):
            value=read(root,relative)
            if relative.startswith('selected-answered-supplement/') and relative.endswith('.json'):expired.append(True)
            return value
        def now(clock):return 2_000_000_000 if expired else 1_000_000_000
        with patch.object(state,'read',side_effect=observed),patch(
                'cf_workflows.installed_sessions.time.clock_gettime_ns',side_effect=now):
            with self.assertRaises(admission.AdmissionError):self.f.transport.answered_supplement_preparation()
        self.assertEqual(expired,[True]);self.assertIsNone(self.f.transport._selected_supplement_preparation)
        self.assertTrue(all(path.exists() for path in self.paths()));self.no_new_session()

    def test_rehashed_actual_receipt_and_witness_cannot_rewrite_answer_or_compiler(self):
        self.prepared();path,reserved=self.paths();value=admission.load_json(path.read_bytes())
        value['answered_gate']['value']['answer']['value']['text']='forged after rehash'
        value['key']=admission.digest({k:v for k,v in value.items() if k!='key'})
        path.chmod(0o600);path.write_bytes(admission.canonical(value))
        held=admission.load_json(reserved.read_bytes());held['previous_proposal_key']='0'*64
        reserved.chmod(0o600);reserved.write_bytes(admission.canonical(held))
        self.assertEqual(admission.load_json(path.read_bytes()),value)
        with self.assertRaises((BindingError,admission.AdmissionError)):self.f.transport.answered_supplement_preparation()
        self.no_new_session()

    def test_rehashed_receipt_alone_refuses_actual_gate_anchor(self):
        self.prepared();path,_=self.paths();value=admission.load_json(path.read_bytes())
        value['answered_gate']['value']['answer']['answer_id']='foreign-answer'
        value['key']=admission.digest({k:v for k,v in value.items() if k!='key'})
        path.chmod(0o600);path.write_bytes(admission.canonical(value))
        with self.assertRaises((BindingError,admission.AdmissionError)):self.f.transport.answered_supplement_preparation()
        self.no_new_session()

    def test_non_supplement_answer_remains_held_without_publication(self):
        gate=self.answered();gate['answer']['value']={'action':'reject'}
        self.assertNotEqual(self.f.preflight()['preflight'],'admitted')
        with self.assertRaises((BindingError,admission.AdmissionError)):self.f.transport.answered_supplement_preparation()
        self.no_new_session()

    def test_unanswered_or_handwritten_constructor_cannot_create_preparation(self):
        with self.assertRaises(BindingError):revision.SelectedSupplementPreparation({'accepted':True})
        with self.assertRaises(BindingError):revision._AnsweredSupplement({'answer':True},2_000_000_000)
        with self.assertRaises((BindingError,admission.AdmissionError)):self.f.transport.answered_supplement_preparation()
        self.assertEqual(self.f.transport.engine.started,[])

    def test_old_strict_parser_stage_and_structure_stay_closed_to_revised_record(self):
        self.prepared();transport=self.f.transport;record=transport._selected_prepared['prepared']
        with self.assertRaises(ValueError):derived_package._selected_plan(record)
        with self.assertRaises(ValueError):derived_package.stage_selected(transport,transport._selected_prepared,self.f.roots)
        value,prepared,target,bundle,_=state.load(transport.retained_root,transport._selected_record['key'],
            transport.context['scope'],state.raw_inputs(transport.context))
        with self.assertRaises(ValueError):state.structure(transport.retained_root,value,prepared,target,bundle)
        self.no_new_session()

    def test_independent_sibling_and_verifier_skill_controls_are_unchanged(self):
        proof=self.prepared();association=admission.load_json(self.f.transport._selected_supplement.content)
        _,old,_,_,_=revision._previous(self.f.transport,association)
        from cf_workflows import skills
        before=skills.prepared_session_plan(old);after=skills.prepared_session_plan(self.f.transport._selected_prepared['prepared'])
        self.assertEqual(before,after)
        self.assertFalse(after['verification']['skills']);self.assertTrue(any(not row['skills'] for row in after['occurrences']))
        self.assertEqual(proof['sessions_digest'],admission.digest(after));self.no_new_session()

    def test_wrong_actual_answer_evidence_refuses_before_revision_compilation(self):
        gate=self.answered();gate['answer']['evidence_id']='foreign-evidence'
        with patch.object(admission,'_prepare_from_facts',wraps=admission._prepare_from_facts):
            self.assertNotEqual(self.f.preflight()['preflight'],'admitted')
        with self.assertRaises((BindingError,admission.AdmissionError)):self.f.transport.answered_supplement_preparation()
        self.no_new_session()

    def test_second_supplement_and_model_change_cannot_reuse_first_seal(self):
        proof=self.prepared()
        arguments={**copy.deepcopy(self.f.arguments),'roles':copy.deepcopy(self.f.roles),
            'roots':copy.deepcopy(self.f.roots),**copy.deepcopy(proof['proposal'])}
        arguments['invocation']['prompts'].append({'id':'second','slot':'additional','text':'second supplement'})
        self.assertEqual(self.f.transport.structural_admission(**arguments)['preflight'],'blocked')
        self.assertIsNone(self.f.transport._selected_supplement_preparation)
        self.no_new_session()

    def test_current_mount_new_target_removed_is_not_repaired_from_old_capture(self):
        self.prepared();target=self.f.transport._selected_target
        path=Path(target['root'])/'workflows/native.yml';path.unlink();self.assertFalse(path.exists())
        with self.assertRaises((BindingError,admission.AdmissionError,ValueError)):self.f.transport.answered_supplement_preparation()
        self.assertFalse(path.exists());self.no_new_session()

    def test_unsealed_subclass_cannot_enter_answered_supplement_path(self):
        class Foreign(selected.SelectedClaimTransport):pass
        self.answered();old=self.f.transport
        foreign=Foreign({**copy.deepcopy(old.context),'caller_deadline':copy.deepcopy(old._caller_deadline)},
            old.engine,roots=self.f.roots,install=self.f.install,retained_root=old.retained_root)
        with self.assertRaises(BindingError):revision.observe(foreign)
        self.no_new_session()

    def test_real_concurrent_first_publishers_compare_complete_first_preparation(self):
        self.answered();captured=[]
        def boundary(transport,arguments,defaults):
            captured.append((copy.deepcopy(arguments),defaults));raise OSError('capture exact original structural arguments')
        with patch.object(revision,'prepare',side_effect=boundary):
            self.assertEqual(self.f.preflight()['preflight'],'blocked')
        self.assertEqual(len(captured),1)
        old=self.f.transport;results=[];errors=[]
        def publish():
            ledger=acceptance.Ledger(self.f.ledger.path,create=False)
            try:
                transport=selected.SelectedClaimTransport({**copy.deepcopy(old.context),
                    'caller_deadline':copy.deepcopy(old._caller_deadline)},old.engine,roots=self.f.roots,
                    install=self.f.install,retained_root=old.retained_root)
                ledger_proof.bind(transport,ledger)
                revision.prepare(transport,*captured[0]);results.append(transport.answered_supplement_preparation().content)
            except BaseException as error:errors.append(error)
            finally:ledger.close()
        threads=[threading.Thread(target=publish) for _ in range(2)]
        for thread in threads:thread.start()
        for thread in threads:thread.join(10);self.assertFalse(thread.is_alive())
        if errors:raise errors[0]
        self.assertEqual(len(results),2);self.assertEqual(results[0],results[1]);self.no_new_session()

    def test_original_strict_wrappers_and_pure_factors_have_exact_inverse_ast(self):
        root=Path(__file__).resolve().parents[1]
        witness=json.loads((root/'tests/fixtures/selected_answered_supplement/inverses.json').read_bytes())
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
        def old(file,name):return ast.parse(witness['functions'][file+':'+name]).body[0]
        def current(file,name):
            from test_selected_current_capsule import restore_current_q1_function
            raw=(root/'cf_workflows'/file).read_bytes()
            if file == 'installed_selected_state.py':
                from selected_session_verification_inverse import restore
                raw=restore(raw)
            node=copy.deepcopy(next(node for node in ast.walk(ast.parse(raw))
                if isinstance(node,ast.FunctionDef) and node.name==name))
            return restore_current_q1_function(self,file,name,node)
        def same(a,b):self.assertEqual(ast.dump(a,include_attributes=False),ast.dump(b,include_attributes=False))
        for name in ('_receipt','_selected_originals','_selected_before_send','_inspect_semantic','selected_binding'):
            same(current('installed_selected_semantics.py',name),old('installed_selected_semantics.py',name))
        profile=current('derived_package.py','_selected_profile')
        tuples=[node for node in ast.walk(profile.body[3]) if isinstance(node,ast.Tuple)
                and [getattr(item,'value',None) for item in node.elts]==['policy_text','instructions','adapters']]
        self.assertEqual(len(tuples),1);tuples[0].elts.insert(0,ast.Constant(value='prompts'))
        profile.name='_selected_plan';same(profile,old('derived_package.py','_selected_plan'))
        context=current('derived_package.py','_selected_preparation_context');context.name='_selected_preparation'
        context.body[-1]=ast.parse('return _selected_plan(record)').body[0]
        same(context,old('derived_package.py','_selected_preparation'))
        material=current('derived_package.py','_selected_material')
        self.assertEqual([ast.dump(node,include_attributes=False) for node in material.body[:-1]],
            [ast.dump(node,include_attributes=False) for node in old('derived_package.py','stage_selected').body[2:28]])
        restore=current('installed_selected_semantics.py','_restore_selected')
        restore.body[-1:]=current('installed_selected_semantics.py','_install_selected_preparation').body
        same(restore,old('installed_selected_semantics.py','_restore_selected'))
        class OriginalCalls(ast.NodeTransformer):
            def visit_Call(self,node):
                node=self.generic_visit(node)
                if ast.unparse(node.func)=='self._stage_selected_preparation':
                    return ast.parse('derived_package.stage_selected(self, prepared, self.roots)',mode='eval').body
                if ast.unparse(node.func)=='self._bind_selected_preparation':
                    report,target,config,role,record=node.args
                    return ast.Call(func=ast.Name(id='selected_binding',ctx=ast.Load()),args=[report],keywords=[
                        ast.keyword(arg='target',value=target),ast.keyword(arg='config',value=config),
                        ast.keyword(arg='selected_role',value=role),ast.keyword(arg='_prepared',value=record)])
                return node
        structural=current('installed_selected_semantics.py','structural_admission')
        block=next(node for node in structural.body if isinstance(node,ast.Try))
        self.assertEqual(ast.unparse(block.body[-1]),
            'return self._complete_selected_preparation(arguments, defaults, captured, prepared, target, revision)')
        block.body[-1:]=OriginalCalls().visit(current('installed_selected_semantics.py','_complete_selected_preparation')).body[1:]
        same(structural,old('installed_selected_semantics.py','structural_admission'))
        restored=current('installed_selected_state.py','_structure');original=old('installed_selected_state.py','structure')
        geometry=current('installed_selected_state.py','_structure_geometry')
        capabilities=current('installed_selected_state.py','_structure_capabilities')
        self.assertEqual(ast.unparse(restored.body[0]),
            'structural, proof, probe, original_root = _structure_geometry(root, value, record, target, bundle, binding, profile_record, archive=archive, _incomplete=_incomplete)')
        final=next(i for i,node in enumerate(restored.body) if isinstance(node,ast.Assign) and
            ast.unparse(node.targets[0])=='capabilities')
        self.assertEqual(ast.unparse(restored.body[final]),
            'capabilities = _structure_capabilities(record, target, structural, proof, bindings)')
        self.assertEqual(ast.unparse(geometry.body[-1]),'return (structural, proof, probe, original_root)')
        self.assertEqual(ast.unparse(capabilities.body[-1]),'return capabilities')
        restored.body=geometry.body[:-1]+restored.body[1:final]+capabilities.body[:-1]+restored.body[final+1:]
        restored.name='structure';restored.args=copy.deepcopy(original.args)
        restored.body.insert(4,ast.parse('_, binding, _ = derived_package._selected_plan(record)').body[0])
        for node in ast.walk(restored):
            if isinstance(node,ast.Name) and node.id=='profile_record':node.id='record'
        same(restored,original)

    def test_expiry_after_witness_publication_retains_partial_state_without_seal(self):
        self.answered();publish=state.publish;expired=[]
        def observed(root,relative,value):
            result=publish(root,relative,value)
            if relative.startswith('selected-answered-supplement/') and relative.endswith('.reserved'):expired.append(True)
            return result
        def now(clock):return 2_000_000_000 if expired else 1_000_000_000
        with patch.object(state,'publish',side_effect=observed),patch(
                'cf_workflows.installed_sessions.time.clock_gettime_ns',side_effect=now):
            self.assertEqual(self.f.preflight()['preflight'],'blocked')
        root=self.f.transport.retained_root/'selected-answered-supplement'
        self.assertEqual(expired,[True]);self.assertEqual(len(list(root.glob('*.reserved'))),1)
        self.assertEqual(list(root.glob('*.json')),[]);self.assertIsNone(self.f.transport._selected_supplement)
        self.assertIsNone(self.f.transport._selected_supplement_preparation);self.no_new_session()

    def test_config_changed_during_real_final_receipt_read_refuses_before_seal(self):
        self.prepared();read=state.read;changed=[]
        def observed(root,relative):
            value=read(root,relative)
            if relative.startswith('selected-answered-supplement/') and relative.endswith('.json'):
                path=self.f.repo/'agents.yml';path.write_bytes(path.read_bytes()+b' ');changed.append(True)
            return value
        with patch.object(state,'read',side_effect=observed):
            with self.assertRaises((BindingError,admission.AdmissionError)):self.f.transport.answered_supplement_preparation()
        self.assertEqual(changed,[True]);self.assertIsNone(self.f.transport._selected_supplement_preparation)
        self.no_new_session()

    def test_readonly_preparation_getter_does_not_write_original_ledger_or_slots(self):
        proof=self.prepared();slots=copy.deepcopy(self.f.transport._selected_slots());changes=self.f.ledger.db.total_changes
        again=self.f.transport.answered_supplement_preparation().document()
        self.assertEqual(again,proof);self.assertEqual(self.f.ledger.db.total_changes,changes)
        self.assertEqual(self.f.transport._selected_slots(),slots);self.no_new_session()


if __name__=='__main__':unittest.main()
