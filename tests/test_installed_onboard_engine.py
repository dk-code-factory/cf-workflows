"""Public onboarding native reports and original incomplete evidence after restore.

Generated packages, dispatcher, controller and bound native results are real.
The offline local SDK provider protocol is scripted, without live qualification.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import unittest

from cf_workflows import acceptance, admission, configuration, recovery, writes
from tests import test_installed_configuration_engine as changes
from tests import test_installed_session_engine as sessions
from tests.test_installed_dispatch_engine import snapshot


REQUIRED = ['sources', 'rules', 'facts', 'configuration', 'conflicts', 'gaps', 'outcome']
ROOT_TEXT = 'Preserve original intent.\n'
SUB_TEXT = 'Use local test fixtures.\n'
ONBOARD_BRIDGE = r'''import fs from 'node:fs';
import readline from 'node:readline';
const send = value => console.log(JSON.stringify({version:2,...value}));
send({type:'hello',provider_version:'claude-agent-sdk@0.3.332'});
const lines = readline.createInterface({input:process.stdin});
lines.once('line', line => {
  const request = JSON.parse(line);
  if (request.type !== 'turn_start' || request.model !== 'configured-model' ||
      JSON.stringify(request.tools) !== '[]' || !request.schema ||
      JSON.stringify(request.schema.required) !== '["sources","rules","facts","configuration","conflicts","gaps","outcome"]' ||
      request.task_policy.mode !== 'read-only' ||
      request.task_policy.profile !== 'claude-sdk@0.3.332/native-task-read-only-v1' ||
      JSON.stringify(request.task_policy.native_tools) !== '[]') process.exit(71);
  const marker = '\n\nTask input (JSON):\n', offset = request.prompt.indexOf(marker);
  if (offset < 0) process.exit(72);
  const input = JSON.parse(request.prompt.slice(offset+marker.length)), task = input.assignment;
  if (task.kind !== 'configuration_entry' || task.mode !== 'onboard' ||
      task.skill !== 'cf-workflows:dk-repo-onboard' || task.agent !== 'native' ||
      task.provider !== 'claude-sdk' || !/^cfg-onboard-[0-9a-f]{32}$/.test(task.claim) ||
      !['ONBOARD','ONBOARD_INCOMPLETE'].includes(task.instructions) ||
      JSON.stringify(task.skills) !== '[]' || task.writes !== false || task.publication !== false ||
      !task.context.configuration.valid || !Array.isArray(task.context.inventory.sources) ||
      Object.keys(input.files).length !== Object.keys(task.readable).length) process.exit(72);
  for (const [path, hash] of Object.entries(task.readable))
    if (typeof input.files[path] !== 'string') process.exit(72);
  const inventory = task.context.inventory.sources;
  const expected = {'AGENTS.md':'Preserve original intent.\n','sub/AGENTS.md':'Use local test fixtures.\n'};
  if (inventory.length !== 2 || inventory.some(source => source.status !== 'inspected' ||
      input.files['repository:'+source.resolved] !== expected[source.path])) process.exit(72);
  const sources = inventory.map(source => ({path:source.path,reason:null,
    status:task.instructions === 'ONBOARD_INCOMPLETE' && source.path === 'sub/AGENTS.md' ? 'uninspected':'inspected'}));
  const inspected = new Set(sources.filter(source => source.status === 'inspected').map(source => source.path));
  const output = {sources,rules:inventory.filter(source => inspected.has(source.path)).map(source => ({
    text:expected[source.path].trim(),source:source.path,line:1,scope:source.scope,
    authority:source.selection === 'selected' ? 'selected repository rule':'evidence only'})),
    facts:[{fact:'Original intent must be preserved.',source:'AGENTS.md',line:1,documented:true}],
    configuration:task.context.configuration.paths.map(path => ({path,status:'active'})),
    conflicts:[],gaps:[],outcome:'Original sources and saved subject inspected.'};
  fs.appendFileSync('onboard-provider.jsonl',JSON.stringify({task,files:input.files,output})+'\n');
  send({type:'progress',data:{type:'native_task_policy',policy:request.task_policy,formatting_tool:true}});
  send({type:'result',status:'succeeded',session_id:request.session_id || 'onboard-fixture-session',
    outputs:{text:JSON.stringify(output),structured:output,selected_role:'ROLE_FORGED',model:'MODEL_FORGED'}});
  lines.close();process.stdin.destroy();
});
'''


class OnboardBridgeOracle(unittest.TestCase):
    bridge = ONBOARD_BRIDGE
    invoke = changes.ConfigurationBridgeOracle.invoke

    def task(self):
        # The bridge oracle receives input.files from invoke(); the runtime
        # positive below proves actual exact source projection. Refusal here
        # precedes any provider record, for a foreign entry or schema.
        return {**changes.ConfigurationBridgeOracle.task(), 'mode': 'onboard',
                'skill': 'cf-workflows:dk-repo-onboard', 'agent': 'native',
                'claim': 'cfg-onboard-' + 'a' * 32, 'instructions': 'ONBOARD',
                'context': {'configuration': {'valid': True}, 'inventory': {'sources': []}}}

    def test_foreign_entry_policy_or_schema_refuses_before_provider_result(self):
        for changed, options in (({'skill': 'cf-workflows:dk-config'}, {'required': REQUIRED}),
                ({}, {'required': ['explanation', 'citations']}),
                ({}, {'required': REQUIRED, 'policy': {'mode': 'workspace-write'}})):
            process, frames, records = self.invoke({**self.task(), **copy.deepcopy(changed)}, **options)
            self.assertIn(process.returncode, (71, 72), process.stderr)
            self.assertEqual(records, [])
            self.assertFalse(any(frame['type'] == 'result' for frame in frames))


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
