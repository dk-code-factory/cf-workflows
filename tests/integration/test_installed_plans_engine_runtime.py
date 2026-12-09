"""Tests that require the real agent-workflow engine."""
from test_installed_plans_engine import *
import hashlib
import json
import os
from pathlib import Path
import sys
import unittest
import test_installed_dispatch_engine_runtime as harness
from cf_workflows import admission, dk_pr_fix
from cf_workflows.installed_plans import PUBLIC_WORKFLOWS, inputs_digest
import test_installed_plans_engine as _offline

@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE'), 'set CF_PLAN_ENGINE to the recorded pinned CLI')
class InstalledProspectivePlans(unittest.TestCase):
    close_server = harness.InstalledDispatcherEngine.close_server
    installed = harness.InstalledDispatcherEngine.installed

    def setUp(self):
        harness.InstalledDispatcherEngine.setUp(self)
        self.dispatch_count = 0

    def dispatch(self, *arguments, **keywords):
        self.dispatch_count += 1
        return harness.InstalledDispatcherEngine.dispatch(self, *arguments, **keywords)

    def workspace(self, host):
        workspace = self.base / ('public graph repository ' + host)
        workspace.mkdir()
        (workspace / 'agents.yml').write_text('agent-runtime: selected\nagents:\n  selected:\n'
            '    provider: codex-app-server\n    sandbox: workspace-write\n'
            '    model: configured-codex\n    command: ' + json.dumps(str(self.tools / 'probe')) + '\n'
            '    authentication: {mode: native, credential-env: INSTALLED_FIXTURE_TOKEN}\n')
        return workspace

    def request(self):
        return {'inputs': {'schema_version': 1, 'kind': 'cf-workflows-admission',
            'request': {'pr': 'https://github.com/fixture/repository/pull/7',
                        'instructions': 'Inspect the exact original <main> graph & its declared inputs.\n'},
            'deployment': {'controller': {'run-timeout': '2h'},
                'execution': {'mode': 'container', 'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
                'agents': {'selected': {'provider': admission.CODEX_PROVIDER, 'sandbox': 'workspace-write'}}},
            'configuration': None, 'phase': 'inspect'}}

    def test_exact_main_and_review_graphs_are_bound_pending_without_execution(self):
        for host in ('codex', 'claude'):
            installed = self.installed(host)
            workspace = self.workspace(host)
            for skill, workflow in PUBLIC_WORKFLOWS.items():
                with self.subTest(host=host, skill=skill):
                    request = self.request()
                    if skill in ('dk-issue', 'dk-commit-message'):
                        request['inputs']['request'] = {
                            'repository': 'github.com/fixture/repository',
                            'instructions': request['inputs']['request']['instructions'],
                            'logical_run': 'prospective-' + host + '-' + skill}
                    if skill == 'dk-ci':
                        request['inputs']['entry_inputs'] = {'options': {'timeout_seconds': 321}}
                    if skill == 'dk-pr-feedback-address':
                        request['inputs']['entry_inputs'] = {'options': {'additional_validation_commands': [['python3', '-m', 'unittest']]}}
                    result = self.dispatch(installed, workspace, request, 'main-' + host + '-' + skill, skill=skill)
                    self.assertEqual(result['status'], 'inspected', result)
                    self.assertEqual(result['target_execution'], 'not_requested')
                    actual = result['admission']
                    self.assertEqual(actual['workflow'], workflow)
                    self.assertEqual(actual['structural'], 'bound_pending', actual)
                    self.assertIsNone(actual['semantic'])
                    self.assertEqual(actual['execution_authority'], 'none')
                    self.assertEqual(actual['custom_inputs'], 'absent')
                    plan = actual['plan']
                    self.assertEqual((plan['bound'], plan['pending'], plan['admitted']), (True, True, False))
                    self.assertEqual((plan['selected_role'], plan['selected_runtime']),
                                     ('selected', 'codex-app-server@0.173.0'))
                    self.assertEqual(plan['inputs_digest'], inputs_digest(actual['projection']['inputs']))
                    self.assertEqual(plan['request_digest'], hashlib.sha256(
                        (self.base / ('main-' + host + '-' + skill + '.json')).read_bytes()).hexdigest())
                    self.assertEqual(plan['config_sha256'], hashlib.sha256((workspace / 'agents.yml').read_bytes()).hexdigest())
                    document = actual['projection']['request_document']
                    self.assertEqual(document['instructions'], self.request()['inputs']['request']['instructions'])
                    self.assertEqual(actual['projection']['request_reference'],
                                     'requests/' + hashlib.sha256(admission.canonical(document)).hexdigest() + '.json')
                    self.assertTrue(plan.get('boundaries') or plan.get('occurrences'))
                    self.assertNotIn('CF_WORKFLOWS_GITHUB_TOKEN', json.dumps(result))
                    if skill == 'dk-ci':
                        self.assertEqual(actual['projection']['inputs']['ci']['timeout_seconds'], 321)
                    if skill == 'dk-pr-feedback-address':
                        self.assertEqual(actual['projection']['inputs']['validation_commands'], [['python3', '-m', 'unittest']])
                    reviewer = installed / 'workflows/agents/reviewer.yaml'
                    self.assertEqual(reviewer.read_bytes(), (dk_pr_fix.INSTALL / 'workflows/agents/reviewer.yaml').read_bytes())
                    self.assertIn('reasoning-effort: "high"', reviewer.read_text())
                    if skill == 'dk-pr-fix':
                        repeated = self.dispatch(installed, workspace, self.request(), 'main-' + host + '-' + skill, skill=skill)
                        self.assertEqual(repeated, result, 'repeated capture changed pure identity')
                        custom = self.request()
                        custom['inputs']['invocation'] = {'prompts': [
                            {'id': 'exact', 'slot': 'task', 'text': 'Inspect <原文> & é\u2028 exactly.\n'}]}
                        inspected = self.dispatch(installed, workspace, custom, 'custom-main-' + host, skill=skill)
                        self.assertEqual(inspected['status'], 'inspected', inspected)
                        self.assertEqual(inspected['admission']['custom_inputs'], 'unassessed')
                        self.assertIsNone(inspected['admission']['semantic'])
                        self.assertNotEqual(inspected['admission']['plan']['identity'], plan['identity'])
                        self.assertEqual(inspected['admission']['plan']['inputs_digest'],
                            inputs_digest(inspected['admission']['projection']['inputs']))
            self.assertFalse(list(self.base.glob('cf-workflows-inspection-*')), 'inspection scratch was retained')
        self.assertEqual(self.dispatch_count, 24)

    def test_unknowns_runtime_mismatch_and_unsupported_controls_reject_without_effects(self):
        for host in ('codex', 'claude'):
            installed = self.installed(host)
            workspace = self.workspace(host)
            for index, (key, value) in enumerate((('workflow_inputs', {'request': 'forged.json'}),
                                                  ('role', 'forged'), ('assignment', 'forged'))):
                request = self.request()
                request['inputs'][key] = value
                result = self.dispatch(installed, workspace, request, 'unknown-' + host + str(index), skill='dk-pr-fix')
                self.assertEqual(result['status'], 'rejected', result)
                self.assertIn(key, json.dumps(result['error']))
            request = self.request()
            request['inputs']['deployment']['agents']['selected']['provider'] = admission.CLAUDE_PROVIDER
            result = self.dispatch(installed, workspace, request, 'runtime-' + host, skill='dk-pr-fix')
            self.assertEqual(result['status'], 'rejected', result)
            self.assertEqual(result['admission']['error']['path'], 'prospective_plan.selected_runtime', result)
            request = self.request()
            request['inputs']['invocation'] = {'prompts': [{'id': 'unsupported', 'slot': 'task', 'text': 'Custom.'}]}
            result = self.dispatch(installed, workspace, request, 'prose-custom-' + host, skill='dk-plain-english')
            self.assertEqual(result['status'], 'rejected', result)
            self.assertEqual(result['admission']['error']['path'], 'custom', result)
            request = self.request()
            request['inputs']['phase'] = 'admit'
            result = self.dispatch(installed, workspace, request, 'main-start-' + host, skill='dk-pr-fix')
            self.assertEqual(result['status'], 'blocked', result)
            self.assertEqual(result['admission']['error']['path'], 'target.procedure', result)
            request = self.request()
            request['inputs']['request']['workflow_inputs'] = {}
            result = self.dispatch(installed, workspace, request, 'nested-unknown-' + host, skill='dk-pr-fix')
            self.assertEqual(result['status'], 'rejected', result)
            self.assertIn('workflow_inputs', json.dumps(result))
            config = workspace / 'agents.yml'
            config.write_text(config.read_text().replace('    sandbox:', '    tools: []\n    sandbox:'))
            result = self.dispatch(installed, workspace, self.request(), 'controls-' + host, skill='dk-pr-fix')
            self.assertEqual(result['status'], 'blocked', result)
            self.assertEqual(result['admission']['structural'], 'unsupported', result)
            self.assertEqual(result['admission']['plan']['diagnostics'], ['unsupported_native_role'])
            self.assertFalse(result['admission']['plan']['bound'])
            role = installed / 'workflows/agents/reviewer.yaml'
            role.write_bytes(role.read_bytes().replace(b'reasoning-effort: "high"', b'reasoning-effort: "low"'))
            result = self.dispatch(installed, workspace, self.request(), 'tampered-role-' + host, skill='dk-pr-fix')
            self.assertEqual(result['status'], 'rejected', result)
            self.assertEqual(result['admission']['error']['path'], 'installation', result)
            self.assertIn('workflows/agents/reviewer.yaml', result['admission']['error']['message'])
            self.assertFalse(list(self.base.glob('cf-workflows-inspection-*')))
        self.assertEqual(self.dispatch_count, 18)
