"""Actual pinned-engine internal assessment graphs, with synthetic provider boundaries.

Temporary descriptor bindings expose internal leaves to plugin test. These are
not installed host entry or independent assessment API qualification.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cf_workflows import admission, semantic, validator_binding
from test_admission import Fixture
from test_validator_binding import ACCEPTED, FakeEngine, policy_receipt, succeeded


class EngineFixtures(Fixture):
    def test_static_assessment_graphs_keep_receipts_and_answers_on_reopen(self):
        cli = os.environ.get('CF_ASSESS_ENGINE')
        if not cli:
            self.skipTest('set CF_ASSESS_ENGINE to the pinned development engine CLI')
        self.deployment['agents']['codex']['provider'] = 'claude-sdk'
        port = FakeEngine(succeeded(ACCEPTED, provider='claude-sdk', tool_policy=policy_receipt()))
        admitted = semantic.admit(request=self.request, configuration=None,
            invocation={'prompts': [{'id': 'custom', 'slot': 'additional', 'text': 'Keep the diff small.'}]},
            deployment=self.deployment, roles=self.roles, roots=self.roots,
            transport=validator_binding.EngineTransport(port, self.roots))
        self.assertEqual(admitted['preflight'], 'admitted', admitted.get('error'))
        [prepared] = port.runs
        self.assertEqual(prepared['workflow'], validator_binding.VALIDATION)
        task = prepared['inputs']['input']['assignment']
        self.assertEqual(prepared['key'], task['claim'])
        root = self.base / 'internal assessment fixture'
        shutil.copytree(validator_binding.INSTALL, root)
        source = {str(path.relative_to(validator_binding.INSTALL)): path.read_bytes()
                  for path in validator_binding.INSTALL.rglob('*') if path.is_file() and '__pycache__' not in path.parts}
        import yaml
        descriptor = root / 'plugin.yaml'
        document = yaml.safe_load(descriptor.read_text())
        for mode, workflow in [('validate', validator_binding.VALIDATION),
                               ('clarify', validator_binding.CLARIFICATION)]:
            name = 'internal-assessment-' + mode
            skill = root / 'skills' / name / 'SKILL.md'
            skill.parent.mkdir()
            skill.write_text('---\nname: ' + name + '\ndescription: Internal fixture binding only.\n---\nExercise the internal static assessment graph only.\n')
            document['skills'].append({'name': name, 'path': str(skill.relative_to(root)), 'workflow': workflow})
        descriptor.write_text(yaml.safe_dump(document, sort_keys=False))
        policy = {'grant': {'mode': 'read-only', 'provider': 'claude-sdk',
                           'profile': 'fixture-local-claude-read-only-v1', 'native-tools': []},
                  'agent': 'current', 'invocation-id': 'current', 'session': 'current', 'formatting-tool': True}
        validation = {'name': 'internal-validator-recovered', 'skill': 'internal-assessment-validate',
            'runtime': 'claude-sdk', 'native-policy-profile': 'fixture-local-claude-read-only-v1',
            'inputs': prepared['inputs'],
            'operations': [{'uses': 'agent/run', 'call': 1,
                'result': {'text': json.dumps(ACCEPTED), 'provider': 'claude-sdk', 'tool_policy': {'grant': {'mode': 'MODEL_FORGED'}}},
                'task-policy': policy}],
            'controls': [{'action': 'reopen', 'expect-state': 'succeeded', 'invocation-count': 1},
                         {'action': 'resume', 'expect-state': 'succeeded', 'invocation-count': 1}],
            'expect': {'state': 'succeeded', 'invocation-count': 1, 'sessions': 1}}
        invalid = copy.deepcopy(validation)
        invalid.update(name='internal-validator-bad-schema', controls=[],
                       expect={'state': 'failed', 'error': 'invalid structured output', 'invocation-count': 1})
        invalid['operations'][0]['result'] = {'text': '{"verdict":"accepted"}'}
        missing = copy.deepcopy(validation)
        missing.update(name='internal-validator-missing-controller-receipt', controls=[],
                       expect={'state': 'needs_attention', 'error': 'native task grant evidence is missing or changed',
                               'invocation-count': 1})
        del missing['operations'][0]['task-policy']
        answer = {'action': 'replace', 'path': 'invocation.prompts[0].text', 'text': 'Only the requested diff.'}
        clarification = {'name': 'internal-clarification-recovered', 'skill': 'internal-assessment-clarify',
            'inputs': {'prompt': 'What scope?', 'evidence_id': task['evidence_id'],
                       'payload': {'request_id': task['request_id'], 'assessment': {'question': 'What scope?'}}},
            'controls': [
                {'action': 'reopen', 'expect-state': 'waiting', 'invocation-count': 0},
                {'action': 'answer', 'step': 'question', 'evidence': 'stale', 'value': answer,
                 'expect-error': 'stale', 'invocation-count': 0},
                {'action': 'answer', 'step': 'question', 'evidence': 'current', 'value': answer,
                 'answer-id': 'original-answer'},
                {'action': 'resume', 'expect-state': 'succeeded', 'invocation-count': 0},
                {'action': 'reopen', 'expect-state': 'succeeded', 'invocation-count': 0},
                {'action': 'resume', 'expect-state': 'succeeded', 'invocation-count': 0}],
            'expect': {'state': 'succeeded', 'invocation-count': 0, 'sessions': 0}}
        (root / 'fixtures/internal-assessment.yaml').write_text(json.dumps(
            {'schema-version': 1, 'cases': [validation, invalid, missing, clarification]}))
        result = subprocess.run([cli, 'plugin', 'test', '--json', str(root)], capture_output=True, text=True,
            timeout=120, env={'PATH': os.environ.get('PATH', ''), 'HOME': str(self.base / 'empty home')})
        report = json.loads(result.stdout)
        self.assertEqual(result.returncode, 0, str(report.get('diagnostics')) + result.stderr)
        self.assertEqual((report['passed'], report['diagnostics'], report['evidence']),
                         (True, [], 'fixture-control-flow'))
        self.assertEqual(len(report['cases']), 45)  # All 41 shipped cases plus four internal bindings.
        cases = {case['name']: case for case in report['cases']}
        recovered = cases[validation['name']]
        [call] = recovered['invocations']
        self.assertEqual((call['uses'], call['phase'], call['call'], call['runtime']),
                         ('agent/run', 'execute', 1, 'claude-sdk'))
        outputs = recovered['outputs']
        receipt = outputs['tool_policy']
        self.assertEqual(receipt['agent'], call['worker'])
        self.assertEqual(receipt['invocation_id'], call['invocation'])
        self.assertTrue(receipt['task_attempt_id'])
        self.assertEqual(receipt['session_fingerprint'], hashlib.sha256(call['session'].encode()).hexdigest())
        self.assertEqual(receipt['grant'], {'mode': 'read-only', 'provider': 'claude-sdk',
            'profile': 'fixture-local-claude-read-only-v1', 'native_tools': []})
        self.assertIs(receipt['formatting_tool'], True)
        self.assertEqual(outputs['verdict'], ACCEPTED)
        # Synthetic engine fixture grants never become production semantic evidence.
        observed = validator_binding.session(task, {'run_id': 'fixture-run', 'status': 'succeeded', 'outputs': outputs})
        with self.assertRaisesRegex(admission.AdmissionError, 'pinned local Claude'):
            semantic.check_session(observed, task, [])
        gate = cases[clarification['name']]
        self.assertEqual((gate['invocation-count'], gate.get('invocations', [])), (0, []))
        self.assertEqual(gate['outputs']['answer'], answer)
        self.assertEqual(gate['outputs']['answer_id'], 'original-answer')
        self.assertTrue(gate['outputs']['gate_id'])
        for name, state in ((invalid['name'], 'failed'), (missing['name'], 'needs_attention')):
            self.assertEqual(cases[name]['state'], state)
            self.assertEqual(cases[name]['invocation-count'], 1)
        self.assertEqual(source, {str(path.relative_to(validator_binding.INSTALL)): path.read_bytes()
            for path in validator_binding.INSTALL.rglob('*') if path.is_file() and '__pycache__' not in path.parts})
