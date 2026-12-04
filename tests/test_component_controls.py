"""Baseline component receipts stay separate from admission and execution."""
import copy
import hashlib
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests.test_admission import Fixture
from tests.test_installed_plans import report as legacy_report

from cf_workflows import admission, component_controls as controls, dk_pr_fix, installed_admission, installed_plans


def evidence(component, config, definition):
    scope = component['intent']['scope']
    domain = 'native-occurrence-reuse-v1'
    workspace = controls.digest(scope['workspace'], domain)
    return {'version': 1, 'kind': 'dispatcher-component-controls-v1', 'identity': 'a' * 64,
        'status': 'controls_admitted', 'execution_authority': 'none', 'task_payload': 'not_validated',
        'provenance': {'caller_digest': 'b' * 64, 'original_package_digest': scope['original_digest'],
            'derived_package_digest': component['intent']['derived_digest'], 'host_digest': scope['host_digest'],
            'request_digest': scope['request_digest'], 'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
            'component': controls.COMPONENT, 'coordinate': controls.COORDINATE,
            **{key: component[key] for key in ('original_component_file_sha256', 'derived_component_file_sha256')},
            'original_closure_digest': 'c' * 64, 'derived_closure_digest': 'd' * 64, 'catalog_digest': 'e' * 64,
            'config_sha256': hashlib.sha256(config).hexdigest(), 'sources_digest': 'f' * 64,
            'inputs_digest': controls.digest(component['inputs'], 'dispatcher-component-controls-v1')},
        'definition_sha256': hashlib.sha256(definition).hexdigest(), 'definition_digest': '1' * 64,
        'output_digest': '2' * 64, 'selected_role': 'selected', 'selected_runtime': 'codex-app-server@0.172.0',
        'effective_controls': {'model': 'configured', 'effort': '', 'native_tools': [], 'broker_grants': [],
            'turns': 8, 'turn_ceiling': 8, 'formatting_tool': True},
        'scoped': {'version': 1, 'status': 'admitted', 'runtime_identity': '3' * 64,
            'workspace_identity': workspace, 'skill_status': 'none',
            'identity': controls.digest(['3' * 64, workspace, 'none', ''], domain)}}


class ComponentControls(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='component controls ')
        self.addCleanup(temporary.cleanup)
        self.repository = Path(temporary.name)
        self.config = b'agent-runtime: selected\n'
        (self.repository / 'agents.yml').write_bytes(self.config)
        self.definition = (dk_pr_fix.INSTALL / 'workflows/agents/leaf.yaml').read_bytes()
        self.identity = {'digest': '4' * 64}
        self.calls = []
        self.mutate = lambda report: None
        self.transport = SimpleNamespace(install=dk_pr_fix.INSTALL, roots={'repository': self.repository},
            context={'scope': {'original_digest': '5' * 64, 'host_digest': '6' * 64,
                              'request_digest': '7' * 64, 'workspace': str(self.repository)}})
        def inspect(*, component):
            self.calls.append(copy.deepcopy(component))
            result = evidence(component, self.config, self.definition)
            self.mutate(result)
            return result
        self.transport.engine = SimpleNamespace(inspect_component_controls_v1=inspect,
                                                package_identity=lambda **kw: self.identity)

    def inspect(self):
        return controls.inspect(self.transport, root=dk_pr_fix.INSTALL, identity=self.identity,
                                inputs={'turns': 8, 'request': 'requests/' + '8' * 64 + '.json'},
                                selected_role='selected', config=self.config)

    def test_fixed_capture_queries_once_without_fabricating_task_payload(self):
        result = self.inspect()
        self.assertEqual(result['status'], 'inspected')
        self.assertEqual(len(self.calls), 1)
        component = self.calls[0]
        self.assertEqual(component['inputs'], {'mode': 'initial', 'definition': 'leaf', 'turns': 8})
        self.assertEqual((component['component'], component['job'], component['step']), (controls.COMPONENT, 'initial', 1))
        self.assertEqual(component['original_component_file_sha256'], hashlib.sha256(
            (dk_pr_fix.INSTALL / controls.COMPONENT).read_bytes()).hexdigest())
        self.assertEqual(result['evidence']['definition_sha256'], hashlib.sha256(self.definition).hexdigest())

    def test_malformed_or_other_proof_domains_cannot_become_controls(self):
        cases = [('version', True), ('kind', 'dispatcher-plan-pure-v1'), ('execution_authority', 'start'),
                 ('task_payload', 'validated'), ('identity', ''), ('extra', 'unexpected')]
        for key, value in cases:
            with self.subTest(key=key):
                self.mutate = lambda report, k=key, v=value: report.update({k: v})
                self.assertEqual(self.inspect()['status'], 'unsupported')
        self.mutate = lambda report: report.pop('scoped')
        self.assertEqual(self.inspect()['status'], 'unsupported')

    def test_omitted_or_empty_baseline_fields_are_valid(self):
        self.assertEqual(self.inspect()['status'], 'inspected')
        for scoped, key in ((False, 'reason'), (True, 'reason'), (True, 'skill_identity')):
            with self.subTest(scoped=scoped, key=key):
                self.mutate = lambda report, s=scoped, k=key: (report['scoped'] if s else report).update({k: ''})
                result = self.inspect()
                self.assertEqual(result['status'], 'inspected')
                checked = result['evidence']['scoped'] if scoped else result['evidence']
                self.assertEqual(checked[key], '')

    def test_present_baseline_fields_reject_nonempty_or_nonstring_values(self):
        for scoped, key, reason in ((False, 'reason', 'component_domain_invalid'),
                                   (True, 'reason', 'component_scoped_not_admitted'),
                                   (True, 'skill_identity', 'component_baseline_only')):
            for value in (False, 0, None, [], {}, True, 1, 'unsupported'):
                with self.subTest(scoped=scoped, key=key, value=value):
                    self.mutate = lambda report, s=scoped, k=key, v=value: (report['scoped'] if s else report).update({k: v})
                    self.assertEqual(self.inspect(), {'status': 'unsupported', 'reason': reason})

    def test_foreign_captured_provenance_and_definition_reject(self):
        fields = ('original_package_digest', 'derived_package_digest', 'host_digest', 'request_digest',
                  'workspace_digest', 'component', 'coordinate', 'original_component_file_sha256',
                  'derived_component_file_sha256', 'config_sha256', 'inputs_digest')
        for field in fields:
            with self.subTest(field=field):
                self.mutate = lambda report, key=field: report['provenance'].update({key: '9' * 64})
                self.assertEqual(self.inspect()['reason'], 'component_provenance_changed')
        for field in ('definition_sha256', 'selected_role', 'selected_runtime'):
            with self.subTest(field=field):
                self.mutate = lambda report, key=field: report.update({key: '9' * 64})
                self.assertEqual(self.inspect()['reason'], 'component_selection_changed')

    def test_unsupported_selected_skills_and_changed_scoped_controls_reject(self):
        for status in ('pending', 'inactive', 'unsupported'):
            with self.subTest(status=status):
                self.mutate = lambda report, value=status: report.update(status=value)
                self.assertEqual(self.inspect()['reason'], 'component_not_admitted')
        for scoped in ({'skill_status': 'admitted', 'skill_identity': 'a' * 64}, {'version': True},
                       {'workspace_identity': 'b' * 64}, {'identity': 'c' * 64}):
            with self.subTest(scoped=scoped):
                self.mutate = lambda report, value=scoped: report['scoped'].update(value)
                self.assertEqual(self.inspect()['status'], 'unsupported')
        for value in (True, 7):
            self.mutate = lambda report, turns=value: report['effective_controls'].update(turns=turns)
            self.assertEqual(self.inspect()['reason'], 'component_controls_unsupported')

    def test_changed_capture_or_engine_failure_returns_only_bounded_diagnostic(self):
        self.transport.engine.package_identity = lambda **kw: {'digest': '9' * 64}
        self.assertEqual(self.inspect(), {'status': 'unsupported', 'reason': 'component_capture_changed'})
        def failed(**kw):
            raise RuntimeError('PRIVATE source and credential detail')
        self.transport.engine.inspect_component_controls_v1 = failed
        self.assertEqual(self.inspect(), {'status': 'unsupported', 'reason': 'component_inspection_failed'})

    def test_ingress_option_is_typed_and_limited_to_feedback_read_inspection(self):
        for skill, phase, value in (('dk-pr-fix', 'inspect', True), ('dk-pr-feedback-read', 'admit', True),
                                    ('dk-pr-feedback-read', 'inspect', 1)):
            with self.subTest(skill=skill, phase=phase, value=value):
                context = {'skill': skill, 'scope': {'skill': skill}, 'request': {'inputs': {
                    'schema_version': 1, 'kind': 'cf-workflows-admission', 'request': {}, 'deployment': {},
                    'configuration': None, 'phase': phase, 'component_controls': value}}}
                with self.assertRaises(admission.AdmissionError) as raised:
                    installed_admission.dispatch(context, object(), retained_root=self.repository / 'retained')
                self.assertEqual(raised.exception.path, 'inputs.component_controls')


class Consumer(Fixture):
    def test_opt_in_result_is_separate_and_unsupported_preserves_legacy_plan(self):
        self.deployment['agents'] = {'selected': {'provider': admission.CODEX_PROVIDER, 'sandbox': 'workspace-write'}}
        (self.repo / 'agents.yml').write_text('agent-runtime: selected\n')
        scope = {'version': 1, 'skill': 'dk-pr-feedback-read', 'request_id': 'outer', 'workspace': str(self.repo),
                 'original_root': str(dk_pr_fix.INSTALL), 'original_digest': '1' * 64,
                 'host_digest': '1' * 64, 'request_digest': '1' * 64}
        identity = {'digest': '1' * 64, 'engine_version': '0.2.14', 'version': '0.1.1'}
        def pure(*, session):
            workflow = 'workflows/feedback-read.yml'
            return legacy_report(config_sha256=hashlib.sha256((self.repo / 'agents.yml').read_bytes()).hexdigest(),
                workspace_digest=hashlib.sha256(str(self.repo).encode()).hexdigest(),
                inputs_digest=installed_plans.inputs_digest(session['intent']['inputs']),
                boundaries=[{'coordinate': workflow + '/feedback', 'kind': 'orchestration',
                             'identity': '2' * 64, 'status': 'pending_execution_admission'}],
                occurrences=[{'coordinate': workflow + '/feedback/task', 'status': 'pending',
                              'role_identity': '3' * 64, 'reason': 'unresolved_occurrence_inputs'}])
        engine = SimpleNamespace(inspect_plan_pure_v1=pure, package_identity=lambda **kw: identity)
        defaults = {'tasks': ['read-feedback'], 'finalizers': [], 'reviewers': []}
        outcomes = []
        with patch.object(installed_plans.derived_package, 'stage', return_value=(str(dk_pr_fix.INSTALL), identity)), \
             patch.object(controls, 'inspect', return_value={'status': 'unsupported', 'reason': 'component_not_admitted'}) as query:
            for enabled in (False, True):
                transport = installed_plans.ProspectiveTransport({'version': 1, 'skill': scope['skill'], 'scope': scope, 'request': {'inputs': {}}},
                    engine, roots=self.roots, install=dk_pr_fix.INSTALL, retained_root=self.base / 'capture',
                    inspect_only=True, component_controls=enabled, read_asset=lambda name: admission.bootstrap_bytes())
                result = transport.structural_admission(request=self.request, configuration=None, invocation=None,
                    deployment=self.deployment, roles=self.roles, roots=self.roots, defaults=defaults)
                self.assertEqual(result['preflight'], 'inspected', result)
                outcomes.append(result)
            query.assert_called_once()
        self.assertNotIn('component_controls', outcomes[0])
        self.assertEqual(outcomes[1]['component_controls'], {'status': 'unsupported', 'reason': 'component_not_admitted'})
        self.assertEqual(outcomes[0], {key: value for key, value in outcomes[1].items() if key != 'component_controls'})
