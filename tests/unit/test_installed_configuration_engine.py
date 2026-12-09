"""Public saved changes with the recorded engine and a local SDK protocol.

The controller, selected-role admission, native results, gates and CAS are real.
The scripted provider uses only Node's standard library. Codex execution and all
unconfigured helper/network commands are forbidden: main is inspected purely.
Run this selected module with CF_PLAN_ENGINE after integrating its exact pin;
an explicitly selected different source fails setup instead of qualifying it.
"""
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


REQUIRED = ['outcome', 'summary', 'operations', 'questions', 'resolutions']
CONFIGURATION_BRIDGE = r'''import fs from 'node:fs';
import readline from 'node:readline';
const send = value => console.log(JSON.stringify({version: 2, ...value}));
send({type: 'hello', provider_version: 'claude-agent-sdk@0.3.332'});
const lines = readline.createInterface({input: process.stdin});
lines.once('line', async line => {
  const request = JSON.parse(line);
  if (request.type !== 'turn_start' || JSON.stringify(request.tools) !== '[]' ||
      request.model !== 'configured-model' || !request.schema ||
      request.task_policy.mode !== 'read-only' ||
      request.task_policy.profile !== 'claude-sdk@0.3.332/native-task-read-only-v1' ||
      JSON.stringify(request.task_policy.native_tools) !== '[]') process.exit(71);
  const marker = '\n\nTask input (JSON):\n';
  const offset = request.prompt.indexOf(marker);
  if (offset < 0) process.exit(72);
  const task = JSON.parse(request.prompt.slice(offset + marker.length)).assignment;
  let value;
  let kind;
  if (JSON.stringify(request.schema.required) === '["outcome","summary","operations","questions","resolutions"]') {
    if (task.schema_version !== 1 || task.kind !== 'configuration_entry' || task.mode !== 'change' ||
        task.agent !== 'z-claude' || task.provider !== 'claude-sdk' ||
        task.skill !== 'cf-workflows:dk-config' || !/^cfgreq_[0-9a-f]{32}-[0-9a-f]{16}$/.test(task.claim) ||
        task.instructions !== 'SAVE_SETTINGS' && task.instructions !== 'ASK_QUESTION' ||
        JSON.stringify(task.skills) !== '[]' || task.writes !== false || task.publication !== false ||
        JSON.stringify(task.readable) !== '{}' || !Array.isArray(task.clarifications)) process.exit(72);
    kind = 'configuration';
    const question = task.instructions === 'ASK_QUESTION' && task.clarifications.length === 0;
    if (!question && task.instructions === 'ASK_QUESTION' &&
        (task.clarifications.length !== 1 || task.clarifications[0].value.choice !== 'save')) process.exit(72);
    const operations = [];
    if (task.context.configuration === null)
      operations.push({op:'add_scope',scope:'repo',selector:{kind:'repository',id:'github.com/fixture/repository'}});
    operations.push({op:'set_permission',scope:'repo',action:'push',value:task.instructions === 'SAVE_SETTINGS'});
    operations.push({op:'set_prompt',scope:'repo',record:{id:'focused',slot:'additional',text:'Keep changes focused.'}});
    value = {outcome:question ? 'questions' : 'proposal',summary:'Synthetic exact saved change.',
      operations:question ? [] : operations.map(item => JSON.stringify(item)),
      questions:question ? [{question:'Save this setting?',paths:['permissions.push']}] : [],resolutions:[]};
  } else if (JSON.stringify(request.schema.required) === '["verdict","summary","conflicts","uncertainties","resolved"]') {
    if (task.schema_version !== 1 || task.kind !== 'configuration_assessment' ||
        !/^cfg_[0-9a-f]{64}$/.test(task.evidence_id) || !task.input || !task.input.custom ||
        task.input.custom.prompts.length !== 1 || task.input.custom.prompts[0].text !== 'Keep changes focused.') process.exit(72);
    kind = 'validation';
    value = {verdict:'accepted',summary:'Synthetic exact assessment.',conflicts:[],uncertainties:[],resolved:[]};
  } else process.exit(72);
  fs.appendFileSync('configuration-provider.jsonl', JSON.stringify({kind,task}) + '\n');
  send({type:'progress',data:{type:'native_task_policy',policy:request.task_policy,formatting_tool:true}});
  if (kind === 'configuration' && task.instructions === 'SAVE_SETTINGS')
    while (!fs.existsSync('release-configuration')) await new Promise(resolve => setTimeout(resolve,25));
  send({type:'result',status:'succeeded',session_id:request.session_id || 'configuration-fixture-session',
    outputs:{text:JSON.stringify(value),structured:value,model:'MODEL_FORGED',
      selected_role:'ROLE_FORGED',tool_policy:{native_role:'ROLE_FORGED',grant:{mode:'MODEL_FORGED'}}}});
  lines.close(); process.stdin.destroy();
});
'''




class ConfigurationBridgeOracle(unittest.TestCase):
    """Exercise the provider script itself before selecting an engine runtime."""
    bridge = CONFIGURATION_BRIDGE

    def test_retained_slot_reader_closes_its_database_before_returning(self):
        from test_installed_configuration_engine_runtime import InstalledConfigurationEngine
        with tempfile.TemporaryDirectory(prefix='retained slot reader ') as directory:
            case = InstalledConfigurationEngine('test_codex_generated_host_saved_change_reentry_and_restart')
            case.environment = {'HOME': directory, 'XDG_STATE_HOME': directory}
            path = Path(directory) / 'cf-workflows/installed-sessions' / ('a' * 64) / 'semantic/sessions.sqlite3'
            path.parent.mkdir(parents=True)
            with closing(sqlite3.connect(path)) as database:
                database.execute('CREATE TABLE session_slots(sequence INTEGER, content TEXT)')
                database.execute('INSERT INTO session_slots VALUES(1,?)', (json.dumps({'reader': 'fixture'}),))
                database.commit()
            connect, opened = sqlite3.connect, []
            def tracked(*args, **kwargs):
                result = connect(*args, **kwargs)
                opened.append(result)
                return result
            with patch.object(sqlite3, 'connect', side_effect=tracked):
                self.assertEqual(case.slots(), [{'reader': 'fixture'}])
            self.assertEqual(len(opened), 1)
            with self.assertRaisesRegex(sqlite3.ProgrammingError, 'closed'):
                opened[0].execute('SELECT 1')

    def invoke(self, task, *, required=REQUIRED, policy=None):
        node = shutil.which('node')
        self.assertIsNotNone(node, 'the explicitly selected SDK protocol fixture requires Node')
        request = {'type': 'turn_start', 'tools': [], 'model': 'configured-model',
            'session_id': 'oracle-session', 'task_policy': policy or {'mode': 'read-only', 'native_tools': [],
                'profile': 'claude-sdk@0.3.332/native-task-read-only-v1'},
            'schema': {'required': required},
            'prompt': 'Exact fixture\n\nTask input (JSON):\n' + json.dumps({'assignment': task, 'files': {}})}
        with tempfile.TemporaryDirectory(prefix='configuration oracle ') as directory:
            bridge = Path(directory) / 'bridge.mjs'
            bridge.write_text(self.bridge)
            (Path(directory) / 'release-configuration').touch()
            completed = subprocess.run([node, str(bridge)], input=json.dumps(request) + '\n',
                cwd=directory, capture_output=True, text=True, timeout=5)
            observed = Path(directory) / 'configuration-provider.jsonl'
            records = [json.loads(line) for line in observed.read_text().splitlines()] if observed.exists() else []
        return completed, [json.loads(line) for line in completed.stdout.splitlines()], records

    @staticmethod
    def task():
        return {'schema_version': 1, 'kind': 'configuration_entry', 'mode': 'change', 'agent': 'z-claude',
            'provider': admission.CLAUDE_PROVIDER, 'skill': 'cf-workflows:dk-config',
            'claim': 'cfgreq_' + 'a' * 32 + '-' + 'b' * 16, 'instructions': 'SAVE_SETTINGS',
            'skills': [], 'writes': False, 'publication': False, 'readable': {}, 'clarifications': [],
            'context': {'configuration': None}}

    def test_proposal_is_exact_typed_strings_and_role_is_not_business_output_authority(self):
        process, frames, records = self.invoke(self.task())
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual([frame['type'] for frame in frames], ['hello', 'progress', 'result'])
        result = frames[-1]['outputs']
        self.assertEqual(result['selected_role'], 'ROLE_FORGED')
        self.assertEqual(result['structured']['outcome'], 'proposal')
        self.assertEqual(json.loads(result['structured']['operations'][0])['op'], 'add_scope')
        self.assertEqual(records, [{'kind': 'configuration', 'task': self.task()}])

    def test_question_answer_changes_only_the_exact_new_claim(self):
        task = self.task()
        task['instructions'] = 'ASK_QUESTION'
        process, frames, _ = self.invoke(task)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(frames[-1]['outputs']['structured']['outcome'], 'questions')
        task['claim'] = 'cfgreq_' + 'a' * 32 + '-' + 'c' * 16
        task['clarifications'] = [{'value': {'choice': 'save'}}]
        process, frames, _ = self.invoke(task)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(frames[-1]['outputs']['structured']['outcome'], 'proposal')

    def test_unconfigured_role_schema_policy_and_answer_fail_before_effect(self):
        for change, options in (({'agent': 'a-codex'}, {}), ({'mode': 'explain'}, {}),
                ({'instructions': 'foreign'}, {}), ({}, {'required': ['outcome']}),
                ({}, {'policy': {'mode': 'workspace-write'}}),
                ({'instructions': 'ASK_QUESTION', 'clarifications': [{'value': {'choice': 'foreign'}}]}, {})):
            with self.subTest(change=change, options=options):
                task = {**self.task(), **copy.deepcopy(change)}
                process, frames, records = self.invoke(task, **options)
                self.assertIn(process.returncode, (71, 72), process.stderr)
                self.assertFalse(any(frame['type'] == 'result' for frame in frames))
                self.assertEqual(records, [])

    def test_validator_accepts_only_the_exact_saved_prompt_subject(self):
        task = {'schema_version': 1, 'kind': 'configuration_assessment', 'evidence_id': 'cfg_' + 'a' * 64,
                'input': {'custom': {'prompts': [{'text': 'Keep changes focused.'}]}}}
        required = ['verdict', 'summary', 'conflicts', 'uncertainties', 'resolved']
        process, frames, records = self.invoke(task, required=required)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(frames[-1]['outputs']['structured']['verdict'], 'accepted')
        self.assertEqual(records, [{'kind': 'validation', 'task': task}])
        task['input']['custom']['prompts'][0]['text'] = 'foreign'
        process, frames, records = self.invoke(task, required=required)
        self.assertEqual(process.returncode, 72, process.stderr)
        self.assertEqual(records, [])
        self.assertFalse(any(frame['type'] == 'result' for frame in frames))


def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
