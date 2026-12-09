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
from tests import test_installed_configuration_engine_runtime as changes
from tests import test_installed_session_engine_runtime as sessions
from tests.test_installed_dispatch_engine_runtime import snapshot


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




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
