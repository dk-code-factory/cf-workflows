"""Actual installed configuration execution against a deterministic SDK protocol.

The recorded engine, generated host route, controller, worker and receipt paths
are production code. Only the provider bridge is scripted; it imports Node's
standard library and never loads an SDK, credential store or network client.
This establishes deterministic execution/recovery, not live-provider support.
"""
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest

from cf_workflows import admission, package, runtime_package
from scripts import check_package_build as build_check
from tests.test_installed_dispatch_engine import read_only, snapshot, writable


# Adapted from pinned upstream controller/dispatcher_session_test.go's
# dispatchSDKFixture: the configuration leaf permits no native filesystem tools.
SDK_BRIDGE = r'''import fs from 'node:fs';
import readline from 'node:readline';
const send = value => console.log(JSON.stringify({version: 2, ...value}));
send({type: 'hello', provider_version: 'claude-agent-sdk@0.3.332'});
const lines = readline.createInterface({input: process.stdin});
lines.once('line', line => {
  const request = JSON.parse(line);
  if (request.type !== 'turn_start' || JSON.stringify(request.tools) !== '[]' ||
      request.task_policy.mode !== 'read-only' || !request.schema ||
      request.task_policy.profile !== 'claude-sdk@0.3.332/native-task-read-only-v1' ||
      JSON.stringify(request.task_policy.native_tools) !== '[]' ||
      JSON.stringify(request.schema.required) !== '["explanation","citations"]' ||
      request.model !== 'configured-model') process.exit(71);
  fs.appendFileSync('provider-effects', 'effect\n');
  send({type: 'progress', data: {type: 'native_task_policy',
    policy: request.task_policy, formatting_tool: true}});
  const value = {explanation: 'Synthetic configuration explanation.', citations: []};
  send({type: 'result', status: 'succeeded', session_id: request.session_id || 'fixture-session',
    outputs: {text: JSON.stringify(value), structured: value, model: 'MODEL_FORGED',
      tool_policy: {grant: {mode: 'MODEL_FORGED'}}}});
  lines.close(); process.stdin.destroy();
});
'''


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE'), 'set CF_PLAN_ENGINE to the recorded pinned CLI')
class InstalledSessionEngine(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='installed session runtime ')
        self.base = Path(self.temp.name).resolve()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(writable, self.base)
        self.previous_alarm_handler = signal.getsignal(signal.SIGALRM)
        self.previous_alarm = signal.getitimer(signal.ITIMER_REAL)
        self.alarm_started = time.monotonic()
        self.addCleanup(self.restore_alarm)
        def deadline(_signum, _frame):
            raise TimeoutError('installed session fixture exceeded its 300-second local deadline')
        signal.signal(signal.SIGALRM, deadline)
        signal.setitimer(signal.ITIMER_REAL, 300)
        self.cli = str(Path(os.environ['CF_PLAN_ENGINE']).resolve())
        identity = json.loads(subprocess.run([self.cli, 'version'], check=True, capture_output=True,
                                            text=True, timeout=30).stdout)
        self.assertEqual(identity['commit'], build_check.TOOLCHAIN_COMMIT)
        self.assertEqual(identity['dirty'], 'false')
        self.assertRegex(identity['source_fingerprint'], r'^[0-9a-f]{64}$')
        self.tools = self.base / 'tools'
        self.tools.mkdir()
        self.forbidden = self.base / 'forbidden-effect'
        for name in ('probe', 'codex', 'claude', 'gh', 'docker', 'podman', 'curl', 'wget'):
            tool = self.tools / name
            tool.write_text('#!/bin/sh\nprintf called >> ' + repr(str(self.forbidden)) + '\nexit 91\n')
            tool.chmod(0o700)
        self.environment = {'PATH': str(self.tools), 'HOME': str(self.base / 'home'),
            'XDG_CONFIG_HOME': str(self.base / 'configuration'), 'XDG_STATE_HOME': str(self.base / 'state'),
            'XDG_CACHE_HOME': str(self.base / 'cache'), 'TMPDIR': str(self.base), 'LANG': 'C.UTF-8',
            'AGENT_WORKFLOW_DISPATCH_PYTHON': sys.executable,
            'INSTALLED_FIXTURE_TOKEN': 'synthetic-private-value-no-live-credential'}

    def command(self, workspace, *args, timeout=30):
        completed = subprocess.run([self.cli, args[0], '--workspace', str(workspace), *args[1:]],
            cwd=workspace, env=self.environment, capture_output=True, text=True, timeout=timeout)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertNotIn(self.environment['INSTALLED_FIXTURE_TOKEN'], completed.stdout + completed.stderr)
        return json.loads(completed.stdout)

    def restore_alarm(self):
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, self.previous_alarm_handler)
        remaining, interval = self.previous_alarm
        if remaining:
            remaining = max(0.001, remaining - (time.monotonic() - self.alarm_started))
        signal.setitimer(signal.ITIMER_REAL, remaining, interval)

    def installed(self, host):
        staged = runtime_package.stage(self.base / ('staged ' + host))
        output = self.base / ('built ' + host)
        completed = subprocess.run([self.cli, 'plugin', 'build', '--target', host, '--output', str(output),
            str(staged)], capture_output=True, text=True, timeout=60)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        installed = self.base / ('relocated package ' + host)
        shutil.copytree(output / 'cf-workflows/plugins/cf-workflows', installed)
        read_only(installed)
        descriptor = package.parse_descriptor((staged / 'plugin.yaml').read_bytes())
        binding = next(item for item in descriptor['skills'] if item['name'] == getattr(self, 'public_skill', 'dk-config'))
        self.assertEqual(json.loads((installed / ('dispatchers/' + binding['name'] + '.json')).read_bytes()),
                         package.dispatcher_manifest(staged, binding, build_modes=True))
        return installed

    def workspace(self, host):
        node = shutil.which('node')
        self.assertIsNotNone(node, 'the explicitly selected SDK protocol fixture requires Node')
        if not (self.tools / 'node').exists():
            (self.tools / 'node').symlink_to(Path(node).resolve())
        workspace = self.base / ('target repository ' + host)
        workspace.mkdir()
        bridge = workspace / 'bridge/bridge.mjs'
        bridge.parent.mkdir()
        bridge.write_text(SDK_BRIDGE)
        metadata = bridge.parent / 'node_modules/@anthropic-ai/claude-agent-sdk/package.json'
        metadata.parent.mkdir(parents=True)
        metadata.write_text('{"version":"0.3.332"}\n')
        (workspace / 'agents.yml').write_text('agent-runtime: native\nagents:\n  native:\n'
            '    provider: claude-sdk\n    bridge: bridge/bridge.mjs\n    model: configured-model\n'
            '    tools: []\n    authentication: {mode: native, credential-env: INSTALLED_FIXTURE_TOKEN}\n')
        return workspace

    def start_controller(self, workspace, *, ready_timeout=10):
        log = (self.base / (workspace.name + ' controller.log')).open('ab')
        self.addCleanup(log.close)
        process = subprocess.Popen([self.cli, 'controller', '--workspace', str(workspace)],
            cwd=workspace, env=self.environment, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        self.addCleanup(self.stop_controller, workspace, process)
        deadline = time.monotonic() + ready_timeout
        while True:
            self.assertIsNone(process.poll(), 'production controller exited before readiness')
            try:
                address = (workspace / '.agent-workflow/controller.address').read_text().strip()
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                    connection.settimeout(1)
                    connection.connect(address)
                    connection.sendall(b'GET /health HTTP/1.0\r\n\r\n')
                    ready = connection.recv(4096)
                if ready.startswith(b'HTTP/1.0 200'):
                    return process
            except (OSError, ValueError):
                pass
            self.assertLess(time.monotonic(), deadline, 'production controller readiness deadline')
            time.sleep(0.05)

    def stop_controller(self, workspace, process, *, shutdown_timeout=10):
        try:
            # The CLI can replace an exited tracked process with a detached
            # controller. Always stop the unique workspace's current owner.
            subprocess.run([self.cli, 'stop', '--workspace', str(workspace)], cwd=workspace,
                env=self.environment, capture_output=True, timeout=5)
            if process.poll() is None:
                process.wait(timeout=shutdown_timeout)
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            # The stop response precedes shutdown. Serve removes this address
            # only after joining its supervised executions; an exited Popen
            # alone says nothing about a detached replacement's workers.
            address = workspace / '.agent-workflow/controller.address'
            deadline = time.monotonic() + shutdown_timeout
            while address.exists():
                self.assertLess(time.monotonic(), deadline,
                                'workspace controller did not finish shutdown')
                time.sleep(0.05)

    def request(self):
        original = 'Explain the saved configuration without changing it.'
        return {'inputs': {'mode': 'explain', 'prompt': original, 'model': '', 'turns': 8,
            'input': {'schema_version': 1, 'request': {'repository': 'github.com/fixture/repository',
                'instructions': original}, 'deployment': {'controller': {'run-timeout': '2h'},
                'execution': {'mode': 'container', 'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
                'agents': {'native': {'provider': admission.CLAUDE_PROVIDER, 'sandbox': 'read-only'}}},
                'configuration': None, 'phase': 'run'}}}

    def dispatch(self, installed, workspace, request_id):
        request = self.base / (request_id + '.json')
        request.write_text(json.dumps(self.request()))
        before = snapshot(installed)
        completed = subprocess.run([self.cli, 'plugin', 'dispatch', '--plugin-root', str(installed),
            '--workspace', str(workspace), '--request-id', request_id, '--request-file', str(request), getattr(self, 'public_skill', 'dk-config')],
            cwd=workspace, env=self.environment, capture_output=True, text=True, timeout=60)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertNotIn(self.environment['INSTALLED_FIXTURE_TOKEN'], completed.stdout + completed.stderr)
        self.assertEqual(snapshot(installed), before)
        self.assertEqual(stat.S_IMODE(installed.stat().st_mode), 0o555)
        self.assertFalse(self.forbidden.exists())
        return json.loads(completed.stdout)

    def complete(self, installed, workspace, request_id):
        deadline = time.monotonic() + 90
        while True:
            result = self.dispatch(installed, workspace, request_id)
            if result['status'] == 'complete':
                return result
            self.assertEqual(result['status'], 'waiting', result)
            self.assertLess(time.monotonic(), deadline, result)
            time.sleep(0.05)

    def evidence(self, workspace):
        [run] = self.command(workspace, 'list')['items']
        self.assertEqual(run['status'], 'succeeded')
        return run['id']

    def test_assertion_cleanup_stops_cold_started_replacement_after_tracked_process_exits(self):
        workspace = self.base / 'replacement cleanup repository'
        workspace.mkdir()
        (workspace / 'agents.yml').write_text('agents:\n  unused:\n'
            '    provider: codex-app-server\n    sandbox: read-only\n'
            '    authentication: {mode: native}\n')
        workflows = workspace / 'workflows'
        workflows.mkdir()
        (workflows / 'wait.yml').write_text('jobs:\n  wait:\n    steps:\n'
            '      - uses: input/wait\n        with:\n'
            '          prompt: Synthetic cleanup fixture\n'
            '          evidence-id: cleanup-fixture-v1\n')
        controller = self.start_controller(workspace)
        controller.terminate()
        controller.wait(timeout=10)
        self.assertIsNotNone(controller.poll())
        self.assertFalse((workspace / '.agent-workflow/controller.address').exists())

        started = subprocess.run([self.cli, 'run', '--workspace', str(workspace), '--detach',
            'workflows/wait.yml'], cwd=workspace, env=self.environment, capture_output=True,
            text=True, timeout=30)
        self.assertEqual(started.returncode, 0, started.stdout + started.stderr)
        self.assertIn('Starting workspace controller', started.stderr)
        run = json.loads(started.stdout)
        self.assertEqual([item['id'] for item in self.command(workspace, 'list')['items']], [run['id']])
        self.assertTrue((workspace / '.agent-workflow/controller.address').is_file())

        # Run a real failing unittest body so its registered cleanup, rather
        # than an explicit normal-path stop, must stop the detached owner.
        def fail_after_cold_start():
            self.fail('synthetic assertion after replacement cold start')
        failed = unittest.FunctionTestCase(fail_after_cold_start)
        failed.addCleanup(self.stop_controller, workspace, controller)
        outcome = unittest.TestResult()
        failed.run(outcome)
        self.assertEqual(len(outcome.failures), 1)
        self.assertEqual(outcome.errors, [])
        self.assertFalse((workspace / '.agent-workflow/controller.address').exists())
        # A fresh foreground owner proves the old owner released the workspace.
        successor = self.start_controller(workspace)
        self.stop_controller(workspace, successor)
        self.assertFalse(self.forbidden.exists())
        self.assertFalse((workspace / 'provider-effects').exists())

    def test_both_hosts_complete_reopen_and_restart_without_another_provider_turn(self):
        try:
            for host in ('codex', 'claude'):
                installed, workspace = self.installed(host), self.workspace(host)
                original_package = snapshot(installed)
                controller = self.start_controller(workspace)
                result = self.complete(installed, workspace, 'configuration-' + host)
                self.assertEqual(result['explanation'], 'Synthetic configuration explanation.')
                self.assertEqual(result['citations'], [])
                [reference] = result['evidence_refs']
                self.assertRegex(reference, r'^native:agent-run:[0-9a-f]{64}$')
                self.assertNotIn('MODEL_FORGED', json.dumps(result))
                original = self.evidence(workspace)
                self.assertEqual(self.complete(installed, workspace, 'configuration-' + host), result)
                self.assertEqual(self.evidence(workspace), original)
                self.stop_controller(workspace, controller)
                controller = self.start_controller(workspace)
                self.assertEqual(self.complete(installed, workspace, 'configuration-' + host), result)
                self.assertEqual(self.evidence(workspace), original)
                self.assertEqual((workspace / 'provider-effects').read_text(), 'effect\n')
                self.assertEqual(snapshot(installed), original_package)
                self.assertTrue((self.base / 'state/cf-workflows/installed-sessions').is_dir())
                self.assertFalse((workspace / 'cf-workflows').exists())
                self.assertFalse((self.base / 'configuration').exists())
                self.stop_controller(workspace, controller)
        finally:
            # Cleanup has its own bounded stop/terminate/kill sequence. A local
            # test deadline must unwind into those cleanups before the outer gate.
            signal.setitimer(signal.ITIMER_REAL, 0)

