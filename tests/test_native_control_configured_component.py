"""Opt-in actual configured inspector; no helper socket, container or provider.

CF_PLAN_ENGINE is the separately built immutable component-probe artifact from
scripts/build_native_control_probe.py; its immutable bytes carry the fixture hash.
"""
import base64
import copy
import hashlib
import importlib
import json
import os
from pathlib import Path
import subprocess
import unittest

from cf_workflows import admission, dk_pr_fix
from scripts.build_native_control_probe import ENGINE_COMMIT, ENGINE_SOURCE_FINGERPRINT, FIXTURE
from test_native_control_delivery import DeliveryFixture

CONFIG = b'''agent-runtime: coder
agents:
  coder:
    provider: codex-app-server
    model: gpt-5.4
    authentication: {mode: native, credential-file: /fixture-unopened/codex-auth.json}
'''


class ConfiguredControls(DeliveryFixture):
    def setUp(self):
        selected = os.environ.get('CF_PLAN_ENGINE')
        if not selected:
            self.skipTest('requires the explicit configured-control component probe')
        super().setUp()
        self.probe = Path(selected)


    def fixture(self, agents):
        staged, app, controls, initial, core, plan, result, ledger = self.compiled(agents)
        prepared = self.record(agents)
        self.assertEqual(prepared['prepared_digest'], staged['manifest']['prepared_digest'])
        root = Path(staged['root'])
        sources = [{'classification': 'nonsecret', 'input': {
            'Path': path.relative_to(root).as_posix(), 'Mode': path.stat().st_mode & 0o777,
            'Data': base64.b64encode(path.read_bytes()).decode()}}
            for path in sorted(root.rglob('*')) if path.is_file()]
        sources.append({'classification': 'nonsecret', 'input': {'Path': 'workspace-agents.yml',
            'Mode': 0o644, 'Data': base64.b64encode(CONFIG).decode()}})
        request = {'schema_version': 1, 'config': 'workspace-agents.yml',
            'workspace_classification': 'nonsecret', 'workspace': '/virtual-workspace',
            'workflow': 'workflows/main.yml', 'sources': sources, 'inputs_classification': 'nonsecret',
            'inputs': dk_pr_fix.prepared_projection(prepared['prepared'])['inputs'], 'native_role': 'coder',
            'envelope': {'version': 1, 'secret_refs': {'github_token': 'FIXTURE_GITHUB_TOKEN_REFERENCE'}}}
        return staged, app, controls, core, plan, result, ledger, request

    def inspect(self, request, component, injury='', *, selected=False):
        raw = json.dumps({'request': request, 'component': component, 'injury': injury,
                          'selected': selected}, ensure_ascii=False).encode()
        self.assertLess(len(raw), 64 << 20)
        process = subprocess.run([str(self.probe)], input=raw, capture_output=True, timeout=15)
        self.assertEqual(process.returncode, 0, process.stderr.decode())
        response = json.loads(process.stdout)
        self.assertEqual(response['fixture_sha256'], hashlib.sha256(FIXTURE.read_bytes()).hexdigest())
        for report in ('cold', 'plan'):
            self.assertEqual(response[report]['engine_identity'], 'verified_from_build_metadata')
            self.assertEqual(response[report]['build']['commit'], ENGINE_COMMIT)
            self.assertEqual(response[report]['build']['source_fingerprint'], ENGINE_SOURCE_FINGERPRINT)
            self.assertEqual(response[report]['build']['dirty'], 'false')
            self.assertEqual(response[report]['execution_authority'], 'none')
            self.assertEqual(response[report]['live_conformance'], 'not_checked')
        return response

    def test_actual_model_effort_occurrences_and_ordinary_sibling_remain_distinct(self):
        agents = [{'model': 'gpt-5.4-mini', 'reasoning_effort': 'low'},
                  {'model': 'gpt-5.4', 'reasoning_effort': 'high'}, {'reasoning_effort': 'medium'}, None]
        staged, app, controls, core, plan, result, ledger, request = self.fixture(agents)
        tasks = [task for task in plan['tasks'] if task['kind'] == 'review']
        for task, requested in zip(tasks, agents):
            assignment, inputs, call = self.delivery(app, core, plan, result, ledger, task)
            if requested is None:
                native, coordinate = call, {'workflow': 'workflows/native.yml', 'job': 'initial', 'step': 1}
            else:
                projected = controls.project_call(plan, task, assignment, call, original_inputs=inputs)
                native, coordinate = projected['delivery_call'], projected['prospective_component']
            component = {**coordinate, 'Classification': 'nonsecret', 'Inputs': native}
            response = self.inspect(request, component)
            actual = response['controls']
            self.assertEqual(actual['status'], 'controls_admitted', response)
            expected = requested or {}
            self.assertEqual(actual['effective_controls']['model'], expected.get('model', 'gpt-5.4'))
            self.assertEqual(actual['effective_controls']['effort'], expected.get('reasoning_effort', 'high'))
            self.assertEqual(actual['effective_controls']['turns'], plan['turns'])
            self.assertEqual(actual['scoped']['skill_status'], 'none')
            self.assertEqual(actual['scoped']['status'], 'admitted')
            self.assertTrue(actual['scoped']['identity'])
            definition = (Path(staged['root']) / ('workflows/agents/' + native['definition'] + '.yaml')).read_bytes()
            self.assertEqual(actual['definition_sha256'], hashlib.sha256(definition).hexdigest())
            if requested is not None:
                reader = importlib.import_module(controls.__package__ + '.controlled_runtime')
                contract = json.loads((Path(staged['root']) / 'workflows/helpers/prfix/native_control_contract.json').read_bytes())
                reader._controls(actual, definition, contract, native, projected['requested_model'], {})
            # Querying another occurrence with this task input keeps its genuine
            # original guard inactive; no sibling can borrow a selected branch.
            if requested is not None and coordinate['job'] != 'initial':
                other = next(row['job'] for row in staged['manifest']['components']
                             if row['job'] != coordinate['job'] and row['job'] != 'initial')
                inactive = self.inspect(request, {**component, 'job': other})
                self.assertEqual(inactive['controls']['status'], 'inactive')
        self.assertEqual(ledger.db.execute('SELECT count(*) FROM claims').fetchone()[0], 0)
        self.assertEqual(ledger.db.execute('SELECT count(*) FROM accepted_reports').fetchone()[0], 0)

    def test_actual_configured_owner_record_classification_and_cancellation_refuse(self):
        staged, app, controls, core, plan, result, ledger, request = self.fixture([
            {'model': 'gpt-5.4-mini', 'reasoning_effort': 'low'}])
        task = next(task for task in plan['tasks'] if task['kind'] == 'review')
        assignment, inputs, call = self.delivery(app, core, plan, result, ledger, task)
        projected = controls.project_call(plan, task, assignment, call, original_inputs=inputs)
        component = {**projected['prospective_component'], 'Classification': 'nonsecret',
                     'Inputs': projected['delivery_call']}
        for injury in ('engine', 'record', 'classification', 'canceled'):
            response = self.inspect(request, component, injury)
            self.assertIn('controls_error', response, (injury, response))
            self.assertNotIn('controls', response)
