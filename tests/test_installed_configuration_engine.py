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
from tests import test_installed_session_engine as sessions
from tests.test_installed_dispatch_engine import snapshot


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
        (workspace / 'bridge/bridge.mjs').write_text(CONFIGURATION_BRIDGE)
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


class ConfigurationBridgeOracle(unittest.TestCase):
    """Exercise the provider script itself before selecting an engine runtime."""
    bridge = CONFIGURATION_BRIDGE

    def test_retained_slot_reader_closes_its_database_before_returning(self):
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
