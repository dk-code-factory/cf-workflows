"""Tests that require the real agent-workflow engine."""
from test_installed_preferences_engine import *
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import time
import unittest
from cf_workflows import acceptance, admission, recovery
from tests import test_installed_configuration_engine_runtime as changes
from tests.test_installed_dispatch_engine_runtime import snapshot
import test_installed_preferences_engine as _offline


def preferences_bridge():
    # Retain the existing SDK handshake and strict role/policy checks. Change
    # only the original entry and its exact typed proposal/assessment subject.
    replacements = {
        "task.skill !== 'cf-workflows:dk-config'": "task.skill !== 'cf-workflows:dk-preferences'",
        "operations.push({op:'set_permission',scope:'repo',action:'push',value:task.instructions === 'SAVE_SETTINGS'});\n"
        "    operations.push({op:'set_prompt',scope:'repo',record:{id:'focused',slot:'additional',text:'Keep changes focused.'}});":
        "operations.push({op:'set_preference',scope:'repo',record:{text:" + json.dumps(TEXT) +
        ",include:" + json.dumps(INCLUDE) + ",exclude:" + json.dumps(EXCLUDE) + "}});",
        "task.input.custom.prompts[0].text !== 'Keep changes focused.'":
        "task.input.custom.prompts[0].text !== " + json.dumps(TEXT) +
        " || JSON.stringify(task.input.custom.prompts[0].scope.applies_to) !== '[\"review\"]'",
    }
    result = changes.CONFIGURATION_BRIDGE
    for original, revised in replacements.items():
        if result.count(original) != 1:
            raise AssertionError('preferences bridge base changed: ' + original)
        result = result.replace(original, revised)
    return result


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE'), 'set CF_PLAN_ENGINE to the recorded pinned CLI')
class InstalledPreferencesEngine(changes.InstalledConfigurationEngine):
    public_skill = 'dk-preferences'
    # Inherit lifecycle helpers, never the sibling entry's acceptance methods.
    test_codex_generated_host_saved_change_reentry_and_restart = None
    test_claude_generated_host_saved_change_reentry_and_restart = None
    test_repository_only_codex_host_saved_change_reentry_and_restart = None
    test_repository_only_claude_host_saved_change_reentry_and_restart = None
    test_codex_generated_host_question_reentry_and_answer = None
    test_claude_generated_host_question_reentry_and_answer = None
    test_repository_only_codex_host_question_reentry_and_answer = None
    test_repository_only_claude_host_question_reentry_and_answer = None

    def workspace(self, host):
        workspace = super().workspace(host)
        (workspace / 'bridge/bridge.mjs').write_text(PREFERENCES_BRIDGE)
        return workspace

    def request(self):
        self.repository_only = True
        result = super().request()
        result['inputs']['input']['options'] = {'default_applies_to': ['review']}
        return result

    def exercise_preferences(self, host):
        installed, workspace = self.installed(host), self.workspace(host)
        original = snapshot(installed)
        controller = self.start_controller(workspace)
        request_id = 'saved-preference-' + host
        deadline = time.monotonic() + 90
        while not self.observed(workspace):
            pending = self.dispatch(installed, workspace, request_id)
            self.assertEqual(pending['status'], 'waiting', pending)
            self.assertLess(time.monotonic(), deadline, pending)
            time.sleep(.05)
        original_slots = self.assert_slots(1)
        self.assertEqual(self.dispatch(installed, workspace, request_id)['status'], 'waiting')
        self.assertEqual(self.slots(), original_slots)
        self.assertFalse(acceptance.locations(self.environment)['configuration'].exists())
        (workspace / 'release-configuration').touch()
        applied = self.settle(installed, workspace, request_id, {'applied'})
        self.assertEqual(applied['write']['status'], 'applied', applied)
        configuration_path = acceptance.locations(self.environment)['configuration']
        saved_bytes = configuration_path.read_bytes()
        [scope] = json.loads(saved_bytes)['scopes']
        [preference] = scope['preferences']
        self.assertEqual((preference['text'], preference['include'], preference['exclude'],
                          preference['applies_to'], preference['condition']),
                         (TEXT, INCLUDE, EXCLUDE, ['review'], None))
        self.assertRegex(preference['id'], r'^pref-[0-9a-f]{16}$')
        self.assertEqual((scope['permissions'], scope['prompts']), ({}, []))
        observed, slots = self.observed(workspace), self.assert_slots(2)
        self.assertEqual([item['kind'] for item in observed], ['configuration', 'validation'])
        self.assertEqual(observed[0]['task']['skill'], 'cf-workflows:dk-preferences')
        self.assertEqual(observed[1]['task']['input']['custom']['prompts'][0]['scope']['applies_to'], ['review'])
        reopened = self.dispatch(installed, workspace, request_id)
        self.assertEqual(reopened['write']['intent_id'], applied['write']['intent_id'])
        self.stop_controller(workspace, controller)

        # Engine state stays in the separate target repository. Delete and
        # restore all suite state and the canonical saved preference, then use
        # the original native receipts after a cold controller restart.
        state_home = Path(self.environment['XDG_STATE_HOME'])
        backup = self.base / 'preferences backup'
        manifest = recovery.backup(state_home, backup, configuration=configuration_path)
        self.assertIsNone(manifest['engine'])
        self.assertTrue(any(row['store'] == 'installed_semantic' for row in manifest['stores'].values()))
        shutil.rmtree(state_home / recovery.SUITE_DIR)
        configuration_path.unlink()
        recovery.restore(backup, state_home, configuration=configuration_path)
        self.assertEqual(configuration_path.read_bytes(), saved_bytes)
        journal = recovery.upgrade(state_home, configuration=configuration_path)
        self.assertEqual(journal['status'], 'applied')
        self.assertEqual(recovery.upgrade(state_home, configuration=configuration_path), journal)
        self.assertEqual(self.slots(), slots)
        controller = self.start_controller(workspace)
        restored = self.dispatch(installed, workspace, request_id)
        self.assertEqual(restored['status'], 'applied', restored)
        self.assertEqual(restored['write']['intent_id'], applied['write']['intent_id'])
        self.assertEqual(configuration_path.read_bytes(), saved_bytes)
        self.assertEqual(self.observed(workspace), observed)
        self.assertEqual(self.slots(), slots)
        self.finish(installed, workspace, original, controller, slots=2)
        # Keep actual identities in the selected test's retained log before the
        # disposable databases and target repository are removed by cleanup.
        print('preferences_component_evidence ' + json.dumps({
            'host': host, 'skill': self.public_skill,
            'engine_sha256': hashlib.sha256(Path(self.cli).read_bytes()).hexdigest(),
            'package_snapshot_sha256': admission.digest(original),
            'configuration_sha256': hashlib.sha256(saved_bytes).hexdigest(),
            'preference_id': preference['id'], 'write_intent': applied['write']['intent_id'],
            'native_runs': [{'id': slot['run_id'], 'purpose': slot['session']['purpose'],
                             'claim': slot['session']['correlation_key']} for slot in slots],
            'provider_turns': len(observed), 'restored_provider_turns': len(self.observed(workspace)),
            'cleanup': 'controller_stopped', 'provider': 'scripted-local-sdk-protocol',
            'live_qualification': False}, sort_keys=True))

    def test_codex_preferences_result_restart_restore_and_idempotent_upgrade(self):
        self.exercise_preferences('codex')

    def test_claude_preferences_result_restart_restore_and_idempotent_upgrade(self):
        self.exercise_preferences('claude')
