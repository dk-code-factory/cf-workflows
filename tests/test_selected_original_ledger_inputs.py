"""Canonical original producer/real SQL; SCRIPTED ports, no SDK or native run."""
import copy
import os
from pathlib import Path
import sqlite3
import threading
from unittest.mock import patch

from test_admission import Fixture
from test_installed_selected_semantics import ScriptedPort, VALIDATOR_ROLE
from cf_workflows import acceptance, admission, dk_pr_fix, runtime_package, semantic
from cf_workflows import selected_claim_inputs as selected, selected_semantic_ledger as ledger_proof
from cf_workflows.validator_binding import BindingError


class OriginalLedger(Fixture):
    def setUp(self):
        super().setUp()
        self.environment = patch.dict(os.environ, {'XDG_STATE_HOME':str(self.base/'state')})
        self.environment.start(); self.addCleanup(self.environment.stop)
        self.install = runtime_package.stage(self.base/'installation')
        self.roles = dk_pr_fix.role_catalog(self.install)
        self.roots[dk_pr_fix.INSTALL_ROOT] = self.install
        self.transport, self.arguments = self.producer('current')
        self.ledger = self.transport.open_ledger(); self.addCleanup(self.ledger.close)

    def producer(self, name, *, model='gpt-5.4', provider=admission.CODEX_PROVIDER, child=False):
        port = ScriptedPort(self.install,self.repo)
        tools = ['Read'] if child else []
        if provider == admission.CLAUDE_PROVIDER:
            def component(report, call):
                report['selected_runtime'] = 'claude-sdk@0.3.332'
                report['effective_controls']['native_tools'] = tools[:]
                report['identity'] = 'a'*64
                report['identity'] = admission.digest({'evidence':report,'intent':port.components[-1]['intent']})
            port.mutate_component = component
        identity = port.package_identity(root=str(self.install))
        scope = {'version':1,'skill':'dk-pr-fix','workspace':str(self.repo),'original_root':str(self.install),
            'original_digest':identity['digest'],'host_digest':identity['host_digest'],
            'request_id':name,'request_digest':'3'*64}
        invocation = {'skills':[self.skill(model=model,children=[{'name':'reader',
            'prompt':'Read the rules.','description':'Required reader','resources':['refs/rules.md']}] if child else [])],
            'options':{'tasks':[{'stage':'reviews','reviewers':[[{'task':'review','skill':'lint-skill'},'review']]}],
                       'finalizers':[]}}
        args = {'request':self.request,'configuration':None,'invocation':invocation,
                'deployment':self.skill_deployment(provider)}
        context = {'skill':'dk-pr-fix','scope':scope,'request':{'inputs':{'phase':'run',**copy.deepcopy(args)}}}
        key = admission.digest({'workspace':str(self.repo),'request_id':name,'skill':'dk-pr-fix'})
        transport = selected.SelectedClaimTransport(context,port,roots=self.roots,install=self.install,
            retained_root=self.base/'retained/cf-workflows/installed-sessions'/key)
        (self.repo/'agents.yml').write_bytes(admission.canonical({'agent-runtime':'task','agents':{
            'task':{'provider':provider,**({'tools':tools} if tools else {})},
            VALIDATOR_ROLE:{'provider':admission.CLAUDE_PROVIDER,'max-turns':8}}}))
        return transport,args

    def preflight(self, transport=None, arguments=None, ledger=None):
        return dk_pr_fix.preflight(**(arguments or self.arguments), repository=self.repo,install=self.install,
            transport=transport or self.transport,ledger=ledger or self.ledger,
            roots={k:v for k,v in self.roots.items() if k not in ('repository',dk_pr_fix.INSTALL_ROOT)},
            home=self.base/'home')

    def accepted(self):
        result = self.preflight()
        self.assertEqual(result['preflight'],'admitted',result)
        proof = self.transport._original_ledger_inputs().document()
        self.assertEqual(proof['original_outcome']['reuse'],result['reuse'])
        self.assertEqual(proof['original_outcome']['assessment'],result['assessment'])
        self.assertEqual(proof['planning']['split']['invalidated'],{'skill:lint-skill':['new']})
        self.no_target(self.transport)
        return result,proof

    def no_target(self, transport):
        self.assertEqual(len(transport.engine.started),1)
        self.assertEqual(transport.engine.started[0]['purpose'],'validation')
        self.assertEqual(transport.engine.started[0]['native_role'],VALIDATOR_ROLE)
        self.assertFalse((transport.retained_root/'sessions').exists())
        with self.assertRaises(BindingError): transport.original_claim_inputs()
        with self.assertRaises(BindingError): transport.native_session({})

    def test_canonical_codex_records_exact_actual_fresh_ledger_split(self):
        _,proof = self.accepted()
        self.assertEqual(proof['mode'],'original-fresh-ledger')
        self.assertEqual(proof['claim_authority'],'not_granted')
        self.assertEqual(proof['current_reuse_authority'],'not_granted')
        self.assertEqual(proof['semantic']['slot']['run_id'],'original-1')
        self.assertEqual(proof['planning']['split']['subjects'],proof['planning']['split']['units'])
        self.assertEqual(len(proof['semantic']['committed']['assessments']),1)

    def test_canonical_claude_local_records_original_skill_free_validator(self):
        self.transport,self.arguments = self.producer('claude',model='claude-sonnet-4-6',provider=admission.CLAUDE_PROVIDER)
        _,proof = self.accepted()
        observation = proof['semantic']['observed_result']['observation']
        self.assertEqual(observation['skills_loaded'],[])
        self.assertEqual(observation['tool_policy']['grant']['native_tools'],[])
        self.assertEqual(proof['source_proposal']['prepared']['runtime']['providers'],{'task':admission.CLAUDE_PROVIDER})

    def test_canonical_claude_declared_read_child_is_semantic_only(self):
        self.transport,self.arguments = self.producer('claude-child',model='claude-sonnet-4-6',provider=admission.CLAUDE_PROVIDER,child=True)
        _,proof = self.accepted()
        [child] = proof['source_proposal']['prepared']['skills']['lint-skill']['children']
        self.assertEqual((child['max_turns'],child['max_calls'],child['tools']),(2,1,['Read']))
        self.assertEqual(proof['semantic']['observed_result']['observation']['skills_loaded'],[])

    def race(self, *, lost=False):
        # Real first prior-version assessment. No positive acceptance SQL is inserted.
        previous,args = self.producer('previous',model='gpt-5.4')
        self.assertEqual(self.preflight(previous,args)['preflight'],'admitted')
        self.transport,self.arguments = self.producer('current',model='gpt-5.4-mini')
        # Same current content but another original source/scope has another
        # capability binding. Its genuine acceptance changes why, not subjects.
        writer,writer_args = self.producer('concurrent-prior',model='gpt-5.4-mini')
        original_plan,original_accept = acceptance.plan,acceptance.Ledger.accept
        captured = {}; calls = 0
        def planner(admitted, ledger):
            nonlocal calls
            result = original_plan(admitted,ledger)
            if ledger is self.ledger:
                calls += 1
                if calls == 2:
                    captured['original'] = copy.deepcopy(result)
                    errors = []
                    def accept_prior():
                        try:
                            other = acceptance.Ledger(self.ledger.path,create=False)
                            try:self.assertEqual(self.preflight(writer,writer_args,other)['preflight'],'admitted')
                            finally:other.close()
                        except BaseException as error:errors.append(error)
                    thread = threading.Thread(target=accept_prior);thread.start();thread.join(5)
                    self.assertFalse(thread.is_alive())
                    if errors:raise errors[0]
                    captured['later'] = original_plan(admitted,ledger)
                    self.assertNotEqual(result['invalidated'],captured['later']['invalidated'])
                    self.assertEqual(semantic.assignment(admitted,admitted['admission']['request_id'],[],result),
                        semantic.assignment(admitted,admitted['admission']['request_id'],[],captured['later']))
            return result
        def accept(ledger,*args,**kwargs):
            value = original_accept(ledger,*args,**kwargs)
            if ledger is self.ledger and lost:raise OSError('lost acknowledgement AFTER real Ledger.accept commit')
            return value
        with patch.object(acceptance,'plan',side_effect=planner),patch.object(acceptance.Ledger,'accept',accept):
            if lost:
                with self.assertRaisesRegex(OSError,'AFTER real'):self.preflight()
            else:self.assertEqual(self.preflight()['preflight'],'admitted')
        self.assertEqual(calls,2)  # Production capture/before-send NEVER replans.
        before = self.ledger.db.total_changes
        proof = self.transport._original_ledger_inputs().document()
        self.assertEqual(self.ledger.db.total_changes,before)
        self.assertEqual(proof['planning']['split'],captured['original'])
        self.assertEqual(proof['original_outcome']['reuse']['invalidated'],captured['original']['invalidated'])
        self.assertNotEqual(proof['original_outcome']['reuse']['invalidated'],captured['later']['invalidated'])
        self.assertEqual(proof['response_acknowledgement'],'not_attested')
        self.no_target(self.transport)
        return proof

    def test_legitimate_prior_version_race_preserves_original_invalidated(self):
        self.race()

    def test_postcommit_lost_ack_retains_actual_split_despite_prior_version_race(self):
        self.race(lost=True)

    def test_start_ack_loss_preserves_one_original_attempt_and_captured_split(self):
        self.transport.engine.lost = True
        waiting = self.preflight(); self.assertEqual(waiting['preflight'],'waiting',waiting)
        self.transport.engine.lost = False
        result = self.preflight(); self.assertEqual(result['preflight'],'admitted',result)
        self.assertTrue(self.transport.engine.looked)
        proof = self.transport._original_ledger_inputs().document()
        self.assertEqual(proof['planning']['split']['invalidated'],{'skill:lint-skill':['new']})
        self.no_target(self.transport)

    def test_current_fast_reuse_is_not_relabelled_fresh(self):
        self.accepted()
        result = self.preflight()
        self.assertNotEqual(result['preflight'],'admitted',result)
        self.assertEqual(len(self.transport.engine.started),1)
        self.assertIsNone(self.transport._selected_ledger_inputs)
        proof = self.transport._original_ledger_inputs().document()
        self.assertEqual(proof['mode'],'original-fresh-ledger')
        self.no_target(self.transport)

    def test_missing_planning_receipt_after_attempt_is_never_recreated(self):
        self.accepted()
        [path] = (self.transport.retained_root/'selected-ledger-plans').glob('*.json');path.unlink()
        with self.assertRaises((BindingError,admission.AdmissionError)):self.transport._original_ledger_inputs()
        self.assertFalse(path.exists());self.no_target(self.transport)

    def test_changed_planning_split_is_an_actual_retained_byte_injury(self):
        self.accepted()
        [path] = (self.transport.retained_root/'selected-ledger-plans').glob('*.json')
        value = admission.load_json(path.read_bytes());value['split']['invalidated']['skill:lint-skill']=['content']
        path.chmod(0o600);path.write_bytes(admission.canonical(value))
        self.assertEqual(admission.load_json(path.read_bytes())['split']['invalidated']['skill:lint-skill'],['content'])
        with self.assertRaises(BindingError):self.transport._original_ledger_inputs()
        self.no_target(self.transport)
    def test_prior_version_before_plan_changes_the_actual_recorded_reason(self):
        previous,args = self.producer('earlier',model='gpt-5.4-mini')
        self.assertEqual(self.preflight(previous,args)['preflight'],'admitted')
        self.transport,self.arguments = self.producer('current',model='gpt-5.4-mini')
        result = self.preflight();self.assertEqual(result['preflight'],'admitted',result)
        proof = self.transport._original_ledger_inputs().document()
        self.assertEqual(proof['planning']['split']['invalidated'],{'skill:lint-skill':['capabilities']})
        self.no_target(self.transport)

    def test_fresh_transport_and_reopened_existing_ledger_read_original_history(self):
        _,proof = self.accepted()
        original = self.transport
        self.ledger.close()
        self.ledger = acceptance.Ledger(self.ledger.path,create=False);self.addCleanup(self.ledger.close)
        self.transport = selected.SelectedClaimTransport(copy.deepcopy(original.context),original.engine,
            roots=self.roots,install=self.install,retained_root=original.retained_root)
        # Actual canonical route binds the reopened Ledger; current REUSED cannot
        # be promoted to fresh U0, but historical observation remains exact.
        result = self.preflight();self.assertNotEqual(result['preflight'],'admitted')
        before = self.ledger.db.total_changes
        self.assertEqual(self.transport._original_ledger_inputs().document(),proof)
        self.assertEqual(self.ledger.db.total_changes,before)
        self.no_target(self.transport)

    def test_ledger_backup_restore_preserves_original_source_journal_association(self):
        _,proof = self.accepted()
        backup = self.base/'ledger-backup.sqlite3'
        self.ledger.backup(backup)
        self.ledger.close();self.ledger.path.unlink()
        restored = acceptance.Ledger.restore(backup,self.ledger.path)
        # Original restore is the canonical producer, not handwritten rows.
        if restored is not None:restored.close()
        self.ledger = acceptance.Ledger(self.ledger.path,create=False);self.addCleanup(self.ledger.close)
        self.ledger.path.chmod(0o600)
        self.preflight()
        self.assertEqual(self.transport._original_ledger_inputs().document(),proof)
        self.no_target(self.transport)

    def test_missing_acceptance_row_refuses_without_reaccept(self):
        self.accepted();self.ledger.db.execute('DELETE FROM acceptances')
        with self.assertRaisesRegex(BindingError,'missing or duplicated'):self.transport._original_ledger_inputs()
        self.assertEqual(self.ledger.db.execute('SELECT count(*) FROM acceptances').fetchone()[0],0)
        self.no_target(self.transport)

    def test_missing_assessment_row_refuses_without_repair(self):
        self.accepted();self.ledger.db.execute('DELETE FROM assessments')
        with self.assertRaisesRegex(BindingError,'missing or duplicated'):self.transport._original_ledger_inputs()
        self.no_target(self.transport)

    def test_changed_committed_acceptance_raw_tokens_refuse(self):
        self.accepted();self.ledger.db.execute("UPDATE acceptances SET requires='[ ]'")
        with self.assertRaises(BindingError):self.transport._original_ledger_inputs()
        self.no_target(self.transport)

    def test_changed_current_validator_policy_refuses_original_ledger_proof(self):
        self.accepted()
        self.transport.engine.mutate_result=lambda value:value['policy']['grant'].update(native_tools=['Read'])
        with self.assertRaises((BindingError,admission.AdmissionError)):self.transport._original_ledger_inputs()
        self.no_target(self.transport)

    def test_changed_current_accepted_verdict_refuses_original_ledger_proof(self):
        self.accepted()
        self.transport.engine.verdict.update(verdict='rejected',conflicts=[{'id':'conflict',
            'paths':['invocation.skills[0]'],'detail':'Exact original conflict.'}])
        with self.assertRaisesRegex(BindingError,'did not accept'):self.transport._original_ledger_inputs()
        self.no_target(self.transport)

    def test_missing_original_semantic_slot_refuses_real_ledger_rows(self):
        self.accepted()
        with sqlite3.connect(self.transport.retained_root/'semantic/sessions.sqlite3') as db:
            db.execute('DELETE FROM session_slots')
        with self.assertRaises(BindingError):self.transport._original_ledger_inputs()
        self.assertEqual(self.ledger.db.execute('SELECT count(*) FROM acceptances').fetchone()[0],1)
        self.no_target(self.transport)

    def test_missing_original_semantic_input_receipt_refuses(self):
        self.accepted();[path]=(self.transport.retained_root/'selected-semantic').glob('*.json');path.unlink()
        with self.assertRaises((BindingError,admission.AdmissionError)):self.transport._original_ledger_inputs()
        self.assertFalse(path.exists());self.no_target(self.transport)

    def test_retained_original_skill_damage_is_actual_and_refuses(self):
        _,proof=self.accepted();[binding]=proof['projection']['manifest']['bindings'].values()
        path=Path(proof['projection']['root'])/'skill-inputs'/binding['input_name']/'SKILL.md'
        path.chmod(0o600);path.write_bytes(b'changed retained original skill')
        self.assertEqual(path.read_bytes(),b'changed retained original skill')
        with self.assertRaises((BindingError,admission.AdmissionError,ValueError)):self.transport._original_ledger_inputs()
        self.no_target(self.transport)

    def test_removed_external_skill_reentry_uses_retained_original_source(self):
        import shutil
        _,proof=self.accepted();shutil.rmtree(self.skills_root)
        self.assertEqual(self.transport._original_ledger_inputs().document(),proof)
        self.no_target(self.transport)

    def test_changed_original_request_values_refuse_and_clear_old_seal(self):
        self.accepted();self.transport.context['request']['inputs']['request']['instructions']+=' foreign'
        with self.assertRaises((BindingError,admission.AdmissionError)):self.transport._original_ledger_inputs()
        self.assertIsNone(self.transport._selected_ledger_inputs);self.no_target(self.transport)

    def test_changed_current_configuration_refuses(self):
        self.accepted();path=self.repo/'agents.yml';path.write_bytes(path.read_bytes()+b' ')
        with self.assertRaises((BindingError,admission.AdmissionError)):self.transport._original_ledger_inputs()
        self.no_target(self.transport)

    def test_foreign_ledger_scope_is_not_authorized_by_real_acceptance_rows(self):
        self.accepted();self.ledger.db.execute("UPDATE meta SET value='foreign-suite' WHERE key='suite'")
        with self.assertRaisesRegex(BindingError,'scope/version'):self.transport._original_ledger_inputs()
        self.no_target(self.transport)

    def test_missing_canonical_ledger_file_refuses_without_recreation(self):
        self.accepted();self.ledger.path.unlink()
        with self.assertRaises((BindingError,OSError)):self.transport._original_ledger_inputs()
        self.assertFalse(self.ledger.path.exists());self.no_target(self.transport)

    def test_arbitrary_ledger_opener_refuses_before_validator(self):
        from cf_workflows.installed_semantics import DeferredLedger
        foreign=DeferredLedger(lambda:self.ledger)
        with self.assertRaisesRegex(BindingError,'opener differs'):self.preflight(ledger=foreign)
        self.assertEqual(self.transport.engine.started,[])
        self.assertIsNone(self.transport._selected_original_ledger)

    def test_real_foreign_ledger_path_refuses_before_validator(self):
        foreign=acceptance.Ledger(self.base/'foreign.sqlite3');self.addCleanup(foreign.close)
        with self.assertRaisesRegex(BindingError,'location differs'):self.preflight(ledger=foreign)
        self.assertEqual(self.transport.engine.started,[])

    def test_original_canonical_deferred_ledger_opens_only_after_preparation(self):
        deferred=self.transport.deferred_ledger()
        self.assertIsNone(deferred.ledger)
        try:
            result=self.preflight(ledger=deferred)
            self.assertEqual(result['preflight'],'admitted',result)
            self.assertIsNotNone(deferred.ledger)
            self.assertEqual(self.transport._original_ledger_inputs().document()['mode'],'original-fresh-ledger')
        finally:deferred.close()
        self.no_target(self.transport)

    def test_handwritten_accepted_proof_and_private_observer_without_journal_refuse(self):
        with self.assertRaises(BindingError):ledger_proof.OriginalLedgerInputs({'accepted':True})
        with self.assertRaises((BindingError,admission.AdmissionError)):ledger_proof.observe(self.transport)
        self.assertEqual(self.transport.engine.started,[])
    def test_postcommit_lost_ack_missing_original_planning_proof_refuses(self):
        self.race(lost=True)
        [path]=(self.transport.retained_root/'selected-ledger-plans').glob('*.json');path.unlink()
        before=self.ledger.db.total_changes
        with self.assertRaises((BindingError,admission.AdmissionError)):self.transport._original_ledger_inputs()
        self.assertEqual(self.ledger.db.total_changes,before)
        self.assertFalse(path.exists());self.no_target(self.transport)

    def test_sibling_and_independent_verifier_projection_is_original_and_skill_free(self):
        _,proof=self.accepted()
        sessions=proof['sessions']
        self.assertEqual(len(sessions['with_skills']),1)
        self.assertTrue(any(not row['skills'] for row in sessions['occurrences']))
        self.assertEqual(sessions['verification']['skills'],[])
        self.assertEqual(sessions['verification']['sources'],sessions['with_skills'])
        self.no_target(self.transport)

    def test_unselected_baseline_semantics_has_no_new_ledger_or_validator_effect(self):
        from test_admission import FakeTransport
        transport=FakeTransport()
        before=self.ledger.db.total_changes
        result=semantic.admit(request=self.request,configuration=None,invocation=None,
            deployment=self.deployment,roles=self.roles,roots=self.roots,transport=transport,ledger=self.ledger)
        self.assertEqual(result['preflight'],'admitted',result)
        self.assertEqual(dict(transport.calls),{'capabilities':1})
        self.assertEqual(self.ledger.db.total_changes,before)
        self.assertFalse((self.transport.retained_root/'selected-ledger-plans').exists())
    def test_missing_reservation_refuses_existing_original_planning_receipt(self):
        self.accepted();[path]=(self.transport.retained_root/'selected-ledger-plans').glob('*.reserved');path.unlink()
        with self.assertRaises((BindingError,admission.AdmissionError)):self.transport._original_ledger_inputs()
        self.assertFalse(path.exists());self.no_target(self.transport)

    def test_changed_committed_session_id_refuses_original_result_association(self):
        self.accepted();self.ledger.db.execute("UPDATE acceptances SET session_id='foreign'")
        with self.assertRaises(BindingError):self.transport._original_ledger_inputs()
        self.no_target(self.transport)

    def test_changed_committed_assessment_membership_refuses(self):
        self.accepted();self.ledger.db.execute("UPDATE assessments SET units='[]'")
        with self.assertRaises(BindingError):self.transport._original_ledger_inputs()
        self.no_target(self.transport)

    def test_structural_only_cannot_mint_an_original_ledger_proof(self):
        result=self.transport.structural_admission(**self.arguments,roles=self.roles,roots=self.roots)
        self.assertEqual(result['preflight'],'semantic_required',result)
        with self.assertRaises((BindingError,admission.AdmissionError)):self.transport._original_ledger_inputs()
        self.assertEqual(self.transport.engine.started,[])
        self.assertEqual(self.ledger.db.execute('SELECT count(*) FROM acceptances').fetchone()[0],0)

    def test_original_split_hook_is_not_an_alternate_context_or_acceptance_constructor(self):
        prepared=self.transport.structural_admission(**self.arguments,roles=self.roles,roots=self.roots)
        split=acceptance.plan(prepared,self.ledger)
        # A direct private call without the original canonical ledger binding
        # cannot create a planning receipt or a final proof.
        ledger_proof._capture_assessment_split(self.transport,self.ledger,prepared,
            {name:self.arguments[name] for name in ('configuration','invocation')},
            prepared['admission']['request_id'],[],split)
        self.assertFalse((self.transport.retained_root/'selected-ledger-plans').exists())
        with self.assertRaises((BindingError,admission.AdmissionError)):self.transport._original_ledger_inputs()
        self.assertEqual(self.transport.engine.started,[])
    def test_original_readonly_row_snapshot_unwinds_without_writes_or_nested_transaction(self):
        _,proof=self.accepted();before=self.ledger.db.total_changes;statements=[]
        self.ledger.db.set_trace_callback(statements.append)
        try:self.assertEqual(self.transport._original_ledger_inputs().document(),proof)
        finally:self.ledger.db.set_trace_callback(None)
        self.assertEqual(self.ledger.db.total_changes,before)
        self.assertFalse(self.ledger.db.in_transaction)
        self.assertEqual(sum(row=='BEGIN' for row in statements),sum(row=='ROLLBACK' for row in statements))
        self.assertGreater(sum(row=='BEGIN' for row in statements),0)
        self.assertFalse(any(row.startswith(('INSERT','UPDATE','DELETE','COMMIT','BEGIN IMMEDIATE')) for row in statements))
        self.ledger.db.execute('BEGIN')
        try:
            with self.assertRaisesRegex(BindingError,'in a transaction'):self.transport._original_ledger_inputs()
            self.assertTrue(self.ledger.db.in_transaction)
        finally:self.ledger.db.execute('ROLLBACK')
        self.no_target(self.transport)
