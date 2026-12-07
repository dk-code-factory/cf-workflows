"""Selected semantic consumer tests: real preparation/capture, scripted ports only.

Generated source conformance is not native, engine-capability or live-provider
qualification. The port refuses every target workflow/effect operation.
"""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
from unittest.mock import patch

from test_admission import Fixture
from test_selected_skill_target import GeneratedCase, IdentityPort, local_preparation
from test_scoped_admission import report as pure_report
from cf_workflows import (acceptance, admission, component_controls, derived_package,
                          scoped_admission, semantic, validator_binding, dk_pr_fix, runtime_package, installed_sessions)
from cf_workflows.installed_semantics import SemanticTransport
from cf_workflows.installed_selected_semantics import SelectedSemanticTransport, VALIDATOR_ROLE
from cf_workflows.validator_binding import BindingError


def component_report(component, install, repository):
    """Independent scripted wire producer, using actual captured files/inputs."""
    scope = component['intent']['scope']
    workspace = hashlib.sha256(scope['workspace'].encode()).hexdigest()
    # Go struct order in workflows.DispatchProvenance, not map-key order.
    provenance = {'version': scope['version'], 'request_id': scope['request_id'],
        'request_digest': scope['request_digest'], 'workspace_digest': workspace,
        'source_digest': scope['original_digest'], 'host_digest': scope['host_digest'], 'skill': scope['skill']}
    encoded = json.dumps(provenance, ensure_ascii=False, separators=(',', ':'))
    for char, escaped in (('&', '\\u0026'), ('<', '\\u003c'), ('>', '\\u003e'),
                          ('\u2028', '\\u2028'), ('\u2029', '\\u2029')):
        encoded = encoded.replace(char, escaped)
    caller = hashlib.sha256(b'dispatcher-component-controls-v1\0' + encoded.encode()).hexdigest()
    root = Path(component['intent']['derived_root'])
    # The real specializer maps the literal definition name to a generated role.
    manifest = admission.load_json((root / derived_package.SELECTED_MANIFEST).read_bytes())
    [selected] = manifest['bindings'].values()
    definition = root / selected['role']
    domain = 'native-occurrence-reuse-v1'
    workspace_identity = component_controls.digest(scope['workspace'], domain)
    evidence = {'version': 1, 'kind': 'dispatcher-component-controls-v1', 'identity': 'a' * 64,
        'status': 'controls_admitted', 'execution_authority': 'none', 'task_payload': 'not_validated',
        'provenance': {'caller_digest': caller, 'original_package_digest': scope['original_digest'],
            'derived_package_digest': component['intent']['derived_digest'], 'host_digest': scope['host_digest'],
            'request_digest': scope['request_digest'], 'workspace_digest': workspace,
            'component': component['component'],
            'coordinate': component['component'] + '/jobs/' + component['job'] + '/steps/' + str(component['step']),
            'original_component_file_sha256': hashlib.sha256((install / component['component']).read_bytes()).hexdigest(),
            'derived_component_file_sha256': hashlib.sha256((root / component['component']).read_bytes()).hexdigest(),
            'original_closure_digest': 'c' * 64, 'derived_closure_digest': 'd' * 64, 'catalog_digest': 'e' * 64,
            'config_sha256': hashlib.sha256((repository / 'agents.yml').read_bytes()).hexdigest(),
            'sources_digest': 'f' * 64,
            'inputs_digest': component_controls.digest(component['inputs'], 'dispatcher-component-controls-v1')},
        'definition_sha256': hashlib.sha256(definition.read_bytes()).hexdigest(), 'definition_digest': '1' * 64,
        'output_digest': '2' * 64, 'selected_role': 'task', 'selected_runtime': 'codex-app-server@0.172.0',
        'effective_controls': {'model': selected['model'], 'effort': '', 'native_tools': [], 'broker_grants': [],
            'turns': component['inputs']['turns'], 'turn_ceiling': component['inputs']['turns'], 'formatting_tool': True},
        'scoped': {'version': 1, 'status': 'admitted', 'runtime_identity': '3' * 64,
            'workspace_identity': workspace_identity, 'skill_status': 'admitted', 'skill_identity': '4' * 64,
            'identity': component_controls.digest(['3' * 64, workspace_identity, 'admitted', '4' * 64], domain)}}
    # Scripted identity binds all inputs, including the outer input projection.
    evidence['identity'] = admission.digest({'evidence': evidence, 'intent': component['intent']})
    return evidence


class ScriptedPort(IdentityPort):
    """A deterministic port protocol fixture, never an authentic capability claim."""
    def __init__(self, install, repository):
        super().__init__(install)
        self.repository = repository
        self.components, self.pures, self.configured, self.started, self.looked = [], [], [], [], []
        self.mutate_component = lambda report, call: None
        self.mutate_pure = lambda report, session: None
        self.after_component = lambda call: None
        self.mutate_configured = lambda report: None
        self.mutate_result = lambda result: None
        self.lost, self.found = False, True
        self.verdict = {'verdict': 'accepted', 'summary': 'Scripted assessment.',
                        'conflicts': [], 'uncertainties': [], 'resolved': []}
        self.runs, self.gates = {}, {}

    def inspect_component_controls_v1(self, *, component):
        self.components.append(copy.deepcopy(component))
        result = component_report(component, self.install, self.repository)
        self.mutate_component(result, len(self.components))
        if 'expected_identity' in component and component['expected_identity'] != result['identity']:
            raise RuntimeError('expected component identity changed')
        self.after_component(len(self.components))
        return result

    def inspect_plan_pure_v1(self, *, session):
        self.pures.append(copy.deepcopy(session))
        # Existing role selection is modeled independently from the expectation.
        config = admission.load_json((self.repository / 'agents.yml').read_bytes())
        role = session['native_role']
        if role not in config['agents']:
            raise RuntimeError('missing original configured role')
        evidence = pure_report(hashlib.sha256((self.install / validator_binding.DEFINITION).read_bytes()).hexdigest())
        scope = session['intent']['scope']
        evidence.update(original_package_digest=scope['original_digest'],
            derived_package_digest=session['intent']['derived_digest'], host_digest=scope['host_digest'],
            request_digest=scope['request_digest'], workspace_digest=hashlib.sha256(scope['workspace'].encode()).hexdigest(),
            selected_role=role, config_sha256=hashlib.sha256((self.repository / 'agents.yml').read_bytes()).hexdigest(),
            inputs_digest=component_controls.digest(session['intent']['inputs'], 'dispatcher-pure-v1'))
        if session['purpose'] == 'validation':
            evidence['occurrences'][0]['coordinate'] = 'workflows/assess-validate.yml/jobs/validate/steps/1'
            evidence['occurrences'][0]['effective_controls'].update(turns=8, turn_ceiling=8)
        else:
            evidence.update(admitted=False, pending=True, occurrences=[], boundaries=[{
                'coordinate': 'workflows/assess-clarify.yml/jobs/clarify/steps/1', 'kind': 'external-input',
                'identity': 'e' * 64, 'status': 'pending_execution_admission'}])
        evidence['identity'] = admission.digest({'session': session, 'evidence': evidence})
        self.mutate_pure(evidence, session)
        return evidence

    def inspect_plan(self, *, session):
        self.configured.append(copy.deepcopy(session))
        result = {'bound': True, 'selection_binding': 'actual-configured-runner',
            'selected_role': session['native_role'], 'selected_runtime': scoped_admission.RUNTIME,
            'admitted': session['purpose'] == 'validation', 'pending': session['purpose'] == 'clarification',
            'identity': 'b' * 64}
        self.mutate_configured(result)
        return result

    def start_session(self, *, session):
        assert session['native_role'] == VALIDATOR_ROLE
        assert session['purpose'] in ('validation', 'clarification')
        self.started.append(copy.deepcopy(session))
        run = {'run_id': 'original-' + str(len(self.started))}
        self.runs[session['correlation_key']] = run
        if session['purpose'] == 'clarification':
            inputs = session['intent']['inputs']
            self.gates[run['run_id']] = {'gate_id': 'gate-1', 'origin_run_id': run['run_id'],
                'job_id': 'clarify', 'step_id': 'question', 'state': 'pending', 'answer': None, **copy.deepcopy(inputs)}
        if self.lost:
            raise OSError('lost acknowledgement')
        return run

    def lookup_session(self, *, session):
        self.looked.append(copy.deepcopy(session))
        return {'found': self.found and session['correlation_key'] in self.runs,
                'retained': self.runs.get(session['correlation_key'])}

    def session_result(self, *, session, run_id):
        policy = {'native_role': VALIDATOR_ROLE, 'grant': {'mode': 'read-only', 'provider': admission.CLAUDE_PROVIDER,
            'profile': semantic.VALIDATOR_POLICY_PROFILE, 'native_tools': []}, 'agent': 'agent-fixture',
            'invocation_id': 'invocation-fixture', 'task_attempt_id': 'attempt-fixture',
            'session_fingerprint': 'f' * 64, 'formatting_tool': True}
        result = {'version': 1, 'session': {'run_id': run_id, 'status': 'succeeded'},
            'plan_identity': session['expected_identity'], 'ready': True, 'selected_role': VALIDATOR_ROLE,
            'definition_sha256': hashlib.sha256((self.install / validator_binding.DEFINITION).read_bytes()).hexdigest(),
            'model': 'reader-model', 'agent': 'agent-fixture', 'task_attempt_id': 'attempt-fixture',
            'invocation_id': 'invocation-fixture', 'policy': policy, 'structured': copy.deepcopy(self.verdict)}
        self.mutate_result(result)
        return result

    def read_gates(self, *, session, run_id):
        return {'version': 1, 'plan_identity': session['expected_identity'],
            'session': {'run_id': run_id, 'status': 'waiting'}, 'gates': [copy.deepcopy(self.gates[run_id])]}


class LocalGuards(Fixture):
    def test_original_slot_readers_close_on_success_and_malformed_slot(self):
        scope = {'workspace': str(self.repo), 'request_id': 'original', 'original_root': str(self.roles_root)}
        transport = SelectedSemanticTransport({'skill': 'dk-pr-fix', 'scope': scope}, object(),
            install=self.roles_root, roots=self.roots, retained_root=self.base / 'retained',
            read_asset=lambda name: admission.bootstrap_bytes())
        _, path = transport._index()
        index = transport._load_index(path)
        slot = {'session': {'correlation_key': 'original'}, 'application_request': 'application',
                'attempted': False, 'run_id': None}
        index['slots'] = [slot]
        transport._write_index(path, index)
        connections, connect = [], sqlite3.connect
        def tracked(*args, **kwargs):
            database = connect(*args, **kwargs)
            connections.append(database)
            return database
        with patch('sqlite3.connect', side_effect=tracked):
            self.assertEqual(transport._selected_slots(), [slot])
            # Preserve the real index schema/scope but refuse a malformed
            # original subordinate reservation after the read completes.
            index['slots'][0]['attempted'] = 'foreign'
            transport._write_index(path, index)
            with self.assertRaises(BindingError):
                transport._selected_slots()
        self.assertEqual(len(connections), 5)
        for database in connections:
            with self.assertRaisesRegex(sqlite3.ProgrammingError, 'closed database'):
                database.execute('SELECT 1')

    def test_invalid_or_default_proposal_never_queries_or_finishes(self):
        class Closed:
            def __getattr__(self, name):
                raise AssertionError('unexpected port operation: ' + name)
        scope = {'workspace': str(self.repo), 'request_id': 'original', 'original_root': str(self.roles_root)}
        transport = SelectedSemanticTransport({'skill': 'dk-pr-fix', 'scope': scope}, Closed(),
            install=self.roles_root, roots=self.roots, retained_root=self.base / 'retained',
            read_asset=lambda name: admission.bootstrap_bytes())
        for invocation in ({'options': {'unknown': 1}}, None):
            with self.subTest(invocation=invocation), patch.object(admission, '_finish', wraps=admission._finish) as finish:
                result = transport.structural_admission(request=self.request, configuration=None, invocation=invocation,
                    deployment=self.deployment, roles=self.roles, roots=self.roots)
                self.assertIn(result['preflight'], ('rejected', 'blocked'))
                finish.assert_not_called()
        with self.assertRaises(BindingError):
            transport.native_session({})
        self.assertFalse(transport.retained_root.exists())


class SelectedChecks:
    def setup_transport(self, name='retained'):
        self.roles=dk_pr_fix.role_catalog(self.install)
        self.roots[dk_pr_fix.INSTALL_ROOT]=self.install
        context=copy.deepcopy(self.transport.context)
        context['request']={'inputs':{'phase':'run',**{key:SelectedChecks.arguments(self)[key] for key in
            ('request','configuration','invocation','deployment')}}}
        self.engine = ScriptedPort(self.install, self.repo)
        key=admission.digest({'workspace':str(self.repo),'request_id':context['scope']['request_id'],'skill':'dk-pr-fix'})
        self.transport = SelectedSemanticTransport(context, self.engine, roots=self.roots, install=self.install,
            retained_root=self.base/name/'cf-workflows/installed-sessions'/key)
        (self.repo / 'agents.yml').write_bytes(admission.canonical({'agent-runtime': 'task', 'agents': {
            'task': {'provider': 'codex-app-server'}, VALIDATOR_ROLE: {'provider': 'claude-sdk', 'max-turns': 8}}}))
        return self.transport

    def arguments(self):
        return {'request': self.request, 'configuration': None, 'invocation': self.prepared['prepared']['invocation'],
            'deployment': self.skill_deployment(admission.CODEX_PROVIDER), 'roles': self.roles, 'roots': self.roots}

    def structural(self):
        return self.transport.structural_admission(**self.arguments())

    def assess(self, ledger=None):
        return semantic.admit(**self.arguments(), transport=self.transport, ledger=ledger)

    def assert_no_target_effect(self):
        self.assertTrue(all(session['purpose'] in ('validation', 'clarification') and
                            session['native_role'] == VALIDATOR_ROLE for session in self.engine.started))
        self.assertFalse((self.transport.retained_root / 'sessions').exists())

    def test_exact_target_repeat_and_two_roles_precede_real_finish(self):
        self.setup_transport()
        with patch.object(admission, '_finish', wraps=admission._finish) as finish:
            result = self.structural()
        self.assertEqual(result['preflight'], 'semantic_required', result)
        self.assertEqual(finish.call_count, 1)
        capabilities = result['snapshot']['capabilities']
        self.assertNotIn('skill_profiles', capabilities)
        self.assertEqual(set(capabilities['bindings']), {'task', VALIDATOR_ROLE})
        self.assertEqual(semantic.validator_agent(result), (VALIDATOR_ROLE, admission.CLAUDE_PROVIDER))
        self.assertEqual(len(self.engine.components), 2)
        self.assertEqual(len(self.engine.pures), 2)
        self.assertEqual(self.engine.components[1]['expected_identity'],
                         capabilities['bindings']['task']['scoped_evidence']['evidence']['identity'])
        self.assertTrue(all(session['native_role'] == VALIDATOR_ROLE for session in self.engine.pures))
        admission.canonical(result)
        self.assertEqual(self.engine.started, [])
        self.assertEqual(self.engine.configured, [])
        self.assertFalse((self.transport.retained_root / 'outer-request.json').exists())
        for session in self.engine.pures:
            self.assertNotIn('prepared', session['intent']['inputs'])
            admission.canonical(session)
        original = SemanticTransport(self.transport.context, self.engine, roots=self.roots,
            install=self.install, retained_root=self.base / 'legacy')
        self.assertEqual(original.structural_admission(**self.arguments())['preflight'], 'rejected')
        with self.assertRaises(BindingError):
            self.transport.native_session({})
        self.assert_no_target_effect()

    def test_component_malformed_foreign_or_unadmitted_blocks_before_finish(self):
        self.setup_transport()
        mutations = [((), 'version', True), ((), 'kind', 'dispatcher-plan-pure-v1'), ((), 'extra', 1),
            ((), 'execution_authority', 'start'), ((), 'task_payload', 'validated'), ((), 'status', 'pending'),
            ((), 'identity', ''), ((), 'selected_role', VALIDATOR_ROLE), ((), 'selected_runtime', 'claude-sdk@0.3.332'),
            ((), 'definition_sha256', '0' * 64), (('scoped',), 'skill_status', 'none'),
            (('scoped',), 'skill_identity', ''), (('scoped',), 'identity', '0' * 64),
            (('scoped',), 'workspace_identity', '0' * 64), (('scoped',), 'reason', False),
            (('effective_controls',), 'model', 'wrong'), (('effective_controls',), 'effort', 'high'),
            (('effective_controls',), 'effort_profile', 'high'), (('effective_controls',), 'native_tools', ['Read']),
            (('effective_controls',), 'broker_grants', ['remote']), (('effective_controls',), 'turns', True)]
        mutations += [(('provenance',), key, '0' * 64) for key in
            ('caller_digest', 'original_package_digest', 'derived_package_digest', 'host_digest', 'request_digest',
             'workspace_digest', 'component', 'coordinate', 'config_sha256', 'inputs_digest',
             'original_component_file_sha256', 'derived_component_file_sha256')]
        for path, key, value in mutations:
            def mutate(report, call, path=path, key=key, value=value):
                for part in path:
                    report = report[part]
                report[key] = value
            self.engine.mutate_component = mutate
            with self.subTest(path=path, key=key), patch.object(admission, '_finish', wraps=admission._finish) as finish:
                self.assertEqual(self.structural()['preflight'], 'blocked')
                finish.assert_not_called()
                self.assertEqual(self.engine.pures, [])
                self.assertEqual(self.engine.started, [])
        self.assert_no_target_effect()

    def test_repeat_config_source_and_retained_tree_drift_never_finish(self):
        self.setup_transport()
        self.engine.mutate_component = lambda report, call: report.update(output_digest='9' * 64) if call == 2 else None
        with patch.object(admission, '_finish', wraps=admission._finish) as finish:
            self.assertEqual(self.structural()['preflight'], 'blocked')
            finish.assert_not_called()
        self.engine.components.clear()
        self.engine.mutate_component = lambda report, call: None
        config = (self.repo / 'agents.yml').read_bytes()
        def change(call):
            if call == 1:
                (self.repo / 'agents.yml').write_bytes(config + b' ')
        self.engine.after_component = change
        with patch.object(admission, '_finish', wraps=admission._finish) as finish:
            self.assertEqual(self.structural()['preflight'], 'blocked')
            finish.assert_not_called()
        (self.repo / 'agents.yml').write_bytes(config)
        self.engine.after_component = lambda call: None
        result = self.structural()
        self.assertEqual(result['preflight'], 'semantic_required', result)
        target = Path(self.engine.components[-1]['intent']['derived_root'])
        role = target / next(iter(admission.load_json((target / derived_package.SELECTED_MANIFEST).read_bytes())['bindings'].values()))['role']
        original = role.read_bytes()
        def late_change(report, session):
            if session['purpose'] == 'clarification':
                role.write_text('changed during question capture')
        self.engine.mutate_pure = late_change
        with patch.object(admission, '_finish', wraps=admission._finish) as finish:
            self.assertEqual(self.structural()['preflight'], 'blocked')
            finish.assert_not_called()
        role.write_bytes(original)
        self.engine.mutate_pure = lambda report, session: None
        role.write_text('changed')
        with patch.object(admission, '_finish', wraps=admission._finish) as finish:
            self.assertEqual(self.structural()['preflight'], 'blocked')
            finish.assert_not_called()
        self.assertEqual(self.engine.started, [])

    def test_validator_and_question_proofs_fail_closed_without_fallback(self):
        self.setup_transport()
        config = (self.repo / 'agents.yml').read_bytes()
        missing = admission.load_json(config)
        del missing['agents'][VALIDATOR_ROLE]
        (self.repo / 'agents.yml').write_bytes(admission.canonical(missing))
        with patch.object(admission, '_finish', wraps=admission._finish) as finish:
            self.assertEqual(self.structural()['preflight'], 'blocked')
            finish.assert_not_called()
        self.assertTrue(all(item['native_role'] == VALIDATOR_ROLE for item in self.engine.pures))
        (self.repo / 'agents.yml').write_bytes(config)
        for field in ('role', 'runtime', 'inputs', 'config', 'definition', 'ceiling', 'tools', 'policy', 'question'):
            def mutate(report, session, field=field):
                if field == 'role': report['selected_role'] = 'task'
                elif field == 'runtime': report['selected_runtime'] = 'codex-app-server@0.172.0'
                elif field == 'inputs': report['inputs_digest'] = '0' * 64
                elif field == 'config': report['config_sha256'] = '0' * 64
                elif session['purpose'] == 'validation':
                    occurrence = report['occurrences'][0]
                    if field == 'definition': occurrence['definition_sha256'] = '0' * 64
                    elif field == 'ceiling': occurrence['effective_controls']['turn_ceiling'] = 32
                    elif field == 'tools': occurrence['effective_controls']['native_tools'] = ['Read']
                    elif field == 'policy': occurrence['runtime_policy']['mode'] = 'workspace-write'
                elif field == 'question': report['boundaries'][0]['coordinate'] = 'foreign'
            self.engine.mutate_pure = mutate
            with self.subTest(field=field), patch.object(admission, '_finish', wraps=admission._finish) as finish:
                expected = 'rejected' if field in ('role', 'runtime', 'definition', 'tools', 'policy') else 'blocked'
                self.assertEqual(self.structural()['preflight'], expected)
                finish.assert_not_called()
                self.assertIsNone(self.transport._validator_binding)
                self.assertIsNone(self.transport._question_binding)
        self.assertEqual(self.engine.started, [])

    def test_inherited_validator_results_reuse_and_foreign_original_request_refuses(self):
        self.setup_transport()
        ledger = acceptance.Ledger(self.base / 'acceptance.sqlite3')
        self.addCleanup(ledger.close)
        first = self.assess(ledger)
        self.assertEqual(first['preflight'], 'admitted', first)
        self.assertEqual(first['semantic'], 'accepted')
        self.assertEqual(len(self.engine.started), 1)
        session = self.engine.started[0]
        assignment = session['intent']['inputs']['input']['assignment']
        self.assertEqual(assignment['skills'], [])
        self.assertEqual(assignment['agent'], VALIDATOR_ROLE)
        self.assertIn('skill:lint-skill/SKILL.md', session['intent']['inputs']['input']['files'])
        again = self.assess(ledger)
        self.assertEqual(again['preflight'], 'admitted', again)
        self.assertEqual(len(self.engine.started), 1)
        self.assertTrue(again['reuse']['reused'])
        # The enclosing request is immutable. A changed original request cannot
        # reuse this scope or start another validator under its old evidence.
        before=len(self.engine.components)
        self.request['instructions'] += ' Preserve another exact constraint.'
        changed = self.assess(ledger)
        self.assertEqual(changed['preflight'], 'blocked', changed)
        self.assertEqual(changed['error']['path'], 'selected.scoped_evidence')
        self.assertEqual(len(self.engine.started), 1)
        self.assertEqual(len(self.engine.components), before)
        self.assertIsNone(self.transport._selected_proof)
        self.assert_no_target_effect()

    def test_lost_ack_is_lookup_only_and_foreign_configured_or_result_refuses(self):
        self.setup_transport()
        self.engine.lost = True
        first = self.assess()
        self.assertEqual(first['preflight'], 'waiting', first)
        self.assertEqual(len(self.engine.started), 1)
        self.engine.found = False
        missing = self.assess()
        self.assertEqual(missing['preflight'], 'waiting', missing)
        self.assertEqual(len(self.engine.started), 1)
        self.engine.found = True
        self.engine.lost = False
        recovered = self.assess()
        self.assertEqual(recovered['preflight'], 'admitted', recovered)
        self.assertEqual(len(self.engine.started), 1)
        self.assertTrue(self.engine.looked)
        self.setup_transport('foreign-configured')
        self.engine.mutate_configured = lambda result: result.update(selected_role='task')
        refused = self.assess()
        self.assertNotEqual(refused['preflight'], 'admitted', refused)
        self.assertEqual(self.engine.started, [])
        self.setup_transport('foreign-result')
        self.engine.mutate_result = lambda result: result['policy'].update(native_role='task')
        refused = self.assess()
        self.assertNotEqual(refused['preflight'], 'admitted', refused)
        self.assertEqual(len(self.engine.started), 1)
        self.assert_no_target_effect()

    def test_clarification_replay_wrong_answer_and_no_target_effect(self):
        self.setup_transport()
        self.engine.verdict.update(verdict='needs_clarification', uncertainties=[{'id': 'u1',
            'paths': ['invocation.skills[0]'], 'question': 'Is the exact selected skill intended?'}])
        pending = self.assess()
        self.assertEqual((pending['preflight'], pending['semantic']), ('waiting', 'needs_clarification'), pending)
        self.assertEqual(len(self.engine.started), 2)
        replay = self.assess()
        self.assertEqual((replay['preflight'], replay['semantic']), ('waiting', 'needs_clarification'), replay)
        self.assertEqual(len(self.engine.started), 2)
        [gate] = self.engine.gates.values()
        gate.update(state='accepted', answer={'answer_id': 'answer-1', 'evidence_id': 'foreign',
                    'value': {'action': 'confirm'}})
        rejected = self.assess()
        self.assertNotEqual(rejected['preflight'], 'admitted', rejected)
        self.assertEqual(len(self.engine.started), 2)
        gate['answer'] = {'answer_id': 'answer-2', 'evidence_id': gate['evidence_id'],
            'value': {'action': 'supplement', 'text': 'Only review the original change.'}}
        revised = self.assess()
        self.assertEqual(revised['preflight'], 'blocked', revised)
        self.assertIsNone(self.transport._selected_proof)
        self.assertEqual(len(self.engine.started), 2)
        self.assert_no_target_effect()

    def test_real_verdict_and_policy_checks_cannot_grant_target_authority(self):
        for verdict in ('rejected', 'blocked'):
            self.setup_transport('verdict-' + verdict)
            self.engine.verdict['verdict'] = verdict
            if verdict == 'rejected':
                self.engine.verdict['conflicts'] = [{'id': 'c1', 'paths': ['invocation.skills[0]'],
                    'detail': 'The exact selected skill conflicts with the requested review.'}]
            result = self.assess()
            self.assertEqual(result['preflight'], verdict, result)
            self.assertEqual(len(self.engine.started), 1)
            self.assert_no_target_effect()
        for field in ('grant', 'plan', 'role', 'attempt', 'authority'):
            self.setup_transport('result-' + field)
            def change(result, field=field):
                if field == 'grant': result['policy']['grant']['native_tools'] = ['Read']
                elif field == 'plan': result['plan_identity'] = '0' * 64
                elif field == 'role': result['selected_role'] = 'task'
                elif field == 'attempt': result['task_attempt_id'] = 'another-attempt'
                else: result['structured']['execution_authority'] = 'target'
            self.engine.mutate_result = change
            result = self.assess()
            self.assertNotEqual(result['preflight'], 'admitted', result)
            self.assertEqual(len(self.engine.started), 1)
            self.assert_no_target_effect()

    def test_removed_source_uses_exact_retained_assignment_and_missing_capture_refuses(self):
        self.setup_transport()
        result = self.structural()
        self.assertEqual(result['preflight'], 'semantic_required', result)
        task = semantic.assignment(result, result['admission']['request_id'], [], acceptance.plan(result, None))
        expected=validator_binding.validate_inputs(task,self.roots)
        shutil.rmtree(self.skills_root)
        # A complete original structural capture includes the validator's exact
        # readable bytes. Mutable sources are never consulted after capture.
        with patch.object(admission,'read_file',wraps=admission.read_file) as reads:
            observed=self.transport.validator_session(task)
        self.assertFalse(any(Path(call.args[0])==self.skills_root for call in reads.call_args_list))
        self.assertEqual(self.engine.started[0]['intent']['inputs'], expected)
        semantic.check_session(observed,task,set())
        self.assertEqual(len(self.engine.started),1)
        self.assert_no_target_effect()

    def test_missing_retained_skill_bytes_refuses_before_first_semantic_start(self):
        self.setup_transport()
        result=self.structural()
        task=semantic.assignment(result,result['admission']['request_id'],[],acceptance.plan(result,None))
        name=next(name for name in task['readable'] if name.startswith('skill:'))
        retained=self.transport._selected_record['readables'][name]['relative']
        path=self.transport.retained_root/retained
        path.chmod(0o600);path.unlink()
        # Keep the mutable source present: it cannot replace missing original
        # captured evidence or permit a fresh semantic attempt.
        self.assertTrue(self.skills_root.exists())
        with self.assertRaisesRegex(derived_package.SelectedCaptureMissing,'retained preparation bytes are missing'):
            self.transport.validator_session(task)
        self.assertEqual(self.engine.started,[])


class CodexSelected(SelectedChecks, GeneratedCase):
    host = 'codex'


class ClaudeSelected(SelectedChecks, GeneratedCase):
    host = 'claude'

class CanonicalCoordinates(Fixture):
    setup_transport = SelectedChecks.setup_transport
    arguments = SelectedChecks.arguments
    structural = SelectedChecks.structural
    assert_no_target_effect = SelectedChecks.assert_no_target_effect
    """Pure source staging; no GeneratedCase or engine/CLI generator startup."""
    def setUp(self):
        super().setUp()
        self.install = runtime_package.stage(self.base / 'canonical-source')
        self.engine = IdentityPort(self.install)
        identity = self.engine.package_identity(root=str(self.install))
        scope = {'version': 1, 'skill': 'dk-pr-fix', 'workspace': str(self.repo),
            'original_root': str(self.install), 'original_digest': identity['digest'],
            'host_digest': identity['host_digest'], 'request_id': 'original', 'request_digest': '3' * 64}
        self.transport = installed_sessions.EngineTransport({'skill': 'dk-pr-fix', 'scope': scope}, self.engine,
            roots=self.roots, install=self.install, retained_root=self.base / 'retained')
        self.prepared = local_preparation(self)

    def test_canonical_first_step_coordinates_bind_and_replay(self):
        # Actual892 seq17 admitted response, not a claim that this scripted port is genuine.
        # Native producer227: i+1; source SHA ef505d85cf4843417bc468419b3a78c3e110b58206a0e61403e089d3b2ee2d78.
        # Captured response canonical SHA d248c74cb43e705ab60391c8735443aa23c6af07a070547f8c602eb7f6c5c028; failure freeze d47caabd639f9f5e1681303409fd5389ee737a9893351fe067b57250553f11de.
        canonical = {
            'validation': 'workflows/assess-validate.yml/jobs/validate/steps/1',
            'clarification': 'workflows/assess-clarify.yml/jobs/clarify/steps/1'}
        def coordinate(report, purpose):
            return report['occurrences'][0] if purpose == 'validation' else report['boundaries'][0]
        captured = []
        def producer_shape(report, session):
            item = coordinate(report, session['purpose'])
            item['coordinate'] = canonical[session['purpose']]
            captured.append({'purpose': session['purpose'], 'coordinate': item['coordinate'],
                'selected_role': report['selected_role'], 'bound': report['bound'],
                'controls': copy.deepcopy(item.get('effective_controls'))})
        self.setup_transport('canonical')
        self.engine.mutate_pure = producer_shape
        original_inspect = self.transport._inspect_semantic
        failures = []
        def observed_inspect(session, scope):
            try:
                return original_inspect(session, scope)
            except BaseException as error:
                failures.append({'purpose': session['purpose'], 'type': type(error).__name__, 'message': str(error)})
                raise
        with patch.object(self.transport, '_inspect_semantic', side_effect=observed_inspect):
            result = self.structural()
        print(json.dumps({'kind': 'selected-canonical-coordinate-original-inspector',
            'reports': captured, 'exceptions': failures}, sort_keys=True), flush=True)
        self.assertEqual(failures, [], failures)
        self.assertEqual(result['preflight'], 'semantic_required', result)
        self.assertEqual(result['structural'], 'accepted')
        self.assertEqual(len(self.engine.pures), 2)
        key = self.transport._selected_record['key']
        original_bindings = copy.deepcopy((self.transport._validator_binding, self.transport._question_binding))
        observed = (len(self.engine.components), len(self.engine.pures), len(self.engine.started), len(self.engine.configured))
        # load alone does not validate pure reports: this calls real load + structure + both pure_binding guards.
        self.assertEqual(self.transport._restore_selected(key), result)
        self.assertEqual((self.transport._validator_binding, self.transport._question_binding), original_bindings)
        self.assertEqual((len(self.engine.components), len(self.engine.pures), len(self.engine.started),
                          len(self.engine.configured)), observed)
        self.assertEqual(self.engine.started, [])
        self.assertEqual(self.engine.configured, [])
        self.assert_no_target_effect()
        sessions = {item['purpose']: copy.deepcopy(item) for item in self.engine.pures}
        structural = self.transport._selected_record['structural']
        reports = {'validation': structural['validator_probe_report'],
                   'clarification': structural['question_probe_report']}
        alterations = [
            ('validation', 'zero', canonical['validation'][:-1] + '0'),
            ('validation', 'foreign-workflow', 'workflows/foreign.yml/jobs/validate/steps/1'),
            ('validation', 'foreign-job', 'workflows/assess-validate.yml/jobs/foreign/steps/1'),
            ('validation', 'reordered', canonical['validation'][:-1] + '2'),
            ('validation', 'ceiling', 9),
            ('clarification', 'zero', canonical['clarification'][:-1] + '0'),
            ('clarification', 'foreign-workflow', 'workflows/foreign.yml/jobs/clarify/steps/1'),
            ('clarification', 'foreign-job', 'workflows/assess-clarify.yml/jobs/foreign/steps/1'),
            ('clarification', 'reordered', canonical['clarification'][:-1] + '2')]
        def injure(report, purpose, field, value):
            if field == 'ceiling': report['occurrences'][0]['effective_controls']['turn_ceiling'] = value
            else: coordinate(report, purpose)['coordinate'] = value
        for purpose, field, value in alterations:
            with self.subTest(channel='retained', purpose=purpose, field=field):
                bad = copy.deepcopy(reports[purpose]); injure(bad, purpose, field, value)
                message = 'validator coordinates differ' if purpose == 'validation' else 'question coordinates differ'
                with self.assertRaisesRegex(admission.AdmissionError, message):
                    self.transport._checked_pure(sessions[purpose], bad)
                self.assertEqual(self.engine.started, [])
                self.assertEqual(self.engine.configured, [])
        for number, (purpose, field, value) in enumerate(alterations):
            with self.subTest(channel='fresh', purpose=purpose, field=field):
                self.setup_transport('refused-' + str(number))
                def altered(report, session):
                    producer_shape(report, session)
                    if session['purpose'] == purpose: injure(report, purpose, field, value)
                self.engine.mutate_pure = altered
                with patch.object(admission, '_finish', wraps=admission._finish) as finish:
                    refused = self.structural()
                self.assertEqual(refused['preflight'], 'blocked', refused)
                self.assertEqual(refused['error']['path'], 'selected.scoped_evidence')
                finish.assert_not_called()
                self.assertEqual(len(self.engine.pures), 1 if purpose == 'validation' else 2)
                self.assertEqual(self.engine.started, [])
                self.assertEqual(self.engine.configured, [])
                self.assert_no_target_effect()
