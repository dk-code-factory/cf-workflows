"""Narrow installed one-leaf harness; generated hosts use a scripted Claude SDK.

No broad test lifecycle is inherited. Only immutable fixture data and package
snapshot helpers are shared with the original installed-session E2E tests.
"""
import hashlib
import http.client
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

import yaml

from cf_workflows import package, runtime_package
from scripts import check_package_build as build_check
from scripts import run_test_pieces as runner
from tests.test_installed_dispatch_engine_runtime import read_only, snapshot, writable
from tests.test_installed_session_engine_runtime import SDK_BRIDGE, InstalledSessionEngine
from tests.test_plan_admission_engine_runtime import SOURCE_FINGERPRINT

HOSTS = ('codex', 'claude')
TARGET = 'workflows/configure-explain.yml'
EXPECTED = {'explanation': 'Synthetic configuration explanation.', 'citations': []}
GRANT = {'mode': 'read-only', 'provider': 'claude-sdk',
         'profile': 'claude-sdk@0.3.332/native-task-read-only-v1', 'native_tools': []}
# Bound the only provider process, including a missing/malformed first frame.
# Record the actual controller request without importing an SDK or network code.
BRIDGE = "setTimeout(() => process.exit(72), 8000).unref();\n" + SDK_BRIDGE.replace(
    "  fs.appendFileSync('provider-effects', 'effect\\n');",
    "  fs.appendFileSync('sdk-turns.jsonl', JSON.stringify({pid: process.pid, "
    "session_id: request.session_id || 'fixture-session', model: request.model, "
    "policy: request.task_policy}) + '\\n');\n"
    "  fs.appendFileSync('provider-effects', 'effect\\n');")


def digest(value):
    return hashlib.sha256(value).hexdigest()


def check_contract():
    """Pure selection check, callable before opting into either actual case."""
    root = package.ROOT
    graph = yaml.safe_load((root / TARGET).read_text())
    assert list(graph['jobs']) == ['explain']
    [step] = graph['jobs']['explain']['steps']
    assert (step['id'], step['uses']) == ('session', 'agent/run')
    assert step['with']['output'] == {'format': 'json', 'repair-attempts': 0, 'schema': 'explain'}
    assert step['with']['agent']['definitions'] == {'leaf': 'agents/configuration.yaml'}
    assert BRIDGE.count("fs.appendFileSync('sdk-turns.jsonl'") == 1
    assert '8000' in BRIDGE and "lines.once('line'" in BRIDGE
    document = json.loads((Path(__file__).parent / 'pieces.json').read_text())
    selected = [p for p in document['pieces'] if p['id'].startswith('installed-session-leaf-')]
    assert len(selected) == 2
    for host, piece in zip(HOSTS, sorted(selected, key=lambda p: HOSTS.index(p['id'].rsplit('-', 1)[1]))):
        assert piece == {'id': 'installed-session-leaf-' + host, 'tier': 'component',
            'selectors': ['test_installed_session_component_runtime.InstalledSession' + host.title() +
                          'Leaf.test_one_configuration_explain_native_leaf'],
            'timeout_seconds': 60, 'requires_engine': True}
    return {'hosts': list(HOSTS), 'workflow': TARGET, 'agent_run_count': 1,
            'sdk_turn_count': 1, 'scripted_transport': 'claude-sdk@0.3.332'}


class Leaf:
    """One disposable case; the testcase owns its cleanup even after assertions."""
    def __init__(self, case, host):
        self.case, self.host = case, host
        self.started = time.monotonic()
        self.deadline = self.started + 45
        self.temp = self._temporary_directory(prefix='installed-one-leaf-' + host + '-')
        self.base = Path(self.temp.name).resolve()
        self.controller = None
        self.receipt = {'host_target': host, 'transport': 'scripted-claude-sdk@0.3.332',
                        'runtime_state': str(self.base), 'commands': [], 'contract': check_contract()}
        case.addCleanup(self.finish)
        self.previous_handler = signal.getsignal(signal.SIGALRM)
        self.previous_alarm = signal.getitimer(signal.ITIMER_REAL)
        def expired(_signum, _frame):
            raise TimeoutError('one installed native leaf exceeded its 45-second work deadline')
        self.work_alarm_handler = expired
        signal.signal(signal.SIGALRM, expired)
        signal.setitimer(signal.ITIMER_REAL, 45)
        self.cli = str(Path(os.environ['CF_PLAN_ENGINE']).resolve())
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
        self.workspace = self.base / 'workspace'
        self.workspace.mkdir()

    def _temporary_directory(self, prefix):
        return tempfile.TemporaryDirectory(prefix=prefix)

    def _dispose_base(self):
        writable(self.base)
        self.temp.cleanup()

    def budget(self, limit):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            # The explicit deadline check and the one-shot alarm report the
            # same expiration. Consume our pending alarm before raising, so it
            # cannot interrupt unittest failure reporting before cleanup runs.
            if signal.getsignal(signal.SIGALRM) is getattr(self, 'work_alarm_handler', None):
                previous_mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGALRM})
                try:
                    signal.setitimer(signal.ITIMER_REAL, 0)
                    if signal.SIGALRM in signal.sigpending():
                        signal.sigwait({signal.SIGALRM})
                finally:
                    signal.pthread_sigmask(signal.SIG_SETMASK, previous_mask)
            raise TimeoutError('one installed native leaf exceeded its 45-second work deadline')
        return min(limit, remaining)

    propagate_caller_deadline = False

    def _dispatch_argv(self, args, started, timeout):
        """Opt-in only: carry the already-owned command end, never restart it."""
        if not self.propagate_caller_deadline or args[:2] != ('plugin', 'dispatch'):
            return args
        if (sys.platform != 'linux' or time.get_clock_info('monotonic').implementation !=
                'clock_gettime(CLOCK_MONOTONIC)'):
            raise ValueError('caller end requires the original Linux CLOCK_MONOTONIC owner')
        end = min(self.deadline, started + timeout)
        numerator, denominator = end.as_integer_ratio()
        end_ns = numerator * 1_000_000_000 // denominator
        if end_ns <= time.clock_gettime_ns(time.CLOCK_MONOTONIC):
            raise TimeoutError('original caller end elapsed before dispatch')
        return (*args[:2], '--caller-end-monotonic-ns', str(end_ns), *args[2:])

    def command(self, *args, limit=5, cleanup=False):
        """Keep each foreground CLI leader reserved through final group cleanup."""
        started = time.monotonic()
        timeout = limit if cleanup else self.budget(limit)
        args = self._dispatch_argv(args, started, timeout)
        with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
            process = subprocess.Popen([self.cli, *args], cwd=self.workspace, env=self.environment,
                stdin=subprocess.DEVNULL, stdout=output, stderr=errors, start_new_session=True)
            try:
                while not runner._leader_exited(process):
                    if time.monotonic() - started >= timeout:
                        raise TimeoutError('bounded CLI exceeded deadline: ' + args[0])
                    time.sleep(.01)
            finally:
                runner._stop(process)
            output.seek(0)
            errors.seek(0)
            stdout, stderr = output.read().decode(), errors.read().decode()
        self.receipt['commands'].append({'argv': list(args), 'seconds': time.monotonic() - started,
            'returncode': process.returncode, 'stdout_sha256': digest(stdout.encode()),
            'stderr_sha256': digest(stderr.encode())})
        self.case.assertEqual(process.returncode, 0, stdout + stderr)
        self.case.assertNotIn(self.environment['INSTALLED_FIXTURE_TOKEN'], stdout + stderr)
        return json.loads(stdout) if stdout.strip() else None

    def http(self, path, body=None):
        connection = http.client.HTTPConnection('localhost', timeout=self.budget(2))
        connection.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        connection.sock.settimeout(self.budget(2))
        address = (self.workspace / '.agent-workflow/controller.address').read_text().strip()
        try:
            connection.sock.connect(address)
            connection.request('GET' if body is None else 'POST', path,
                               body=None if body is None else json.dumps(body),
                               headers={'Content-Type': 'application/json'})
            response = connection.getresponse()
            data = response.read()
            self.case.assertEqual(response.status, 200, data)
            return json.loads(data)
        finally:
            connection.close()

    def prepare(self):
        actual = self.command('version', limit=3)
        expected_version = package.parse_descriptor((package.ROOT / 'plugin.yaml').read_bytes())['engine-version']
        self.case.assertEqual({k: actual[k] for k in ('commit', 'version', 'dirty', 'source_fingerprint')},
            {'commit': build_check.TOOLCHAIN_COMMIT, 'version': expected_version,
             'dirty': 'false', 'source_fingerprint': SOURCE_FINGERPRINT})
        self.receipt.update(engine={'version': actual, 'sha256': digest(Path(self.cli).read_bytes())},
                            source=runner.source_identity(Path(__file__).resolve().parents[1]),
                            helper_sha256=digest(Path(__file__).read_bytes()),
                            sdk_fixture_sha256=digest(BRIDGE.encode()))
        node = shutil.which('node')
        self.case.assertIsNotNone(node, 'scripted SDK protocol requires Node')
        node = Path(node).resolve()
        (self.tools / 'node').symlink_to(node)
        node_version = subprocess.run([str(node), '--version'], capture_output=True, check=True,
                                      text=True, timeout=self.budget(2)).stdout.strip()
        self.receipt['node'] = {'path': str(node), 'version': node_version, 'sha256': digest(node.read_bytes())}
        bridge = self.workspace / 'bridge/bridge.mjs'
        bridge.parent.mkdir()
        bridge.write_text(BRIDGE)
        metadata = bridge.parent / 'node_modules/@anthropic-ai/claude-agent-sdk/package.json'
        metadata.parent.mkdir(parents=True)
        metadata.write_text('{"version":"0.3.332"}\n')
        agents = self.workspace / 'agents.yml'
        agents.write_text('agent-runtime: native\nagents:\n  native:\n'
            '    provider: claude-sdk\n    bridge: bridge/bridge.mjs\n    model: configured-model\n'
            '    tools: []\n    authentication: {mode: native, credential-env: INSTALLED_FIXTURE_TOKEN}\n')
        self.receipt['agents_sha256'] = digest(agents.read_bytes())
        staged = runtime_package.stage(self.base / 'staged')
        built = self.base / 'built'
        self.command('plugin', 'build', '--target', self.host, '--output', str(built), str(staged), limit=12)
        self.installed = self.base / 'relocated installation'
        shutil.copytree(built / 'cf-workflows/plugins/cf-workflows', self.installed)
        read_only(self.installed)
        binding = next(item for item in package.parse_descriptor((staged / 'plugin.yaml').read_bytes())['skills']
                       if item['name'] == 'dk-config')
        manifest = json.loads((self.installed / 'dispatchers/dk-config.json').read_bytes())
        self.case.assertEqual(manifest, package.dispatcher_manifest(staged, binding, build_modes=True))
        self.original = snapshot(self.installed)
        self.case.assertEqual(package.parse_descriptor(
            (self.installed / 'plugin.yaml').read_bytes())['hosts'], [self.host])
        self.receipt['host_manifest_sha256'] = digest(
            (self.installed / 'dispatchers/dk-config.json').read_bytes())
        self.receipt['leaf_workflow_sha256'] = digest((self.installed / TARGET).read_bytes())
        self.receipt['sdk_metadata_sha256'] = digest(metadata.read_bytes())
        self.receipt['installation_sha256'] = digest(json.dumps(self.original, sort_keys=True).encode())
        # Reuse only the original immutable request data, never its test lifecycle.
        request = InstalledSessionEngine.request(None)
        self.request_path = self.base / 'request.json'
        self.request_path.write_text(json.dumps(request))
        self.receipt['request_sha256'] = digest(self.request_path.read_bytes())

    def execute(self):
        log = (self.base / 'controller.log').open('wb')
        self.controller_log = log
        self.controller = subprocess.Popen([self.cli, 'controller', '--workspace', str(self.workspace)],
            cwd=self.workspace, env=self.environment, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            start_new_session=True)
        ready_by = time.monotonic() + self.budget(5)
        while True:
            self.case.assertFalse(runner._leader_exited(self.controller), 'foreground controller exited')
            try:
                if self.http('/health') is not None:
                    break
            except (OSError, ValueError):
                self.case.assertLess(time.monotonic(), ready_by, 'controller readiness deadline')
                time.sleep(.05)
        complete_by = time.monotonic() + self.budget(20)
        for count in range(1, 21):
            self.case.assertFalse(runner._leader_exited(self.controller), 'foreground owner exited')
            result = self.command('plugin', 'dispatch', '--plugin-root', str(self.installed),
                '--workspace', str(self.workspace), '--request-id', 'one-leaf-' + self.host,
                '--request-file', str(self.request_path), 'dk-config')
            if result['status'] == 'complete':
                break
            self.case.assertEqual(result['status'], 'waiting', result)
            self.case.assertLess(time.monotonic(), complete_by, 'single session completion deadline')
            time.sleep(.05)
        else:
            self.case.fail('single session did not complete within 20 dispatch observations')
        self.receipt['dispatch_observations'] = count
        self.case.assertEqual({key: result[key] for key in EXPECTED}, EXPECTED)
        [reference] = result['evidence_refs']
        self.case.assertRegex(reference, r'^native:agent-run:[0-9a-f]{64}$')
        [run] = self.command('list', '--workspace', str(self.workspace))['items']
        self.case.assertEqual(run['status'], 'succeeded')
        [record_path] = list((self.base / 'state').glob('cf-workflows/installed-sessions/*/sessions/*.json'))
        record = json.loads(record_path.read_bytes())
        self.case.assertIs(record['attempted'], True)
        session = record['session']
        self.case.assertEqual((session['result_workflow'], session['result_job'], session['result_step']),
                              (TARGET, 'explain', 'session'))
        raw = self.http('/dispatcher/session-result', {'session': session, 'run_id': run['id']})
        self.case.assertIs(raw['ready'], True)
        self.case.assertEqual(raw['session']['status'], 'succeeded')
        self.case.assertEqual(raw['plan_identity'], session['expected_identity'])
        self.case.assertEqual(raw['structured'], EXPECTED)
        self.case.assertEqual(raw['model'], 'configured-model')
        self.case.assertEqual(raw['definition_sha256'],
            digest((self.installed / 'workflows/agents/configuration.yaml').read_bytes()))
        policy = raw['policy']
        self.case.assertEqual(policy['grant'], GRANT)
        self.case.assertIs(policy['formatting_tool'], True)
        self.case.assertEqual(policy['agent'], raw['agent'])
        for key in ('invocation_id', 'task_attempt_id'):
            self.case.assertTrue(raw[key])
            self.case.assertEqual(policy[key], raw[key])
        [worker] = self.http('/runs/' + run['id'] + '/workers')
        [message] = self.http('/runs/' + run['id'] + '/workers/' + worker['id'] + '/messages')
        self.case.assertEqual(worker['id'], raw['agent'])
        self.case.assertEqual(message['id'], raw['invocation_id'])
        self.case.assertEqual(message['task_attempt_id'], raw['task_attempt_id'])
        self.case.assertEqual(message['status'], 'succeeded')
        self.case.assertEqual(policy['session_fingerprint'], digest(worker['session_id'].encode()))
        [attempt] = self.command('attempts', '--workspace', str(self.workspace), run['id'])
        self.case.assertEqual((attempt['job_id'], attempt['step_id'], attempt['status']),
                              ('explain', 'session', 'succeeded'))
        self.case.assertEqual(attempt.get('repair_count', 0), 0)
        [turn] = [json.loads(line) for line in (self.workspace / 'sdk-turns.jsonl').read_text().splitlines()]
        self.case.assertEqual(turn['session_id'], worker['session_id'])
        self.case.assertEqual((self.workspace / 'provider-effects').read_text(), 'effect\n')
        self.case.assertNotIn('MODEL_FORGED', json.dumps(result) + json.dumps(raw))
        self.case.assertEqual(snapshot(self.installed), self.original)
        self.case.assertEqual(stat.S_IMODE(self.installed.stat().st_mode), 0o555)
        self.case.assertFalse(self.forbidden.exists())
        self.case.assertFalse((self.base / 'configuration').exists())
        self.receipt.update(result=result, typed_receipt=raw, sdk_turn=turn,
                            counts={'runs': 1, 'workers': 1, 'messages': 1, 'attempts': 1, 'sdk_turns': 1})

    def leftovers(self):
        """Read-only diagnostics; never signal IDs discovered through /proc."""
        result = []
        for entry in Path('/proc').iterdir():
            if not entry.name.isdigit() or int(entry.name) == os.getpid():
                continue
            try:
                fields = (entry / 'stat').read_text().rsplit(') ', 1)[1].split()
                if fields[0] in ('Z', 'X'):
                    continue
                cwd = (entry / 'cwd').resolve()
                if cwd.is_relative_to(self.base):
                    result.append(int(entry.name))
            except (OSError, ValueError):
                pass
        return result

    def _emit_cleanup_receipt(self):
        print('INSTALLED_LEAF_RECEIPT ' + json.dumps(self.receipt, sort_keys=True), flush=True)

    def finish(self):
        signal.setitimer(signal.ITIMER_REAL, 0)
        cleanup_started = time.monotonic()
        try:
            if self.controller is not None:
                try:
                    # A dispatch may cold-start another owner after this
                    # tracked leader exits. Stop the unique workspace's current
                    # owner even when the original reserved leader has exited.
                    self.command('stop', '--workspace', str(self.workspace), limit=3, cleanup=True)
                    until = time.monotonic() + 3
                    address = self.workspace / '.agent-workflow/controller.address'
                    while (address.exists() or not runner._leader_exited(self.controller)) and time.monotonic() < until:
                        time.sleep(.02)
                finally:
                    # _stop reserves the unreaped direct leader until its last
                    # group signal. No signals target discovered descendants.
                    runner._stop(self.controller)
                    self.controller_log.close()
                self.case.assertFalse((self.workspace / '.agent-workflow/controller.address').exists())
            remaining = self.leftovers()
            self.receipt['cleanup'] = {'leftover_pids': remaining,
                'address_removed': not (self.workspace / '.agent-workflow/controller.address').exists(),
                'seconds': time.monotonic() - cleanup_started}
            self.case.assertEqual(remaining, [], 'owned workspace processes remain after engine stop')
        finally:
            self.receipt.setdefault('cleanup', {'completed': False,
                'leftover_pids': self.leftovers(),
                'address_removed': not (self.workspace / '.agent-workflow/controller.address').exists(),
                'seconds': time.monotonic() - cleanup_started})
            self.receipt['seconds'] = time.monotonic() - self.started
            signal.signal(signal.SIGALRM, self.previous_handler)
            remaining, interval = self.previous_alarm
            if remaining:
                remaining = max(.001, remaining - self.receipt['seconds'])
            signal.setitimer(signal.ITIMER_REAL, remaining, interval)
            try:
                self._emit_cleanup_receipt()
            finally:
                self._dispose_base()
