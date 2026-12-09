"""Original compiler and semantic SQL journal; SCRIPTED ports, no SDK/native run."""
import copy
import hashlib
import shutil
import unittest
from pathlib import Path

from test_admission import Fixture
from test_installed_selected_semantics_runtime import ScriptedPort, VALIDATOR_ROLE
from test_selected_claim_original_inputs import OriginalInputs
from cf_workflows import acceptance, admission, dk_pr_fix, runtime_package, semantic, skills
from cf_workflows import selected_claim_inputs as selected
from cf_workflows.validator_binding import BindingError


class ClaudeInputs(Fixture):
    def setUp(self):
        super().setUp()
        self.install = runtime_package.stage(self.base / 'installation')
        self.roles = dk_pr_fix.role_catalog(self.install)
        self.roots[dk_pr_fix.INSTALL_ROOT] = self.install
        self.engine = ScriptedPort(self.install, self.repo)
        self.injure_component = lambda report, call: None
        self.engine.mutate_component = self.component
        identity = self.engine.package_identity(root=str(self.install))
        scope = {'version':1, 'skill':'dk-pr-fix', 'workspace':str(self.repo),
            'original_root':str(self.install), 'original_digest':identity['digest'],
            'host_digest':identity['host_digest'], 'request_id':'original', 'request_digest':'3'*64}
        key = admission.digest({'workspace':str(self.repo), 'request_id':'original', 'skill':'dk-pr-fix'})
        self.transport = selected.SelectedClaimTransport({'skill':'dk-pr-fix', 'scope':scope}, self.engine,
            roots=self.roots, install=self.install,
            retained_root=self.base/'retained/cf-workflows/installed-sessions'/key)
        self.configure()

    def configure(self, *, child=False, arguments='', tools=None):
        declaration = [{'name':'reader', 'prompt':'Read the declared rules.', 'description':'Read rules',
                        'resources':['refs/rules.md']}] if child else []
        self.invocation = {'skills':[self.skill(model='claude-sonnet-4-6', arguments=arguments,
                                                children=declaration)], 'options':{
            'tasks':[{'stage':'reviews','reviewers':[[{'task':'review','skill':'lint-skill'},'review']]}],
            'finalizers':[]}}
        self.prepared = admission.prepare(**self.arguments())
        self.assertEqual(self.prepared['preflight'], 'prepared', self.prepared)
        self.transport.context['request'] = {'inputs':{'phase':'run', **{key:value for key,value in
            self.arguments().items() if key in ('request','configuration','invocation','deployment')}}}
        self.tools = ['Read'] if child else ([] if tools is None else tools)
        (self.repo/'agents.yml').write_bytes(admission.canonical({'agent-runtime':'task','agents':{
            'task':{'provider':admission.CLAUDE_PROVIDER, 'tools':self.tools},
            VALIDATOR_ROLE:{'provider':admission.CLAUDE_PROVIDER,'max-turns':8}}}))

    def arguments(self):
        return {'request':self.request,'configuration':None,'invocation':self.invocation,
            'deployment':self.skill_deployment(admission.CLAUDE_PROVIDER), 'roles':self.roles,'roots':self.roots}

    def component(self, report, call):
        config = admission.load_json((self.repo/'agents.yml').read_bytes())
        report['selected_runtime'] = config['agents']['task']['provider']+'@0.3.332'
        report['effective_controls']['native_tools'] = copy.deepcopy(config['agents']['task'].get('tools', []))
        self.injure_component(report, call)
        report['identity'] = 'a'*64
        report['identity'] = admission.digest({'evidence':report, 'intent':self.engine.components[-1]['intent']})

    def assess(self, ledger=None):
        return semantic.admit(**self.arguments(), transport=self.transport, ledger=ledger)

    project = OriginalInputs.project
    accepted = OriginalInputs.accepted
    no_target = OriginalInputs.no_target

    def assert_fixed_validator(self, proof):
        task = proof['semantic']['task']
        self.assertEqual(task['skills'], [])
        self.assertEqual(task['tools'], 'read-only')
        self.assertFalse(task['publication'])
        observation = proof['semantic']['observed_result']['observation']
        self.assertEqual(observation['skills_loaded'], [])
        self.assertIsNone(observation['operations'])
        self.assertEqual(observation['tool_policy']['grant']['native_tools'], [])
        self.assertEqual(observation['tool_policy']['native_role'], VALIDATOR_ROLE)
        occurrence = proof['semantic']['receipt']['pure_report']['occurrences'][0]
        self.assertEqual(occurrence['effective_controls']['turns'], 8)
        self.assertEqual(occurrence['effective_controls']['turn_ceiling'], 8)
        for session in self.engine.started:
            self.assertEqual(session['native_role'], VALIDATOR_ROLE)
            self.assertEqual(session['purpose'], 'validation')
        self.assertEqual(self.transport._selected_structural['snapshot']['capabilities']['bindings']['task']['provider'],
                         admission.CLAUDE_PROVIDER)
        self.no_target()

    def test_canonical_local_preflight_seals_actual_original_journal(self):
        value = dk_pr_fix.preflight(**{key:value for key,value in self.arguments().items()
            if key not in ('roles','roots')}, repository=self.repo, install=self.install,
            transport=self.transport, roots={k:v for k,v in self.roots.items()
                if k not in ('repository',dk_pr_fix.INSTALL_ROOT)}, home=self.base/'home')
        self.assertEqual(value['preflight'], 'admitted', value)
        proof = self.transport.original_claim_inputs().document()
        self.assertEqual(proof['projection'], value['selected_specialization'])
        self.assertEqual(proof['raw_request'], self.transport.context['request'])
        self.assertEqual(proof['semantic']['slot']['run_id'], 'original-1')
        self.assert_fixed_validator(proof)

    def test_required_read_child_is_declared_only_and_validator_stays_skill_free(self):
        self.configure(child=True)
        value, proof = self.accepted()
        original = self.prepared['prepared']['skills']['lint-skill']['children']
        self.assertEqual(len(original), 1)
        self.assertEqual({k:original[0][k] for k in ('tools','max_turns','max_calls','background')},
                         {'tools':['Read'],'max_turns':2,'max_calls':1,'background':False})
        sessions = skills.session_plan(value)
        self.assertEqual(sessions, proof['sessions'])
        self.assertEqual(self.prepared['prepared']['profiles']['task'], {admission.CLAUDE_CHILD_PROFILE})
        report = self.transport._selected_proof['evidence']
        self.assertEqual(report['effective_controls']['effort'], '')
        self.assertEqual(report['effective_controls']['native_tools'], ['Read'])
        self.assertNotIn('selected_skill', report)
        self.assert_fixed_validator(proof)

    def test_local_arguments_resources_and_read_ceiling_keep_original_values(self):
        self.configure(arguments='Inspect literal <rules> & report.', tools=['Read'])
        _, proof = self.accepted()
        self.assertEqual(proof['raw_request']['inputs']['invocation']['skills'][0]['arguments'],
                         'Inspect literal <rules> & report.')
        self.assertEqual(self.prepared['prepared']['profiles']['task'], {admission.CLAUDE_SKILL_PROFILE})
        self.assert_fixed_validator(proof)

    test_lost_ack_reentry_reuses_one_actual_original_session = OriginalInputs.test_lost_validator_start_response_reconciles_original_slot_before_sealing

    def test_removed_external_root_reentry_reads_retained_original_skill(self):
        self.configure(child=True)
        _, proof = self.accepted()
        shutil.rmtree(self.skills_root)
        self.assertEqual(self.transport.original_claim_inputs().document(), proof)
        self.no_target()

    def test_child_resource_retained_byte_injury_is_real_and_refuses(self):
        self.configure(child=True)
        _, proof = self.accepted()
        [binding] = proof['projection']['manifest']['bindings'].values()
        path = Path(proof['projection']['root'])/'skill-inputs'/binding['input_name']/'refs/rules.md'
        path.chmod(0o600); path.write_bytes(b'changed retained child resource')
        self.assertEqual(path.read_bytes(), b'changed retained child resource')
        with self.assertRaises((BindingError, admission.AdmissionError, ValueError)):
            self.transport.original_claim_inputs()
        self.no_target()

    def test_generated_role_byte_injury_refuses_without_repair(self):
        _, proof = self.accepted()
        [binding] = proof['projection']['manifest']['bindings'].values()
        path = Path(proof['projection']['root'])/binding['role']
        path.chmod(0o600); before=path.read_bytes(); path.write_bytes(before+b' ')
        with self.assertRaises((BindingError, admission.AdmissionError, ValueError)):
            self.transport.original_claim_inputs()
        self.assertEqual(path.read_bytes(), before+b' ')
        self.no_target()

    def assert_structural_refused(self):
        result = self.assess()
        self.assertIn(result['preflight'], ('blocked','rejected'), result)
        self.assertEqual(self.engine.started, [])
        with self.assertRaises(BindingError): self.transport.original_claim_inputs()

    def test_changed_repeat_report_refuses_before_validator(self):
        self.injure_component = lambda r,c: r['scoped'].update(skill_identity=('5' if c==2 else '4')*64)
        self.assert_structural_refused()

    # These exercise the actual original SQL/readers, now under Claude routing.
    test_missing_semantic_receipt_refuses_and_never_repairs = OriginalInputs.test_missing_semantic_receipt_refuses_and_never_repairs
    test_missing_index_slot_refuses_without_recreating_original_attempt = OriginalInputs.test_missing_index_slot_refuses_without_recreating_original_attempt
    test_changed_original_raw_values_refuse_and_clear_previous_seal = OriginalInputs.test_changed_original_raw_values_refuse_and_clear_previous_seal
    test_retained_slot_run_change_refuses_without_restarting = OriginalInputs.test_retained_slot_run_change_refuses_without_restarting
    test_current_configuration_change_refuses_without_reassessment = OriginalInputs.test_current_configuration_change_refuses_without_reassessment
    test_changed_current_validator_verdict_refuses_old_accepted_proof = OriginalInputs.test_changed_current_validator_verdict_refuses_old_accepted_proof
    test_original_result_policy_attempt_identity_remains_mandatory = OriginalInputs.test_original_result_policy_attempt_identity_remains_mandatory
    test_arbitrary_transport_subclass_cannot_mint_proof = OriginalInputs.test_arbitrary_transport_subclass_cannot_mint_proof
    test_changed_proposal_or_unretained_clarification_cannot_mint_seal = OriginalInputs.test_changed_proposal_or_unretained_clarification_cannot_mint_seal
    test_original_pending_question_never_seals_a_claim = OriginalInputs.test_original_pending_question_never_seals_a_claim
    test_reused_only_acceptance_remains_separate_closed_prerequisite = OriginalInputs.test_reused_only_acceptance_remains_separate_closed_prerequisite

    def test_structural_success_or_handwritten_accepted_dictionary_cannot_seal(self):
        structural = self.transport.structural_admission(**self.arguments())
        self.assertEqual(structural['preflight'], 'semantic_required', structural)
        split = acceptance.plan(structural, None)
        task = semantic.assignment(structural, structural['admission']['request_id'], [], split)
        forged = semantic.outcome(structural, self.transport._selected_proposal, task['request_id'],
            {'verdict':'accepted','summary':'invented','conflicts':[],'uncertainties':[],'resolved':[]}, [],
            {'role':task['role'],'definition_sha256':task['definition_sha256'],'agent':task['agent'],
             'session_id':'invented','result_ref':'invented','claim':task['claim']}, split=split)
        with self.assertRaises(BindingError): self.project(forged)
        with self.assertRaises(BindingError): self.transport.original_claim_inputs()
        self.assertEqual(self.engine.started, [])

    def test_missing_original_preparation_fact_refuses_without_reassessment(self):
        _, proof = self.accepted()
        self.assertEqual(self.transport.original_claim_inputs().document(), proof)
        retained = self.transport.retained_root
        key = self.transport._selected_record['preparation_validation']['key']
        preparation = admission.load_json((retained/'selected-preparations'/(key+'.json')).read_bytes())
        [guidance] = [fact for fact in preparation['facts']['guidance']['closure']
                      if fact['path'] == 'AGENTS.md']
        reference = guidance['read']['bytes']
        path = retained/reference['relative']
        self.assertEqual(path.parent, retained/'selected-preparation-blobs')
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), reference['sha256'])
        self.assertTrue(path.is_file())
        path.chmod(0o600); path.unlink()
        with self.assertRaises((BindingError, admission.AdmissionError, ValueError)):
            self.transport.original_claim_inputs()
        self.assertFalse(path.exists()); self.no_target()

    def test_claude_semantic_proof_does_not_unhold_codex_only_capsule(self):
        from cf_workflows import selected_input_capsule
        self.accepted()
        with self.assertRaises((BindingError, admission.AdmissionError, ValueError)):
            selected_input_capsule.stage(self.transport)
        self.no_target()
    def test_fresh_transport_restores_child_semantic_proof_without_new_start(self):
        self.configure(child=True)
        value, proof = self.accepted()
        original = self.transport
        self.transport = selected.SelectedClaimTransport(copy.deepcopy(original.context), self.engine,
            roots=self.roots, install=self.install, retained_root=original.retained_root)
        self.project(self.assess())
        self.assertEqual(self.transport.original_claim_inputs().document(), proof)
        self.assertEqual(proof['semantic']['admitted'], value)
        self.assert_fixed_validator(proof)


class SourcePins(unittest.TestCase):
    def test_old_capsule_and_skill_free_validator_sources_remain_byte_exact(self):
        # semantic.py adds only inverse-proved canonical U0/U1 plan branches.
        sources = {
            'cf_workflows/selected_input_capsule.py':'6df528952f0b4011f872bc45d5bc92932a65b8b2ec770223443f1bfcb22a8c24',
            'cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix/selected_claim_inputs.py':'0ff1664aa9d0f8f90070da2d9108fb575bb2d4034b4a2f0c8c9c96bb82a9a375',
            'cf_workflows/installed_semantics.py':'7910a767f4fd5722dae4a1a9cb0ad93fb94a6f105cb8df166e1e5017680afaa4',
            'cf_workflows/semantic.py':'29c14e76343c22cffdeef9d7936d10410788e0f7f69ea893d535b5b4e0a72509',
            'cf_workflows/validator_binding.py':'f0238ff3fb370bccfb8960ddc3d46221d686065410c1ec66086777d64f9ee47a',
        }
        for relative, expected in sources.items():
            self.assertEqual(hashlib.sha256((Path(__file__).parents[2]/relative).read_bytes()).hexdigest(), expected)
