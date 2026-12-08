"""Unchanged installed main graph, real helpers and synthetic provider protocol.

This reconstructs the full default scenario; the inaccessible historical #14
harness is not represented as bit-identical provenance. No live effects run.
"""
from collections import Counter
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import sqlite3
import stat
import struct
import subprocess
import sys
import tempfile
import time
import unittest

from cf_workflows import admission, dk_pr_fix, installed_workflow_state, package
from scripts import check_package_build as build_check
from tests import test_installed_session_engine as session_harness
from tests.test_installed_dispatch_engine import snapshot, writable
from tests.test_plan_admission_engine import SOURCE_FINGERPRINT

FIXTURES = Path(__file__).resolve().parent / 'fixtures/main_workflow'
# One full, no-findings/default-permission scenario, derived from the shipped
# graph: twelve task calls (the responder is selected twice), eleven fresh
# native claims, two CI passes and their empty publication barriers. The older
# unavailable harness reported 10/56; its source cannot establish this scenario.
EXPECTED_HELPERS = Counter(snapshot_request=1, prepare=1, alignment_gate=1,
    claim=12, native_accept=11, task_status=12, decisions_gate=1, decisions_status=1,
    publication_list=8, responses_settle=2, responses_status=2, alignment=1, ci=2,
    coverage=1, completion=1)


def require_pidfd():
    if not callable(getattr(os, 'pidfd_open', None)) or not callable(getattr(signal, 'pidfd_send_signal', None)):
        raise RuntimeError('full-main ownership cleanup requires interpreter pidfd APIs before spawning')


def process_identity(pid):
    """Linux process birth and isolated session identity; never trust a PID alone."""
    try:
        root = Path('/proc') / str(pid)
        fields = (root / 'stat').read_text().rsplit(')', 1)[1].split()
        return (pid, int(fields[19]), int(fields[3]), root.stat().st_uid)
    except (FileNotFoundError, ProcessLookupError):
        # An opened proc-stat fd can report ESRCH after the task is reaped.
        return None


def session_processes(owner):
    current = process_identity(owner[0])
    if current is not None and current != owner:
        raise AssertionError('controller PID identity changed; refusing signals')
    members = []
    for entry in Path('/proc').iterdir():
        if entry.name.isdigit():
            identity = process_identity(int(entry.name))
            if identity and identity[2:] == owner[2:] and identity[1] >= owner[1]:
                # Zombies have exited and cannot execute effects. Popen.wait
                # still reaps the controller itself below.
                try:
                    fields = (entry / 'stat').read_text().rsplit(')', 1)[1].split()
                except (FileNotFoundError, ProcessLookupError):
                    # The member can exit after its identity was observed.
                    continue
                if fields[0] != 'Z':
                    members.append(identity)
    return members


def signal_owned(identity, signum):
    # pidfd prevents PID reuse between the identity check and signal delivery.
    try:
        descriptor = os.pidfd_open(identity[0])
    except ProcessLookupError:
        return
    try:
        current = process_identity(identity[0])
        if current is None:
            return
        if current != identity:
            raise AssertionError('process identity changed; refusing signal')
        signal.pidfd_send_signal(descriptor, signum)
    except ProcessLookupError:
        pass
    finally:
        os.close(descriptor)


def address_identity(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise AssertionError('controller address is not a regular file')
    return (info.st_dev, info.st_ino, info.st_uid, hashlib.sha256(path.read_bytes()).hexdigest())


def short_root():
    return tempfile.TemporaryDirectory(prefix='cf-main-', dir='/tmp')


def compiler_identity(go, environment, source):
    result = subprocess.run([str(go), 'env', '-json', 'GOVERSION', 'GOTOOLDIR'], cwd=source,
        env=environment, capture_output=True, timeout=60, check=True)
    settings = json.loads(result.stdout)
    paths = {'go': go, 'compile': Path(settings['GOTOOLDIR']) / 'compile',
             'link': Path(settings['GOTOOLDIR']) / 'link'}
    return {'settings': settings, 'tools': {name: hashlib.sha256(path.read_bytes()).hexdigest()
                                          for name, path in paths.items()}}


def controller_identity(cli, binary):
    return {'commit': build_check.TOOLCHAIN_COMMIT, 'source_fingerprint': SOURCE_FINGERPRINT,
        'fixture_sources': {name: hashlib.sha256((FIXTURES / name).read_bytes()).hexdigest()
                            for name in ('controller.go', 'controller_test.go')},
        'cli_sha256': hashlib.sha256(Path(cli).read_bytes()).hexdigest(),
        'binary_sha256': hashlib.sha256(binary.read_bytes()).hexdigest()}


def build_controller(engine, work, *, cli=None):
    """Fresh archive only; this command overlay never mutates source/cache inputs."""
    cli = cli or build_check.build_cli(engine, work)
    source = work / 'agent-workflow source'
    fingerprint = build_check.source_fingerprint(engine, build_check.TOOLCHAIN_COMMIT, source)
    build_check.require(fingerprint == SOURCE_FINGERPRINT, 'main fixture source fingerprint changed')
    command = source / 'cmd/cf-main-fixture'
    binary = work / 'bin/cf-main-fixture'
    metadata = 'github.com/dk-code-factory/agent-workflow/internal/buildinfo.'
    flags = (f'-X {metadata}Commit={build_check.TOOLCHAIN_COMMIT} -X {metadata}Dirty=false '
             f'-X {metadata}SourceFingerprint={fingerprint}')
    selected_go = shutil.which('go')
    build_check.require(selected_go is not None, 'fixture build requires a Go compiler')
    go = Path(selected_go).resolve(strict=True)
    environment = {**os.environ, **build_check.GO_ENV, 'GOTOOLCHAIN': 'local', 'GOENV': 'off'}
    primary = None
    command.mkdir()  # A preexisting/unowned command is never removed.
    try:
        for original, target in [('controller.go', 'main.go'), ('controller_test.go', 'main_test.go')]:
            shutil.copyfile(FIXTURES / original, command / target)
        compiler = compiler_identity(go, environment, source)
        checked = subprocess.run([str(go), 'test', './cmd/cf-main-fixture'], cwd=source,
            env=environment, capture_output=True, timeout=120)
        build_check.require(checked.returncode == 0, checked.stderr.decode() + checked.stdout.decode())
        result = subprocess.run([str(go), 'build', '-ldflags', flags, '-o', str(binary), './cmd/cf-main-fixture'],
            cwd=source, env=environment, capture_output=True, timeout=600)
        build_check.require(result.returncode == 0, result.stderr.decode())
        build_check.require(compiler_identity(go, environment, source) == compiler, 'fixture compiler changed')
    except BaseException as error:
        primary = error
    finally:
        try:
            shutil.rmtree(command)
            build_check.require(build_check.source_fingerprint(engine, build_check.TOOLCHAIN_COMMIT, source) == fingerprint,
                                'production source changed while building fixture command')
        except BaseException as error:
            if primary is None: raise
            primary.add_note('fixture source cleanup/check failed: ' + str(error))
    if primary is not None: raise primary
    receipt = {**controller_identity(cli, binary), 'compiler': compiler,
        'flags': flags, 'environment_sha256': admission.digest(environment)}
    binary.with_suffix('.json').write_text(json.dumps(receipt))
    return cli, binary


def declared_outputs(completion):
    return {'complete': completion['complete'], 'ready': completion['ready'],
        'provisional': completion['provisional']['provisional'], 'clean_review': completion['clean_review'],
        'repository_drafting': completion.get('repository_drafting')}


def observe_value(case, value, binding, root):
    """Independently bind public observations to the genuine retained reservation."""
    identity, scope = binding['identity'], binding['scope']
    expected_provenance = {'version': 1, 'request_id': scope['request_id'],
        'request_digest': scope['request_digest'], 'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
        'source_digest': scope['original_digest'], 'host_digest': scope['host_digest'], 'skill': 'dk-pr-fix', 'purpose': 'workflow'}
    case.assertEqual(value['run_id'], root)
    case.assertEqual(value['target_execution'], 'requested')
    for name in ('engine_status', 'workflow_result'):
        item = value[name]; projection = item['workflow']
        case.assertEqual(item['version'], 1); case.assertIs(type(item['version']), int)
        case.assertEqual(projection['version'], 1); case.assertIs(type(projection['version']), int)
        case.assertEqual(projection['run_id'], root)
        case.assertEqual(projection['package'], identity)
        case.assertEqual(projection['provenance'], expected_provenance)
        case.assertEqual(item['plan_identity'], binding['configured_identity'])
        case.assertIs(type(item['terminal']), bool); case.assertIs(type(item['succeeded']), bool)
        case.assertEqual(item['terminal'], projection['status'] in ('succeeded', 'failed', 'canceled', 'skipped'))
        case.assertEqual(item['succeeded'], projection['status'] == 'succeeded')
        case.assertFalse(item['terminal'] and not item['succeeded'], value)
    result = value['workflow_result']
    case.assertIs(type(result['ready']), bool)
    if result['ready']:
        case.assertTrue(result['terminal'] and result['succeeded'])
        outputs = result['outputs']
        case.assertEqual(outputs, {'complete': True, 'ready': True, 'provisional': False,
                                   'clean_review': True, 'repository_drafting': None})
        public = {name: outputs[name] for name in ('complete', 'ready', 'provisional', 'clean_review')}
        case.assertTrue(all(type(v) is bool for v in public.values()))
        case.assertEqual({name: value[name] for name in public}, public)
        case.assertNotIn('repository_drafting', value)
        case.assertEqual(value['status'], 'complete')
    else:
        case.assertNotIn('outputs', result)
        case.assertTrue(all(name not in value for name in ('complete', 'ready', 'provisional', 'clean_review')))
        case.assertFalse(result['terminal'], value)
        case.assertEqual(value['status'], 'waiting')
    return result['ready'] and value['engine_status']['terminal'] and value['engine_status']['succeeded']


@unittest.skipUnless(os.environ.get('CF_MAIN_CONTROLLER') and os.environ.get('CF_PLAN_ENGINE'),
                     'set CF_MAIN_CONTROLLER and CF_PLAN_ENGINE to the source-bound fixture build')
class InstalledMainEngine(unittest.TestCase):
    installed = session_harness.InstalledSessionEngine.installed
    command = session_harness.InstalledSessionEngine.command

    def setUp(self):
        require_pidfd()
        retained = os.environ.get('CF_MAIN_ARTIFACTS')
        if retained:
            self.base = Path(tempfile.mkdtemp(prefix='main ', dir=retained)).resolve()
        else:
            temp = tempfile.TemporaryDirectory(prefix='installed full main ')
            self.base = Path(temp.name).resolve()
            self.addCleanup(temp.cleanup)
        self.addCleanup(writable, self.base)
        print('main fixture artifacts: ' + str(self.base), flush=True)
        self.cli = str(Path(os.environ['CF_PLAN_ENGINE']).resolve())
        self.controller = Path(os.environ['CF_MAIN_CONTROLLER']).resolve()
        receipt = self.controller.with_suffix('.json').read_bytes()
        receipt_sha = os.environ.get('CF_MAIN_CONTROLLER_RECEIPT_SHA256', '')
        self.assertTrue(admission.SHA256.fullmatch(receipt_sha),
                        'independently supplied controller receipt SHA256 required')
        self.assertEqual(hashlib.sha256(receipt).hexdigest(), receipt_sha,
                         'controller receipt differs from trusted build receipt')
        identity = json.loads(receipt)
        expected = controller_identity(self.cli, self.controller)
        self.assertEqual({key: identity[key] for key in expected}, expected)
        self.assertEqual(set(identity), set(expected) | {'compiler', 'flags', 'environment_sha256'})
        self.assertEqual(set(identity['compiler']['tools']), {'go', 'compile', 'link'})
        self.assertTrue(all(admission.SHA256.fullmatch(v) for v in identity['compiler']['tools'].values()))
        version = json.loads(subprocess.run([self.cli, 'version'], check=True, capture_output=True,
                                          text=True, timeout=30).stdout)
        self.assertEqual((version['commit'], version['source_fingerprint'], version['dirty']),
                         (build_check.TOOLCHAIN_COMMIT, SOURCE_FINGERPRINT, 'false'))
        short = short_root()
        self.addCleanup(short.cleanup)
        self.socket_root = Path(short.name); self.socket_root.chmod(0o700)
        self.assertLess(len(str(self.socket_root / ('cache/agent-workflow/sockets/' + 'a' * 24 + '.sock')).encode()), 100)
        self.tools = self.base / 'tools'
        self.tools.mkdir()
        self.forbidden = self.base / 'forbidden-effect'
        for name in ('codex', 'claude', 'gh', 'docker', 'podman', 'curl', 'wget', 'node'):
            tool = self.tools / name
            tool.write_text('#!/bin/sh\nprintf called >> ' + repr(str(self.forbidden)) + '\nexit 91\n')
            tool.chmod(0o700)
        (self.tools / 'git').symlink_to(Path(shutil.which('git')).resolve())
        self.environment = {'PATH': str(self.tools), 'HOME': str(self.base / 'home'),
            'XDG_CONFIG_HOME': str(self.base / 'configuration'), 'XDG_STATE_HOME': str(self.base / 'state'),
            'XDG_CACHE_HOME': str(self.socket_root / 'cache'), 'TMPDIR': str(self.socket_root), 'LANG': 'C.UTF-8',
            'AGENT_WORKFLOW_DISPATCH_PYTHON': sys.executable,
            'INSTALLED_FIXTURE_TOKEN': 'synthetic-private-value-no-live-credential',
            'CF_WORKFLOWS_GITHUB_TOKEN': 'synthetic-private-value-no-live-credential',
            'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull}

    def workspace(self, host, installed):
        workspace = self.base / ('target ' + host)
        workspace.mkdir()
        def git(*arguments):
            return subprocess.run(['git', '-c', 'core.hooksPath=' + os.devnull, *arguments],
                cwd=workspace, env=self.environment, capture_output=True, check=True, timeout=30).stdout.decode().strip()
        git('init', '-q', '-b', 'main')
        git('config', 'user.name', 'Deterministic Fixture')
        git('config', 'user.email', 'fixture@example.invalid')
        git('config', 'commit.gpgsign', 'false')
        (workspace / '.git/info/exclude').write_text('.agent-workflow/\n')
        (workspace / '.git/cf-fixture').mkdir()
        provider = workspace / '.git/cf-fixture/provider'
        provider.write_text('#!' + sys.executable + '\n' + (FIXTURES / 'provider.py').read_text())
        provider.chmod(0o700)
        shutil.copyfile(FIXTURES / 'reports.py', provider.parent / 'reports.py')
        auth = workspace / '.git/cf-fixture/auth.json'
        auth.write_text(json.dumps({'tokens': {'access_token': 'SYNTHETIC_NOT_A_CREDENTIAL',
                                             'account_id': 'fixture-account'}}))
        (workspace / 'agents.yml').write_text('controller: {run-timeout: 2h}\nagent-runtime: selected\nagents:\n  selected:\n'
            '    provider: codex-app-server\n    sandbox: workspace-write\n    model: configured-codex\n'
            '    command: ' + json.dumps(str(provider)) + '\n'
            '    authentication: {mode: native, credential-file: ' + json.dumps(str(auth)) + '}\n')
        (workspace / 'AGENTS.md').write_text('Inspect source and report evidence. Do not publish or change source.\n')
        (workspace / 'value.py').write_text('value = 1\n')
        git('add', '.');git('commit', '-qm', 'Introduce fixture value')
        target = git('rev-parse', 'HEAD')
        git('checkout', '-qb', 'fix')
        (workspace / 'value.py').write_text('value = 2\n')
        git('add', '.');git('commit', '-qm', 'Set fixture value to 2')
        head = git('rev-parse', 'HEAD')
        git('remote', 'add', 'origin', 'https://github.com/fixture/repository.git')
        git('update-ref', 'refs/remotes/origin/main', target)
        evidence = {'metadata': {'html_url': 'https://github.com/fixture/repository/pull/7', 'number': 7,
            'state': 'open', 'merged': False, 'draft': False, 'mergeable': True, 'mergeable_state': 'clean',
            'title': 'Set fixture value to 2',
            'body': 'The fixture value was stale.', 'updated_at': 'fixture-time',
            'user': {'id': 1, 'login': 'fixture'},
            'head': {'sha': head, 'ref': 'fix', 'repo': {'full_name': 'fixture/repository'}},
            'base': {'sha': target, 'ref': 'main', 'repo': {'full_name': 'fixture/repository'}}},
            'viewer': {'id': 1, 'login': 'fixture'}, 'comments': [], 'reviews': [], 'inline': [], 'threads': []}
        spec = self.base / ('helper ' + host + '.json')
        state = dk_pr_fix.state_namespace(Path(self.environment['XDG_STATE_HOME']), workspace)
        spec.write_text(json.dumps({'workspace': str(workspace), 'state': str(state),
            'helpers': str(installed / 'workflows/helpers'), 'pr': evidence['metadata']['html_url'],
            'head': head, 'evidence': evidence, 'log': str(self.base / ('helpers ' + host + '.jsonl'))}))
        return workspace, spec

    def start_controller(self, workspace, spec, *, ready_timeout=10):
        log = (self.base / (workspace.name + ' controller.log')).open('ab')
        self.addCleanup(log.close)
        process = subprocess.Popen([str(self.controller), str(workspace), sys.executable,
            str(FIXTURES / 'helper.py'), str(spec)], cwd=workspace, env=self.environment,
            stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        process.cf_owner = process_identity(process.pid)
        process.cf_address = None
        process.cf_socket = None
        self.addCleanup(self.stop_controller, workspace, process)
        self.assertIsNotNone(process.cf_owner)
        self.assertEqual(process.cf_owner[2], process.pid)
        deadline = time.monotonic() + ready_timeout
        while True:
            self.assertIsNone(process.poll(), 'fixture production controller exited')
            try:
                address = (workspace / '.agent-workflow/controller.address').read_text().strip()
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                    connection.settimeout(1);connection.connect(address)
                    connection.sendall(b'GET /health HTTP/1.0\r\n\r\n')
                    if connection.recv(4096).startswith(b'HTTP/1.0 200'):
                        self.assertEqual(process_identity(process.pid), process.cf_owner)
                        process.cf_address = address_identity(workspace / '.agent-workflow/controller.address')
                        process.cf_socket = Path(address)
                        return process
            except OSError:
                pass
            self.assertLess(time.monotonic(), deadline, 'fixture controller readiness bound')
            time.sleep(0.05)

    def stop_controller(self, workspace, process, *, shutdown_timeout=10, fallback_timeout=5):
        """Retain cleanup failures after bounded, identity-checked owned cleanup."""
        errors, stages = [], []
        owner = process.cf_owner
        if owner is None:
            self.fail('controller identity unavailable; refusing cleanup signals')
        address = workspace / '.agent-workflow/controller.address'
        try:
            members = session_processes(owner)
            if members and process.poll() is None:
                if process.cf_address is not None:
                    if address_identity(address) != process.cf_address:
                        raise AssertionError('controller address identity changed; refusing stop request')
                    # Authenticate the connected peer before the supported
                    # shutdown request; a locator alone carries no PID authority.
                    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                        connection.settimeout(5)
                        connection.connect(address.read_text().strip())
                        peer, uid, _ = struct.unpack('3i', connection.getsockopt(
                            socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('3i')))
                        if peer != owner[0] or uid != owner[3] or process_identity(peer) != owner:
                            raise AssertionError('controller socket peer identity changed; refusing stop request')
                        connection.sendall(b'POST /shutdown HTTP/1.0\r\nContent-Length: 0\r\n\r\n')
                        response = connection.recv(4096)
                        stages.append({'stop_response': response.decode(errors='replace')})
                        if b' 200 ' not in response.split(b'\r\n', 1)[0]:
                            errors.append('controller stop request failed')
                else:
                    signal_owned(owner, signal.SIGTERM)
                try:
                    process.wait(timeout=shutdown_timeout)
                except subprocess.TimeoutExpired:
                    errors.append('controller graceful shutdown exceeded bound')
        except (AssertionError, OSError, subprocess.TimeoutExpired) as error:
            errors.append(str(error))
        # Each phase has one shared allowance for all descendants, never one
        # timeout per PID. The engine gives provider processes their own groups;
        # the new isolated session retains ownership across those groups.
        for signum in (signal.SIGTERM, signal.SIGKILL):
            try:
                deadline = time.monotonic() + fallback_timeout
                while True:
                    process.poll()
                    members = session_processes(owner)
                    if not members:
                        break
                    for identity in members:
                        signal_owned(identity, signum)
                    if time.monotonic() >= deadline:
                        break
                    time.sleep(min(0.05, max(0, deadline - time.monotonic())))
                stages.append({'signal': signum, 'survivors': session_processes(owner)})
            except (AssertionError, OSError) as error:
                errors.append(str(error))
                break
        try:
            process.poll()
            survivors = session_processes(owner)
            if survivors or process.poll() is None:
                errors.append('owned controller or descendants survived bounded cleanup')
        except (AssertionError, OSError) as error:
            survivors = 'identity unavailable'
            errors.append(str(error))
        # Forced exit can bypass Go's deferred socket/address removal. Retain
        # those artifacts and fail cleanup; never unlink another owner's files.
        if address.exists() or address.is_symlink():
            errors.append('controller address remains after bounded cleanup')
        retained_socket = getattr(process, 'cf_socket', None)
        if retained_socket is not None and (retained_socket.exists() or retained_socket.is_symlink()):
            errors.append('controller socket remains after bounded cleanup')
        diagnostic = {'owner': owner, 'stages': stages, 'survivors': survivors, 'errors': errors}
        diagnostic_path = self.base / ('cleanup ' + str(process.pid) + '.json')
        attempts = json.loads(diagnostic_path.read_text()) if diagnostic_path.exists() else []
        attempts.append(diagnostic)
        diagnostic_path.write_text(json.dumps(attempts, indent=2))
        if errors:
            self.fail('full-main controller cleanup failed: ' + '; '.join(errors))

    def dispatch(self, installed, workspace, request_id, *, deadline=None):
        request = self.base / (request_id + '.json')
        request.write_text(json.dumps({'inputs': {'schema_version': 1, 'kind': 'cf-workflows-admission',
            'phase': 'run', 'request': {'pr': 'https://github.com/fixture/repository/pull/7',
                'instructions': 'Inspect and finish the full default PR maintenance plan.'},
            'deployment': {'controller': {'run-timeout': '2h'},
                'execution': {'mode': 'container', 'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
                'agents': {'selected': {'provider': admission.CODEX_PROVIDER, 'sandbox': 'workspace-write'}}},
            'configuration': None}}))
        remaining = deadline - time.monotonic() if deadline is not None else 60
        self.assertGreater(remaining, 0, 'full unchanged main root exceeded 3600 seconds')
        result = subprocess.run([self.cli, 'plugin', 'dispatch', '--plugin-root', str(installed),
            '--workspace', str(workspace), '--request-id', request_id, '--request-file', str(request), 'dk-pr-fix'],
            cwd=workspace, env=self.environment, capture_output=True, text=True, timeout=min(60, remaining))
        if deadline is not None:
            self.assertLess(time.monotonic(), deadline, 'full unchanged main root exceeded 3600 seconds')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        value = json.loads(result.stdout)
        (self.base / ('latest ' + workspace.name + '.json')).write_text(result.stdout)
        return value

    def exercise(self, host):
        installed = self.installed(host)
        original_package = snapshot(installed)
        staged_descriptor = package.parse_descriptor((self.base / ('staged ' + host) / 'plugin.yaml').read_bytes())
        entry = next(item for item in staged_descriptor['skills'] if item['name'] == 'dk-pr-fix')
        self.assertEqual(json.loads((installed / 'dispatchers/dk-pr-fix.json').read_bytes()),
                         package.dispatcher_manifest(self.base / ('staged ' + host), entry, build_modes=True))
        self.assertEqual((installed / 'workflows/main.yml').read_bytes(),
                         (dk_pr_fix.INSTALL / 'workflows/main.yml').read_bytes())
        workspace, spec = self.workspace(host, installed)
        target_before = {name: (workspace / name).read_bytes() for name in ('AGENTS.md', 'value.py', 'agents.yml')}
        git_before = subprocess.run(['git', 'status', '--porcelain'], cwd=workspace,
            env=self.environment, check=True, capture_output=True, timeout=30).stdout
        process = self.start_controller(workspace, spec)
        deadline = time.monotonic() + 3600
        result = self.observe_root(installed, workspace, 'main-' + host, deadline)
        root = result['run_id']
        self.assertEqual(self.dispatch(installed, workspace, 'main-' + host), result)
        self.assertTrue(result['complete'] and result['ready'])
        observed = self.qualify(host, workspace, spec, root, result)
        self.stop_controller(workspace, process)
        process = self.start_controller(workspace, spec)
        self.assertEqual(self.dispatch(installed, workspace, 'main-' + host), result)
        self.assertEqual(self.qualify(host, workspace, spec, root, result), observed)
        self.assertEqual(snapshot(installed), original_package)
        self.assertFalse(self.forbidden.exists())
        self.assertEqual({name: (workspace / name).read_bytes() for name in target_before}, target_before)
        self.assertEqual(subprocess.run(['git', 'status', '--porcelain'], cwd=workspace,
            env=self.environment, check=True, capture_output=True, timeout=30).stdout, git_before)
        self.stop_controller(workspace, process)

    def observe_root(self, installed, workspace, request_id, deadline):
        """Start can already be terminal; every observation retains one root and bound."""
        result = self.dispatch(installed, workspace, request_id, deadline=deadline)
        self.assertIn('run_id', result, result)
        root = result['run_id']
        binding = self.original_binding(installed, workspace, request_id)
        while True:
            self.assertLess(time.monotonic(), deadline, 'full unchanged main root exceeded 3600 seconds')
            self.assertEqual(self.original_binding(installed, workspace, request_id), binding)
            if observe_value(self, result, binding, root): return result
            time.sleep(min(5, max(0, deadline - time.monotonic())))
            result = self.dispatch(installed, workspace, request_id, deadline=deadline)
            self.assertIn('run_id', result, result)

    def original_binding(self, installed, workspace, request_id):
        key = admission.digest({'workspace': str(workspace), 'request_id': request_id, 'skill': 'dk-pr-fix'})
        retained = Path(self.environment['XDG_STATE_HOME']) / 'cf-workflows/installed-sessions' / key
        path = retained / 'workflows' / (key + '.json')
        saved = json.loads(path.read_text()); scope = saved['binding']['scope']
        self.assertEqual((scope['skill'], scope['workspace'], scope['original_root'], scope['request_id']),
                         ('dk-pr-fix', str(workspace), str(installed), request_id))
        installed_workflow_state.validate(saved, retained, scope)
        self.assertIs(saved['attempted'], True)
        self.assertEqual(saved['binding']['request_inputs_digest'],
            admission.digest(json.loads((self.base / (request_id + '.json')).read_text())['inputs']))
        return {**saved['binding'], 'configured_identity': saved['workflow']['expected_identity']}

    def qualify(self, host, workspace, spec_path, root, public):
        spec = json.loads(spec_path.read_text())
        state = Path(spec['state'])
        calls = [json.loads(line) for line in Path(spec['log']).read_text().splitlines()]
        executed = [call for call in calls if call['phase'] == 'execute']
        operations = Counter(call['input']['operation'] if call['operation'] == 'invoke'
                             else call['operation'] for call in executed)
        self.assertEqual(operations, EXPECTED_HELPERS)
        self.assertEqual(sum(operations.values()), 57)
        keys = [call['context']['operation_key'] for call in executed]
        self.assertEqual(len(set(keys)), 57, 'a helper execution boundary replayed')
        [preparation] = [call['input']['payload'] for call in executed
                        if call['operation'] == 'invoke' and call['input']['operation'] == 'prepare']
        for name in ('tasks', 'finalizers', 'reviewers', 'limits'):
            self.assertEqual(preparation['controls'][name], admission.DEFAULTS[name])
        artifacts = {path.name: json.loads(path.read_text()) for path in (state / 'artifacts').glob('*.json')}
        [plan] = [value for value in artifacts.values()
                  if 'execution_fingerprint' in value and 'tasks' in value and 'stages' in value]
        self.assertEqual({call['context']['execution_fingerprint'] for call in calls}, {plan['execution_fingerprint']})
        native_ids = {task['id'] for task in plan['tasks'] if task['id'] != 'ci_repair'}
        self.assertEqual(len(native_ids), 11)
        native = [json.loads(line) for line in (workspace / '.git/cf-fixture/native.jsonl').read_text().splitlines()]
        turns = [frame for frame in native if frame['method'] == 'turn/start']
        self.assertEqual(len(turns), 11)
        assigned = []
        for frame in turns:
            text = '\n'.join(item['text'] for item in frame['params']['input'])
            assignment = json.loads(text.split('\n\nTask input (JSON):\n', 1)[1])
            assignment = assignment.get('assignment', assignment)
            assigned.append(assignment['task']['id'])
            self.assertEqual(assignment['findings'], [])
            self.assertNotIn('supplied_skill', assignment['task'])
        self.assertEqual(set(assigned), native_ids)
        sessions = {}
        for frame in native:
            sessions.setdefault(frame['pid'], []).append(frame)
        self.assertEqual(len(sessions), 11)
        for frames in sessions.values():
            self.assertEqual(Counter(frame['method'] for frame in frames), Counter({
                'initialize': 1, 'initialized': 1, 'skills/list': 2, 'skills/config/write': 2,
                'thread/start': 1, 'turn/start': 1}))
            [start] = [frame['params'] for frame in frames if frame['method'] == 'thread/start']
            self.assertEqual(start['approvalPolicy'], 'never')
            disabled = {frame['params']['path'] for frame in frames if frame['method'] == 'skills/config/write'}
            self.assertEqual(disabled, {str(workspace / name / 'SKILL.md') for name in ('repo-skill', 'user-skill')})
            self.assertTrue(all(frame['params']['enabled'] is False for frame in frames
                                if frame['method'] == 'skills/config/write'))
        ledgers = [path for path in (state / 'runs').glob('*.sqlite') if len(path.stem) == 64]
        self.assertEqual(len(ledgers), 1)
        with closing(sqlite3.connect(ledgers[0].as_uri() + '?mode=ro', uri=True)) as db:
            claims = list(db.execute('SELECT task,state,agent FROM claims'))
            self.assertEqual({task for task, _, _ in claims}, native_ids)
            self.assertEqual({state for _, state, _ in claims}, {'complete'})
            self.assertEqual(len({agent for _, _, agent in claims}), 11)
            agents = {task: agent for task, _, agent in claims}
            reviewer = next(task['id'] for task in plan['tasks'] if task['kind'] == 'review')
            self.assertNotEqual(agents[reviewer], agents['finding_verification'])
            self.assertEqual(db.execute('SELECT count(*) FROM report_rejections').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM publication_effects').fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM operations WHERE state!='complete'").fetchone()[0], 0)
            [completion] = db.execute("SELECT result FROM operations WHERE kind='completion'").fetchall()
        complete = artifacts[Path(completion[0]).name]['result']['output']
        self.assertTrue(complete['complete'], complete)
        self.assertTrue(complete['ready'], complete)
        self.assertEqual(hashlib.sha256(admission.canonical(artifacts[Path(completion[0]).name])).hexdigest() + '.json',
                         Path(completion[0]).name)
        self.assertEqual(declared_outputs(complete), public['workflow_result']['outputs'])
        self.assertEqual({key: value for key, value in declared_outputs(complete).items()
                          if key != 'repository_drafting'},
                         {key: public[key] for key in ('complete', 'ready', 'provisional', 'clean_review')})
        self.assertNotIn('repository_drafting', public)
        evidence = {'root': root, 'source_commit': build_check.TOOLCHAIN_COMMIT,
            'source_fingerprint': SOURCE_FINGERPRINT, 'native_sessions': 11, 'helper_executions': 57,
            'helper_operations': dict(operations), 'claims': sorted(claims),
            'application_completion': complete}
        (self.base / ('qualification ' + host + '.json')).write_text(json.dumps(evidence, indent=2))
        return evidence

    def test_codex_full_default_main_original_root(self):
        self.exercise('codex')

    def test_claude_full_default_main_original_root(self):
        self.exercise('claude')
