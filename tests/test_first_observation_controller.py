"""Closed optional real transport probe; no full entry acceptance credit."""
from contextlib import closing
import hashlib
import http.client
import json
import os
import re
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import sys
import time
import unittest

from scripts import run_test_pieces as runner
from tests.test_installed_dispatch_engine import read_only, writable

FIXTURE = Path(__file__).parent / 'fixtures/first_observation'
TUPLE = Path('/extra/dkropachev/tmp/cf-engine-performance-a039-build-proposal-20261206/performance-tuple.json')
TUPLE_SHA = '0bbe6d6c5802e422acd817afe0db2387fcd2b9f59e9292edc868e9cf929817a9'
SHA = lambda value: hashlib.sha256(value).hexdigest()
SYNTHETIC_AUTH = {'tokens': {'access_token': 'SYNTHETIC_NOT_A_CREDENTIAL',
                           'account_id': 'SYNTHETIC_UNUSED_ACCOUNT_ID_7D6D907A'}}


ProbeNotReady = OSError


def validate_health(value, selected):
    if (type(value) is not dict or set(value) != {'version', 'engine_version', 'build',
            'capabilities', 'roles_hash', 'parallel'} or type(value['version']) is not int
            or value['version'] != 1 or value['engine_version'] != '0.2.20'
            or type(value['build']) is not dict or set(value['build']) != {
                'version', 'commit', 'dirty', 'source_fingerprint', 'go', 'os', 'arch'}
            or value['build'] != {'version': '0.2.20', 'commit': selected['commit'], 'dirty': 'false',
                'source_fingerprint': selected['source_fingerprint'], 'go': 'go1.27.3', 'os': 'linux', 'arch': 'amd64'}
            or type(value['parallel']) is not int or value['parallel'] != 4
            or type(value['roles_hash']) is not str or not re.fullmatch('[0-9a-f]{64}', value['roles_hash'])
            or type(value['capabilities']) is not list or not value['capabilities']
            or any(type(item) is not str for item in value['capabilities'])
            or len(set(value['capabilities'])) != len(value['capabilities'])
            or 'structured-containers-v1' not in value['capabilities']):
        raise ValueError('original probe controller health identity differs')
    return value


def validate_ready(value):
    checks = {'storage', 'scheduler', 'cleanup', 'state_permissions', 'state_capacity',
              'temporary_capacity', 'temporary_write'}
    if (type(value) is not dict or set(value) != {'ready', 'checks', 'filesystems'}
            or type(value['ready']) is not bool or type(value['checks']) is not dict
            or set(value['checks']) != checks or type(value['filesystems']) is not dict
            or set(value['filesystems']) != {'state', 'temporary'}):
        raise ValueError('original probe controller readiness schema differs')
    if not value['ready'] or any(state != 'ok' for state in value['checks'].values()):
        raise ProbeNotReady('original probe controller is not ready')
    return value


def validate_deadline_captures(raw_end, host_end, retained_end):
    # Python ingress and each authenticated RPC independently shorten the same
    # original CLI end. Their sampling loss need not order the two captures.
    if any(type(end) is not int or end <= 0 or end > raw_end
           for end in (raw_end, host_end, retained_end)):
        raise ValueError('captured deadline exceeds the original raw CLI end')


def validate_task_state_temp_path(root):
    # The real Go service uses MkdirTemp("aw-task-state-") and rpc.sock.
    # Linux sockaddr_un.sun_path includes its terminating NUL byte.
    candidate = Path(root) / 'aw-task-state-4294967295/rpc.sock'
    if len(os.fsencode(candidate)) >= 108:
        raise ValueError('original probe temporary socket path exceeds Linux limit')
    return candidate


def stage_probe(source):
    """Finite source assembly shared by pure preflight and the actual probe."""
    (source / 'skills/probe').mkdir(parents=True)
    (source / 'workflows/helpers').mkdir(parents=True)
    (source / 'host').mkdir()
    modules = Path(__file__).parents[1] / 'cf_workflows'
    target = source / 'host/cf_workflows'; target.mkdir()
    for path in modules.glob('*.py'):
        (target / path.name).write_bytes(path.read_bytes())
    shutil.copytree(modules / 'bootstrap', target / 'bootstrap',
                    ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    from cf_workflows.helper_sources import NAMES
    codecs = {name: (modules / ('workflows/dk-pr-fix/workflows/helpers/prfix/' + name + '.py')).read_bytes()
              for name in NAMES}
    (target / '_retained_helper_sources.py').write_text('SOURCES = ' + repr(codecs) + '\n')
    (source / 'host/main.py').write_bytes((FIXTURE / 'host.py').read_bytes())
    (source / 'skills/probe/SKILL.md').write_text('---\nname: probe\n'
        'description: Inspect the original finite transport probe.\n---\nUse only the fixed workflow.\n')
    (source / 'workflows/probe.yml').write_bytes((FIXTURE / 'probe.yml').read_bytes())
    (source / 'workflows/helpers/action.py').write_text('raise RuntimeError("physical helper bypass forbidden")\n')
    (source / 'plugin.yaml').write_text('schema-version: 1\nname: first-observation-probe\nversion: 0.0.1\n'
        'engine-version: 0.2.20\nhosts: [codex]\nskills:\n  - name: probe\n'
        '    path: skills/probe/SKILL.md\n    workflow: workflows/probe.yml\n'
        '    host-dispatcher:\n      protocol-version: 1\n      entrypoint: host/main.py\n'
        '      dependencies: [host/cf_workflows]\nresources: [workflows/]\n')
    return source


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_FIRST_OBSERVATION_RUN') == '1',
                     'closed actual-controller proposal requires separate coordinator approval')
class FirstObservationController(unittest.TestCase):
    def setUp(self):
        self.started = time.monotonic()
        self.work_end = self.started + 20
        self.cleanup_end = self.work_end + 15
        self.raw_end_ns = int(self.work_end * 1_000_000_000)
        self.assertEqual(SHA(TUPLE.read_bytes()), TUPLE_SHA)
        self.tuple = json.loads(TUPLE.read_bytes())
        for path, digest in self.tuple['sha256'].items():
            self.assertEqual(SHA(Path(path).read_bytes()), digest, path)
        self.cli = self.tuple['cli']
        self.assertEqual(Path(os.environ['CF_PLAN_ENGINE']).resolve(strict=True), Path(self.cli).resolve(strict=True))
        self.controller = self.tuple['authenticated_controller']
        self.base = Path(os.environ['CF_FIRST_OBSERVATION_OUTPUT'])
        self.assertTrue(self.base.is_absolute())
        self.assertFalse(self.base.exists())
        self.assertEqual(self.base.parent, self.base.parent.resolve(strict=True))
        self.base.mkdir(mode=0o700)
        self.workspace = self.base / 'workspace'; self.workspace.mkdir(mode=0o700)
        self.process = None
        self.controllers = []
        self.receipt = {'kind': 'scaled-original-work-first-observation-controller-proof',
            'tuple_sha256': TUPLE_SHA, 'work_seconds': 20, 'foreground_seconds': 12,
            'cleanup_seconds': 15, 'outer_seconds': 45, 'raw_original_end_ns': self.raw_end_ns,
            'full_entry_qualification': False, 'provider_calls': 0, 'github_calls': 0, 'commands': []}
        self.environment = {'PATH': os.defpath, 'HOME': str(self.base / 'home'),
            'XDG_STATE_HOME': str(self.base / 'state'), 'XDG_CONFIG_HOME': str(self.base / 'config'),
            'XDG_CACHE_HOME': str(self.base / 'cache'), 'TMPDIR': str(self.base), 'LANG': 'C.UTF-8',
            'AGENT_WORKFLOW_DISPATCH_PYTHON': sys.executable}
        self.addCleanup(self.cleanup)
        self.private_tmp = Path(tempfile.mkdtemp(prefix='cf-fo-', dir='/tmp'))
        validate_task_state_temp_path(self.private_tmp)
        self.receipt['private_tmp'] = str(self.private_tmp)
        self.environment['TMPDIR'] = str(self.private_tmp)

    def command(self, *args):
        remaining = min(12, self.work_end - time.monotonic())
        self.assertGreater(remaining, 0, 'original scaled work end elapsed')
        started = time.monotonic()
        result = subprocess.run([self.cli, *args], env=self.environment, cwd=self.workspace,
            stdin=subprocess.DEVNULL, capture_output=True, timeout=remaining)
        self.receipt['commands'].append({'argv': list(args), 'seconds': time.monotonic() - started,
            'returncode': result.returncode, 'stdout_sha256': SHA(result.stdout), 'stderr_sha256': SHA(result.stderr)})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout) if result.stdout.strip() else None

    def start_controller(self):
        self.assertIsNone(self.process)
        log = (self.base / 'controller.log').open('ab')
        self.addCleanup(log.close)
        self.process = subprocess.Popen([self.controller, str(self.workspace), sys.executable,
            str(FIXTURE / 'helper.py'), str(self.spec)], env=self.environment, cwd=self.workspace,
            stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        self.controllers.append(self.process)
        end = min(self.work_end, time.monotonic() + 3)
        while True:
            self.assertIsNone(self.process.poll(), 'original controller exited')
            try:
                address = (self.workspace / '.agent-workflow/controller.address').read_text().strip()
                values = {}
                for endpoint in ('/health', '/ready'):
                    connection = http.client.HTTPConnection('localhost', timeout=min(1, end-time.monotonic()))
                    connection.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    connection.sock.settimeout(min(1, end-time.monotonic()))
                    try:
                        connection.sock.connect(address); connection.request('GET', endpoint)
                        response = connection.getresponse(); values[endpoint] = json.loads(response.read())
                        if endpoint == '/ready': validate_ready(values[endpoint])
                        else: validate_health(values[endpoint], self.tuple)
                        self.assertEqual(response.status, 200)
                    finally: connection.close()
                self.receipt.setdefault('controller_readiness', []).append(values)
                return
            except (OSError, ProbeNotReady):
                if time.monotonic() >= end: raise TimeoutError('original controller readiness end')
                time.sleep(.01)

    def stop_controller(self):
        original = self.process
        self.assertIsNotNone(original)
        try:
            self.command('stop', '--workspace', str(self.workspace))
            original.wait(timeout=min(3, max(.001, self.work_end-time.monotonic())))
        finally:
            runner._stop(original)
            self.process = None
        self.assertFalse((self.workspace / '.agent-workflow/controller.address').exists())

    def cleanup(self):
        failure = None
        if self.process is not None:
            try:
                runner._stop(self.process)
                self.process = None
            except BaseException as error:
                failure = error
                self.receipt['cleanup_error'] = type(error).__name__
        if not hasattr(self, 'base'): return
        self.receipt['finished_monotonic'] = time.monotonic()
        self.receipt['owned_controller_reaped'] = all(child.returncode is not None for child in self.controllers)
        try:
            self.receipt['deadline_inventory'] = self.inventory(require_admitted=False) if (self.workspace / '.agent-workflow/state.db').exists() else []
        except Exception as error:
            self.receipt['inventory_error'] = type(error).__name__
        if hasattr(self, 'private_tmp'):
            self.receipt['private_tmp_entries'] = sorted(path.name for path in self.private_tmp.iterdir())
            if not self.receipt['private_tmp_entries']:
                self.private_tmp.rmdir()
            self.receipt['private_tmp_retained'] = self.private_tmp.exists()
        path = self.base / 'receipt.json'; path.write_text(json.dumps(self.receipt, sort_keys=True, indent=2) + '\n')
        path.chmod(0o600)
        if failure is not None: raise failure

    def inventory(self, *, require_admitted=True):
        path = self.workspace / '.agent-workflow/state.db'
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=0)) as db:
            rows = [{'id': ident, 'deadline': json.loads(snapshot).get('caller_deadline')}
                    for ident, snapshot in db.execute('SELECT id,snapshot FROM runs')]
            admissions = list(db.execute('SELECT request_id,run_id FROM admission_requests'))
        if not require_admitted and not admissions and not rows:
            return []
        self.assertEqual(len(admissions), 1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(admissions[0][1], rows[0]['id'])
        return rows

    def dispatch(self):
        return self.command('plugin', 'dispatch', '--plugin-root', str(self.installed),
            '--workspace', str(self.workspace), '--request-id', 'original-probe',
            '--request-file', str(self.request), '--caller-end-monotonic-ns', str(self.raw_end_ns), 'probe')

    def test_initial_pending_retains_same_original_work_end_through_cold_lookup(self):
        source = stage_probe(self.base / 'source')
        provider = self.base / 'forbidden-provider'
        provider.write_text('#!' + sys.executable + '\nfrom pathlib import Path\nPath(' +
            repr(str(self.base / 'provider-called')) + ').write_text("called")\n'
            'raise AssertionError("provider forbidden")\n'); provider.chmod(0o700)
        auth = self.base / 'synthetic-auth.json'
        auth.write_text(json.dumps(SYNTHETIC_AUTH))
        (self.workspace / 'agents.yml').write_text('controller: {run-timeout: 30s}\nagent-runtime: selected\n'
            'execution: {mode: container, image: "ghcr.io/fixture/probe@sha256:' + 'a'*64 + '"}\n'
            'agents:\n  selected:\n    provider: codex-app-server\n    sandbox: read-only\n'
            '    model: configured-codex\n    command: ' + json.dumps(str(provider)) + '\n'
            '    authentication: {mode: native, credential-file: ' + json.dumps(str(auth)) + '}\n')
        self.request = self.base / 'request.json'; self.request.write_text('{"inputs":{}}\n')
        self.spec = self.base / 'spec.json'; self.spec.write_text(json.dumps({
            'workspace': str(self.workspace), 'log': str(self.base / 'helpers.jsonl')})); self.spec.chmod(0o600)
        (self.base / 'helpers.jsonl').write_bytes(b''); (self.base / 'helpers.jsonl').chmod(0o600)
        self.command('plugin', 'build', '--target', 'codex', '--output', str(self.base / 'build'), str(source))
        self.installed = self.base / 'relocated read-only package'
        shutil.copytree(self.base / 'build/first-observation-probe/plugins/first-observation-probe', self.installed)
        read_only(self.installed)
        self.start_controller()
        first = self.dispatch()
        self.assertEqual(first['observed']['status'], 'waiting', first)
        self.assertEqual(first['calls'], ['status', 'result', 'gates'])
        self.assertLess(time.monotonic(), self.work_end)
        original = self.inventory()
        self.assertEqual(original[0]['id'], first['observed']['run_id'])
        end = original[0]['deadline']['end_ns']
        self.receipt.update(first=first, original_root=original[0]['id'])
        validate_deadline_captures(self.raw_end_ns, first['original_end_ns'], end)
        held = self.dispatch()
        self.assertEqual(held['observed']['status'], 'waiting', held)
        self.assertEqual(held['calls'], ['status', 'result', 'gates'])
        self.assertEqual(held['observed']['run_id'], original[0]['id'])
        self.assertEqual(self.inventory(), original)
        self.receipt['held_lookup'] = held
        release = self.workspace / 'probe-release.json'
        release.write_text('{"release":"original"}\n'); release.chmod(0o600)
        complete = self.dispatch()
        self.assertEqual(complete['observed']['status'], 'complete', complete)
        self.assertEqual(complete['calls'], ['status', 'result'])
        self.assertEqual(self.inventory(), original)
        self.stop_controller(); self.start_controller()
        restored = self.dispatch()
        self.assertEqual(restored, complete)
        self.assertEqual(self.inventory(), original)
        hooks = [json.loads(line) for line in (self.base / 'helpers.jsonl').read_text().splitlines()]
        self.assertTrue(hooks)
        self.assertEqual(sum(hook['phase'] == 'execute' for hook in hooks), 1)
        self.assertTrue(all(hook['caller_deadline']['end_ns'] <= end for hook in hooks))
        self.assertFalse((self.base / 'provider-called').exists())
        self.receipt.update(first=first, terminal=complete, restored=restored, helpers=hooks,
                            passed=True, original_root=original[0]['id'])
        self.stop_controller()
