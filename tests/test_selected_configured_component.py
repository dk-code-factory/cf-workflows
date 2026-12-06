"""Actual configured selected inspector with original CF source and compiler.

Semantic assessment and remote snapshot are scripted. No helper socket,
provider turn, child execution, continuation or recovery is qualified here.
"""
import base64
import copy
import hashlib
import importlib
import json
import os
from pathlib import Path
import shutil
from unittest.mock import patch

from cf_workflows import admission, dk_pr_fix
from test_admission import Fixture
from test_dk_pr_fix import git
from test_native_control_delivery import DeliveryFixture
import test_native_control_configured_component as component_fixture
import test_skill_installation as skill_fixture

CLAUDE_CONFIG = b'''agent-runtime: coder
agents:
  coder:
    provider: claude-sdk
    bridge: fixture-bridge/bridge.mjs
    model: claude-sonnet-4-6
    tools: [Read]
    execution: {mode: local}
    authentication: {mode: native, credential-env: FIXTURE_TOKEN_REFERENCE}
'''


class SelectedConfigured(Fixture):
    prepared = skill_fixture.Specialization.prepared
    helpers = DeliveryFixture.helpers
    delivery = DeliveryFixture.delivery
    inspect = component_fixture.ConfiguredControls.inspect

    def setUp(self):
        selected = os.environ.get('CF_PLAN_ENGINE')
        if not selected:
            self.skipTest('requires the explicit configured-control component probe')
        super().setUp()
        self.probe = Path(selected)
        self.install = self.base / 'installed source'
        shutil.copytree(dk_pr_fix.INSTALL, self.install)
        self.home = self.base / 'state home'
        for args in (('config', 'user.email', 'fixture@example.invalid'), ('config', 'user.name', 'Fixture'),
                     ('config', 'commit.gpgsign', 'false'), ('add', '.'), ('commit', '-q', '-m', 'Guidance')):
            git(self.repo, *args)

    def fixture(self, *, provider='codex-app-server', children=None):
        model = 'gpt-5.4' if provider == 'codex-app-server' else 'claude-sonnet-4-6'
        prepared = self.prepared(model=model, provider=provider, children=children)
        self.assertEqual(prepared['preflight'], 'admitted', prepared)
        dk_pr_fix.stage_request(prepared)
        root = Path(prepared['installation']['root'])
        compiler, app, controls, capture = self.helpers(root)
        core = importlib.import_module(controls.__package__ + '.core')
        values = copy.deepcopy(prepared['inputs']); values.pop('request')
        values = {key: value for key, value in values.items() if not key.startswith('supplied_') or key == 'supplied_bindings'}
        state = self.base / 'compiler-state'
        state.mkdir()
        env = patch.dict(os.environ, CF_WORKFLOWS_STATE=str(state)); env.start(); self.addCleanup(env.stop)
        snapshot = {'head': git(self.repo, 'rev-parse', 'HEAD'),
                    'local_tree': git(self.repo, 'rev-parse', 'HEAD^{tree}'), 'paths': ['AGENTS.md']}
        with patch.object(capture, 'capture', return_value=copy.deepcopy(snapshot)):
            result = compiler.prepare(self.repo, prepared['state']['request_document'], values, 'f' * 64, object())
        plan = core.read_artifact(self.repo, result['plan'])
        ledger = core.Ledger(self.repo, plan['logical_run'], plan['pr']['url']); self.addCleanup(ledger.close)
        sources = [{'classification': 'nonsecret', 'input': {'Path': path.relative_to(root).as_posix(),
            'Mode': path.stat().st_mode & 0o777, 'Data': base64.b64encode(path.read_bytes()).decode()}}
            for path in sorted(root.rglob('*')) if path.is_file()]
        workspace_sources = {'workspace-agents.yml': component_fixture.CONFIG}
        if provider == 'claude-sdk':
            workspace_sources = {'workspace-agents.yml': CLAUDE_CONFIG,
                'fixture-bridge/bridge.mjs': b'// captured component fixture; never executed\n',
                'fixture-bridge/node_modules/@anthropic-ai/claude-agent-sdk/package.json': b'{"version":"0.3.332"}'}
        sources.extend({'classification': 'nonsecret', 'input': {'Path': name, 'Mode': 0o644,
            'Data': base64.b64encode(raw).decode()}} for name, raw in workspace_sources.items())
        selected_inputs = {key: value for key, value in prepared['inputs'].items()
                           if key.startswith('supplied_') and key != 'supplied_bindings'}
        request = {'schema_version': 1, 'config': 'workspace-agents.yml',
            'workspace_classification': 'nonsecret', 'workspace': '/virtual-workspace',
            'workflow': 'workflows/main.yml', 'sources': sources, 'inputs_classification': 'nonsecret',
            'inputs': prepared['inputs'], 'native_role': 'coder',
            'skills': [{'input': name, 'prefix': 'skill-inputs/' + name} for name in selected_inputs],
            'envelope': {'version': 1, 'secret_refs': {'github_token': 'FIXTURE_GITHUB_TOKEN_REFERENCE'}}}
        return prepared, root, app, controls, core, plan, result, ledger, selected_inputs, request

    def test_genuine_selected_call_and_unselected_sibling_use_distinct_configured_inspectors(self):
        prepared, root, app, controls, core, plan, result, ledger, selected_inputs, request = self.fixture()
        tasks = [task for task in plan['tasks'] if task['kind'] == 'review']
        selected_task = next(task for task in tasks if 'supplied_skill' in task)
        sibling = next(task for task in tasks if 'supplied_skill' not in task)
        for task, selected in ((selected_task, True), (sibling, False)):
            assignment, inputs, native = self.delivery(app, core, plan, result, ledger, task)
            controls._associate_call(plan, task, assignment, native, inputs)
            native.update(copy.deepcopy(selected_inputs))
            native['supplied_bindings'] = copy.deepcopy(prepared['inputs']['supplied_bindings'])
            job = 'initial_' + admission.digest(task['id'])[:20] if selected else 'initial'
            component = {'workflow': 'workflows/native.yml', 'job': job, 'step': 1,
                         'Classification': 'nonsecret', 'Inputs': native}
            response = self.inspect(request, component, selected=selected)
            actual = response['controls']
            self.assertEqual(actual['status'], 'controls_admitted', response)
            self.assertEqual(actual['scoped']['skill_status'], 'admitted' if selected else 'none')
            if selected:
                skill = actual['selected_skill']
                self.assertEqual(skill['profile'], admission.CODEX_SKILL_PROFILE)
                self.assertTrue(skill['continuation_requires_evidence'])
                self.assertEqual(skill['resources'], ['refs/rules.md'])
                self.assertEqual(set(skill), {'identity', 'binding_ref', 'profile', 'arguments_digest',
                    'children_digest', 'resources', 'effective_parent_tools', 'resolved_effort',
                    'continuation_requires_evidence'})
                self.assertRegex(skill['identity'], r'^[0-9a-f]{64}$')
                self.assertEqual(skill['arguments_digest'], hashlib.sha256(b'native-plan-structural-v2\0""').hexdigest())
                self.assertRegex(skill['children_digest'], r'^[0-9a-f]{64}$')
                self.assertTrue(actual['scoped']['skill_identity'])
                self.assertIn('baseline_error', response)
                self.assertNotIn('baseline_controls', response)
                self.assertEqual(actual['effective_controls']['model'], 'gpt-5.4')
                self.assertEqual(actual['effective_controls']['effort'], '')
            else:
                self.assertNotIn('selected_skill', actual)
                refused = self.inspect(request, component, selected=True)
                self.assertIn('controls_error', refused)
            native_doc = json.loads((root / 'workflows/native.yml').read_bytes())
            definition_path = native_doc['jobs'][job]['steps'][0]['with']['agent']['definitions'][task['definition']]
            self.assertEqual(actual['definition_sha256'], hashlib.sha256((root / 'workflows' / definition_path).read_bytes()).hexdigest())
        self.assertEqual(ledger.db.execute('SELECT count(*) FROM claims').fetchone()[0], 0)

    def test_selected_source_remapping_and_configured_owner_injuries_refuse(self):
        prepared, root, app, controls, core, plan, result, ledger, selected_inputs, request = self.fixture()
        task = next(task for task in plan['tasks'] if 'supplied_skill' in task)
        assignment, inputs, native = self.delivery(app, core, plan, result, ledger, task)
        controls._associate_call(plan, task, assignment, native, inputs)
        native.update(copy.deepcopy(selected_inputs))
        native['supplied_bindings'] = copy.deepcopy(prepared['inputs']['supplied_bindings'])
        component = {'workflow': 'workflows/native.yml', 'job': 'initial_' + admission.digest(task['id'])[:20],
                     'step': 1, 'Classification': 'nonsecret', 'Inputs': native}
        for injury in ('engine', 'record', 'classification', 'canceled', 'directory', 'missing'):
            query = copy.deepcopy(component)
            name = next(iter(selected_inputs))
            if injury == 'directory': query['Inputs'][name] = {'directory': '/foreign/supplied-skill'}
            if injury == 'missing': query['Inputs'].pop(name)
            response = self.inspect(request, query, injury if injury not in ('directory', 'missing') else '', selected=True)
            self.assertIn('controls_error', response, (injury, response))
            self.assertNotIn('controls', response)

    def test_claude_declared_read_child_controls_and_independent_verifier_are_configured(self):
        child = {'name': 'review', 'prompt': 'Inspect rules.', 'description': 'Inspect rules',
                 'resources': ['refs/rules.md']}
        prepared, root, app, controls, core, plan, result, ledger, selected_inputs, request = self.fixture(
            provider='claude-sdk', children=[child])
        task = next(task for task in plan['tasks'] if 'supplied_skill' in task)
        assignment, inputs, native = self.delivery(app, core, plan, result, ledger, task)
        controls._associate_call(plan, task, assignment, native, inputs)
        native.update(copy.deepcopy(selected_inputs))
        native['supplied_bindings'] = copy.deepcopy(prepared['inputs']['supplied_bindings'])
        component = {'workflow': 'workflows/native.yml', 'job': 'initial_' + admission.digest(task['id'])[:20],
                     'step': 1, 'Classification': 'nonsecret', 'Inputs': native}
        response = self.inspect(request, component, selected=True)
        actual = response['controls']; skill = actual['selected_skill']
        self.assertEqual(actual['status'], 'controls_admitted', response)
        self.assertEqual(skill['profile'], admission.CLAUDE_CHILD_PROFILE)
        self.assertEqual(skill['effective_parent_tools'], ['Read'])
        self.assertEqual(skill['resolved_effort'], 'high')
        self.assertNotEqual(skill['children_digest'], hashlib.sha256(b'native-plan-structural-v2\0null').hexdigest())
        self.assertIn('baseline_error', response)
        verifier = next(task for task in plan['tasks'] if task['id'] == 'finding_verification')
        self.assertNotIn('supplied_skill', verifier)
        assignment, inputs, native = self.delivery(app, core, plan, result, ledger, verifier)
        controls._associate_call(plan, verifier, assignment, native, inputs)
        native.update(copy.deepcopy(selected_inputs))
        native['supplied_bindings'] = copy.deepcopy(prepared['inputs']['supplied_bindings'])
        component.update(job='initial', Inputs=native)
        actual = self.inspect(request, component)['controls']
        self.assertEqual(actual['status'], 'controls_admitted')
        self.assertEqual(actual['scoped']['skill_status'], 'none')
        self.assertNotIn('selected_skill', actual)
        self.assertEqual(actual['effective_controls']['effort'], 'high')
        self.assertEqual(actual['effective_controls']['effort_profile'],
                         'claude-sdk@0.3.332/cli-2.1.332/sonnet46-native-high-v1')
        reader = importlib.import_module(controls.__package__ + '.controlled_runtime')
        native_doc = json.loads((root / 'workflows/native.yml').read_bytes())
        raw = (root / 'workflows/agents/verifier.yaml').read_bytes()
        contract = {'output_contract': native_doc['schemas']['task-report']}
        reader._controls(actual, raw, contract, native, None, {})
        for injury in ('missing-profile', 'runtime', 'model'):
            changed = copy.deepcopy(actual)
            if injury == 'missing-profile': changed['effective_controls'].pop('effort_profile')
            elif injury == 'runtime': changed['selected_runtime'] = 'codex-app-server@0.172.0'
            else: changed['effective_controls']['model'] = 'foreign'
            with self.subTest(injury=injury), self.assertRaises(reader.rc.RuntimeUnavailable):
                reader._controls(changed, raw, contract, native, None, {})
        self.assertEqual(ledger.db.execute('SELECT count(*) FROM claims').fetchone()[0], 0)
