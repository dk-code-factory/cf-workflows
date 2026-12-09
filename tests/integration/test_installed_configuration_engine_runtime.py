"""Tests that require the real agent-workflow engine."""
from test_installed_configuration_engine import *
from contextlib import closing
import copy
import json
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
from cf_workflows import acceptance, admission, configuration, writes
from tests import test_installed_session_engine_runtime as sessions
from tests.test_installed_dispatch_engine_runtime import snapshot
import test_installed_configuration_engine as _offline

@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE'), 'set CF_PLAN_ENGINE to the recorded pinned CLI')
class InstalledConfigurationEngine(sessions.InstalledSessionEngine):
    # Reuse lifecycle/build helpers without selecting their separate test cases.
    test_both_hosts_complete_reopen_and_restart_without_another_provider_turn = None
    test_assertion_cleanup_stops_cold_started_replacement_after_tracked_process_exits = None

    def tearDown(self):
        signal.setitimer(signal.ITIMER_REAL, 0)

    def start_controller(self, workspace):
        return super().start_controller(workspace, ready_timeout=30)

    def stop_controller(self, workspace, process):
        return super().stop_controller(workspace, process, shutdown_timeout=30)

    def workspace(self, host):
        workspace = super().workspace(host)
        self.assertEqual(CONFIGURATION_BRIDGE.count('0.3.332'), 2)
        (workspace / 'bridge/bridge.mjs').write_text(CONFIGURATION_BRIDGE.replace('0.3.332', '0.3.334'))
        # The default role is deliberately Codex. Only the explicit Claude role
        # can execute a configuration/validation subsidiary; no union of tools.
        (workspace / 'agents.yml').write_text('agent-runtime: a-codex\nagents:\n'
            '  a-codex:\n    provider: codex-app-server\n    sandbox: workspace-write\n'
            '    model: configured-codex\n    command: ' + json.dumps(str(self.tools / 'codex')) + '\n'
            '    authentication: {mode: native, credential-env: INSTALLED_FIXTURE_TOKEN}\n'
            '  z-claude:\n    provider: claude-sdk\n    bridge: bridge/bridge.mjs\n'
            '    model: configured-model\n    tools: []\n'
            '    authentication: {mode: native, credential-env: INSTALLED_FIXTURE_TOKEN}\n')
        return workspace

    def request(self):
        instruction = getattr(self, 'instruction', 'SAVE_SETTINGS')
        target = ({'repository': 'github.com/fixture/repository'} if getattr(self, 'repository_only', False)
                  else {'pr': 'https://github.com/fixture/repository/pull/7'})
        return {'inputs': {'mode': 'change', 'prompt': instruction, 'model': '', 'turns': 8,
            'input': {'schema_version': 1, 'request': {**target, 'instructions': instruction},
                'deployment': {'controller': {'run-timeout': '2h'},
                    'execution': {'mode': 'container', 'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
                    'agents': {'a-codex': {'provider': admission.CODEX_PROVIDER, 'sandbox': 'workspace-write'},
                               'z-claude': {'provider': admission.CLAUDE_PROVIDER, 'sandbox': 'read-only'}}},
                'configuration': None}}}

    def settle(self, installed, workspace, request_id, statuses):
        deadline = time.monotonic() + 120
        while True:
            result = self.dispatch(installed, workspace, request_id)
            if result['status'] in statuses:
                return result
            self.assertEqual(result['status'], 'waiting', result)
            self.assertLess(time.monotonic(), deadline, result)
            time.sleep(.05)

    def observed(self, workspace):
        path = workspace / 'configuration-provider.jsonl'
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def slots(self):
        state = acceptance.locations(self.environment)['ledger'].parent / 'installed-sessions'
        found = []
        for path in sorted(state.glob('*/semantic/sessions.sqlite3')):
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as database:
                found.extend(json.loads(row[0]) for row in database.execute(
                    'SELECT content FROM session_slots ORDER BY sequence'))
        return found

    def assert_slots(self, expected):
        slots = self.slots()
        self.assertEqual(len(slots), expected, slots)
        for slot in slots:
            session = slot['session']
            self.assertEqual(session['native_role'], 'z-claude')
            self.assertTrue(slot['attempted'])
            self.assertTrue(slot['run_id'])
            if session['purpose'] == 'configuration':
                self.assertEqual((session['result_workflow'], session['result_job'], session['result_step']),
                                 ('workflows/configure-change.yml', 'change', 'session'))
            else:
                self.assertIn(session['purpose'], ('validation', 'clarification'))
        self.assertEqual(len({slot['session']['correlation_key'] for slot in slots}), len(slots))
        return slots

    def exercise(self, host):
        installed, workspace = self.installed(host), self.workspace(host)
        original = snapshot(installed)
        controller = self.start_controller(workspace)
        request_id = 'saved-change-' + host
        deadline = time.monotonic() + 90
        while not self.observed(workspace):
            pending = self.dispatch(installed, workspace, request_id)
            self.assertEqual(pending['status'], 'waiting', pending)
            self.assertLess(time.monotonic(), deadline, pending)
            time.sleep(.05)
        original_slots = self.assert_slots(1)
        for _ in range(2):
            self.assertEqual(self.dispatch(installed, workspace, request_id)['status'], 'waiting')
        self.assertEqual(self.slots(), original_slots)
        self.assertEqual([item['kind'] for item in self.observed(workspace)], ['configuration'])
        self.assertFalse(acceptance.locations(self.environment)['configuration'].exists())
        (workspace / 'release-configuration').touch()
        applied = self.settle(installed, workspace, request_id, {'applied'})
        self.assertEqual(applied['write']['status'], 'applied', applied)
        self.assertTrue(any(ref.startswith('prospective:') for ref in applied['evidence_refs']))
        self.assertEqual([item['kind'] for item in self.observed(workspace)], ['configuration', 'validation'])
        self.assert_slots(2)
        configuration_path = acceptance.locations(self.environment)['configuration']
        first_bytes = configuration_path.read_bytes()
        saved = json.loads(first_bytes)
        self.assertEqual(saved['scopes'][0]['permissions'], {'push': True})
        self.assertEqual(saved['scopes'][0]['prompts'],
                         [{'id': 'focused', 'slot': 'additional', 'text': 'Keep changes focused.'}])
        # Discard a real completed public response: a caller that loses its
        # acknowledgement reopens the original intent, with no native restart.
        self.dispatch(installed, workspace, request_id)
        reopened = self.dispatch(installed, workspace, request_id)
        self.assertEqual(reopened['write']['intent_id'], applied['write']['intent_id'])
        self.assertEqual(configuration_path.read_bytes(), first_bytes)
        self.assertEqual(len(self.observed(workspace)), 2)
        self.stop_controller(workspace, controller)
        controller = self.start_controller(workspace)
        self.assertEqual(self.dispatch(installed, workspace, request_id)['status'], 'applied')
        self.assertEqual(len(self.observed(workspace)), 2)
        self.finish(installed, workspace, original, controller, slots=2)

    def exercise_question(self, host):
        installed, workspace = self.installed(host), self.workspace(host)
        original = snapshot(installed)
        controller = self.start_controller(workspace)
        configuration_path = acceptance.locations(self.environment)['configuration']
        # Explicit fixture content, without fabricated semantic/native receipts.
        # The real proposal must change push=True to False and assess its exact
        # saved prompt before the CAS writer. The initial revision stays intact
        # until the original gate's answer is applied.
        baseline = configuration.empty_configuration()
        baseline['scopes'] = [{'id': 'repo',
            'selector': {'kind': 'repository', 'id': 'github.com/fixture/repository'},
            'options': {}, 'permissions': {'push': True}, 'skills': [], 'preferences': [],
            'prompts': [{'id': 'focused', 'slot': 'additional', 'text': 'Keep changes focused.'}]}]
        writes.FileStore(configuration_path).write(None, baseline)
        first_bytes = configuration_path.read_bytes()
        self.assertFalse(acceptance.locations(self.environment)['ledger'].exists())
        self.instruction = 'ASK_QUESTION'
        question_id = 'saved-question-' + host
        deadline = time.monotonic() + 90
        while True:
            question = self.dispatch(installed, workspace, question_id)
            self.assertEqual(question['status'], 'waiting', question)
            if question.get('gate'):
                break
            self.assertLess(time.monotonic(), deadline, question)
            time.sleep(.05)
        gate = question['gate']
        question_slots = self.assert_slots(2)
        self.assertEqual(self.dispatch(installed, workspace, question_id)['gate'], gate)
        self.assertEqual(self.slots(), question_slots)
        self.assertEqual(configuration_path.read_bytes(), first_bytes)
        [run] = [run for run in self.command(workspace, 'list')['items'] if run['status'] == 'waiting']
        answer = self.base / 'saved configuration answer.json'
        answer.write_text(json.dumps({'choice': 'save'}))
        self.command(workspace, 'answer', '--gate', gate['gate_id'], '--evidence-id', gate['evidence_id'],
                     '--answer-id', 'saved-answer-1', '--answer-file', str(answer), run['id'])
        final = self.settle(installed, workspace, question_id, {'applied'})
        self.assertEqual(final['write']['status'], 'applied', final)
        self.assertNotEqual(configuration_path.read_bytes(), first_bytes)
        self.assertEqual(json.loads(configuration_path.read_bytes())['scopes'][0]['permissions'], {'push': False})
        observed = self.observed(workspace)
        self.assertEqual([item['kind'] for item in observed],
                         ['configuration', 'configuration', 'validation'])
        claims = [item['task']['claim'] for item in observed if item['kind'] == 'configuration']
        self.assertEqual(len(set(claims)), 2)
        self.assertEqual(self.dispatch(installed, workspace, question_id)['status'], 'applied')
        self.assertEqual(self.observed(workspace), observed)
        self.finish(installed, workspace, original, controller, slots=4)

    def finish(self, installed, workspace, original, controller, *, slots):
        final_slots = self.assert_slots(slots)
        runs = self.command(workspace, 'list')['items']
        self.assertEqual({run['id'] for run in runs}, {slot['run_id'] for slot in final_slots},
                         'a configured main or replacement run escaped the subsidiary journal')
        self.assertTrue(all(run['status'] == 'succeeded' for run in runs), runs)
        ledger = acceptance.Ledger(acceptance.locations(self.environment)['ledger'])
        try:
            self.assertEqual([(intent['status'], intent['dispatches']) for intent in ledger.writes()],
                             [('applied', 1)])
        finally:
            ledger.close()
        self.assertEqual(snapshot(installed), original)
        self.assertFalse(self.forbidden.exists())
        self.stop_controller(workspace, controller)

    def test_codex_generated_host_saved_change_reentry_and_restart(self):
        self.exercise('codex')

    def test_claude_generated_host_saved_change_reentry_and_restart(self):
        self.exercise('claude')

    def test_repository_only_codex_host_saved_change_reentry_and_restart(self):
        self.repository_only = True
        self.exercise('codex')

    def test_repository_only_claude_host_saved_change_reentry_and_restart(self):
        self.repository_only = True
        self.exercise('claude')

    def test_codex_generated_host_question_reentry_and_answer(self):
        self.exercise_question('codex')

    def test_claude_generated_host_question_reentry_and_answer(self):
        self.exercise_question('claude')

    def test_repository_only_codex_host_question_reentry_and_answer(self):
        self.repository_only = True
        self.exercise_question('codex')

    def test_repository_only_claude_host_question_reentry_and_answer(self):
        self.repository_only = True
        self.exercise_question('claude')
