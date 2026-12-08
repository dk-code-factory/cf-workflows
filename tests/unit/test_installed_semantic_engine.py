"""Public semantic admission with the recorded engine and local SDK protocol only."""
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from tests import test_installed_session_engine_runtime as session_fixture
from cf_workflows import admission, validator_binding

SEMANTIC_BRIDGE = session_fixture.SDK_BRIDGE.replace(
    "JSON.stringify(request.schema.required) !== '[\"explanation\",\"citations\"]' ||", '')
SEMANTIC_BRIDGE = SEMANTIC_BRIDGE.replace(
    "fs.appendFileSync('provider-effects', 'effect\\n');",
    "const validation = request.schema.required.includes('verdict');\n"
    "fs.appendFileSync('provider-effects', validation ? 'validator\\n' : 'target\\n');")
SEMANTIC_BRIDGE = SEMANTIC_BRIDGE.replace(
    "const value = {explanation: 'Synthetic configuration explanation.', citations: []};",
    "let value = {explanation: 'Synthetic configuration explanation.', citations: []};\n"
    "let subject;\n"
    "if (validation) {\n"
    "  const marker = '\\n\\nTask input (JSON):\\n';\n"
    "  const offset = request.prompt.indexOf(marker);\n"
    "  if (offset < 0) process.exit(72);\n"
    "  const task = JSON.parse(request.prompt.slice(offset + marker.length));\n"
    "  const assignment = task.assignment;\n"
    "  if (JSON.stringify(request.schema.required) !== '[\"verdict\",\"summary\",\"conflicts\",\"uncertainties\",\"resolved\"]' ||\n"
    "      assignment.schema_version !== 1 || assignment.kind !== 'configuration_assessment' ||\n"
    "      !/^cfg_[0-9a-f]{64}$/.test(assignment.evidence_id) ||\n"
    "      !Array.isArray(assignment.input.custom.prompts) || assignment.input.custom.prompts.length !== 1) process.exit(72);\n"
    "  const prompt = assignment.input.custom.prompts[0];\n"
    "  if (prompt.id !== 'custom' || prompt.path !== 'invocation.prompts[0]' || prompt.slot !== 'task') process.exit(72);\n"
    "  subject = prompt.text;\n"
    "  if (!['SUBJECT_ACCEPT', 'SUBJECT_PENDING', 'SUBJECT_REJECT', 'SUBJECT_CLARIFY', 'ANSWER_SETTLED'].includes(subject)) process.exit(72);\n"
    "  fs.appendFileSync('validator-inputs.jsonl', JSON.stringify({schema_version: assignment.schema_version,\n"
    "    kind: assignment.kind, request_id: assignment.request_id, evidence_id: assignment.evidence_id, input: assignment.input}) + '\\n');\n"
    "  const rejected = subject === 'SUBJECT_REJECT';\n"
    "  const clarify = subject === 'SUBJECT_CLARIFY';\n"
    "  value = {verdict: rejected ? 'rejected' : clarify ? 'needs_clarification' : 'accepted',\n"
    "    summary: 'Synthetic assessment.', conflicts: rejected ? [{id:'c1',paths:['invocation.prompts[0]'],detail:'Contradiction.'}] : [],\n"
    "    uncertainties: clarify ? [{id:'u1',paths:['invocation.prompts[0]'],question:'Clarify the prompt.'}] : [], resolved: []};\n"
    "}")

SEMANTIC_BRIDGE = SEMANTIC_BRIDGE.replace("lines.once('line', line => {", "lines.once('line', async line => {")
SEMANTIC_BRIDGE = SEMANTIC_BRIDGE.replace(
    "  send({type: 'result'", "  if (validation && subject === 'SUBJECT_PENDING') {\n"
    "    while (!fs.existsSync('release-validator')) await new Promise(resolve => setTimeout(resolve, 25));\n"
    "  }\n  send({type: 'result'")




@unittest.skipUnless(shutil.which('node'), 'the local SDK protocol fixture requires Node')
class SemanticBridgeOracle(unittest.TestCase):
    def invoke(self, subject, *, context='', answer='', schema_version=1, evidence_id=None, required=None):
        proposal = {'custom': {'prompts': [{'id': 'custom', 'path': 'invocation.prompts[0]',
                                           'slot': 'task', 'text': subject}]}}
        identity = evidence_id or 'cfg_' + admission.digest(proposal)
        assignment = {'schema_version': schema_version, 'kind': 'configuration_assessment',
                      'request_id': 'oracle-request', 'evidence_id': identity, 'input': proposal,
                      'clarifications': [{'answer_id': 'answer-1', 'value': {'text': answer}}]}
        task = {'assignment': assignment, 'files': {}, 'context': context}
        request = {'type': 'turn_start', 'tools': [], 'model': 'configured-model',
                   'session_id': 'oracle-session', 'instructions': context,
                   'task_policy': {'mode': 'read-only', 'native_tools': [],
                                   'profile': 'claude-sdk@0.3.332/native-task-read-only-v1'},
                   'schema': {'required': required or ['verdict', 'summary', 'conflicts', 'uncertainties', 'resolved']},
                   'prompt': validator_binding.PROMPT + '\n\nTask input (JSON):\n' + json.dumps(task)}
        with tempfile.TemporaryDirectory(prefix='semantic oracle ') as directory:
            bridge = Path(directory) / 'bridge.mjs'
            bridge.write_text(SEMANTIC_BRIDGE)
            process = subprocess.run([shutil.which('node'), str(bridge)], input=json.dumps(request) + '\n',
                                     cwd=directory, capture_output=True, text=True, timeout=5)
            frames = [json.loads(line) for line in process.stdout.splitlines()]
            record = Path(directory) / 'validator-inputs.jsonl'
            seen = [json.loads(line) for line in record.read_text().splitlines()] if record.exists() else []
        return process, frames, seen, identity

    def test_stale_proposal_remains_uncertain_when_only_answer_or_context_has_settled_token(self):
        for context, answer in (('ANSWER_SETTLED', ''), ('', 'ANSWER_SETTLED'),
                                ('ANSWER_SETTLED', 'ANSWER_SETTLED')):
            with self.subTest(context=context, answer=answer):
                process, frames, seen, identity = self.invoke('SUBJECT_CLARIFY', context=context, answer=answer)
                self.assertEqual(process.returncode, 0, process.stderr)
                self.assertEqual([frame['type'] for frame in frames], ['hello', 'progress', 'result'])
                self.assertEqual(frames[0], {'version': 2, 'type': 'hello',
                                           'provider_version': 'claude-agent-sdk@0.3.332'})
                self.assertEqual(frames[-1]['status'], 'succeeded')
                self.assertEqual(frames[-1]['session_id'], 'oracle-session')
                self.assertEqual(frames[-1]['outputs']['structured'], {
                    'verdict': 'needs_clarification', 'summary': 'Synthetic assessment.', 'conflicts': [],
                    'uncertainties': [{'id': 'u1', 'paths': ['invocation.prompts[0]'],
                                       'question': 'Clarify the prompt.'}], 'resolved': []})
                self.assertEqual(len(seen), 1)
                self.assertEqual(seen[0]['evidence_id'], identity)
                self.assertEqual(seen[0]['request_id'], 'oracle-request')
                self.assertEqual(seen[0]['input']['custom']['prompts'][0]['text'], 'SUBJECT_CLARIFY')

    def test_revised_proposal_accepts_with_exact_input_identity(self):
        process, frames, seen, identity = self.invoke('ANSWER_SETTLED')
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(frames[-1]['outputs']['structured'], {
            'verdict': 'accepted', 'summary': 'Synthetic assessment.', 'conflicts': [],
            'uncertainties': [], 'resolved': []})
        self.assertEqual(seen[0]['evidence_id'], identity)
        self.assertEqual(seen[0]['input']['custom']['prompts'][0]['text'], 'ANSWER_SETTLED')

    def test_invalid_assignment_identity_schema_and_unknown_subject_do_not_return_a_verdict(self):
        for subject, options in (('SUBJECT_CLARIFY', {'schema_version': 2}),
                                 ('SUBJECT_CLARIFY', {'evidence_id': 'foreign'}),
                                 ('SUBJECT_CLARIFY', {'required': ['verdict']}),
                                 ('unrecognized', {})):
            with self.subTest(subject=subject, options=options):
                process, frames, seen, _ = self.invoke(subject, **options)
                self.assertEqual(process.returncode, 72, process.stderr)
                self.assertFalse(any(frame['type'] == 'result' for frame in frames))
                self.assertEqual(seen, [])


class FixtureDeadline(unittest.TestCase):
    def test_semantic_cleanup_disarms_local_deadline_before_registered_process_cleanups(self):
        from test_installed_semantic_engine_runtime import InstalledSemanticEngine
        with patch.object(signal, 'setitimer') as cancel:
            InstalledSemanticEngine.tearDown(object())
        cancel.assert_called_once_with(signal.ITIMER_REAL, 0)


def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
