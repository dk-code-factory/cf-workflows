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
