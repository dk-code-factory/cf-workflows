"""Public semantic admission with the recorded engine and local SDK protocol only."""
import json
import os
import signal
import time
import unittest
from unittest.mock import patch

from tests import test_installed_session_engine as session_fixture

SEMANTIC_BRIDGE = session_fixture.SDK_BRIDGE.replace(
    "JSON.stringify(request.schema.required) !== '[\"explanation\",\"citations\"]' ||", '')
SEMANTIC_BRIDGE = SEMANTIC_BRIDGE.replace(
    "fs.appendFileSync('provider-effects', 'effect\\n');",
    "const validation = request.schema.required.includes('verdict');\n"
    "fs.appendFileSync('provider-effects', validation ? 'validator\\n' : 'target\\n');")
SEMANTIC_BRIDGE = SEMANTIC_BRIDGE.replace(
    "const value = {explanation: 'Synthetic configuration explanation.', citations: []};",
    "let value = {explanation: 'Synthetic configuration explanation.', citations: []};\n"
    "if (validation) {\n"
    "  const rejected = JSON.stringify(request).includes('SUBJECT_REJECT');\n"
    "  const clarify = JSON.stringify(request).includes('SUBJECT_CLARIFY') && !JSON.stringify(request).includes('ANSWER_SETTLED');\n"
    "  value = {verdict: rejected ? 'rejected' : clarify ? 'needs_clarification' : 'accepted',\n"
    "    summary: 'Synthetic assessment.', conflicts: rejected ? [{id:'c1',paths:['invocation.prompts[0]'],detail:'Contradiction.'}] : [],\n"
    "    uncertainties: clarify ? [{id:'u1',paths:['invocation.prompts[0]'],question:'Clarify the prompt.'}] : [], resolved: []};\n"
    "}")

SEMANTIC_BRIDGE = SEMANTIC_BRIDGE.replace("lines.once('line', line => {", "lines.once('line', async line => {")
SEMANTIC_BRIDGE = SEMANTIC_BRIDGE.replace(
    "  send({type: 'result'", "  if (validation && JSON.stringify(request).includes('SUBJECT_PENDING')) {\n"
    "    while (!fs.existsSync('release-validator')) await new Promise(resolve => setTimeout(resolve, 25));\n"
    "  }\n  send({type: 'result'")


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE'), 'set CF_PLAN_ENGINE to the recorded pinned CLI')
class InstalledSemanticEngine(session_fixture.InstalledSessionEngine):
    # Inherit fixture helpers, not its independently covered test methods.
    test_both_hosts_complete_reopen_and_restart_without_another_provider_turn = None
    test_assertion_cleanup_stops_cold_started_replacement_after_tracked_process_exits = None

    # At most two registered controllers: 300s local + 2 * 75s worst-case
    # cleanup = 450s, leaving 30s inside each 480s outer gate. Baseline helpers
    # retain their ten-second startup/shutdown defaults.
    def tearDown(self):
        # Let every registered process cleanup finish even if an assertion or
        # the local deadline failed. restore_alarm subsequently restores the
        # enclosing test runner's previous signal handler and timer.
        signal.setitimer(signal.ITIMER_REAL, 0)

    def start_controller(self, workspace):
        return super().start_controller(workspace, ready_timeout=30)

    def stop_controller(self, workspace, process):
        return super().stop_controller(workspace, process, shutdown_timeout=30)

    def workspace(self, host):
        workspace = super().workspace(host)
        (workspace / 'bridge/bridge.mjs').write_text(SEMANTIC_BRIDGE)
        return workspace

    def request(self):
        document = super().request()
        subject = getattr(self, 'subject', 'SUBJECT_ACCEPT')
        if subject is not None:
            document['inputs']['input']['invocation'] = {'prompts': [
                {'id': 'custom', 'slot': 'task', 'text': subject}]}
        document['inputs']['input']['phase'] = getattr(self, 'phase', 'run')
        if getattr(self, 'admission_only', False):
            return {'inputs': {**document['inputs']['input'], 'kind': 'cf-workflows-admission', 'phase': 'admit'}}
        return document

    def settle(self, installed, workspace, request_id, expected):
        deadline = time.monotonic() + 120
        while True:
            result = self.dispatch(installed, workspace, request_id)
            if result['status'] in expected:
                return result
            self.assertEqual(result['status'], 'waiting', result)
            self.assertLess(time.monotonic(), deadline, result)
            time.sleep(.05)

    def reject_scope_bypasses(self, installed, workspace, request_id):
        original = self.subject
        original_runs = {run['id'] for run in self.command(workspace, 'list')['items']}
        try:
            for subject, phase, admission_only in ((None, 'run', False), ('SUBJECT_ACCEPT', 'run', False),
                                                    (original, 'inspect', False), (None, 'run', True)):
                self.subject, self.phase, self.admission_only = subject, phase, admission_only
                changed = self.dispatch(installed, workspace, request_id)
                self.assertEqual(changed['status'], 'blocked', changed)
                error = changed.get('error', changed.get('admission', {}).get('error'))
                self.assertIn('scope', error['message'])
                self.assertEqual({run['id'] for run in self.command(workspace, 'list')['items']}, original_runs)
        finally:
            self.subject, self.phase, self.admission_only = original, 'run', False
        return original_runs

    def test_actual_acceptance_reuse_and_restart_codex_host(self):
        installed, workspace = self.installed('codex'), self.workspace('codex')
        controller = self.start_controller(workspace)
        accepted = self.settle(installed, workspace, 'semantic-accepted', {'complete'})
        self.assertEqual((workspace / 'provider-effects').read_text(), 'validator\ntarget\n')
        self.assertEqual(self.settle(installed, workspace, 'semantic-accepted', {'complete'}), accepted)
        self.stop_controller(workspace, controller)
        controller = self.start_controller(workspace)
        self.assertEqual(self.settle(installed, workspace, 'semantic-accepted', {'complete'}), accepted)
        # A fresh enclosing request reuses original acceptance evidence, while
        # its distinct target intent still receives a separately bound session.
        reused = self.settle(installed, workspace, 'semantic-reused', {'complete'})
        self.assertEqual(reused['admission']['semantic'], 'accepted')
        self.assertEqual((workspace / 'provider-effects').read_text(), 'validator\ntarget\ntarget\n')
        self.subject = 'SUBJECT_PENDING'
        waiting = self.dispatch(installed, workspace, 'semantic-pending-validator')
        self.assertEqual(waiting['status'], 'waiting', waiting)
        self.assertEqual(waiting['admission']['pending']['phase'], 'validator', waiting)
        original_runs = self.reject_scope_bypasses(installed, workspace, 'semantic-pending-validator')
        self.assertEqual((workspace / 'provider-effects').read_text().count('target\n'), 2)
        self.assertEqual(self.dispatch(installed, workspace, 'semantic-pending-validator')['status'], 'waiting')
        self.assertEqual({run['id'] for run in self.command(workspace, 'list')['items']}, original_runs)
        (workspace / 'release-validator').write_text('Release the original synthetic validator.\n')
        self.settle(installed, workspace, 'semantic-pending-validator', {'complete'})
        self.assertEqual((workspace / 'provider-effects').read_text(), 'validator\ntarget\ntarget\nvalidator\ntarget\n')
        self.stop_controller(workspace, controller)

    def test_actual_rejection_has_no_target_claude_host(self):
        self.subject = 'SUBJECT_REJECT'
        installed, workspace = self.installed('claude'), self.workspace('claude')
        controller = self.start_controller(workspace)
        rejected = self.settle(installed, workspace, 'semantic-rejected', {'rejected', 'blocked'})
        self.assertEqual(rejected['status'], 'rejected', rejected)
        self.assertEqual(rejected['admission']['assessment']['conflicts'][0]['paths'], ['invocation.prompts[0]'])
        self.assertEqual((workspace / 'provider-effects').read_text(), 'validator\n')
        self.assertEqual(self.settle(installed, workspace, 'semantic-rejected', {'rejected'}), rejected)
        self.assertEqual((workspace / 'provider-effects').read_text(), 'validator\n')
        self.stop_controller(workspace, controller)

    def test_actual_question_revised_proposal_claude_host(self):
        installed, workspace = self.installed('claude'), self.workspace('claude')
        controller = self.start_controller(workspace)
        self.subject, self.admission_only = 'SUBJECT_ACCEPT', True
        cached = self.settle(installed, workspace, 'semantic-cached-admission', {'admitted'})
        self.assertEqual(cached['admission']['semantic'], 'accepted')
        self.subject, self.admission_only = 'SUBJECT_CLARIFY', False
        deadline = time.monotonic() + 120
        while True:
            result = self.dispatch(installed, workspace, 'semantic-question')
            self.assertEqual(result['status'], 'waiting', result)
            if result.get('admission', {}).get('pending', {}).get('phase') == 'question':
                self.assertEqual(result['admission']['semantic'], 'needs_clarification')
                self.assertTrue(result['admission']['assessment']['uncertainties'])
                self.assertIsNotNone(result['admission']['assessment']['validator'])
            if result.get('admission', {}).get('gate'):
                break
            self.assertLess(time.monotonic(), deadline, result)
            time.sleep(.05)
        question = result['admission']['gate']
        self.reject_scope_bypasses(installed, workspace, 'semantic-question')
        self.assertEqual(self.dispatch(installed, workspace, 'semantic-question')['admission']['gate'], question)
        self.assertEqual((workspace / 'provider-effects').read_text(), 'validator\nvalidator\n')
        self.stop_controller(workspace, controller)
        controller = self.start_controller(workspace)
        self.assertEqual(self.dispatch(installed, workspace, 'semantic-question')['admission']['gate'], question)
        self.assertEqual((workspace / 'provider-effects').read_text(), 'validator\nvalidator\n')
        answer = self.base / 'answer.json'
        answer.write_text(json.dumps({'action': 'replace', 'path': 'invocation.prompts[0].text',
                                     'text': 'ANSWER_SETTLED'}))
        runs = self.command(workspace, 'list')['items']
        question_runs = [run for run in runs if run['status'] == 'waiting']
        self.assertEqual(len(question_runs), 1, runs)
        self.command(workspace, 'answer', '--gate', question['gate_id'], '--evidence-id', question['evidence_id'],
                     '--answer-id', 'answer-1', '--answer-file', str(answer), question_runs[0]['id'])
        final = self.settle(installed, workspace, 'semantic-question', {'complete'})
        self.assertEqual(final['status'], 'complete')
        self.assertEqual(final['admission']['proposal']['invocation']['prompts'][0]['text'], 'ANSWER_SETTLED')
        self.assertEqual(final['admission']['clarifications'][0]['answer_id'], 'answer-1')
        self.assertEqual((workspace / 'provider-effects').read_text(), 'validator\nvalidator\nvalidator\ntarget\n')
        self.assertEqual(self.settle(installed, workspace, 'semantic-question', {'complete'}), final)
        self.stop_controller(workspace, controller)


class FixtureDeadline(unittest.TestCase):
    def test_semantic_cleanup_disarms_local_deadline_before_registered_process_cleanups(self):
        with patch.object(signal, 'setitimer') as cancel:
            InstalledSemanticEngine.tearDown(object())
        cancel.assert_called_once_with(signal.ITIMER_REAL, 0)
