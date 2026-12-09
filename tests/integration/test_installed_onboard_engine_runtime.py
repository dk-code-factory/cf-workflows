"""Tests that require the real agent-workflow engine."""
from test_installed_onboard_engine import *
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import unittest
from cf_workflows import acceptance, admission, configuration, recovery, writes
from tests import test_installed_configuration_engine_runtime as changes
from tests import test_installed_session_engine_runtime as sessions
from tests.test_installed_dispatch_engine_runtime import snapshot
import test_installed_onboard_engine as _offline

@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE'), 'set CF_PLAN_ENGINE to the recorded pinned CLI')
class InstalledOnboardEngine(sessions.InstalledSessionEngine):
    public_skill = 'dk-repo-onboard'
    test_both_hosts_complete_reopen_and_restart_without_another_provider_turn = None
    test_assertion_cleanup_stops_cold_started_replacement_after_tracked_process_exits = None
    settle = changes.InstalledConfigurationEngine.settle

    def workspace(self, host):
        workspace = super().workspace(host)
        (workspace / 'bridge/bridge.mjs').write_text(ONBOARD_BRIDGE)
        (workspace / 'AGENTS.md').write_text(ROOT_TEXT)
        (workspace / 'sub').mkdir()
        (workspace / 'sub/AGENTS.md').write_text(SUB_TEXT)
        return workspace

    def request(self):
        result = super().request()
        instruction = 'ONBOARD_INCOMPLETE' if getattr(self, 'incomplete', False) else 'ONBOARD'
        result['inputs']['mode'] = 'onboard'
        result['inputs']['prompt'] = instruction
        result['inputs']['input']['request']['instructions'] = instruction
        del result['inputs']['input']['phase']
        return result

    def observed(self, workspace):
        path = workspace / 'onboard-provider.jsonl'
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def exercise_onboard(self, host):
        installed, workspace = self.installed(host), self.workspace(host)
        original = snapshot(installed)
        saved = acceptance.locations(self.environment)['configuration']
        baseline = configuration.empty_configuration()
        baseline['scopes'] = [{'id': 'repo', 'selector': {'kind': 'repository',
            'id': 'github.com/fixture/repository'}, 'options': {'tasks': ['address-feedback']},
            'permissions': {'push': True}, 'skills': [], 'preferences': [], 'prompts': []}]
        writes.FileStore(saved).write(None, baseline)
        saved_bytes = saved.read_bytes()
        controller = self.start_controller(workspace)
        request_id = 'onboard-' + host
        status = 'incomplete' if getattr(self, 'incomplete', False) else 'complete'
        result = self.settle(installed, workspace, request_id, {status})
        self.assertEqual(result['report']['outcome']['authority'], 'none')
        self.assertEqual(result['report']['outcome']['saved'], [])
        self.assertTrue(result['report']['configuration'])
        self.assertEqual({source['selection'] for source in result['report']['sources']}, {'selected', 'unselected'})
        self.assertFalse(any(permission['effective'] for permission in result['admission']['snapshot']['permissions'].values()))
        if status == 'incomplete':
            self.assertTrue(any(gap['subject'] == 'sub/AGENTS.md' for gap in result['report']['gaps']))
        else:
            self.assertEqual(result['report']['gaps'], [])
            self.assertEqual({rule['authority'] for rule in result['report']['rules']},
                             {'selected repository rule', 'evidence only'})
        self.assertEqual(self.dispatch(installed, workspace, request_id), result)
        run_id = self.evidence(workspace)
        observed = self.observed(workspace)
        self.assertEqual(len(observed), 1)
        self.assertEqual(saved.read_bytes(), saved_bytes)
        self.assertFalse(acceptance.locations(self.environment)['ledger'].exists())
        self.stop_controller(workspace, controller)
        state_home = Path(self.environment['XDG_STATE_HOME'])
        backup = self.base / 'onboard backup'
        manifest = recovery.backup(state_home, backup, configuration=saved)
        self.assertIsNone(manifest['engine'])
        shutil.rmtree(state_home / recovery.SUITE_DIR)
        saved.unlink()
        recovery.restore(backup, state_home, configuration=saved)
        controller = self.start_controller(workspace)
        self.assertEqual(self.dispatch(installed, workspace, request_id), result)
        self.assertEqual(self.evidence(workspace), run_id)
        self.assertEqual(self.observed(workspace), observed)
        self.assertEqual(saved.read_bytes(), saved_bytes)
        self.assertFalse(acceptance.locations(self.environment)['ledger'].exists())
        self.assertEqual(snapshot(installed), original)
        self.assertFalse(self.forbidden.exists())
        self.stop_controller(workspace, controller)
        print('onboard_component_evidence ' + json.dumps({'host': host, 'skill': self.public_skill,
            'status': result['status'], 'freshness': result['freshness'], 'native_run': run_id,
            'session_id': result['session_id'], 'native_refs': result['evidence_refs'],
            'engine_sha256': hashlib.sha256(Path(self.cli).read_bytes()).hexdigest(),
            'package_snapshot_sha256': admission.digest(original),
            'configuration_sha256': hashlib.sha256(saved_bytes).hexdigest(),
            'report_sha256': admission.digest(result['report']), 'provider_turns': 1,
            'restored_provider_turns': len(self.observed(workspace)),
            'cleanup': 'controller_stopped', 'provider': 'scripted-local-sdk-protocol',
            'live_qualification': False}, sort_keys=True))

    def test_codex_original_report_and_saved_subject_survive_restore(self):
        self.exercise_onboard('codex')

    def test_claude_original_report_and_saved_subject_survive_restore(self):
        self.exercise_onboard('claude')

    def test_incomplete_original_report_remains_incomplete_after_restore(self):
        self.incomplete = True
        self.exercise_onboard('claude')
