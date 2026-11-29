"""Pinned-engine static configuration leaves via disposable internal skill bindings.

These scripted receipts prove control flow and completed-run recovery, not the
public host route or provider enforcement. The shipped descriptor stays unchanged.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cf_workflows import admission, configuration, configuration_binding, dk_pr_fix
from test_configuration_binding import ACCEPTED, Binding, ENABLE, Port, change, onboarding


class EngineFixtures(Binding):
    def test_static_configuration_modes_retain_original_controller_receipts(self):
        cli = os.environ.get('CF_CONFIG_ENGINE')
        if not cli:
            self.skipTest('set CF_CONFIG_ENGINE to the pinned development engine CLI')
        prepared = []

        def capture(port):
            [run] = [run for run in port.runs if run['workflow'] in configuration_binding.SESSION_WORKFLOWS.values()]
            task = run['inputs']['input']['assignment']
            prepared.append((run, port.retained[task['claim']]['outputs'][task['mode']]['structured']))

        onboard = Port([onboarding], receipt=True)
        self.assertEqual(self.onboard(onboard)['status'], 'complete')
        capture(onboard)
        explain = Port([lambda task: {'explanation': 'Pushes are off by default.', 'citations': ['permissions.push']}],
                       receipt=True)
        self.assertEqual(configuration.explain(request=self.request('Explain the configuration.'),
            store=self.store, deployment=self.deployment, repository=self.repo,
            transport=self.transport(explain))['status'], 'complete')
        capture(explain)
        changed = Port([change(*ENABLE)], receipt=True)
        self.assertEqual(self.configure(changed)['status'], 'applied')
        capture(changed)
        record = {'text': 'Prefer pytest fixtures.', 'include': [{'type': 'directory', 'path': 'tests'}],
                  'applies_to': ['review']}
        preferred = Port([change({'op': 'add_scope', 'scope': 'me', 'selector': {'kind': 'personal', 'id': 'me'}},
                                {'op': 'set_preference', 'scope': 'me', 'record': record})],
                         receipt=True, validators=[ACCEPTED])
        self.assertEqual(self.configure(preferred, name='dk-preferences',
                                       instructions='Prefer pytest fixtures in tests.')['status'], 'applied')
        capture(preferred)
        source = {str(path.relative_to(dk_pr_fix.INSTALL)): path.read_bytes()
                  for path in dk_pr_fix.INSTALL.rglob('*') if path.is_file() and '__pycache__' not in path.parts}
        root = self.base / 'internal configuration fixture'
        shutil.copytree(dk_pr_fix.INSTALL, root)
        import yaml
        document = yaml.safe_load((root / 'plugin.yaml').read_text())
        for mode, workflow in configuration_binding.SESSION_WORKFLOWS.items():
            name = 'internal-configuration-' + mode
            skill = root / 'skills' / name / 'SKILL.md'
            skill.parent.mkdir()
            skill.write_text('---\nname: ' + name + '\ndescription: Internal fixture binding only.\n---\nExercise a static configuration session only.\n')
            document['skills'].append({'name': name, 'path': str(skill.relative_to(root)), 'workflow': workflow})
        (root / 'plugin.yaml').write_text(yaml.safe_dump(document, sort_keys=False))
        policy = {'grant': {'mode': 'read-only', 'provider': 'claude-sdk',
                           'profile': 'fixture-local-claude-read-only-v1', 'native-tools': []},
                  'agent': 'current', 'invocation-id': 'current', 'session': 'current', 'formatting-tool': True}
        scenarios = []
        for run, body in prepared:
            task = run['inputs']['input']['assignment']
            self.assertEqual(run['workflow'], configuration_binding.SESSION_WORKFLOWS[task['mode']])
            self.assertEqual(run['key'], task['claim'])
            self.assertNotIn('mode', run['inputs'])
            name = 'internal-' + task['skill'].split(':')[1] + '-' + task['mode']
            scenarios.append({'name': name, 'skill': 'internal-configuration-' + task['mode'],
                'runtime': 'claude-sdk', 'native-policy-profile': 'fixture-local-claude-read-only-v1',
                'inputs': run['inputs'], 'operations': [{'uses': 'agent/run', 'call': 1,
                    'result': {'text': json.dumps(body), 'provider': 'claude-sdk',
                               'tool_policy': {'grant': {'mode': 'MODEL_FORGED'}}}, 'task-policy': policy}],
                'controls': [{'action': 'reopen', 'expect-state': 'succeeded', 'invocation-count': 1},
                             {'action': 'resume', 'expect-state': 'succeeded', 'invocation-count': 1}],
                'expect': {'state': 'succeeded', 'invocation-count': 1, 'sessions': 1, 'worker-remaining': [7]}})
        (root / 'fixtures/internal-configuration.yaml').write_text(json.dumps({'schema-version': 1, 'cases': scenarios}))
        result = subprocess.run([cli, 'plugin', 'test', '--json', str(root)], capture_output=True, text=True,
            timeout=120, env={'PATH': os.environ.get('PATH', ''), 'HOME': str(self.base / 'empty home')})
        report = json.loads(result.stdout)
        self.assertEqual(result.returncode, 0, str(report.get('diagnostics')) + result.stderr)
        self.assertEqual((report['passed'], report['diagnostics'], report['evidence']), (True, [], 'fixture-control-flow'))
        self.assertEqual(len(report['cases']), 45)  # All 41 shipped cases plus four internal scenarios.
        cases = {case['name']: case for case in report['cases']}
        for scenario, (run, body) in zip(scenarios, prepared):
            with self.subTest(case=scenario['name']):
                case = cases[scenario['name']]
                task = run['inputs']['input']['assignment']
                [call] = case['invocations']
                self.assertEqual((case['invocation-count'], call['call'], call['uses'], call['runtime']),
                                 (1, 1, 'agent/run', 'claude-sdk'))
                self.assertFalse(call.get('requested-session'))
                active = case['outputs'][task['mode']]
                self.assertEqual(active['structured'], body)
                self.assertEqual(json.loads(active['text']), body)
                self.assertEqual(active['schema_repair_count'], 0)
                receipt = active['tool_policy']
                self.assertEqual((receipt['agent'], active['agent']), (call['worker'], call['worker']))
                self.assertEqual(receipt['invocation_id'], call['invocation'])
                self.assertTrue(receipt['task_attempt_id'])
                self.assertEqual(receipt['session_fingerprint'], hashlib.sha256(call['session'].encode()).hexdigest())
                self.assertEqual(receipt['grant'], call['native-policy'])
                self.assertEqual(receipt['grant'], {'mode': 'read-only', 'provider': 'claude-sdk',
                    'profile': 'fixture-local-claude-read-only-v1', 'native_tools': []})
                self.assertIs(receipt['formatting_tool'], True)
                observed = configuration_binding.session(task, {'run_id': 'fixture-run', 'status': 'succeeded',
                                                               'outputs': case['outputs']})
                class FixtureReceipt:
                    def native_session(self, assignment):
                        return copy.deepcopy(observed)
                with self.assertRaisesRegex(configuration.Blocked, 'pinned local Claude'):
                    configuration.run_session(FixtureReceipt(), task)
        self.assertEqual(source, {str(path.relative_to(dk_pr_fix.INSTALL)): path.read_bytes()
            for path in dk_pr_fix.INSTALL.rglob('*') if path.is_file() and '__pycache__' not in path.parts})
