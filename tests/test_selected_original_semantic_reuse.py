"""Real canonical Ledger/journals; SCRIPTED original carrier/ports, no runtime."""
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
from cf_workflows import acceptance, admission, semantic
from cf_workflows import selected_claim_inputs as selected, selected_semantic_reuse as reuse
from cf_workflows.validator_binding import BindingError


class OriginalReuse(unittest.TestCase):
    def setUp(self):
        self.f = original.OriginalLedger('test_canonical_codex_records_exact_actual_fresh_ledger_split')
        self.f.setUp(); self.addCleanup(self.f.doCleanups)
        # Reuse the EXISTING scripted original carrier fixture. This is not
        # authenticated engine time or a new production allowance. The unchanged
        # real caller_end_ns parser checks its actual scope and exact end.
        self.clock = patch('cf_workflows.installed_sessions.time.clock_gettime_ns',return_value=1_000_000_000)
        self.clock.start();self.addCleanup(self.clock.stop)
        self.carrier(self.f.transport)

    def carrier(self, transport):
        value = copy.deepcopy(CallerDeadline().port()._caller_deadline)
        value['scope'] = copy.deepcopy(transport.context['scope'])
        transport.context.update(package_digest=value['scope']['original_digest'],host_digest=value['scope']['host_digest'])
        transport._caller_deadline = value

    def accepted(self, *, provider=None, child=False, lost=False):
        f=self.f
        if provider:
            f.transport,f.arguments=f.producer('claude-child' if child else 'claude',
                model='claude-sonnet-4-6',provider=provider,child=child)
            self.carrier(f.transport)
        if lost:
            accept=acceptance.Ledger.accept
            def committing(ledger,*args,**kwargs):
                result=accept(ledger,*args,**kwargs)
                if ledger is f.ledger:raise OSError('actual committed U0 ACK lost')
                return result
            with patch.object(acceptance.Ledger,'accept',committing),self.assertRaisesRegex(OSError,'actual committed'):
                f.preflight()
            seed=f.transport._original_ledger_inputs().document()
        else:
            _,seed=f.accepted()
        self.seed=seed
        return seed

    def reuse(self):
        f=self.f;before=f.ledger.db.total_changes
        starts=copy.deepcopy(f.transport.engine.started)
        slots=copy.deepcopy(f.transport._selected_slots())
        result=f.preflight()
        self.assertEqual(result['preflight'],'admitted',result)
        proof=f.transport.original_reused_inputs().document()
        self.assertEqual(proof['original_outcome']['assessment'],result['assessment'])
        self.assertEqual(proof['original_outcome']['reuse'],result['reuse'])
        self.assertIsNone(result['assessment']['validator'])
        self.assertEqual(result['reuse']['subjects'],[])
        self.assertEqual(result['reuse']['invalidated'],{})
        self.assertEqual(f.ledger.db.total_changes,before)
        self.assertEqual(f.transport.engine.started,starts)
        self.assertEqual(f.transport._selected_slots(),slots)
        self.assertEqual(len(starts),1)
        self.assertEqual(f.transport._caller_deadline['end_ns'],2_000_000_000)
        self.assertEqual(proof['prior_evidence'],self.seed)
        self.assertEqual(proof['execution_authority'],'none')
        self.assertEqual(proof['response_acknowledgement'],'not_attested')
        self.assertIsNone(f.transport._selected_ledger_inputs)
        self.assertIsNone(f.transport._selected_claim_inputs)
        with self.assertRaises(BindingError):f.transport.original_claim_inputs()
        with self.assertRaises(BindingError):f.transport.native_session({})
        return proof

    def fresh(self):
        f=self.f;old=f.transport
        f.ledger.close();f.ledger=acceptance.Ledger(f.ledger.path,create=False);self.addCleanup(f.ledger.close)
        context={**copy.deepcopy(old.context),'caller_deadline':copy.deepcopy(old._caller_deadline)}
        f.transport=selected.SelectedClaimTransport(context,old.engine,roots=f.roots,
            install=f.install,retained_root=old.retained_root)
        from cf_workflows import selected_semantic_ledger
        selected_semantic_ledger.bind(f.transport,f.ledger)

    def paths(self):
        [path]=(self.f.transport.retained_root/'selected-ledger-reuse').glob('*.json')
        return path,path.with_suffix('.reserved')

    def rehash(self,change):
        path,reserved=self.paths();value=admission.load_json(path.read_bytes());change(value)
        value['key']=admission.digest({k:v for k,v in value.items() if k!='key'})
        path.chmod(0o600);path.write_bytes(admission.canonical(value));reserved.chmod(0o600)
        reserved.write_bytes(admission.canonical({'key':value['key']}))
        self.assertEqual(admission.load_json(path.read_bytes()),value)

    def test_codex_actual_fast_reuse_has_no_new_validator_or_sql_acceptance(self):
        self.accepted();proof=self.reuse()
        self.assertEqual(proof['sessions'],self.seed['sessions'])
        self.assertEqual(proof['planning']['split']['units'],self.seed['planning']['split']['units'])
        self.assertFalse(proof['sessions']['verification']['skills'])
        self.assertTrue(any(not row['skills'] for row in proof['sessions']['occurrences']))

    def test_claude_local_actual_fast_reuse_keeps_original_semantic_profile(self):
        self.accepted(provider=admission.CLAUDE_PROVIDER);self.reuse()

    def test_claude_declared_read_child_reuse_remains_semantic_only(self):
        seed=self.accepted(provider=admission.CLAUDE_PROVIDER,child=True);self.reuse()
        [child]=seed['source_proposal']['prepared']['skills']['lint-skill']['children']
        self.assertEqual((child['max_turns'],child['max_calls'],child['tools']),(2,1,['Read']))
        self.assertEqual(seed['semantic']['observed_result']['observation']['skills_loaded'],[])

    def test_actual_first_plan_is_the_only_plan_and_no_late_why(self):
        self.accepted();planner=acceptance.plan;captured=[]
        def plan(admitted,ledger):
            value=planner(admitted,ledger);captured.append(copy.deepcopy(value));return value
        with patch.object(acceptance,'plan',side_effect=plan),patch.object(acceptance.Ledger,'why',side_effect=AssertionError('late why')):
            proof=self.reuse();self.f.transport.original_reused_inputs()
        self.assertEqual(captured,[proof['planning']['split']])

    def test_legitimate_new_acceptance_after_actual_fast_plan_does_not_rewrite_split(self):
        self.accepted();writer,args=self.f.producer('later-original',model='gpt-5.4-mini')
        # Restore the current unchanged original configuration written by producer.
        # Both declarations use the same provider and original role controls.
        planner=acceptance.plan;actual=[];errors=[]
        def plan(admitted,ledger):
            value=planner(admitted,ledger)
            if ledger is self.f.ledger:
                actual.append(copy.deepcopy(value))
                def accept_later():
                    other=acceptance.Ledger(ledger.path,create=False)
                    try:self.assertEqual(self.f.preflight(writer,args,other)['preflight'],'admitted')
                    except BaseException as error:errors.append(error)
                    finally:other.close()
                thread=threading.Thread(target=accept_later);thread.start();thread.join(5)
                self.assertFalse(thread.is_alive())
                if errors:raise errors[0]
            return value
        starts=copy.deepcopy(self.f.transport.engine.started)
        with patch.object(acceptance,'plan',side_effect=plan):
            result=self.f.preflight()
        self.assertEqual(result['preflight'],'admitted',result)
        proof=self.f.transport.original_reused_inputs().document()
        self.assertEqual(actual,[proof['planning']['split']])
        self.assertEqual(self.f.transport.engine.started,starts)
        self.assertEqual(proof['planning']['split']['invalidated'],{})

    def test_postcommit_u0_lost_ack_then_fast_reuse_has_one_start(self):
        self.accepted(lost=True);self.reuse()

    def test_fresh_transport_reopened_ledger_readonly_observation_matches(self):
        self.accepted();proof=self.reuse();self.fresh();before=self.f.ledger.db.total_changes
        self.assertEqual(self.f.transport.original_reused_inputs().document(),proof)
        self.assertEqual(self.f.ledger.db.total_changes,before)
        self.assertIsNone(self.f.transport._selected_reuse_capture)

    def test_original_ledger_backup_restore_keeps_reuse_evidence_without_repair(self):
        self.accepted();proof=self.reuse();f=self.f
        backup=f.base/'semantic-backup.sqlite3';f.ledger.backup(backup);f.ledger.close();f.ledger.path.unlink()
        restored=acceptance.Ledger.restore(backup,f.ledger.path)
        if restored is not None:restored.close()
        f.ledger=acceptance.Ledger(f.ledger.path,create=False);self.addCleanup(f.ledger.close);f.ledger.path.chmod(0o600)
        from cf_workflows import selected_semantic_ledger
        selected_semantic_ledger.bind(f.transport,f.ledger)
        self.assertEqual(f.transport.original_reused_inputs().document(),proof)

    def test_rehashed_invalidated_and_reservation_cannot_replace_actual_original_split(self):
        self.accepted();self.reuse();self.rehash(lambda v:v['split']['invalidated'].update({'skill:lint-skill':['content']}))
        self.fresh()
        with self.assertRaises(BindingError):self.f.transport.original_reused_inputs()

    def test_rehashed_original_native_reference_refuses_actual_committed_seed(self):
        self.accepted();self.reuse();self.rehash(lambda v:v['split']['reused'][0]['record'].update(result_ref='native:foreign'))
        self.fresh()
        with self.assertRaises(BindingError):self.f.transport.original_reused_inputs()

    def test_rehashed_subjects_refuse_instead_of_inventing_new_validator(self):
        self.accepted();self.reuse();self.rehash(lambda v:v['split']['subjects'].append(v['split']['units'][0]))
        with self.assertRaises(BindingError):self.f.transport.original_reused_inputs()
        self.assertEqual(len(self.f.transport.engine.started),1)

    def test_rehashed_actual_u0_plan_slot_receipt_input_hash_refuses_unchanged_native_commit(self):
        from cf_workflows import component_controls
        from cf_workflows.installed_semantics import SemanticTransport
        self.accepted();self.reuse();f=self.f
        [path]=(f.transport.retained_root/'selected-ledger-plans').glob('*.json')
        plan=admission.load_json(path.read_bytes());plan['split']['invalidated']['skill:lint-skill']=['content']
        plan['key']=admission.digest({k:v for k,v in plan.items() if k!='key'})
        path.chmod(0o600);path.write_bytes(admission.canonical(plan));reserve=path.with_suffix('.reserved')
        reserve.chmod(0o600);reserve.write_bytes(admission.canonical({'key':plan['key']}))
        _,dbpath=f.transport._index();index=f.transport._load_index(dbpath);[slot]=index['slots']
        session=copy.deepcopy(slot['session']);session['intent']['inputs']['input']['original_assessment']['planning_key']=plan['key']
        bare={k:v for k,v in session.items() if k not in ('expected_identity','expected_pure_identity')}
        scope={'original_package_digest':session['intent']['scope']['original_digest'],
            'derived_package_digest':session['intent']['derived_digest'],'host_digest':session['intent']['scope']['host_digest'],
            'request_digest':session['intent']['scope']['request_digest'],
            'workspace_digest':hashlib.sha256(session['intent']['scope']['workspace'].encode()).hexdigest()}
        report,binding=f.transport._inspect_semantic(bare,scope);session['expected_pure_identity']=report['identity']
        slot['session']=session;f.transport._write_index(dbpath,index)
        [receipt_path]=(f.transport.retained_root/'selected-semantic').glob('*.json')
        receipt=admission.load_json(receipt_path.read_bytes());receipt.update(
            session={k:v for k,v in session.items() if k!='expected_identity'},pure_report=report,binding=binding,
            inputs_digest=component_controls.digest(session['intent']['inputs'],'dispatcher-pure-v1'))
        receipt_path.chmod(0o600);receipt_path.write_bytes(admission.canonical(receipt))
        self.assertEqual(f.transport._load_index(dbpath)['slots'][0]['session'],session)
        self.assertEqual(admission.load_json(receipt_path.read_bytes()),receipt)
        observed=SemanticTransport._validator_result(f.transport,plan['assignment'],session,report,{'run_id':slot['run_id']})
        self.assertNotEqual(observed['result_ref'],self.seed['semantic']['committed']['acceptances'][0]['result_ref'])
        self.assertEqual(f.transport.engine.started[0]['intent']['inputs'],self.seed['semantic']['slot']['session']['intent']['inputs'])
        before=[dict(row) for row in f.ledger.db.execute('SELECT * FROM acceptances ORDER BY seq')]
        self.fresh()
        with self.assertRaisesRegex(BindingError,'missing or duplicated'):f.transport.original_reused_inputs()
        self.assertEqual([dict(row) for row in f.ledger.db.execute('SELECT * FROM acceptances ORDER BY seq')],before)
        self.assertEqual(len(f.transport.engine.started),1)

    def test_selected_actual_row_token_injury_refuses_without_reaccept(self):
        self.accepted();self.reuse();self.f.ledger.db.execute("UPDATE acceptances SET requires='[ ]'")
        before=self.f.ledger.db.total_changes
        with self.assertRaises(BindingError):self.f.transport.original_reused_inputs()
        self.assertEqual(self.f.ledger.db.total_changes,before)

    def test_missing_selected_assessment_refuses_without_repair(self):
        self.accepted();self.reuse();self.f.ledger.db.execute('DELETE FROM assessments')
        with self.assertRaises(BindingError):self.f.transport.original_reused_inputs()

    def test_removed_receipt_refuses_orphan_before_source_observation(self):
        self.accepted();self.reuse();path,_=self.paths();path.unlink()
        with patch.object(reuse.original,'observe',side_effect=AssertionError('mutable seed read')):
            with self.assertRaisesRegex(BindingError,'partial'):self.f.preflight()
        self.assertFalse(path.exists())

    def test_removed_reservation_refuses_without_recreation(self):
        self.accepted();self.reuse();_,path=self.paths();path.unlink()
        with self.assertRaisesRegex(BindingError,'partial'):self.f.transport.original_reused_inputs()
        self.assertFalse(path.exists())

    def test_removed_both_markers_getter_refuses_no_historical_ack_claim(self):
        self.accepted();self.reuse();path,reserved=self.paths();path.unlink();reserved.unlink()
        with self.assertRaisesRegex(BindingError,'missing'):self.f.transport.original_reused_inputs()
        self.assertFalse(path.exists());self.assertFalse(reserved.exists())
        # A separately invoked ORIGINAL fast path is a new observation, not restore.
        self.assertEqual(self.f.preflight()['preflight'],'admitted')
        self.assertEqual(self.f.transport.original_reused_inputs().document()['response_acknowledgement'],'not_attested')

    def test_lost_receipt_publication_retains_reservation_and_never_repairs(self):
        self.accepted();write=reuse.derived_package.write
        def lost(path,value):
            if path.parent.name=='selected-ledger-reuse' and path.suffix=='.json':raise OSError('before reuse receipt publication')
            return write(path,value)
        with patch.object(reuse.derived_package,'write',side_effect=lost),self.assertRaisesRegex(OSError,'before reuse'):
            self.f.preflight()
        with self.assertRaisesRegex(BindingError,'partial'):self.f.preflight()
        self.assertEqual(len(self.f.transport.engine.started),1)

    def test_lost_ack_after_publication_fresh_reader_preserves_original_fact(self):
        self.accepted();write=reuse.derived_package.write
        def lost(path,value):
            result=write(path,value)
            if path.parent.name=='selected-ledger-reuse' and path.suffix=='.json':raise OSError('after durable reuse publication')
            return result
        with patch.object(reuse.derived_package,'write',side_effect=lost),self.assertRaisesRegex(OSError,'after durable'):
            self.f.preflight()
        self.fresh();proof=self.f.transport.original_reused_inputs().document()
        self.assertEqual(proof['planning']['original_return'],'not_attested')
        self.assertEqual(len(self.f.transport.engine.started),1)

    def test_removed_external_skill_positive_uses_original_retained_source(self):
        self.accepted();proof=self.reuse();shutil.rmtree(self.f.skills_root)
        self.assertEqual(self.f.transport.original_reused_inputs().document(),proof)
        self.assertEqual(self.f.preflight()['preflight'],'admitted')

    def test_actual_retained_skill_byte_injury_refuses(self):
        self.accepted();proof=self.reuse();[binding]=proof['projection']['manifest']['bindings'].values()
        path=Path(proof['projection']['root'])/'skill-inputs'/binding['input_name']/'SKILL.md'
        path.chmod(0o600);path.write_bytes(b'actual changed retained skill')
        self.assertEqual(path.read_bytes(),b'actual changed retained skill')
        with self.assertRaises((BindingError,admission.AdmissionError,ValueError)):self.f.transport.original_reused_inputs()

    def test_missing_original_native_slot_cannot_be_replaced_by_reused_receipt(self):
        self.accepted();self.reuse()
        with sqlite3.connect(self.f.transport.retained_root/'semantic/sessions.sqlite3') as db:db.execute('DELETE FROM session_slots')
        with self.assertRaises(BindingError):self.f.transport.original_reused_inputs()

    def test_changed_current_validator_policy_refuses_reused_native_reference(self):
        self.accepted();self.reuse()
        self.f.transport.engine.mutate_result=lambda value:value['policy']['grant'].update(native_tools=['Read'])
        with self.assertRaises((BindingError,admission.AdmissionError)):self.f.transport.original_reused_inputs()

    def test_stale_open_ledger_handle_replaced_current_path_refuses(self):
        self.accepted();self.reuse();f=self.f
        f.ledger.path.rename(f.ledger.path.with_suffix('.original'));new=acceptance.Ledger(f.ledger.path);new.close();f.ledger.path.chmod(0o600)
        with self.assertRaises(BindingError):f.transport.original_reused_inputs()

    def test_replaced_path_preserving_seed_rows_but_foreign_candidate_history_refuses(self):
        self.accepted();self.reuse();f=self.f
        backup=f.base/'copy.sqlite3';f.ledger.backup(backup)
        f.ledger.path.rename(f.ledger.path.with_suffix('.old-open'))
        shutil.copyfile(backup,f.ledger.path);f.ledger.path.chmod(0o600)
        # Actual injury adds an EARLIER eligible candidate while original seed rows
        # stay byte exact. The old handle must not stand in for current path.
        with sqlite3.connect(f.ledger.path) as db:
            row=db.execute('SELECT unit,identity,components,requires,answers FROM acceptances').fetchone()
            db.execute('INSERT INTO acceptances(seq,unit,identity,components,requires,evidence_id,request_id,'
                'result_ref,session_id,answers) VALUES(0,?,?,?,?,?,?,?,?,?)',
                (*row[:4],'foreign-history','foreign-request','foreign-result','foreign-session',row[4]))
        with self.assertRaisesRegex(BindingError,'connection/file read-set'):
            f.transport.original_reused_inputs()

    def test_changed_original_request_refuses_and_clears_reused_seal(self):
        self.accepted();self.reuse();self.f.transport.context['request']['inputs']['request']['instructions']+=' changed'
        with self.assertRaises((BindingError,admission.AdmissionError)):
            self.f.transport.original_reused_inputs()
        self.assertIsNone(self.f.transport._selected_reuse_inputs)

    def test_changed_config_refuses_original_source_even_with_retained_reuse_receipt(self):
        self.accepted();self.reuse();path=self.f.repo/'agents.yml';path.write_bytes(path.read_bytes()+b' ')
        with self.assertRaises((BindingError,admission.AdmissionError)):
            self.f.transport.original_reused_inputs()

    def test_rehashed_seed_keys_do_not_supply_genuine_original_input_or_native_result(self):
        self.accepted();self.reuse();self.rehash(lambda v:v.update(prior_u0_key='f'*64,prior_planning_key='e'*64))
        with self.assertRaises(BindingError):self.f.transport.original_reused_inputs()

    def test_original_unselected_noncanonical_semantics_has_zero_new_reuse_effects(self):
        from test_admission import FakeTransport
        f=self.f;port=FakeTransport();before=f.ledger.db.total_changes
        result=semantic.admit(request=f.request,configuration=None,invocation=None,deployment=f.deployment,
            roles=f.roles,roots=f.roots,transport=port,ledger=f.ledger)
        self.assertEqual(result['preflight'],'admitted',result)
        self.assertEqual(dict(port.calls),{'capabilities':1})
        self.assertEqual(f.ledger.db.total_changes,before)
        self.assertFalse((f.transport.retained_root/'selected-ledger-reuse').exists())

    def test_missing_carrier_retains_old_held_route_and_no_reuse_receipt(self):
        self.accepted();self.f.transport._caller_deadline=None
        result=self.f.preflight();self.assertNotEqual(result['preflight'],'admitted')
        self.assertFalse((self.f.transport.retained_root/'selected-ledger-reuse').exists())
        self.assertEqual(len(self.f.transport.engine.started),1)

    def test_expired_original_carrier_refuses_before_publication(self):
        self.accepted();self.f.transport._caller_deadline['end_ns']=1
        with self.assertRaises(admission.AdmissionError):self.f.preflight()
        self.assertFalse((self.f.transport.retained_root/'selected-ledger-reuse').exists())

    def test_foreign_original_carrier_refuses_before_publication(self):
        self.accepted();self.f.transport._caller_deadline['scope']['request_id']='foreign'
        with self.assertRaises(admission.AdmissionError):self.f.preflight()
        self.assertFalse((self.f.transport.retained_root/'selected-ledger-reuse').exists())

    def test_expiry_after_real_reservation_never_publishes_receipt_or_renews_end(self):
        self.accepted();write=reuse.derived_package.write;expired=[]
        def reserved(path,value):
            result=write(path,value)
            if path.parent.name=='selected-ledger-reuse' and path.suffix=='.reserved':expired.append(True)
            return result
        def now(clock):return 2_000_000_000 if expired else 1_000_000_000
        with patch.object(reuse.derived_package,'write',side_effect=reserved),patch(
                'cf_workflows.installed_sessions.time.clock_gettime_ns',side_effect=now):
            with self.assertRaises(admission.AdmissionError):self.f.preflight()
        root=self.f.transport.retained_root/'selected-ledger-reuse'
        self.assertEqual(len(list(root.glob('*.reserved'))),1)
        self.assertEqual(list(root.glob('*.json')),[])
        self.assertEqual(self.f.transport._caller_deadline['end_ns'],2_000_000_000)
        with self.assertRaisesRegex(BindingError,'partial'):self.f.preflight()
        self.assertEqual(len(self.f.transport.engine.started),1)

    def test_expiry_during_real_final_receipt_read_retains_history_but_no_capture(self):
        self.accepted();read=reuse.state.read;expired=[]
        def observed(root,relative):
            result=read(root,relative)
            if relative.startswith('selected-ledger-reuse/') and relative.endswith('.json'):
                expired.append(True)
            return result
        def now(clock):return 2_000_000_000 if expired else 1_000_000_000
        before=self.f.ledger.db.total_changes
        with patch.object(reuse.state,'read',side_effect=observed),patch(
                'cf_workflows.installed_sessions.time.clock_gettime_ns',side_effect=now):
            with self.assertRaises(admission.AdmissionError):self.f.preflight()
        self.assertEqual(expired,[True])
        self.assertIsNone(self.f.transport._selected_reuse_capture)
        self.assertIsNone(self.f.transport._selected_reuse_inputs)
        path,reservation=self.paths()
        receipt=admission.load_json(path.read_bytes());held=admission.load_json(reservation.read_bytes())
        self.assertEqual(held,{'key':receipt['key']})
        self.assertEqual(receipt['original_return'],'not_attested')
        self.assertEqual(receipt['split']['invalidated'],{})
        self.assertEqual(self.f.transport._caller_deadline['end_ns'],2_000_000_000)
        self.assertEqual(self.f.ledger.db.total_changes,before)
        self.assertEqual(len(self.f.transport.engine.started),1)

    def test_changed_carrier_during_native_read_refuses_and_preserves_end(self):
        self.accepted();observe=reuse.original.observe
        def changed(transport):
            result=observe(transport);transport._caller_deadline['end_ns']+=1;return result
        with patch.object(reuse.original,'observe',side_effect=changed),self.assertRaises(BindingError):self.f.preflight()
        self.assertFalse((self.f.transport.retained_root/'selected-ledger-reuse').exists())

    def test_complete_proof_limit_refuses_actual_full_encoding(self):
        self.accepted();self.reuse();observe=reuse.original.observe
        def large(transport):
            proof=observe(transport);value=proof.document();value['padding']='x'*((1<<20)-len(proof.content)-128)
            return reuse.original.OriginalLedgerInputs(value,_seal=reuse.original._SEAL)
        with patch.object(reuse.original,'observe',side_effect=large),self.assertRaisesRegex(BindingError,'independent|fixed bound'):
            self.f.transport.original_reused_inputs()

    def test_no_public_constructor_or_handwritten_accepted_seed(self):
        with self.assertRaises(BindingError):reuse.SelectedReuseInputs({'accepted':True})
        with self.assertRaises((BindingError,admission.AdmissionError)):reuse.observe(self.f.transport)
        self.assertEqual(self.f.transport.engine.started,[])

    def test_acceptance_and_original_u0_modules_are_byte_exact(self):
        root=Path(__file__).resolve().parents[1]
        expected=json.loads((root/'tests/fixtures/selected_original_reuse/inverses.json').read_bytes())
        for name,digest in expected['unchanged'].items():
            if name in ('cf_workflows/admission.py','cf_workflows/semantic.py',
                        'cf_workflows/acceptance.py','cf_workflows/installed_semantics.py'):
                # The fixed historical raw hash is retained; exact pure-factor
                # inversion now proves this deliberately superseded file.
                from test_retained_selected_result import assert_module_inverse
                assert_module_inverse(self,name,digest)
            else:
                self.assertEqual(hashlib.sha256((root/name).read_bytes()).hexdigest(),digest,name)
        before=ast.parse((root/'tests/fixtures/selected_original_reuse/original-admit.py.txt').read_bytes())
        current=ast.parse((root/'cf_workflows/semantic.py').read_bytes())
        from test_selected_current_capsule import restore_current_semantic_guards
        functions={node.name:node for node in current.body if isinstance(node,ast.FunctionDef)}
        restored=restore_current_semantic_guards(self,functions)
        for name in ('assess','admit'):
            changed=copy.deepcopy(functions)
            changed[name].body[2].body.append(ast.Pass())
            with self.assertRaises(AssertionError):restore_current_semantic_guards(self,changed)
        changed=copy.deepcopy(functions);changed['admit'].body.append(ast.Pass())
        with self.assertRaises(AssertionError):restore_current_semantic_guards(self,changed)
        fn=restored['admit']
        # Delete exactly the new static branch; every original statement remains.
        branch=next(x for x in ast.walk(fn) if isinstance(x,ast.If) and isinstance(x.test,ast.UnaryOp)
            and isinstance(x.test.operand,ast.Subscript) and ast.unparse(x.test.operand)=="split['subjects']")
        self.assertEqual([ast.unparse(x) for x in branch.body[:2]],
            ['from .selected_claim_inputs import SelectedClaimTransport','if type(transport) is SelectedClaimTransport:\n    from .selected_semantic_reuse import _capture_reused_split\n    _capture_reused_split(transport, ledger, admitted, proposal, request_id, split)'])
        del branch.body[:2]
        self.assertEqual(ast.dump(fn,include_attributes=False),ast.dump(before.body[0],include_attributes=False))
