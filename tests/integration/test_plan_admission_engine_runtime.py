"""Tests that require the real agent-workflow engine."""
from test_plan_admission_engine import *
import base64
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from cf_workflows import dk_pr_fix
from scripts import check_package_build as build_check
import test_plan_admission_engine as _offline

SOURCE_FINGERPRINT = 'd41a780d51a51d3b1ff39b0685db5a8c8288e59fabce3abd032278608adcf037'

def request(workspace, workflow='workflows/main.yml', extra=None, inputs=None):
    sources = {'agents.yml': CONFIG,
        'workflows/main.yml': b'jobs: {review: {steps: [{uses: agent/run, with: {agent: reviewer.yaml, prompt: Review}}]}}\n',
        'workflows/reviewer.yaml': b'name: reviewer\ndescription: Review\ninstructions: Inspect captured material\ntool-policy: read-only\n',
        'bridge/bridge.mjs': b'// Captured only; never executed.\n',
        'bridge/node_modules/@anthropic-ai/claude-agent-sdk/package.json': b'{"version":"0.3.334"}'}
    sources.update(extra or {})
    return {'schema_version': 1, 'config': 'agents.yml', 'workflow': workflow,
            'workspace': str(workspace), 'workspace_classification': 'nonsecret',
            'inputs_classification': 'nonsecret', 'inputs': inputs or {},
            'sources': [{'classification': 'nonsecret', 'input': {'Path': name, 'Mode': 0o644,
                        'Data': base64.b64encode(data).decode()}} for name, data in sorted(sources.items())]}


class EngineFixtures(unittest.TestCase):
    @unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE'), 'set CF_PLAN_ENGINE to the recorded pinned CLI')
    def test_recorded_cli_binds_parameterized_leaves_and_keeps_runtime_branches_pending(self):
        with tempfile.TemporaryDirectory(prefix='captured plan evidence ') as temp:
            base = Path(temp)
            home, workspace = base / 'absent home', base / 'absent workspace'
            environment = {'PATH': '', 'HOME': str(home), 'XDG_STATE_HOME': str(base / 'absent state'),
                           'PLAN_FIXTURE_TOKEN': 'synthetic-environment-value-never-a-credential'}
            def inspect(document, admitted, *, bound=None, pending=False):
                bound = admitted if bound is None else bound
                before = copy.deepcopy(document)
                completed = subprocess.run([os.environ['CF_PLAN_ENGINE'], 'plan-admission', '--request', '-'],
                    input=json.dumps(document), text=True, capture_output=True, timeout=30,
                    cwd=base, env=environment)
                self.assertEqual(completed.returncode == 0, bound, completed.stdout + completed.stderr)
                self.assertEqual(document, before)
                self.assertEqual(completed.stderr, '' if bound else 'plan-admission request is unadmitted\n')
                self.assertNotIn(environment['PLAN_FIXTURE_TOKEN'], completed.stdout)
                self.assertEqual(list(base.iterdir()), [], 'inspection must not initialize workspace, home or state')
                report = json.loads(completed.stdout)
                self.assertEqual((report['schema_version'], report['kind'], report['admitted']),
                                 (1, 'native-plan-admission', admitted))
                self.assertEqual((report['bound'], report['pending']), (bound, pending))
                self.assertEqual((report['execution_authority'], report['local_runtime'], report['live_conformance']),
                                 ('none', 'not_checked', 'not_checked'))
                self.assertEqual(report['engine_identity'], 'verified_from_build_metadata')
                self.assertEqual({key: report['build'][key] for key in ('commit', 'version', 'dirty', 'source_fingerprint')},
                    {'commit': build_check.TOOLCHAIN_COMMIT, 'version': '0.2.20', 'dirty': 'false',
                     'source_fingerprint': SOURCE_FINGERPRINT})
                return report
            positive = request(workspace)
            report = inspect(positive, True)
            self.assertRegex(report['identity'], r'^[0-9a-f]{64}$')
            self.assertEqual(report['config_digest'], hashlib.sha256(CONFIG).hexdigest())
            [occurrence] = report['occurrences']
            self.assertEqual((occurrence['role'], occurrence['model'], occurrence['status'], occurrence['skill']),
                             ('reader', 'reader-model', 'admitted', 'none'))
            self.assertEqual(occurrence['native_tools'], ['Read'])
            self.assertEqual(occurrence['broker_grants'], [])
            self.assertTrue(all(role['prerequisites'] == 'unverified' for role in report['roles']))
            self.assertEqual({entry['path']: entry['sha256'] for entry in report['sources']},
                {item['input']['Path']: hashlib.sha256(base64.b64decode(item['input']['Data'])).hexdigest()
                 for item in positive['sources']})
            self.assertEqual(inspect(positive, True), report)
            changed = copy.deepcopy(positive)
            definition = next(item['input'] for item in changed['sources']
                              if item['input']['Path'] == 'workflows/reviewer.yaml')
            definition['Data'] = base64.b64encode(base64.b64decode(definition['Data']).replace(
                b'Inspect captured material', b'Inspect changed captured material')).decode()
            altered = inspect(changed, True)
            self.assertNotEqual(altered['identity'], report['identity'])
            self.assertNotEqual(altered['occurrences'][0]['definition_digest'], occurrence['definition_digest'])
            selected_writer = copy.deepcopy(positive)
            config = next(item['input'] for item in selected_writer['sources'] if item['input']['Path'] == 'agents.yml')
            config['Data'] = base64.b64encode(CONFIG.replace(b'agent-runtime: reader', b'agent-runtime: writer')).decode()
            writer_report = inspect(selected_writer, True)
            [writer_occurrence] = writer_report['occurrences']
            self.assertEqual((writer_occurrence['role'], writer_occurrence['model'], writer_occurrence['native_tools']),
                             ('writer', 'writer-model', []))
            self.assertEqual(writer_occurrence['broker_grants'], [])
            self.assertNotEqual(writer_report['identity'], report['identity'])
            roles = {item['role']: item for item in writer_report['roles']}
            self.assertNotEqual(roles['reader']['identity'], roles['writer']['identity'])
            self.assertEqual(writer_occurrence['role_identity'], roles['writer']['identity'])
            self.assertEqual(inspect(positive, True), report)
            for workflow, definition, inputs, turns in [
                ('workflows/assess-validate.yml', 'workflows/validator/configuration-validator.yaml',
                 {'prompt': 'Synthetic proposal ${{ needs.private.outputs.value }}',
                  'input': {'sequence': 9007199254740993, 'nested': {'enabled': True}}}, 32),
                ('workflows/configure-explain.yml', 'workflows/agents/configuration.yaml',
                 {'prompt': 'Synthetic proposal', 'input': {}, 'model': '', 'turns': 8}, 8)]:
                with self.subTest(workflow=workflow):
                    extra = {name: (dk_pr_fix.INSTALL / name).read_bytes() for name in (workflow, definition)}
                    captured = request(workspace, workflow, extra, inputs)
                    resolved = inspect(captured, True)
                    [selected] = resolved['occurrences']
                    self.assertEqual((resolved['selected_role'], resolved['selected_runtime']),
                                     ('reader', 'claude-sdk@0.3.334'))
                    self.assertEqual((selected['status'], selected['model'], selected['turns'],
                                      selected['workspace'], selected['skill']),
                                     ('admitted', 'reader-model', turns, str(workspace), 'none'))
                    self.assertRegex(selected['controls_digest'], r'^[0-9a-f]{64}$')
                    self.assertEqual(selected['native_tools'], ['Read'])
                    sources = {item['path']: item['sha256'] for item in resolved['sources']}
                    self.assertEqual(sources[definition], hashlib.sha256(extra[definition]).hexdigest())
                    self.assertNotIn(inputs['prompt'], json.dumps(resolved))
                    if workflow == 'workflows/configure-explain.yml':
                        override = copy.deepcopy(captured)
                        override['inputs'].update(model='override-model', turns=4.0)
                        changed = inspect(override, True)
                        self.assertEqual((changed['occurrences'][0]['model'], changed['occurrences'][0]['turns']),
                                         ('override-model', 4))
                        self.assertNotEqual(changed['identity'], resolved['identity'])
                        override['inputs']['turns'] = 4.5
                        invalid = inspect(override, False)
                        self.assertNotIn('identity', invalid)
                        unresolved = request(workspace, workflow,
                            {**extra, workflow: extra[workflow].replace(b'model: ${{ inputs.model }}',
                                b'model: ${{ steps.previous.outputs.model }}')}, inputs)
                        unresolved['envelope'] = {'version': 1}
                        deferred = inspect(unresolved, False, bound=True, pending=True)
                        self.assertRegex(deferred['identity'], r'^[0-9a-f]{64}$')
                        self.assertEqual(deferred['occurrences'][0]['status'], 'pending')
                        self.assertNotIn('native_policy', deferred['occurrences'][0])
                        del unresolved['envelope']
                        rejected = inspect(unresolved, False)
                        self.assertNotIn('identity', rejected)
