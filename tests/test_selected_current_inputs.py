"""Real canonical preparation/facts/semantic journal; engine ports SCRIPTED only."""
import copy
import hashlib
import json
from pathlib import Path
import shutil
from unittest.mock import patch

from test_admission import Fixture
from test_installed_selected_semantics import ScriptedPort, VALIDATOR_ROLE
from cf_workflows import admission, acceptance, dk_pr_fix, runtime_package, semantic
from cf_workflows import selected_current_inputs as current, selected_current_capsule as capsule
from cf_workflows import selected_claim_inputs as legacy, selected_input_capsule as old_capsule
from cf_workflows.validator_binding import BindingError


class CurrentInputs(Fixture):
    def setUp(self):
        super().setUp()
        self.install = runtime_package.stage(self.base/'installation')
        self.roles = dk_pr_fix.role_catalog(self.install)
        self.roots[dk_pr_fix.INSTALL_ROOT] = self.install
        self.engine = ScriptedPort(self.install, self.repo)
        identity = self.engine.package_identity(root=str(self.install))
        scope = {'version':1, 'skill':'dk-pr-fix', 'workspace':str(self.repo),
            'original_root':str(self.install), 'original_digest':identity['digest'],
            'host_digest':identity['host_digest'], 'request_id':'original', 'request_digest':'3'*64}
        key = admission.digest({'workspace':str(self.repo), 'request_id':'original', 'skill':'dk-pr-fix'})
        self.transport = current.CurrentInitialSelectedTransport({'skill':'dk-pr-fix','scope':scope}, self.engine,
            roots=self.roots, install=self.install,
            retained_root=self.base/'retained/cf-workflows/installed-sessions'/key)
        self.injure_component = lambda report, call: None
        self.engine.mutate_component = self.component
        self.configure()

    def configure(self, provider=admission.CODEX_PROVIDER, *, child=False, arguments=''):
        self.provider = provider
        children = [{'name':'reader','prompt':'Read the declared rules.','description':'Read rules',
                     'resources':['refs/rules.md']}] if child else []
        self.invocation = {'skills':[self.skill(model='claude-sonnet-4-6' if child else 'selected-model',
            arguments=arguments, children=children)], 'options':{
            'tasks':[{'stage':'reviews','reviewers':[[{'task':'review','skill':'lint-skill'},'review']]}],
            'finalizers':[]}}
        self.deployment = self.skill_deployment(provider)
        self.tools = ['Read'] if child else []
        self.transport.context['request'] = {'inputs':{'phase':'run', **{key:value for key,value in
            self.arguments().items() if key in ('request','configuration','invocation','deployment')}}}
        (self.repo/'agents.yml').write_bytes(admission.canonical({'agent-runtime':'task','agents':{
            'task':{'provider':provider,'tools':self.tools},
            VALIDATOR_ROLE:{'provider':admission.CLAUDE_PROVIDER,'max-turns':8}}}))

    def arguments(self):
        return {'request':self.request,'configuration':None,'invocation':self.invocation,
            'deployment':self.deployment,'roles':self.roles,'roots':self.roots}

    def component(self, report, call):
        report['selected_runtime'] = ('codex-app-server@0.173.0' if self.provider==admission.CODEX_PROVIDER
                                      else 'claude-sdk@0.3.334')
        report['effective_controls']['native_tools'] = copy.deepcopy(self.tools)
        self.injure_component(report, call)
        report['identity']='a'*64
        report['identity']=admission.digest({'evidence':report,'intent':self.engine.components[-1]['intent']})

    def produce(self):
        value = dk_pr_fix.preflight(**{k:v for k,v in self.arguments().items() if k not in ('roles','roots')},
            repository=self.repo,install=self.install,transport=self.transport,
            roots={k:v for k,v in self.roots.items() if k not in ('repository',dk_pr_fix.INSTALL_ROOT)},
            home=self.base/'home')
        self.assertEqual(value['preflight'],'admitted',value)
        proof=self.transport.current_initial_inputs().document()
        self.assertEqual(proof['kind'],'cf-selected-current-original-inputs-v1')
        self.assertEqual(proof['projection'],value['selected_specialization'])
        self.assertEqual(proof['semantic']['slot']['run_id'],'original-1')
        self.assertEqual(proof['semantic']['admitted'], {k:value[k] for k in proof['semantic']['admitted']})
        return value,proof

    def no_target(self):
        self.assertEqual(len(self.engine.started),1)
        self.assertTrue(all(s['purpose']=='validation' and s['native_role']==VALIDATOR_ROLE for s in self.engine.started))
        with self.assertRaises(BindingError): self.transport.native_session({})
        self.assertFalse((self.transport.retained_root/'sessions').exists())

    def expected_profile(self, child=False):
        if self.provider==admission.CODEX_PROVIDER:
            return 'codex-app-server@0.173.0/local-skill-no-delegation-v1'
        return 'claude-sdk@0.3.334/'+('sonnet46-one-read-child-v1' if child else 'local-skill-v1')

    def canonical_capsule(self, *, child=False):
        seen=[]
        from cf_workflows import installed_selected_state as state
        original=state.capture
        def capture(*args,**kwargs):
            record=args[3]['prepared'];seen.append(copy.deepcopy(record['profiles']))
            self.assertEqual(record['profiles'],{'task':{self.expected_profile(child)}})
            return original(*args,**kwargs)
        with patch.object(state,'capture',side_effect=capture): value,proof=self.produce()
        self.assertEqual(seen,[{'task':{self.expected_profile(child)}}])
        self.assertEqual(proof['prepared']['profiles'],{'task':[self.expected_profile(child)]})
        self.assertEqual(proof['prepared_digest'],admission.digest(proof['prepared']))
        task=proof['semantic']['task'];self.assertEqual(task['skills'],[])
        self.assertEqual(task['tools'],'read-only');self.assertFalse(task['publication'])
        observation=proof['semantic']['observed_result']['observation']
        self.assertEqual(observation['skills_loaded'],[])
        self.assertEqual(observation['tool_policy']['grant']['native_tools'],[])
        self.assertEqual(proof['semantic']['receipt']['pure_report']['occurrences'][0]['effective_controls']['turn_ceiling'],8)
        published=capsule.stage(self.transport)
        consumer=capsule._consumer();base,saved=consumer.validate_package(Path(published['root']))
        self.assertEqual(saved,published['capsule']);self.assertEqual(saved['original'],proof)
        self.assertEqual(saved['kind'],'cf-selected-current-input-capsule-v1')
        self.assertEqual(saved['execution_authority'],'none')
        with self.assertRaises((ValueError,KeyError)):
            old_capsule._consumer().validate_package(Path(published['root']))
        contract,selected=consumer.selected_source.validate(base)
        self.assertEqual(len(selected),1)
        self.assertTrue(any(not row['skills'] for row in contract['sessions']['occurrences']))
        self.assertEqual(contract['sessions']['verification']['skills'],[])
        self.no_target()
        return proof,published,contract

    def test_codex_current_profile_is_compiled_captured_assessed_and_published(self):
        self.canonical_capsule()

    def test_claude_current_local_profile_keeps_literal_arguments_and_resources(self):
        self.configure(admission.CLAUDE_PROVIDER,arguments='Inspect literal <rules> & report.')
        proof,_,contract=self.canonical_capsule()
        self.assertEqual(contract['resolved_skills']['lint-skill']['arguments'],'Inspect literal <rules> & report.')
        self.assertEqual(proof['source_proposal']['structural']['component_report']['effective_controls']['effort'],'')

    def test_claude_current_declared_read_child_is_captured_without_execution_claim(self):
        self.configure(admission.CLAUDE_PROVIDER,child=True)
        proof,_,contract=self.canonical_capsule(child=True)
        [child]=contract['resolved_skills']['lint-skill']['children']
        self.assertEqual({k:child[k] for k in ('tools','max_turns','max_calls','background')},
                         {'tools':['Read'],'max_turns':2,'max_calls':1,'background':False})
        report=proof['source_proposal']['structural']['component_report']
        self.assertEqual(report['effective_controls']['effort'],'')
        self.assertNotIn('selected_skill',report)

    def test_legacy_canonical_producer_and_capsule_still_compile_original_profiles(self):
        original=self.transport
        self.transport=legacy.SelectedClaimTransport(copy.deepcopy(original.context),self.engine,
            roots=self.roots,install=self.install,retained_root=original.retained_root)
        self.engine.mutate_component=lambda report,call:None
        value=dk_pr_fix.preflight(**{k:v for k,v in self.arguments().items() if k not in ('roles','roots')},
            repository=self.repo,install=self.install,transport=self.transport,
            roots={k:v for k,v in self.roots.items() if k not in ('repository',dk_pr_fix.INSTALL_ROOT)},home=self.base/'home')
        self.assertEqual(value['preflight'],'admitted',value)
        proof=self.transport.original_claim_inputs().document()
        self.assertEqual(proof['prepared']['profiles'],{'task':['codex-app-server@0.172.0/local-skill-no-delegation-v1']})
        published=old_capsule.stage(self.transport)
        old_capsule._consumer().validate_package(Path(published['root']))
        with self.assertRaises((ValueError,KeyError)):capsule._consumer().validate_package(Path(published['root']))
        self.no_target()

    def test_legacy_component_report_cannot_admit_current_compiler(self):
        self.injure_component=lambda r,c:r.update(selected_runtime='codex-app-server@0.172.0')
        value=semantic.admit(**self.arguments(),transport=self.transport)
        self.assertEqual(value['preflight'],'blocked',value);self.assertEqual(self.engine.started,[])
        with self.assertRaises(BindingError):self.transport.current_initial_inputs()

    def test_current_component_wrong_model_refuses_before_validator(self):
        self.injure_component=lambda r,c:r['effective_controls'].update(model='foreign-model')
        value=semantic.admit(**self.arguments(),transport=self.transport)
        self.assertEqual(value['preflight'],'blocked',value);self.assertEqual(self.engine.started,[])

    def test_declared_child_high_effort_is_not_substituted_for_dispatcher_empty_effort(self):
        self.configure(admission.CLAUDE_PROVIDER,child=True)
        self.injure_component=lambda r,c:r['effective_controls'].update(effort='high')
        value=semantic.admit(**self.arguments(),transport=self.transport)
        self.assertEqual(value['preflight'],'blocked',value);self.assertEqual(self.engine.started,[])

    def test_required_child_missing_read_refuses(self):
        self.configure(admission.CLAUDE_PROVIDER,child=True)
        self.injure_component=lambda r,c:r['effective_controls'].update(native_tools=[])
        self.assertEqual(semantic.admit(**self.arguments(),transport=self.transport)['preflight'],'blocked')
        self.assertEqual(self.engine.started,[])

    def test_ledger_refuses_before_both_original_plan_boundaries(self):
        ledger=acceptance.Ledger(self.base/'acceptance.sqlite3');self.addCleanup(ledger.close)
        with patch.object(acceptance,'plan',side_effect=AssertionError('plan after current ledger')):
            with self.assertRaises(admission.AdmissionError):semantic.admit(**self.arguments(),transport=self.transport,ledger=ledger)
            with self.assertRaises(admission.AdmissionError):semantic.assess({}, {}, 'original', [], self.transport,ledger)
        self.assertEqual(self.engine.components,[]);self.assertEqual(self.engine.started,[])

    def test_fresh_current_transport_replays_actual_original_facts_and_session(self):
        _,proof=self.produce();original=self.transport
        self.transport=current.CurrentInitialSelectedTransport(copy.deepcopy(original.context),self.engine,
            roots=self.roots,install=self.install,retained_root=original.retained_root)
        _,second=self.produce();self.assertEqual(second,proof);self.no_target()

    def test_lost_validator_start_ack_reconciles_same_original_current_session(self):
        self.engine.lost=True
        waiting=semantic.admit(**self.arguments(),transport=self.transport)
        self.assertEqual(waiting['preflight'],'waiting',waiting)
        with self.assertRaises(BindingError):self.transport.current_initial_inputs()
        self.engine.lost=False
        self.produce();self.no_target();self.assertTrue(self.engine.looked)

    def test_rehashed_profile_record_refuses_against_original_target_and_slot(self):
        _,proof=self.produce()
        path=self.transport.retained_root/'selected-proposals'/(proof['proposal_key']+'.json')
        value=json.loads(path.read_bytes());value['prepared']['profiles']['task']=['codex-app-server@0.172.0/local-skill-no-delegation-v1']
        value['prepared_digest']=admission.digest(value['prepared'])
        path.write_bytes(admission.canonical(value))
        with self.assertRaises((BindingError,admission.AdmissionError,ValueError)):self.transport.current_initial_inputs()
        self.assertEqual(len(self.engine.started),1)

    def test_mixed_or_unsupported_profile_markers_cannot_select_replay(self):
        for values in (['codex-app-server@0.173.0/local-skill-no-delegation-v1','claude-sdk@0.3.332/local-skill-v1'],
                       ['codex-app-server@0.174.0/local-skill-no-delegation-v1']):
            with self.assertRaises(admission.AdmissionError):admission._selected_profile_epoch({'profiles':{'task':values}})
        self.assertEqual(self.engine.started,[])

    def test_missing_original_semantic_receipt_never_repairs_or_restarts(self):
        self.produce();[path]=(self.transport.retained_root/'selected-semantic').glob('*.json');path.unlink()
        with self.assertRaises((BindingError,admission.AdmissionError,ValueError)):self.transport.current_initial_inputs()
        self.assertFalse(path.exists());self.assertEqual(len(self.engine.started),1)

    def test_missing_slot_never_recreates_current_validator(self):
        self.produce()
        import sqlite3
        with sqlite3.connect(self.transport.retained_root/'semantic/sessions.sqlite3') as db:db.execute('DELETE FROM session_slots')
        with self.assertRaises((BindingError,admission.AdmissionError,ValueError)):self.transport.current_initial_inputs()
        self.assertEqual(len(self.engine.started),1)

    def test_original_validator_policy_injury_refuses_current_proof(self):
        self.produce();self.engine.mutate_result=lambda r:r['policy'].update(task_attempt_id='foreign')
        with self.assertRaises(BindingError):self.transport.current_initial_inputs()
        self.assertEqual(len(self.engine.started),1)

    def test_changed_source_config_refuses_without_reassessment(self):
        self.produce();p=self.repo/'agents.yml';p.write_bytes(p.read_bytes()+b' ')
        with self.assertRaises((BindingError,admission.AdmissionError,ValueError)):self.transport.current_initial_inputs()
        self.assertEqual(len(self.engine.started),1)

    def test_partial_publication_refuses_before_mutable_producer_and_exact_restore_reenters(self):
        self.produce();published=capsule.stage(self.transport);root=Path(published['root']);aside=self.base/'restore';root.rename(aside)
        with patch.object(self.transport,'current_initial_inputs',side_effect=AssertionError('partial repair')):
            with self.assertRaisesRegex(ValueError,'partial original'):capsule.stage(self.transport)
        aside.rename(root)
        with patch.object(capsule,'_original_files',side_effect=AssertionError('restaging')):
            self.assertEqual(capsule.stage(self.transport),published)
        self.no_target()

    def test_retained_resource_damage_refuses_after_external_root_loss(self):
        _,proof=self.produce();shutil.rmtree(self.skills_root)
        self.assertEqual(self.transport.current_initial_inputs().document(),proof)
        [binding]=proof['projection']['manifest']['bindings'].values()
        p=Path(proof['projection']['root'])/'skill-inputs'/binding['input_name']/'refs/rules.md'
        p.chmod(0o600);p.write_bytes(b'changed retained original resource')
        with self.assertRaises((BindingError,admission.AdmissionError,ValueError)):self.transport.current_initial_inputs()
        self.assertEqual(len(self.engine.started),1)

    def test_foreign_subclass_and_handwritten_seal_refuse(self):
        with self.assertRaises(BindingError):current.CurrentInitialSelectedInputs({})
        class Foreign(current.CurrentInitialSelectedTransport):pass
        self.transport.__class__=Foreign
        with self.assertRaises(BindingError):semantic.admit(**self.arguments(),transport=self.transport)
        self.assertEqual(self.engine.started,[])

    def test_changed_or_revised_original_values_cannot_enter_initial_current_producer(self):
        args=self.arguments();args['invocation']=copy.deepcopy(self.invocation)
        args['invocation']['skills'][0]['model']='different'
        with self.assertRaises(BindingError):semantic.admit(**args,transport=self.transport)
        self.assertEqual(self.engine.components,[]);self.assertEqual(self.engine.started,[])
