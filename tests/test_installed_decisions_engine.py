"""Own public decisions lifecycle with real helpers, native claims and results.

Uses the reviewed source-bound main controller. Its container boundary invokes
the real installed helpers locally; container/image execution and GitHub are
scripted boundaries. The Codex app-server provider is offline and scripted.
"""
from collections import Counter
from contextlib import closing
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import time
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission, decisions, dk_pr_fix, installed_recovery, installed_workflow_state, recovery, runtime_package
from tests import test_installed_main_engine as main
from tests.test_installed_dispatch_engine import snapshot


INSTRUCTION = 'Use the existing helper lifecycle for this PR.'
DECISION = {'id': 'helper-lifecycle', 'subject': 'Existing helper lifecycle',
    'text': INSTRUCTION, 'status': 'settled', 'scope': 'this PR', 'sources': ['instruction:request']}
ENGINE393 = ('4e7a46f847de4c562e6891e03fbd0555a9e0cdc7',
             '9ce137cdd30db307c163a935290cc6883bba965f5c8e7c1a699e012783cc6d7d')
REPORT_EXTENSION = '''
base_report = report
def report(assignment, workspace):
    assert assignment['task']['kind'] == 'decisions'
    assert assignment['task']['writes'] is False
    assert any(source['id'] == 'instruction:request' and source['authority'] == 'user'
               for source in assignment['decisions']['sources'])
    output = base_report(assignment, workspace)
    value = json.loads(output['deliverables'])
    value['decisions']['decisions'] = [DECISION]
    output['deliverables'] = json.dumps(value)
    return output
'''


class SupportingRootObservation(unittest.TestCase):
    def test_both_authenticated_observations_must_settle_before_reentry_comparison(self):
        outputs = {'complete': True, 'ready': False, 'provisional': False}
        first = {'status': 'complete', 'run_id': 'a' * 32, **outputs,
            'workflow_result': {'outputs': outputs},
            'engine_status': {'terminal': False, 'succeeded': False, 'workflow': {'status': 'running'}}}
        final = {**first, 'engine_status': {'terminal': True, 'succeeded': True,
                                         'workflow': {'status': 'succeeded'}}}
        self.dispatch = Mock(side_effect=[first, final])
        self.original_binding = Mock(return_value={'original': 'binding'})
        self.wait_status = Mock(return_value=final['engine_status'])
        result = InstalledDecisionsEngine.completed(self, Path('/install'), Path('/workspace'),
            'original', deadline=time.monotonic() + 10)
        self.assertEqual(result, final)
        self.assertEqual(self.dispatch.call_count, 2)
        self.assertEqual(self.original_binding.call_count, 3)
        self.wait_status.assert_called_once()

    def test_running_wait_changes_do_not_repeat_public_cli_reads_or_renew_end(self):
        outputs = {'complete': True, 'ready': False, 'provisional': False}
        first = {'status': 'waiting', 'run_id': 'a' * 32}
        terminal = {'terminal': True, 'succeeded': True, 'workflow': {'status': 'succeeded'}}
        final = {'status': 'complete', **first, **outputs, 'workflow_result': {'outputs': outputs},
                 'engine_status': terminal}
        final['status'] = 'complete'
        self.dispatch = Mock(side_effect=[first, final])
        binding = {'original': 'binding'}
        self.original_binding = Mock(return_value=binding)
        self.wait_status = Mock(side_effect=[None, {'terminal': False, 'succeeded': False,
            'workflow': {'status': 'running'}}, terminal])
        end = time.monotonic() + 10
        self.assertEqual(InstalledDecisionsEngine.completed(self, Path('/install'), Path('/workspace'),
            'original', deadline=end), final)
        self.assertEqual(self.dispatch.call_count, 2)
        self.assertEqual(self.wait_status.call_count, 3)
        for call in self.wait_status.call_args_list:
            self.assertEqual(call.args, (Path('/workspace'), binding, 'a' * 32))
            self.assertEqual(call.kwargs, {'end_ns': int(end * 1_000_000_000)})

    def test_wait_failure_never_becomes_public_completion(self):
        self.dispatch = Mock(return_value={'status': 'waiting', 'run_id': 'a' * 32})
        self.original_binding = Mock(return_value={'original': 'binding'})
        self.wait_status = Mock(side_effect=TimeoutError('original read end expired'))
        with self.assertRaises(TimeoutError):
            InstalledDecisionsEngine.completed(self, Path('/install'), Path('/workspace'),
                'original', deadline=time.monotonic() + 10)
        self.assertEqual(self.dispatch.call_count, 1)

    def test_wait_transport_carries_exact_original_binding_end_and_closes(self):
        root = 'a' * 32
        workflow = {'intent': {'scope': {'original': 'scope'}}, 'expected_identity': 'b' * 64}
        status = {'workflow': {'run_id': root}, 'plan_identity': 'b' * 64,
                  'terminal': True, 'succeeded': True}
        connection = Mock()
        response = connection.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps(status).encode()
        workspace = Mock()
        workspace.__truediv__ = Mock(return_value=Mock(read_text=Mock(return_value='/owned/controller.sock')))
        end = time.monotonic_ns() + 10_000_000_000
        with patch('tests.test_installed_decisions_engine.http.client.HTTPConnection', return_value=connection), \
                patch('tests.test_installed_decisions_engine.socket.socket') as sock:
            self.assertEqual(InstalledDecisionsEngine.wait_status(self, workspace,
                {'workflow': workflow}, root, end_ns=end), status)
        args = connection.request.call_args.args
        self.assertEqual(args[:2], ('POST', '/dispatcher/wait-workflow-status'))
        self.assertEqual(json.loads(args[2]), {'workflow': workflow, 'run_id': root})
        control = json.loads(args[3]['Agent-Workflow-Original-Caller-Deadline'])
        self.assertEqual(control['scope'], workflow['intent']['scope'])
        self.assertEqual(control['deadline']['end_ns'], end)
        sock.return_value.connect.assert_called_once_with('/owned/controller.sock')
        connection.close.assert_called_once()

    def test_wait_transport_refuses_foreign_root_and_closes_on_http_error(self):
        workflow = {'intent': {'scope': {}}, 'expected_identity': 'b' * 64}
        workspace = Mock()
        workspace.__truediv__ = Mock(return_value=Mock(read_text=Mock(return_value='/owned/controller.sock')))
        for http_status, root in ((409, 'a' * 32), (200, 'c' * 32)):
            connection = Mock()
            connection.getresponse.return_value.status = http_status
            connection.getresponse.return_value.read.return_value = json.dumps({'workflow': {'run_id': root},
                'plan_identity': 'b' * 64, 'terminal': True, 'succeeded': True}).encode()
            with patch('tests.test_installed_decisions_engine.http.client.HTTPConnection', return_value=connection), \
                    patch('tests.test_installed_decisions_engine.socket.socket'), self.assertRaises(AssertionError):
                InstalledDecisionsEngine.wait_status(self, workspace, {'workflow': workflow}, 'a' * 32,
                    end_ns=time.monotonic_ns() + 10_000_000_000)
            connection.close.assert_called_once()

    def test_quiet_socket_read_is_bounded_closed_and_has_no_status_authority(self):
        connection = Mock()
        connection.getresponse.side_effect = socket.timeout('quiet original root')
        workspace = Mock()
        workspace.__truediv__ = Mock(return_value=Mock(read_text=Mock(return_value='/owned/controller.sock')))
        workflow = {'intent': {'scope': {}}, 'expected_identity': 'b' * 64}
        with patch('tests.test_installed_decisions_engine.http.client.HTTPConnection', return_value=connection), \
                patch('tests.test_installed_decisions_engine.socket.socket') as sock:
            self.assertIsNone(InstalledDecisionsEngine.wait_status(self, workspace, {'workflow': workflow},
                'a' * 32, end_ns=time.monotonic_ns() + 120_000_000_000))
        sock.return_value.settimeout.assert_called_once_with(20)
        connection.close.assert_called_once()


@unittest.skipUnless(os.environ.get('CF_MAIN_CONTROLLER') and os.environ.get('CF_PLAN_ENGINE'),
                     'set CF_MAIN_CONTROLLER and CF_PLAN_ENGINE to the source-bound fixture build')
class InstalledDecisionsEngine(main.InstalledMainEngine):
    public_skill = 'dk-pr-decisions'
    test_codex_full_default_main_original_root = None
    test_claude_full_default_main_original_root = None

    def setUp(self):
        selected = os.environ.get('CF_SUPPORT_ENGINE_TUPLE', 'recorded-package-v1')
        self.assertIn(selected, ('recorded-package-v1', 'engine393-v1'))
        self.component_tuple = selected
        if selected == 'engine393-v1':
            # This explicit component tuple does not change the package pin or
            # its qualification. The original harness still validates the CLI,
            # controller bytes, independent receipt hash and reviewed overlay.
            with patch.object(main.build_check, 'TOOLCHAIN_COMMIT', ENGINE393[0]), \
                    patch.object(main, 'SOURCE_FINGERPRINT', ENGINE393[1]):
                super().setUp()
        else:
            super().setUp()

    def workspace(self, host, installed):
        workspace, spec = super().workspace(host, installed)
        reports = workspace / '.git/cf-fixture/reports.py'
        reports.write_text(reports.read_text() + '\nDECISION = ' + repr(DECISION) + '\n' + REPORT_EXTENSION)
        return workspace, spec

    def start_controller(self, workspace, spec):
        return super().start_controller(workspace, spec, ready_timeout=30)

    def installed(self, host):
        if self.component_tuple == 'recorded-package-v1':
            return super().installed(host)
        stage = runtime_package.stage
        def component_stage(destination):
            staged = stage(destination)
            descriptor = staged / 'plugin.yaml'
            text = descriptor.read_text()
            original = 'engine-version: "0.2.15"'
            if original not in text:
                original = 'engine-version: 0.2.15'
            self.assertEqual(text.count(original), 1)
            descriptor.write_text(text.replace(original, 'engine-version: "0.2.19"'))
            source = staged / runtime_package.MODULES / 'source-installation.json'
            record = json.loads(source.read_text())
            record['descriptor'] = descriptor.read_text()
            source.write_text(json.dumps(record, sort_keys=True, indent=2) + '\n')
            dk_pr_fix.write_closure(staged)
            return staged
        with patch.object(runtime_package, 'stage', side_effect=component_stage):
            return super().installed(host)

    def dispatch(self, installed, workspace, request_id, *, deadline=None):
        request = self.base / (request_id + '.json')
        request.write_text(json.dumps({'inputs': {'schema_version': 1, 'kind': 'cf-workflows-admission',
            'phase': 'run', 'request': {'pr': 'https://github.com/fixture/repository/pull/7',
                'instructions': INSTRUCTION},
            'deployment': {'controller': {'run-timeout': '2h'},
                'execution': {'mode': 'container', 'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
                'agents': {'selected': {'provider': admission.CODEX_PROVIDER, 'sandbox': 'workspace-write'}}},
            'configuration': None}}))
        remaining = deadline - time.monotonic() if deadline is not None else 60
        self.assertGreater(remaining, 0, 'decisions original root exceeded its component deadline')
        completed = subprocess.run([self.cli, 'plugin', 'dispatch', '--plugin-root', str(installed),
            '--workspace', str(workspace), '--request-id', request_id, '--request-file', str(request), self.public_skill],
            cwd=workspace, env=self.environment, capture_output=True, text=True, timeout=min(60, remaining))
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertNotIn(self.environment['INSTALLED_FIXTURE_TOKEN'], completed.stdout + completed.stderr)
        (self.base / ('latest ' + workspace.name + '.json')).write_text(completed.stdout)
        return json.loads(completed.stdout)

    def original_binding(self, installed, workspace, request_id):
        key = installed_recovery.request_key({'workspace': str(workspace),
            'request_id': request_id, 'skill': self.public_skill})
        retained = Path(self.environment['XDG_STATE_HOME']) / 'cf-workflows/installed-sessions' / key
        saved = json.loads((retained / 'workflows' / (key + '.json')).read_text())
        installed_workflow_state.validate(saved, retained, saved['binding']['scope'])
        self.assertEqual(saved['binding']['scope']['skill'], self.public_skill)
        self.assertIs(saved['attempted'], True)
        self.assertEqual(saved['binding']['request_inputs_digest'],
            admission.digest(json.loads((self.base / (request_id + '.json')).read_text())['inputs']))
        return saved

    def completed(self, installed, workspace, request_id, *, deadline):
        result, binding, root = None, None, None
        end_ns = int(deadline * 1_000_000_000)
        settled = False
        while True:
            # Public admission and public completion remain mandatory. Between
            # them use the authenticated original-root wait, not repeated CLI
            # preparation, package inspection and retained-state validation.
            if result is None or settled:
                result = self.dispatch(installed, workspace, request_id, deadline=deadline)
            self.assertIn(result['status'], ('waiting', 'complete'), result)
            self.assertNotIn(result.get('engine_status', {}).get('workflow', {}).get('status'),
                             ('needs_attention', 'failed', 'canceled'), result)
            self.assertIn('run_id', result, result)
            if root is None:
                root, binding = result['run_id'], self.original_binding(installed, workspace, request_id)
            self.assertEqual(result['run_id'], root)
            self.assertEqual(self.original_binding(installed, workspace, request_id), binding)
            if result['status'] == 'complete':
                self.assertTrue(result['complete'], result)
                self.assertFalse(result['provisional'], result)
                self.assertEqual(result['workflow_result']['outputs'],
                                 {name: result[name] for name in ('complete', 'ready', 'provisional')})
                # Status and output are separate authenticated observations.
                # A short root can finish between them; retain the same root
                # and wait until both observations are terminal/succeeded.
                if result['engine_status']['terminal'] and result['engine_status']['succeeded']:
                    return result
            self.assertLess(time.monotonic(), deadline, result)
            status = self.wait_status(workspace, binding, root, end_ns=end_ns)
            if status is None:
                continue  # A bounded socket read timed out; the original end is unchanged.
            self.assertNotIn(status['workflow']['status'], ('needs_attention', 'failed', 'canceled'), status)
            settled = status['terminal'] and status['succeeded']

    def wait_status(self, workspace, binding, root, *, end_ns):
        remaining = (end_ns - time.monotonic_ns()) / 1_000_000_000
        self.assertGreater(remaining, 0, 'original component wait end expired')
        workflow = binding['workflow']
        control = {'scope': workflow['intent']['scope'], 'deadline': {'version': 1,
            'clock': 'linux-clock-monotonic-v1', 'end_ns': end_ns,
            'boot_id': Path('/proc/sys/kernel/random/boot_id').read_text().strip()}}
        address = (workspace / '.agent-workflow/controller.address').read_text().strip()
        # The controller has a 30-second response-write bound. Cancel a quiet
        # read before it expires, then wait again under the SAME original end.
        timeout = min(20, remaining)
        connection = http.client.HTTPConnection('controller', timeout=timeout)
        try:
            connection.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            connection.sock.settimeout(timeout)
            connection.sock.connect(address)
            connection.request('POST', '/dispatcher/wait-workflow-status',
                json.dumps({'workflow': workflow, 'run_id': root}),
                {'Content-Type': 'application/json',
                 'Agent-Workflow-Original-Caller-Deadline': json.dumps(control)})
            response = connection.getresponse()
            raw = response.read((1 << 20) + 1)
            self.assertEqual(response.status, 200, raw[:4096])
            self.assertLessEqual(len(raw), 1 << 20)
            status = json.loads(raw)
        except socket.timeout:
            return None
        finally:
            connection.close()
        self.assertEqual(status['workflow']['run_id'], root)
        self.assertEqual(status['plan_identity'], workflow['expected_identity'])
        self.assertIs(type(status['terminal']), bool)
        self.assertIs(type(status['succeeded']), bool)
        return status

    def observations(self, workspace, spec):
        config = json.loads(spec.read_text())
        calls = [json.loads(line) for line in Path(config['log']).read_text().splitlines()]
        executed = [call for call in calls if call['phase'] == 'execute']
        operations = Counter(call['input']['operation'] if call['operation'] == 'invoke'
                             else call['operation'] for call in executed)
        keys = [call['context']['operation_key'] for call in executed]
        self.assertEqual(len(keys), len(set(keys)), 'helper boundary replayed')
        [preparation] = [call['input']['payload'] for call in executed
                        if call['operation'] == 'invoke' and call['input']['operation'] == 'prepare']
        self.assertEqual(preparation['controls']['tasks'], decisions.PRESET['tasks'])
        self.assertEqual(preparation['controls']['finalizers'], [])
        self.assertEqual(preparation['controls']['reviewers'], [])
        self.assertFalse(any(preparation['controls']['permissions'].values()))
        namespace = Path(config['state'])
        ledgers = [path for path in (namespace / 'runs').glob('*.sqlite') if len(path.stem) == 64]
        self.assertEqual(len(ledgers), 1)
        with closing(sqlite3.connect(ledgers[0].as_uri() + '?mode=ro', uri=True)) as db:
            claims = list(db.execute('SELECT task,state,agent FROM claims'))
            self.assertEqual(len(claims), 1)
            self.assertEqual(claims[0][1], 'complete')
            self.assertEqual(db.execute('SELECT count(*) FROM report_rejections').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM publication_effects').fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM operations WHERE state!='complete'").fetchone()[0], 0)
        [reconciliation] = list((namespace / 'runs').glob('*.reconciliation.sqlite'))
        with closing(sqlite3.connect(reconciliation.as_uri() + '?mode=ro', uri=True)) as db:
            [row] = db.execute('SELECT claim,report,value FROM results').fetchall()
        retained = json.loads(row[2])
        self.assertEqual(retained['decisions'], [DECISION])
        native = [json.loads(line) for line in (workspace / '.git/cf-fixture/native.jsonl').read_text().splitlines()]
        turns = [frame for frame in native if frame['method'] == 'turn/start']
        self.assertEqual(len(turns), 1)
        self.assertEqual(operations['native_accept'], 1)
        self.assertEqual(operations['claim'], 1)
        return {'helper_operations': dict(operations), 'helper_executions': len(executed),
                'native_turns': len(turns), 'claims': claims, 'decisions': retained, 'accepted_report': row[1]}

    def exercise_decisions(self, host):
        installed = self.installed(host)
        original = snapshot(installed)
        for name in ('workflows/decisions.yml', 'workflows/main.yml'):
            self.assertEqual((installed / name).read_bytes(), (dk_pr_fix.INSTALL / name).read_bytes())
        workspace, spec = self.workspace(host, installed)
        target_before = {name: (workspace / name).read_bytes() for name in ('AGENTS.md', 'value.py', 'agents.yml')}
        controller = self.start_controller(workspace, spec)
        request_id = 'decisions-' + host
        result = self.completed(installed, workspace, request_id, deadline=time.monotonic() + 120)
        (self.base / ('original public ' + host + '.json')).write_text(json.dumps(result, indent=2))
        observed = self.observations(workspace, spec)
        self.assertEqual(self.dispatch(installed, workspace, request_id), result)
        self.stop_controller(workspace, controller)
        state_home = Path(self.environment['XDG_STATE_HOME'])
        backup = self.base / 'decisions backup'
        recovery.backup(state_home, backup)
        # The application snapshot contains both the host state and mounted
        # helper namespace. All are this fixture's isolated, stopped writers.
        shutil.rmtree(state_home)
        recovery.restore(backup, state_home)
        controller = self.start_controller(workspace, spec)
        self.assertEqual(self.dispatch(installed, workspace, request_id), result)
        self.assertEqual(self.observations(workspace, spec), observed)
        self.assertEqual(snapshot(installed), original)
        self.assertEqual({name: (workspace / name).read_bytes() for name in target_before}, target_before)
        self.assertFalse(self.forbidden.exists())
        self.stop_controller(workspace, controller)
        evidence = {'host': host, 'skill': self.public_skill, 'root': result['run_id'],
            'component_tuple': self.component_tuple,
            'outputs': result['workflow_result']['outputs'], 'engine_sha256': hashlib.sha256(Path(self.cli).read_bytes()).hexdigest(),
            'controller_sha256': hashlib.sha256(self.controller.read_bytes()).hexdigest(),
            'package_snapshot_sha256': admission.digest(original), **observed,
            'cleanup': 'owned_controller_stopped', 'release_qualification': False,
            'boundaries': 'scripted provider, GitHub and local helper/container boundary'}
        (self.base / ('decisions qualification ' + host + '.json')).write_text(json.dumps(evidence, indent=2))
        print('decisions_component_evidence ' + json.dumps(evidence, sort_keys=True))

    def test_codex_original_decisions_native_result_and_restore(self):
        self.exercise_decisions('codex')

    def test_claude_original_decisions_native_result_and_restore(self):
        self.exercise_decisions('claude')
