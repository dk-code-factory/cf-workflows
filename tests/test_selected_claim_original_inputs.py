"""Original semantic journal and source, SCRIPTED ports; no engine or target run."""
import copy
import json
from pathlib import Path
import sqlite3

from test_admission import Fixture
from test_installed_selected_semantics import SelectedChecks, ScriptedPort
from test_selected_skill_target import local_preparation
from cf_workflows import (acceptance, admission, dk_pr_fix, runtime_package, semantic,
                          selected_claim_inputs as selected, skills)
from cf_workflows.installed_sessions import EngineTransport
from cf_workflows.validator_binding import BindingError


class OriginalInputs(Fixture):
    def setUp(self):
        super().setUp()
        self.install = runtime_package.stage(self.base / 'installation')
        self.roles = dk_pr_fix.role_catalog(self.install)
        self.roots[dk_pr_fix.INSTALL_ROOT] = self.install
        self.engine = ScriptedPort(self.install, self.repo)
        identity = self.engine.package_identity(root=str(self.install))
        scope = {'version': 1, 'skill': 'dk-pr-fix', 'workspace': str(self.repo),
            'original_root': str(self.install), 'original_digest': identity['digest'],
            'host_digest': identity['host_digest'], 'request_id': 'original', 'request_digest': '3' * 64}
        self.transport = EngineTransport({'skill': 'dk-pr-fix', 'scope': scope}, self.engine,
            roots=self.roots, install=self.install, retained_root=self.base / 'retained')
        self.prepared = local_preparation(self)
        SelectedChecks.setup_transport(self)
        original = self.transport
        self.transport = selected.SelectedClaimTransport(original.context, self.engine,
            roots=self.roots, install=self.install, retained_root=original.retained_root)

    def assess(self, ledger=None):
        return semantic.admit(**SelectedChecks.arguments(self), transport=self.transport, ledger=ledger)

    def project(self, value):
        return self.transport._selected_specialization(value,
            inputs=dk_pr_fix.workflow_projection(value['snapshot'])['inputs'], entry='workflows/main.yml')

    def accepted(self):
        value = self.assess()
        self.assertEqual(value['preflight'], 'admitted', value)
        self.project(value)
        return value, self.transport.original_claim_inputs().document()

    def no_target(self):
        self.assertEqual(len(self.engine.started), 1)
        self.assertTrue(all(row['purpose'] == 'validation' for row in self.engine.started))
        self.assertFalse((self.transport.retained_root / 'sessions').exists())
        with self.assertRaises(BindingError):
            self.transport.native_session({})

    def test_actual_original_semantic_journal_seals_request_values_and_exact_sources(self):
        value, proof = self.accepted()
        self.assertEqual(proof['execution_authority'], 'none')
        self.assertEqual(proof['claim_authority'], 'not_granted')
        self.assertEqual(proof['raw_request'], self.transport.context['request'])
        self.assertEqual(proof['semantic']['admitted'], value)
        self.assertEqual(proof['semantic']['slot']['run_id'], 'original-1')
        self.assertEqual(proof['semantic']['task']['skills'], [])
        self.assertEqual(proof['semantic']['task']['tools'], 'read-only')
        self.assertEqual(proof['semantic']['task']['publication'], False)
        self.assertEqual(proof['key'], admission.digest({k:v for k,v in proof.items() if k!='key'}))
        self.assertEqual(proof['projection']['manifest'], self.transport._selected_target['manifest'])
        self.no_target()

    def test_canonical_preflight_projects_and_seals_without_new_public_factory(self):
        value = dk_pr_fix.preflight(request=self.request, configuration=None,
            invocation=self.prepared['prepared']['invocation'],
            deployment=self.skill_deployment(admission.CODEX_PROVIDER), repository=self.repo,
            install=self.install, transport=self.transport, roots={k:v for k,v in self.roots.items()
                if k not in ('repository', dk_pr_fix.INSTALL_ROOT)}, home=self.base/'home')
        self.assertEqual(value['preflight'], 'admitted', value)
        proof = self.transport.original_claim_inputs().document()
        self.assertEqual(value['selected_specialization'], proof['projection'])
        self.assertFalse(value['installation']['certified'])
        self.no_target()

    def test_structural_success_or_handwritten_accepted_dictionary_cannot_seal(self):
        structural = self.transport.structural_admission(**SelectedChecks.arguments(self))
        self.assertEqual(structural['preflight'], 'semantic_required')
        split = acceptance.plan(structural, None)
        task = semantic.assignment(structural, structural['admission']['request_id'], [], split)
        forged = semantic.outcome(structural, self.transport._selected_proposal, task['request_id'],
            {'verdict':'accepted','summary':'invented','conflicts':[],'uncertainties':[],'resolved':[]}, [],
            {'role':task['role'],'definition_sha256':task['definition_sha256'],'agent':task['agent'],
             'session_id':'invented','result_ref':'invented','claim':task['claim']}, split=split)
        with self.assertRaises(BindingError): self.project(forged)
        with self.assertRaises(BindingError): self.transport.original_claim_inputs()
        self.assertEqual(self.engine.started, [])
        with self.assertRaises(BindingError): selected.SelectedClaimInputs(forged)

    def test_changed_accepted_summary_refuses_actual_original_result(self):
        value = self.assess(); value['assessment']['summary'] = 'invented accepted summary'
        with self.assertRaisesRegex(BindingError, 'actual original semantic outcome'): self.project(value)
        with self.assertRaises(BindingError): self.transport.original_claim_inputs()

    def test_changed_original_raw_values_refuse_and_clear_previous_seal(self):
        self.accepted()
        self.transport.context['request']['inputs']['request']['instructions'] += ' changed'
        with self.assertRaises((BindingError, admission.AdmissionError)):
            self.transport.original_claim_inputs()
        self.assertIsNone(self.transport._selected_claim_inputs)
        self.no_target()

    def test_retained_slot_run_change_refuses_without_restarting(self):
        self.accepted()
        database = self.transport.retained_root/'semantic/sessions.sqlite3'
        with sqlite3.connect(database) as db:
            sequence, content = db.execute('SELECT sequence,content FROM session_slots').fetchone()
            slot = json.loads(content); slot['run_id'] = 'foreign-run'
            db.execute('UPDATE session_slots SET content=? WHERE sequence=?',
                (admission.canonical(slot).decode(),sequence))
        # A port result for another original run is not made current by its schema.
        self.engine.mutate_result = lambda result: result['session'].update(run_id='original-1')
        with self.assertRaises(BindingError): self.transport.original_claim_inputs()
        self.no_target()

    def test_missing_semantic_receipt_refuses_and_never_repairs(self):
        self.accepted()
        [receipt] = (self.transport.retained_root/'selected-semantic').glob('*.json')
        receipt.unlink()
        with self.assertRaises((BindingError, admission.AdmissionError)):
            self.transport.original_claim_inputs()
        self.assertFalse(receipt.exists()); self.no_target()

    def test_removed_retained_skill_bytes_refuse_without_mutable_source_fallback(self):
        _, proof = self.accepted()
        [binding] = proof['projection']['manifest']['bindings'].values()
        path = self.transport.retained_root/'selected-targets'/proof['projection']['manifest']['key']/'skill-inputs'/binding['input_name']/'SKILL.md'
        self.assertTrue(path.exists());path.chmod(0o600);path.write_bytes(b'changed original skill')
        self.assertEqual(path.read_bytes(), b'changed original skill')
        with self.assertRaises((BindingError, admission.AdmissionError, ValueError)):
            self.transport.original_claim_inputs()
        self.no_target()

    def test_current_configuration_change_refuses_without_reassessment(self):
        self.accepted(); path=self.repo/'agents.yml'; path.write_bytes(path.read_bytes()+b' ')
        with self.assertRaises((BindingError, admission.AdmissionError)):
            self.transport.original_claim_inputs()
        self.no_target()

    def test_changed_current_validator_verdict_refuses_old_accepted_proof(self):
        self.accepted(); self.engine.verdict.update(verdict='rejected', conflicts=[{'id':'conflict',
            'paths':['invocation.skills[0]'], 'detail':'Actual original selected input conflicts.'}])
        with self.assertRaisesRegex(BindingError,'did not accept'):
            self.transport.original_claim_inputs()
        self.no_target()

    def test_exact_reentry_retains_original_ids_and_detached_documents(self):
        _, original=self.accepted()
        first=self.transport.original_claim_inputs(); detached=first.document();detached['scope']['request_id']='foreign'
        second=self.transport.original_claim_inputs()
        self.assertEqual(first.content,second.content)
        self.assertEqual(second.document(),original)
        self.no_target()

    def test_missing_index_slot_refuses_without_recreating_original_attempt(self):
        self.accepted(); database=self.transport.retained_root/'semantic/sessions.sqlite3'
        with sqlite3.connect(database) as db: db.execute('DELETE FROM session_slots')
        with self.assertRaisesRegex(BindingError,'one exact original'):
            self.transport.original_claim_inputs()
        self.no_target()

    def test_reused_only_acceptance_remains_separate_closed_prerequisite(self):
        ledger=acceptance.Ledger(self.base/'acceptance.sqlite3');self.addCleanup(ledger.close)
        first=self.assess(ledger);self.assertEqual(first['semantic'],'accepted')
        reused=self.assess(ledger);self.assertTrue(reused['reuse']['reused'])
        with self.assertRaisesRegex(BindingError,'reuse requires'):
            self.project(reused)
        self.no_target()

    def test_sibling_and_independent_verifier_are_exact_original_session_projection(self):
        expected_sessions=skills.prepared_session_plan(self.prepared['prepared'])
        _, proof=self.accepted(); sessions=proof['sessions']; selected_rows=[row for row in sessions['occurrences'] if row['skills']]
        self.assertEqual(len(selected_rows),1)
        self.assertTrue(any(not row['skills'] for row in sessions['occurrences']))
        self.assertEqual(sessions['verification']['skills'],[])
        self.assertEqual(sessions['verification']['sources'],sessions['with_skills'])
        self.assertEqual(sessions,expected_sessions)
        self.no_target()

    def test_arbitrary_transport_subclass_cannot_mint_proof(self):
        value=self.assess()
        class Foreign(selected.SelectedClaimTransport): pass
        self.transport.__class__=Foreign
        with self.assertRaisesRegex(BindingError,'exact original transport'):self.project(value)
        with self.assertRaises(BindingError):self.transport.original_claim_inputs()

    def test_changed_proposal_or_unretained_clarification_cannot_mint_seal(self):
        value=self.assess()
        changed=copy.deepcopy(value)
        changed['proposal']['invocation']['skills'][0]['model']='foreign-model'
        with self.assertRaises(BindingError):self.project(changed)
        changed=copy.deepcopy(value)
        changed['clarifications']=[{'gate_id':'foreign','evidence_id':value['assessment']['evidence_id'],
            'answer_id':'foreign','value':{'action':'supplement','text':'invented'},
            'conflicts':[],'uncertainties':[]}]
        with self.assertRaises(BindingError):self.project(changed)
        with self.assertRaises(BindingError):self.transport.original_claim_inputs()
        self.no_target()

    def test_lost_validator_start_response_reconciles_original_slot_before_sealing(self):
        self.engine.lost=True
        pending=self.assess();self.assertEqual(pending['preflight'],'waiting')
        with self.assertRaises(BindingError):self.transport.original_claim_inputs()
        self.engine.found=False
        self.assertEqual(self.assess()['preflight'],'waiting')
        self.engine.found=True;self.engine.lost=False
        value=self.assess();self.assertEqual(value['preflight'],'admitted')
        self.project(value);proof=self.transport.original_claim_inputs().document()
        self.assertEqual(proof['semantic']['slot']['run_id'],'original-1')
        self.assertTrue(self.engine.looked);self.no_target()

    def test_original_result_policy_attempt_identity_remains_mandatory(self):
        self.accepted()
        self.engine.mutate_result=lambda value:value['policy'].update(task_attempt_id='foreign')
        with self.assertRaisesRegex(BindingError,'attempt identities differ'):
            self.transport.original_claim_inputs()
        self.no_target()

    def test_missing_preparation_receipt_cannot_be_rebuilt_from_mutable_inputs(self):
        self.accepted()
        [path]=(self.transport.retained_root/'selected-proposals').glob('*.json');path.unlink()
        with self.assertRaises((BindingError,admission.AdmissionError)):
            self.transport.original_claim_inputs()
        self.assertFalse(path.exists());self.no_target()

    def test_claude_profile_is_held_by_original_producer_before_validator(self):
        arguments=SelectedChecks.arguments(self)
        arguments['deployment']=self.skill_deployment(admission.CLAUDE_PROVIDER)
        result=semantic.admit(**arguments,transport=self.transport)
        self.assertNotEqual(result['preflight'],'admitted')
        with self.assertRaises(BindingError):self.transport.original_claim_inputs()
        self.assertEqual(self.engine.started,[])

    def test_original_pending_question_never_seals_a_claim(self):
        self.engine.verdict.update(verdict='needs_clarification',uncertainties=[{'id':'question',
            'paths':['invocation.skills[0]'],'question':'Use this exact original skill?'}])
        waiting=self.assess()
        self.assertEqual((waiting['preflight'],waiting['semantic']),('waiting','needs_clarification'))
        self.assertEqual([row['purpose'] for row in self.engine.started],['validation','clarification'])
        with self.assertRaises(BindingError):self.project(waiting)
        with self.assertRaises(BindingError):self.transport.original_claim_inputs()
        self.assertFalse((self.transport.retained_root/'sessions').exists())

    def test_foreign_enclosing_scope_refuses_the_old_seal(self):
        self.accepted();self.transport.context['scope']['request_id']='foreign'
        with self.assertRaises(BindingError):self.transport.original_claim_inputs()
        self.assertIsNone(self.transport._selected_claim_inputs)
        self.no_target()

    def test_existing_selected_transport_sources_remain_byte_exact(self):
        # Pins include approved Claude routing and the exact U0 planning/preflight
        # branches and U1's exact initial fastpath branch. Inverse witnesses
        # preserve every original body around them.
        import hashlib
        for name, expected in ORIGINAL_SOURCES.items():
            self.assertEqual(hashlib.sha256((Path(__file__).parents[1]/name).read_bytes()).hexdigest(),expected,name)


ORIGINAL_SOURCES = {'cf_workflows/installed_selected_semantics.py': '1a6bf5828ead9ee921d5cb125a9a7079e32acd393f4a66dc9ba1622cb7526fb8', 'cf_workflows/installed_selected_state.py': 'a1629d50e8ce4fc00ad1d95a020742e06d83ca64de53e38fccca85176e5cb7fc', 'cf_workflows/installed_semantics.py': 'c47c11570870317c4aa2041ec7194ca2b042b370a5f8be0845ba6bca044cb663', 'cf_workflows/semantic.py': '6643150508db9068231a8128e6faa99c3bcb7039b1ef2e2f67ebd00d02d3b8c6', 'cf_workflows/dk_pr_fix.py': '194e24692ba7f2349b23e3c7dd0e07319d441ec250eacf840e8176dba89814df', 'cf_workflows/derived_package.py': 'a49888c3e075072104de6a5cb2fd4cd3c224ee7af8c25de2ebb0b233312ba60f', 'cf_workflows/installed_workflows.py': '45772e5d7a9c60e4ebe6357f4c38c4afdffedd880365d99de4026ff613729641', 'cf_workflows/installed_plans.py': '3678e15f45cc2e05db1c8ea28b01930947ee7e6eb56dc281e33043f9f1fa65f8', 'cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix/app.py': 'a78d29ecd083324b2c08c52e56d26c319dbe44e5f00d6c7ddee1443bd8f66646', 'cf_workflows/workflows/dk-pr-fix/workflows/helpers/action.py': '20c3bf3816bf2c8f31ab9b1c6fb47317a6c0c63adb4bac5f73e07a236908d062', 'cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix/selected_source.py': 'a82daa64c546003bf90d1d6f19358429f97108ec67dcbe53eb60b3a0cd452e78', 'cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix/ordinary_checklist_applied.py': '00edbb618484fe48eced3e812e4f3df883157c01420dd381c378426025441d55', 'cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix/ordinary_process.py': '10c185ab114741005852ec44946c4a9d5cbc850645305f9eb4bc20f1163baa70'}
