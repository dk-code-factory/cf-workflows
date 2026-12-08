"""Opt-in original public feedback-read early-stop boundaries; never completion."""
from contextlib import closing
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import sqlite3
import stat
import struct
import subprocess
import tempfile
import threading
import time

import yaml

from cf_workflows import admission, dk_pr_fix, installed_recovery, installed_workflow_state, package
from scripts import check_package_build as build_check
from scripts import run_test_pieces as runner
from tests import installed_feedback_fixture as fixture
from tests.installed_feedback_evidence import Closure, owned_file
from tests.installed_session_component import Leaf, digest
from tests.test_installed_dispatch_engine_runtime import read_only, snapshot

PODMAN_SELECTION_KEYS = ('PATH', 'HOME', 'XDG_RUNTIME_DIR', 'XDG_CONFIG_HOME',
                         'XDG_DATA_HOME', 'TMPDIR')

def runtime_environment(environment):
    return {key: environment[key] for key in PODMAN_SELECTION_KEYS if key in environment}

def configure_storage(environment, store, runtime_dir):
    """Select the reviewed store through a selector the stock runner retains."""
    storage = Path(environment['XDG_CONFIG_HOME']) / 'containers/storage.conf'
    storage.parent.mkdir(parents=True)
    with storage.open('x') as stream:
        stream.write('[storage]\ndriver = "overlay"\ngraphroot = ' +
            json.dumps(store['graphRoot']) + '\nrunroot = ' + json.dumps(store['runRoot']) + '\n')
    environment.pop('CONTAINERS_STORAGE_CONF', None)
    environment['XDG_RUNTIME_DIR'] = str(runtime_dir)
    return storage


class FeedbackBoundary(Leaf):
    host_target = 'codex'

    def public_fixture(self):
        return fixture

    def provider_fixture(self):
        return self.public_fixture().FIXTURE / 'hold_codex.py'

    def prepare_provider(self):
        bridge = self.workspace / 'bridge/hold_codex.py'
        bridge.parent.mkdir()
        bridge.write_bytes(self.provider_fixture().read_bytes())
        bridge.chmod(0o700)
        return bridge

    def __init__(self, case, boundary):
        super().__init__(case, self.host_target)
        if boundary not in ('pending-reentry', 'stopped-restart', 'stopped-attention-reentry', 'public-canceled-restart'):
            raise ValueError('explicit fixed public boundary required')
        self.boundary = boundary
        self.receipt.update(contract=self.public_fixture().check_contract(), boundary=boundary,
            transport='SCRIPTED Codex app-server HOLD fixture; no completion')
        self.evidence = Path(tempfile.mkdtemp(prefix='feedback-boundary-',
            dir=os.environ['CF_F03F_RECEIPTS'])).resolve()
        self.receipt['evidence_directory'] = str(self.evidence)
        self.configure_short_tmp()
        self.podman = None
        self.runtime_ready = False
        self.completed = False
        self.capture_number = 0
        self.request_id = 'f03f-feedback-read'
        self.environment['CF_WORKFLOWS_GITHUB_TOKEN'] = self.environment['INSTALLED_FIXTURE_TOKEN']
        self.namespace = dk_pr_fix.state_namespace(Path(self.environment['XDG_STATE_HOME']), self.workspace)
        self.request_key = installed_recovery.request_key({'workspace': str(self.workspace),
            'request_id': self.request_id, 'skill': self.public_fixture().ENTRY})
        self.retained = Path(self.environment['XDG_STATE_HOME']) / 'cf-workflows/installed-sessions' / self.request_key

    def configure_short_tmp(self):
        # The pinned engine uses TMPDIR/aw-task-state-<uint32>/rpc.sock. Keep this
        # component's allocation independent of the piece runner's long path.
        self.short_tmp = Path(tempfile.mkdtemp(prefix='f3-', dir=os.environ.get('TMPDIR', '/tmp')))
        try:
            self.short_tmp_fd = os.open(self.short_tmp, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except Exception:
            self.short_tmp.rmdir()
            raise
        owned = os.fstat(self.short_tmp_fd)
        self.receipt['short_tmp'] = {'path': str(self.short_tmp), 'device': owned.st_dev,
            'inode': owned.st_ino, 'uid': owned.st_uid, 'mode': stat.S_IMODE(owned.st_mode),
            'max_task_state_socket_bytes': len(os.fsencode(self.short_tmp / 'aw-task-state-4294967295/rpc.sock'))}
        self.case.assertEqual(self.short_tmp, self.short_tmp.resolve(strict=True))
        self.case.assertEqual(owned.st_uid, os.getuid())
        self.case.assertEqual(stat.S_IMODE(owned.st_mode), 0o700)
        self.case.assertLessEqual(self.receipt['short_tmp']['max_task_state_socket_bytes'], 107)
        self.environment['TMPDIR'] = str(self.short_tmp)

    def cleanup_short_tmp(self):
        record = self.receipt['short_tmp']
        started = time.monotonic()
        handler, alarm = signal.getsignal(signal.SIGALRM), signal.getitimer(signal.ITIMER_REAL)
        def expired(_signum, _frame):
            raise TimeoutError('owned short TMPDIR cleanup deadline')
        try:
            signal.signal(signal.SIGALRM, expired)
            signal.setitimer(signal.ITIMER_REAL, 2)
            cleanup = self.receipt.get('cleanup', {})
            if not cleanup.get('address_removed') or cleanup.get('leftover_pids', ['unknown']):
                raise ValueError('retain scratch until owned engine shutdown is confirmed')
            current = self.short_tmp.lstat()
            reserved = os.fstat(self.short_tmp_fd)
            expected = (record['device'], record['inode'], record['uid'], record['mode'])
            for identity in (current, reserved):
                if (identity.st_dev, identity.st_ino, identity.st_uid,
                        stat.S_IMODE(identity.st_mode)) != expected or not stat.S_ISDIR(identity.st_mode):
                    raise ValueError('owned scratch identity changed; refusing removal')
            record['entries_after_engine_stop'] = sorted(os.listdir(self.short_tmp_fd))
            shutil.rmtree(self.short_tmp)
            record['removed'] = not self.short_tmp.exists()
        except Exception as error:
            record.update(removed=False, cleanup_error=type(error).__name__)
        finally:
            os.close(self.short_tmp_fd)
            self.short_tmp_fd = None
            record['cleanup_seconds'] = time.monotonic() - started
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, handler)
            if alarm[0]:
                signal.setitimer(signal.ITIMER_REAL, max(.001, alarm[0] - record['cleanup_seconds']), alarm[1])

    def runtime(self, *args, cleanup=False):
        """Read-only Podman inspection, with the same reserved-leader cleanup."""
        if args[:2] not in (('image', 'inspect'), ('ps', '-a'), ('info', '--format=json')):
            raise ValueError('component runtime diagnostics are read-only')
        started = time.monotonic()
        timeout = 1 if cleanup else self.budget(3)
        with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
            process = subprocess.Popen([self.podman, *args], cwd=self.workspace,
                env=runtime_environment(self.environment), stdin=subprocess.DEVNULL, stdout=stdout,
                stderr=stderr, start_new_session=True)
            try:
                while not runner._leader_exited(process):
                    if time.monotonic() - started >= timeout:
                        raise TimeoutError('bounded Podman inspection exceeded deadline')
                    time.sleep(.01)
            finally:
                runner._stop(process)
            stdout.seek(0)
            stderr.seek(0)
            output, errors = stdout.read(), stderr.read()
        commands = self.receipt.setdefault('runtime_commands', [])
        prefix = self.evidence / ('runtime-' + str(len(commands) + 1))
        for suffix, data in (('.stdout', output), ('.stderr', errors)):
            with prefix.with_suffix(suffix).open('xb') as stream:
                stream.write(data)
            prefix.with_suffix(suffix).chmod(0o600)
        commands.append({'argv': list(args),
            'seconds': time.monotonic() - started, 'returncode': process.returncode,
            'environment': runtime_environment(self.environment), 'evidence_prefix': str(prefix),
            'stdout_sha256': digest(output), 'stderr_sha256': digest(errors)})
        self.case.assertEqual(process.returncode, 0, errors.decode(errors='replace'))
        return json.loads(output)

    def observer_identity(self):
        """Bind this workspace locator/socket to the reserved foreground owner."""
        self.budget(0)
        if runner._leader_exited(self.controller):
            raise ValueError('observer reserved controller exited')
        locator = self.workspace / '.agent-workflow/controller.address'
        if locator != locator.resolve():
            raise ValueError('observer locator must be canonical')
        descriptor = os.open(locator, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
                raise ValueError('observer locator ownership')
            data = os.read(descriptor, 257)
        finally:
            os.close(descriptor)
        address = data.decode().strip()
        if len(data) > 256 or not address.startswith('/') or len(os.fsencode(address)) >= 100:
            raise ValueError('observer socket address')
        path = Path(address)
        if path != path.resolve():
            raise ValueError('observer socket must be canonical')
        sock = path.lstat()
        if not stat.S_ISSOCK(sock.st_mode) or sock.st_uid != os.getuid() or stat.S_IMODE(sock.st_mode) != 0o600:
            raise ValueError('observer socket ownership')
        current = locator.lstat()
        if (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino):
            raise ValueError('observer locator changed during read')
        identity = {'locator': [info.st_dev, info.st_ino], 'address': address,
                    'socket': [sock.st_dev, sock.st_ino], 'pid': self.controller.pid, 'uid': os.getuid()}
        if hasattr(self, 'observer_owner') and identity != self.observer_owner:
            raise ValueError('observer current owner changed')
        return identity

    def owned_get(self, path, expected, *, until=None):
        # Linux Unix permissions plus kernel peer credentials authenticate the
        # existing owner. The stock controller has no HTTP bearer-token API.
        if path != '/health' and not re.fullmatch('/runs/[0-9a-f]{32}', path):
            raise ValueError('fixed fixture GET endpoint required')
        owner = self.observer_identity()
        self.observer_owner = owner
        self.receipt['observer_owner'] = owner
        started, stamp = time.monotonic(), time.time()
        deadline = started + self.budget(1)
        if until is not None:
            deadline = min(deadline, until)
        if deadline <= started:
            raise TimeoutError('observer enclosing setup deadline')
        connection = http.client.HTTPConnection('localhost')
        channel = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        connection.sock = channel
        # Keep this exact socket reserved even when HTTPConnection closes its
        # own handle after Connection: close. Shutdown interrupts connect/send,
        # status/informational headers and body reads at one absolute deadline.
        reserved = channel.dup()
        cancel, fired = threading.Event(), threading.Event()
        def expire():
            if not cancel.wait(max(0, deadline - time.monotonic())):
                fired.set()
                try:
                    reserved.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
        watchdog = threading.Thread(target=expire, name='f03c-observer-deadline', daemon=False)
        def remaining():
            value = min(deadline, self.deadline) - time.monotonic()
            if value <= 0:
                raise TimeoutError('observer request deadline')
            channel.settimeout(value)
        response = None
        try:
            watchdog.start()
            remaining()
            channel.connect(owner['address'])
            pid, uid, _gid = struct.unpack('3i', channel.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if (pid, uid) != (owner['pid'], owner['uid']):
                raise ValueError('observer peer is not reserved owner')
            remaining()
            connection.request('GET', path)
            remaining()
            response = connection.getresponse()
            if response.status != 200:
                raise ValueError('observer HTTP status')
            data = bytearray()
            while not response.isclosed():
                remaining()
                block = response.read1(min(65536, 1048577 - len(data)))
                if not block:
                    break
                data.extend(block)
                if len(data) > 1048576:
                    raise ValueError('observer response exceeds 1MiB')
        except (OSError, http.client.HTTPException) as error:
            self.budget(0)  # Preserve the original outer work deadline.
            if fired.is_set() or time.monotonic() >= deadline:
                raise TimeoutError('observer absolute request deadline') from error
            raise
        finally:
            cancel.set()
            joined_at = time.monotonic()
            if watchdog.ident is not None:
                watchdog.join(.2)
            alive = watchdog.is_alive()
            self.receipt.setdefault('observer_watchdogs', []).append({
                'expired': fired.is_set(), 'joined': not alive,
                'join_seconds': time.monotonic() - joined_at})
            if alive:
                # Retain the reserved descriptor if an unexpected scheduler or
                # shutdown failure prevents joining; never reuse/close its FD.
                self.observer_watchdog_leaks = getattr(self, 'observer_watchdog_leaks', [])
                self.observer_watchdog_leaks.append((watchdog, reserved))
            else:
                reserved.close()
            if response is not None:
                response.close()
            connection.close()
            channel.close()
            if alive:
                raise RuntimeError('observer watchdog did not join; owned descriptor retained')
        if fired.is_set() or time.monotonic() >= deadline:
            raise TimeoutError('observer absolute request deadline')
        self.observer_identity()
        self.budget(0)
        def pairs(items):
            value = {}
            for key, item in items:
                if key in value:
                    raise ValueError('observer duplicate JSON key')
                value[key] = item
            return value
        def nonfinite(_value):
            raise ValueError('observer nonfinite JSON')
        value = json.loads(data, object_pairs_hook=pairs, parse_constant=nonfinite)
        if not isinstance(value, dict):
            raise ValueError('observer run object required')
        for key, item in expected.items():
            if type(value.get(key)) is not type(item) or value[key] != item:
                raise ValueError('observer run binding changed: ' + key)
        if path != '/health' and (not isinstance(value.get('jobs'), dict) or not isinstance(value.get('status'), str)):
            raise ValueError('observer run schema')
        if time.monotonic() >= deadline:
            raise TimeoutError('observer request deadline')
        self.receipt.setdefault('run_observations', []).append({'started_monotonic': started,
            'started_unix': stamp, 'finished_monotonic': time.monotonic(),
            'path': path, 'id': value.get('id'), 'status': value.get('status', 'health'), 'bytes': len(data), 'sha256': digest(data)})
        return value

    def owned_containers(self, *, cleanup=False):
        workspace_hash = digest(str(self.workspace).encode())
        return self.runtime('ps', '-a', '--filter', 'label=agent-workflow.workspace=' +
                            workspace_hash, '--format', 'json', cleanup=cleanup)

    def image_prerequisite(self):
        image_receipt_path = Path(os.environ['CF_F03F_IMAGE_RECEIPT']).resolve(strict=True)
        image_receipt = json.loads(image_receipt_path.read_bytes())
        context = json.loads((self.public_fixture().FIXTURE / 'image-context.json').read_bytes())
        self.case.assertIs(image_receipt['passed'], True)
        self.case.assertEqual(image_receipt['context'], context)
        self.case.assertEqual(image_receipt['leftover_containers'], [])
        self.case.assertEqual(image_receipt['image_id'], self.public_fixture().IMAGE_ID)
        self.case.assertIn(self.public_fixture().IMAGE, image_receipt['image']['RepoDigests'])
        self.image = self.public_fixture().IMAGE
        self.receipt['image_prerequisite'] = {'path': str(image_receipt_path),
            'sha256': digest(image_receipt_path.read_bytes()), 'image_id': self.public_fixture().IMAGE_ID, 'image_reference': self.image}
        return image_receipt, context

    def engine_identity(self):
        return {'commit': build_check.TOOLCHAIN_COMMIT, 'version': '0.2.15', 'dirty': 'false',
                'source_fingerprint': self.public_fixture().ENGINE_FINGERPRINT}

    def prepare(self):
        # This dependency is intentionally explicit. No old CLI/no-guardian or
        # cross-worktree module fallback is permitted before F03c0 is present.
        from scripts import container_component_artifacts as artifacts
        bundle = Path(os.environ['CF_F03F_BUNDLE']).resolve(strict=True)
        self.cli = str(artifacts.stage_bundle(bundle, self.base / 'engine'))
        self.case.assertEqual(digest(Path(self.cli).read_bytes()),
                              digest(Path(os.environ['CF_PLAN_ENGINE']).resolve().read_bytes()))
        actual = self.command('version', limit=3)
        self.case.assertEqual({k: actual[k] for k in ('commit', 'version', 'dirty', 'source_fingerprint')},
            self.engine_identity())
        self.receipt.update(source=runner.source_identity(Path(__file__).resolve().parents[1]),
            helper_sha256=digest(Path(__file__).read_bytes()),
            fixture_helper_sha256=digest(Path(self.public_fixture().__file__).read_bytes()),
            provider_fixture_sha256=digest(self.provider_fixture().read_bytes()),
            engine={'version': actual, 'sha256': digest(Path(self.cli).read_bytes()),
                    'bundle': json.loads((self.base / 'engine/bundle.json').read_bytes())})
        image_receipt, context = self.image_prerequisite()
        self.podman = shutil.which('podman')
        self.case.assertIsNotNone(self.podman, 'explicit rootless Podman prerequisite')
        self.podman = str(Path(self.podman).resolve(strict=True))
        store = image_receipt['podman_info']['store']
        self.case.assertTrue(image_receipt['podman_info']['host']['security']['rootless'])
        self.case.assertEqual(store['graphDriverName'], 'overlay')
        self.case.assertEqual(store['graphOptions'], {})
        # The piece runner deliberately replaces XDG_RUNTIME_DIR. The reviewed
        # rootless runtime directory therefore needs its own explicit input.
        runtime_dir = Path(os.environ['CF_F03F_RUNTIME_DIR'])
        self.case.assertEqual(runtime_dir, runtime_dir.resolve(strict=True))
        self.case.assertEqual(runtime_dir.stat().st_uid, os.getuid())
        self.case.assertEqual(Path(store['runRoot']).parent, runtime_dir)
        storage = configure_storage(self.environment, store, runtime_dir)
        self.environment.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_COUNT='0', GIT_CONFIG_PARAMETERS='', GIT_TEMPLATE_DIR='')
        for name, binary in (('podman', self.podman), ('git', shutil.which('git'))):
            self.case.assertIsNotNone(binary)
            target = Path(binary).resolve(strict=True)
            (self.tools / name).unlink(missing_ok=True)
            (self.tools / name).symlink_to(target)
            self.receipt.setdefault('host_tools', {})[name] = {
                'path': str(target), 'sha256': digest(target.read_bytes())}
        # Probe with precisely the credential-free selection environment the
        # stock container runner will use, before any controller/start.
        current_info = self.runtime('info', '--format=json')
        self.case.assertTrue(current_info['host']['security']['rootless'])
        for key in ('graphRoot', 'runRoot', 'graphDriverName', 'graphOptions'):
            self.case.assertEqual(current_info['store'][key], store[key])
        [current_image] = self.runtime('image', 'inspect', self.image)
        self.case.assertEqual(current_image['Id'].removeprefix('sha256:'), self.public_fixture().IMAGE_ID.removeprefix('sha256:'))
        self.case.assertEqual(current_image['Config'], image_receipt['image']['Config'])
        self.receipt['storage_config_sha256'] = digest(storage.read_bytes())
        self.receipt['storage_config_path'] = str(storage)
        self.runtime_ready = True
        self.case.assertEqual(self.owned_containers(), [])
        commits = self.public_fixture().seed(self.workspace)
        self.case.assertEqual(commits, context['commits'])
        self.receipt['git'] = commits
        (self.workspace / '.fixture-observations').mkdir()
        bridge = self.prepare_provider()
        configuration = {'agent-runtime': 'native', **self.public_fixture().deployment()}
        configuration['execution']['cleanup'] = 'strict'
        configuration['agents']['native'].update(command=str(bridge), model='configured-model',
            authentication={'mode': 'api-key', 'credential-env': 'INSTALLED_FIXTURE_TOKEN'})
        agents = self.workspace / 'agents.yml'
        agents.write_text(yaml.safe_dump(configuration, sort_keys=False))
        self.receipt['agents_sha256'] = digest(agents.read_bytes())
        project = self.public_fixture().stage(self.base / 'project')
        self.command('plugin', 'build', '--target', self.host, '--output', str(self.base / 'built'), str(project), limit=8)
        self.installed = self.base / 'relocated installation'
        shutil.copytree(self.base / 'built/cf-workflows/plugins/cf-workflows', self.installed)
        read_only(self.installed); self.original = snapshot(self.installed)
        self.receipt['installation'] = self.original
        self.request_path = self.base / 'request.json'
        self.request_path.write_bytes(self.public_fixture().canonical(self.public_fixture().public_request()))
        self.receipt['request_sha256'] = digest(self.request_path.read_bytes())
        binding = next(x for x in package.parse_descriptor((project / 'plugin.yaml').read_bytes())['skills']
                       if x['name'] == self.public_fixture().ENTRY)
        self.case.assertEqual(json.loads((self.installed / ('dispatchers/' + self.public_fixture().ENTRY + '.json')).read_bytes()),
                              package.dispatcher_manifest(project, binding, build_modes=True))

    def start_controller(self):
        if self.controller is not None:
            raise ValueError('stop and reap original owner before restart')
        self.controller_log = (self.base / 'controller.log').open('ab')
        self.controller = subprocess.Popen([self.cli, 'controller', '--workspace', str(self.workspace)],
            cwd=self.workspace, env=self.environment, stdin=subprocess.DEVNULL,
            stdout=self.controller_log, stderr=self.controller_log, start_new_session=True)
        record = {'pid': self.controller.pid, 'started_monotonic': time.monotonic(), 'started_unix': time.time()}
        self.receipt.setdefault('controller_generations', []).append(record)
        until = time.monotonic() + self.budget(3)
        while True:
            try:
                self.owned_get('/health', {'version': 1, 'engine_version': self.engine_identity()['version']})
                break
            except FileNotFoundError:
                if time.monotonic() >= until:
                    raise TimeoutError('owned controller readiness deadline')
                time.sleep(self.budget(.02))
        record['owner'] = self.observer_owner

    def stop_controller(self):
        original = self.controller
        if original is None:
            raise ValueError('no reserved controller to stop')
        started = time.monotonic()
        try:
            self.command('stop', '--workspace', str(self.workspace), limit=3)
            until = time.monotonic() + self.budget(3)
            address = self.workspace / '.agent-workflow/controller.address'
            while address.exists() or not runner._leader_exited(original):
                if time.monotonic() >= until:
                    raise TimeoutError('owned controller stop deadline')
                time.sleep(self.budget(.02))
        finally:
            runner._stop(original)  # Only the still-reserved direct leader/group.
            self.controller_log.close()
        self.controller = None
        self.receipt['controller_generations'][-1].update(stopped=True, stop_seconds=time.monotonic() - started)
        self.case.assertFalse((self.workspace / '.agent-workflow/controller.address').exists())
        del self.observer_owner  # A new pin requires a new reserved, ready owner.

    def dispatch_public(self, label):
        started, stamp = time.monotonic(), time.time()
        try:
            value = self.command('plugin', 'dispatch', '--plugin-root', str(self.installed),
                '--workspace', str(self.workspace), '--request-id', self.request_id,
                '--request-file', str(self.request_path), self.public_fixture().ENTRY, limit=30)
            self.receipt.setdefault('public_dispatches', []).append({'label': label,
                'started_monotonic': started, 'started_unix': stamp,
                'finished_monotonic': time.monotonic(), 'response': value})
            return value
        finally:
            try:
                self.capture_materials(label)  # Before the caller's first assertion.
            except Exception as error:
                self.receipt.setdefault('material_capture_errors', []).append(
                    {'label': label, 'error_type': type(error).__name__})

    def command(self, *args, limit=5, cleanup=False):
        """Retain interrupted public dispatch evidence before propagating failure."""
        cancel = args[:1] == ('cancel',)
        if args[:2] != ('plugin', 'dispatch') and not cancel:
            return super().command(*args, limit=limit, cleanup=cleanup)
        if cancel and (len(args) != 6 or args[1:5] != ('--workspace', str(self.workspace), '--timeout', '2s')
                       or args[5] != self.receipt['root_observation']['id']):
            raise ValueError('only original-root public cancel command permitted')
        started, stamp = time.monotonic(), time.time()
        # One public dispatch includes capture, admission and retained reads.
        # Its allocation never resets the component's original 45-second alarm.
        timeout = self.budget(min(limit, 2 if cancel else 30))
        args = self._dispatch_argv(args, started, timeout)
        record = {'argv': list(args), 'started_monotonic': started, 'started_unix': stamp,
                  'timeout_seconds': timeout}
        commands = self.receipt.setdefault('commands', [])
        commands.append(record)
        prefix = self.evidence / ('command-' + str(len(commands)))
        failure = None
        streams = {}
        with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
            process = subprocess.Popen([self.cli, *args], cwd=self.workspace, env=self.environment,
                stdin=subprocess.DEVNULL, stdout=output, stderr=errors, start_new_session=True)
            record['pid'] = process.pid
            try:
                while not runner._leader_exited(process):
                    if time.monotonic() - started >= timeout:
                        raise TimeoutError('bounded CLI exceeded deadline: ' + args[0])
                    if max(os.fstat(output.fileno()).st_size, os.fstat(errors.fileno()).st_size) > 1048576:
                        raise ValueError('public dispatch output exceeds evidence limit')
                    time.sleep(min(.01, max(0, timeout - (time.monotonic() - started))))
            except BaseException as error:
                failure = error
            finally:
                try:
                    runner._stop(process)  # Reserved direct child; no late PID/group probes.
                except BaseException as error:
                    record['cleanup_error'] = type(error).__name__
                    if failure is None:
                        failure = error
                record.update(returncode=process.returncode, finished_monotonic=time.monotonic(),
                              seconds=time.monotonic() - started)
                for name, stream in (('stdout', output), ('stderr', errors)):
                    try:
                        size = os.fstat(stream.fileno()).st_size
                        stream.seek(0)
                        raw = stream.read(1048576)
                        path = prefix.with_suffix('.' + name)
                        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                        with os.fdopen(descriptor, 'wb') as retained:
                            retained.write(raw)
                        record[name] = {'path': str(path), 'bytes': len(raw), 'total_bytes': size,
                                        'truncated': size > len(raw), 'sha256': digest(raw)}
                        streams[name] = raw
                        if size > len(raw) and failure is None:
                            failure = ValueError('public dispatch output exceeds evidence limit')
                    except BaseException as error:
                        record.setdefault('capture_errors', {})[name] = type(error).__name__
                        if failure is None:
                            failure = error
                record['outcome'] = 'error' if failure is not None else 'completed'
                if failure is not None:
                    record['error_type'] = type(failure).__name__
        if failure is not None:
            raise failure
        self.case.assertEqual(process.returncode, 0, 'retained public CLI failed; see private command evidence')
        self.case.assertFalse(self.environment['INSTALLED_FIXTURE_TOKEN'].encode() in
                              streams['stdout'] + streams['stderr'], 'credential in private command output')
        return json.loads(streams['stdout']) if streams['stdout'].strip() else None

    def observe_root(self, response, *, until=None):
        run_id = response.get('run_id')
        status = response.get('engine_status', {})
        if not isinstance(run_id, str) or not re.fullmatch('[0-9a-f]{32}', run_id):
            raise ValueError('public dispatcher did not return a known original root')
        expected = {'version': 1, 'id': run_id, 'origin_run_id': run_id,
            'execution_generation': 1, 'workflow_ref': self.public_fixture().WORKFLOW,
            'native_plan_sha': status['plan_identity']}
        root = self.owned_get('/runs/' + run_id, expected, **({'until': until} if until is not None else {}))
        self.receipt['root_observation'] = root
        return root

    def capture_materials(self, label):
        """Exact owned bodies only; missing/oversized evidence is explicit."""
        self.capture_number += 1
        target = self.evidence / ('materials-' + str(self.capture_number))
        target.mkdir(mode=0o700)
        deadline = time.monotonic() + 1
        records, values = {}, {}
        def copy(path, name):
            try:
                if time.monotonic() >= deadline:
                    raise TimeoutError('bounded material capture')
                path = Path(path)
                if not path.is_relative_to(self.base) or path != path.resolve():
                    raise ValueError('unowned evidence path')
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
                    raise ValueError('evidence must be one owned regular file')
                with path.open('rb') as stream:
                    raw = stream.read(1048577)
                if len(raw) > 1048576 or time.monotonic() >= deadline:
                    raise ValueError('bounded evidence body')
                destination = target / name
                destination.write_bytes(raw); destination.chmod(0o600)
                records[name] = {'status': 'captured', 'sha256': digest(raw), 'bytes': len(raw)}
                values[name] = admission.load_json(raw)
            except Exception as error:
                records[name] = {'status': 'missing' if isinstance(error, FileNotFoundError) else 'error',
                                 'error_type': type(error).__name__}
        copy(self.retained / 'outer-request.json', 'outer-request.json')
        copy(self.retained / 'workflows' / (self.request_key + '.json'), 'reservation.json')
        saved = values.get('reservation.json')
        if isinstance(saved, dict):
            try:
                intent = saved['workflow']['intent']
                reference = intent['inputs']['request']
                if not re.fullmatch(r'requests/[0-9a-f]{64}\.json', reference):
                    raise ValueError('private request coordinate')
                copy(self.namespace / reference, 'private-request.json')
                derived = Path(intent['derived_root'])
                if derived.parent != self.retained / 'packages' or not re.fullmatch('[0-9a-f]{64}', derived.name):
                    raise ValueError('original package coordinate')
                copy(derived.with_suffix('.json'), 'package-receipt.json')
            except (KeyError, TypeError, ValueError) as error:
                records['references'] = {'status': 'error', 'error_type': type(error).__name__}
        references = set()
        def scan(value):
            stack, nodes = [(value, 0)], 0
            while stack:
                item, depth = stack.pop(); nodes += 1
                if nodes > 50000 or depth > 32 or time.monotonic() >= deadline:
                    records['references'] = {'status': 'error', 'error_type': 'ReferenceScanLimit'}
                    return
                if isinstance(item, str) and re.fullmatch(r'artifacts/[0-9a-f]{64}\.json', item):
                    references.add(item)
                elif isinstance(item, dict):
                    stack.extend((child, depth + 1) for child in item.values())
                elif isinstance(item, list):
                    stack.extend((child, depth + 1) for child in item)
        scan(self.receipt.get('root_observation', {}))
        scan(values.get('reservation.json', {}))
        for reference in sorted(references)[:32]:
            copy(self.namespace / reference, 'artifact-' + Path(reference).name)
        if len(references) > 32:
            records['artifacts'] = {'status': 'error', 'error_type': 'ReferenceLimit'}
        self.receipt.setdefault('material_captures', []).append({'label': label,
            'directory': str(target), 'records': records})
        return values

    def require_materials(self):
        capture = self.receipt['material_captures'][-1]
        for name in ('outer-request.json', 'reservation.json', 'private-request.json', 'package-receipt.json',
                     *[n for n in capture['records'] if n.startswith('artifact') or n == 'references']):
            self.case.assertEqual(capture['records'].get(name, {}).get('status'), 'captured', (name, capture))
        values = {name: admission.load_json((Path(capture['directory']) / name).read_bytes())
                  for name in ('outer-request.json', 'reservation.json', 'private-request.json', 'package-receipt.json')}
        outer, saved = values['outer-request.json'], values['reservation.json']
        installed_workflow_state.validate(saved, self.retained, outer['scope'])
        self.case.assertIs(saved['attempted'], True)
        self.case.assertIs(saved['configured']['bound'], True)
        self.case.assertEqual(saved['configured']['selected_role'], 'native')
        self.case.assertEqual(saved['configured']['selected_runtime'], 'codex-app-server@0.172.0')
        self.case.assertEqual(saved['workflow']['expected_identity'], saved['configured']['identity'])
        self.case.assertEqual(saved['binding']['request_inputs_digest'], admission.digest(self.public_fixture().public_request()['inputs']))
        self.case.assertEqual(outer['scope']['workspace'], str(self.workspace))
        self.case.assertEqual(outer['scope']['original_root'], str(self.installed))
        self.case.assertEqual(outer['scope']['request_id'], self.request_id)
        self.case.assertEqual(values['package-receipt.json']['identity'], saved['binding']['identity'])
        self.case.assertEqual(digest(self.public_fixture().canonical(values['private-request.json'])),
                              Path(saved['workflow']['intent']['inputs']['request']).stem)
        return saved

    def _evidence_closure(self, target, deadline):
        return Closure(self.base, self.namespace, target, deadline)

    def runtime_snapshot(self, label, *, until=None):
        """Capture the exact engine DB before querying any actual count assertion."""
        source = self.workspace / '.agent-workflow/state.db'
        if source != source.resolve() or not stat.S_ISREG(source.lstat().st_mode):
            raise ValueError('owned engine DB required')
        deadline = time.monotonic() + .8
        if until is not None:
            deadline = min(deadline, until)
        capture = self._evidence_closure(self.evidence / (label + '-records'), deadline)
        target = capture.backup(source, 'engine.sqlite')
        with closing(sqlite3.connect(target.as_uri() + '?mode=ro', uri=True, timeout=0)) as database:
            rows = list(capture.records(database, 'runs', ' WHERE id=origin_id'))
            admissions = list(capture.query(database, 'SELECT run_id FROM admission_requests'))
            counts = {name: next(capture.query(database, 'SELECT COUNT(*) FROM ' + name))[0]
                      for name in ('runs', 'attempts', 'action_attempts', 'workers', 'messages', 'invocations')}
            actions = list(capture.records(database, 'action_attempts'))
        held = self.workspace / '.fixture-observations/codex-held.jsonl'
        observations = []
        if held.exists():
            owned_file(held, self.base)
            with held.open('rb') as stream:
                raw = stream.read(1048577)
            if len(raw) > 1048576:
                raise ValueError('bounded held provider observation required')
            observations = [admission.load_json(line) for line in raw.splitlines()]
            (self.evidence / (label + '-codex-held.jsonl')).write_bytes(raw)
        value = {'label': label, 'engine_database': str(target), 'database_backup': 'time bounded, not file-size bounded',
            'roots': [{key: row[key] for key in ('id', 'status', 'workflow_ref')} for row in rows],
            'admission_root_ids': [row[0] for row in admissions], 'counts': counts,
            'action_operations': [{'operation': row.get('input', {}).get('operation'),
                                   'record': row} for row in actions],
            'provider_observations': observations}
        self.receipt.setdefault('runtime_snapshots', []).append(value)
        return value

    def require_one_root(self, snapshot, run_id):
        self.case.assertEqual([row['id'] for row in snapshot['roots']], [run_id])
        self.case.assertEqual(snapshot['roots'][0]['workflow_ref'], self.public_fixture().WORKFLOW)
        self.case.assertEqual(snapshot['admission_root_ids'], [run_id])
        for held in snapshot['provider_observations']:
            self.case.assertIs(held['report_emitted'], False)
            self.case.assertEqual(held['task']['skill'], 'read-feedback')
            self.case.assertEqual(held['task']['kind'], 'inspection')
            self.case.assertEqual(held['task']['definition'], 'leaf')
        # These are observed asynchronous prefix counts, never fixed expected counts.
        # Provider observation and DB capture race ordinary progress; retain
        # both actual observations without inventing an equal prefix count.

    def require_pending(self, value, run_id=None):
        self.case.assertEqual(value['status'], 'waiting', value)
        self.case.assertEqual(value['target_execution'], 'requested')
        result = value['workflow_result']
        self.case.assertIs(result['terminal'], False)
        self.case.assertIs(result['ready'], False)
        self.case.assertIs(result['succeeded'], False)
        self.case.assertNotIn('outputs', result)
        self.case.assertNotIn('complete', value)
        if run_id is not None:
            self.case.assertEqual(value['run_id'], run_id)
        return value['run_id']

    def attention_binding(self, captured, run_id, plan_identity, *, status='needs_attention'):
        """Read the captured durable identity; never resume or mutate the root."""
        source = owned_file(Path(captured['engine_database']), self.evidence)
        until = time.monotonic() + self.budget(.2)
        with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True, timeout=0)) as database:
            database.set_progress_handler(lambda: 0 if time.monotonic() < until else 1, 100)
            rows = database.execute('SELECT generation,origin_id,owner,CASE WHEN length(CAST(record AS BLOB))'
                '<=1048576 THEN record END FROM runs WHERE id=? LIMIT 2', (run_id,)).fetchall()
        self.case.assertEqual(len(rows), 1)
        generation, origin, owner, raw = rows[0]
        self.case.assertEqual(generation, 1)
        self.case.assertEqual(origin, run_id)
        self.case.assertIsNotNone(raw, 'bounded original root record required')
        if isinstance(raw, str): raw = raw.encode()
        record = admission.load_json(raw)
        self.case.assertEqual({key: record.get(key) for key in
            ('id', 'origin_run_id', 'execution_generation', 'native_plan_sha', 'status', 'workflow_ref')},
            {'id': run_id, 'origin_run_id': run_id, 'execution_generation': generation,
             'native_plan_sha': plan_identity, 'status': status, 'workflow_ref': self.public_fixture().WORKFLOW})
        files = {}
        for name, path, expected in (
                ('agents', self.workspace / 'agents.yml', self.receipt['agents_sha256']),
                ('request', self.request_path, self.receipt['request_sha256']),
                ('storage', Path(self.receipt['storage_config_path']), self.receipt['storage_config_sha256']),
                ('provider_fixture', self.workspace / 'bridge/hold_codex.py', self.receipt['provider_fixture_sha256'])):
            path = owned_file(path, self.base)
            with path.open('rb') as stream:
                value = stream.read(1048577)
            self.case.assertLessEqual(len(value), 1048576)
            files[name] = digest(value)
            self.case.assertEqual(files[name], expected)
            self.budget(0)
        if time.monotonic() >= until:
            raise TimeoutError('stopped attention binding read deadline')
        return {'generation': generation, 'origin_run_id': origin, 'owner': owner,
                'root_record_sha256': digest(raw), 'files': files}

    def cancel_original(self, first):
        """Explicit public control, bounded observations; never infer terminality."""
        started = time.monotonic()
        until = min(self.deadline, started + 5)
        owner = self.observer_identity()
        record = {'started_monotonic': started, 'deadline_monotonic': until,
                  'owner': owner, 'observations': [], 'cancels': [], 'snapshots': []}
        self.receipt['public_cancel_setup'] = record
        def remaining(limit):
            value = min(until, self.deadline) - time.monotonic()
            if value <= 0:
                raise TimeoutError('original-root cancel setup exceeded shared 5-second budget')
            return min(limit, value)
        def observe(label):
            remaining(0)
            root = self.observe_root(first, until=until)
            record['observations'].append({'label': label, 'root': root})
            remaining(0)
            return root
        def preserve(label):
            remaining(0)
            record['snapshots'].append(self.runtime_snapshot(label, until=until))
            remaining(0)
        def cancel():
            self.case.assertEqual(self.observer_identity(), owner)
            value = self.command('cancel', '--workspace', str(self.workspace), '--timeout', '2s',
                                 first['run_id'], limit=remaining(2))
            record['cancels'].append(value)  # Before asserting the response.
            self.case.assertEqual(value, {'id': first['run_id'], 'cancellation_requested': True})
            self.case.assertIs(value['cancellation_requested'], True)
            self.case.assertEqual(self.observer_identity(), owner)
            remaining(0)
        root = observe('before-first-cancel')
        self.case.assertEqual(root['status'], 'running')
        preserve('before-first-cancel')
        cancel()
        while True:
            root = observe('after-cancel-' + str(len(record['cancels'])))
            if root['status'] in ('failed', 'canceled', 'skipped'):
                before = next((x['root'] for x in record['observations'] if x['label'] == 'before-second-cancel'), None)
                if before is not None:
                    self.case.assertEqual(root.get('failure_class'), before.get('failure_class'))
                    self.case.assertEqual(root['jobs'], before['jobs'])
                record.update(terminal_root=root, finished_monotonic=time.monotonic())
                return
            self.case.assertIn(root['status'], ('queued', 'running', 'needs_attention', 'waiting', 'interrupted'))
            if root['status'] == 'needs_attention' and len(record['cancels']) == 1:
                record['observations'].append({'label': 'before-second-cancel', 'root': root})
                preserve('before-second-cancel')  # Full DB includes actual internal/worker/message records.
                cancel()  # The stock API decides active versus inactive under its own mutex.
            else:
                time.sleep(remaining(.1))

    def execute(self):
        self.start_controller()
        first = self.dispatch_public('first-start')
        saved = self.require_materials()
        run_id = self.require_pending(first)
        self.case.assertEqual(first['engine_status']['plan_identity'], saved['workflow']['expected_identity'])
        self.case.assertEqual(first['workflow_result']['plan_identity'], saved['workflow']['expected_identity'])
        self.observe_root(first)
        self.capture_materials('first-root-body')
        if self.boundary in ('stopped-restart', 'stopped-attention-reentry', 'public-canceled-restart'):
            until = time.monotonic() + self.budget(4)
            while self.receipt['root_observation']['status'] == 'queued':
                if time.monotonic() >= until:
                    raise TimeoutError('original root did not begin within bounded prefix')
                time.sleep(self.budget(.1)); self.observe_root(first)
            self.case.assertEqual(self.receipt['root_observation']['status'], 'running')
            canceled = self.boundary == 'public-canceled-restart'
            if canceled:
                self.cancel_original(first)  # Actual terminal state is required before ANY stop.
            self.stop_controller()
            self.capture_stable('stopped-baseline')
            baseline = self.runtime_snapshot('stopped-baseline')
            self.require_one_root(baseline, run_id)
            attention = self.boundary == 'stopped-attention-reentry'
            if attention:
                self.case.assertEqual(baseline['roots'][0]['status'], 'needs_attention')
                original_binding = self.attention_binding(baseline, run_id, saved['workflow']['expected_identity'])
            else:
                self.case.assertIn(baseline['roots'][0]['status'], ('failed', 'canceled', 'skipped'))
                if canceled:
                    original_binding = self.attention_binding(baseline, run_id, saved['workflow']['expected_identity'],
                        status=baseline['roots'][0]['status'])
            self.start_controller()
            second = self.dispatch_public('attention-reentry' if attention else
                'canceled-reentry' if canceled else 'restart-reentry')
            self.require_materials()
            self.case.assertEqual(second['run_id'], run_id)
            if attention:
                self.require_pending(second, run_id)
                for name in ('engine_status', 'workflow_result'):
                    self.case.assertEqual(second[name]['workflow']['run_id'], run_id)
                    self.case.assertEqual(second[name]['workflow']['status'], 'needs_attention')
                    self.case.assertIs(second[name]['terminal'], False)
                    self.case.assertIs(second[name]['succeeded'], False)
            else:
                self.case.assertEqual(second['status'], 'blocked', second)
                result = second['workflow_result']
                self.case.assertIs(result['terminal'], True)
                self.case.assertIs(result['ready'], False)
                self.case.assertNotIn('outputs', result)
                self.case.assertNotIn('complete', second)
                self.case.assertEqual(second['error']['path'], 'workflow_result')
                if canceled:
                    for name in ('engine_status', 'workflow_result'):
                        self.case.assertEqual(second[name]['workflow']['run_id'], run_id)
                        self.case.assertEqual(second[name]['workflow']['status'], baseline['roots'][0]['status'])
                        self.case.assertIs(second[name]['terminal'], True)
                        self.case.assertIs(second[name]['succeeded'], False)
            after = self.runtime_snapshot('attention-after' if attention else
                'canceled-after' if canceled else 'restart-after')
            self.require_one_root(after, run_id)
            self.case.assertEqual(after['counts'], baseline['counts'])
            self.case.assertEqual(after['roots'], baseline['roots'])
            if attention or canceled:
                self.case.assertEqual(after['action_operations'], baseline['action_operations'])
                self.case.assertEqual(after['provider_observations'], baseline['provider_observations'])
                self.case.assertEqual(self.attention_binding(after, run_id,
                    saved['workflow']['expected_identity'], **({'status': baseline['roots'][0]['status']} if canceled else {})), original_binding)
                self.receipt['canceled_reentry' if canceled else 'attention_reentry'] = {'original_binding': original_binding,
                    'same_durable_root_and_configuration': True, 'no_new_execution_effects': True}
        else:
            second = self.dispatch_public('pending-reentry')
            self.require_materials(); self.require_pending(second, run_id)
            self.observe_root(second); self.capture_materials('pending-root-body')
            self.require_one_root(self.runtime_snapshot('pending-after'), run_id)
        self.case.assertEqual(second['engine_status']['plan_identity'], saved['workflow']['expected_identity'])
        self.case.assertEqual(second['workflow_result']['plan_identity'], saved['workflow']['expected_identity'])
        self.case.assertEqual(self.require_materials(), saved)
        self.case.assertEqual(snapshot(self.installed), self.original)
        self.case.assertFalse(self.forbidden.exists())
        self.receipt.update(original_root=run_id, result=second,
            qualification='public early-stop boundary only; no application/native completion')
        self.completed = True

    def capture_stable(self, label):
        """Require stopped owner and preserve a finite complete known-reference graph."""
        address = self.workspace / '.agent-workflow/controller.address'
        original = getattr(self, 'controller', None)
        # Once our own cleanup has reaped this Popen, returncode is retained
        # termination proof. Never probe its now-released numeric PID/group.
        reserved_running = (original is not None and original.returncode is None
                            and not runner._leader_exited(original))
        if address.exists() or reserved_running:
            raise ValueError('stable evidence requires stopped and reaped owner')
        target = self.evidence / ('stable-' + label)
        result = self._evidence_closure(target, time.monotonic() + 1.5).capture(
            self.workspace / '.agent-workflow/state.db',
            self.receipt.get('original_root') or self.receipt.get('root_observation', {}).get('id'))
        self.receipt.setdefault('stable_captures', []).append(result)
        return result

    def capture_failure_evidence(self):
        records = {}
        try:
            self.capture_materials('failure-before-cleanup')
            records['materials'] = 'captured'
        except Exception as error:
            records['materials'] = type(error).__name__
        try:
            self.runtime_snapshot('failure')
            records['engine_database'] = 'captured'
        except Exception as error:
            records['engine_database'] = type(error).__name__
        log = self.base / 'controller.log'
        try:
            if getattr(self, 'controller_log', None) and not self.controller_log.closed:
                self.controller_log.flush()
            with log.open('rb') as stream:
                raw = stream.read(1048577)
            if len(raw) > 1048576:
                raise ValueError('bounded controller log')
            target = self.evidence / 'controller.log'
            target.write_bytes(raw); target.chmod(0o600)
            records['controller_log'] = 'captured'
        except Exception as error:
            records['controller_log'] = type(error).__name__
        self.receipt['failure_evidence'] = records

    def leftovers(self):
        values = super().leftovers()
        if getattr(self, 'runtime_ready', False):
            try:
                containers = self.owned_containers(cleanup=True)
                self.receipt['cleanup_containers'] = containers
                values.extend('container:' + item['Id'] for item in containers)
            except Exception as error:
                values.append('container-inspection-failed:' + type(error).__name__)
        # Leaf calls this after stock stop/reap, before deleting its namespace,
        # including completed=True. Retain the first outcome if its finally
        # invokes diagnostics again; do not replace an original test exception.
        if not getattr(self, 'final_capture_attempted', False):
            self.final_capture_attempted = True
            try:
                if values:
                    raise ValueError('stable capture owner/process/container stop unproven')
                handler, alarm = signal.getsignal(signal.SIGALRM), signal.getitimer(signal.ITIMER_REAL)
                started = time.monotonic()
                def expired(*_):
                    raise TimeoutError('final stopped evidence total 2-second deadline')
                try:
                    signal.signal(signal.SIGALRM, expired); signal.setitimer(signal.ITIMER_REAL, 2)
                    self.capture_stable('final-before-delete')
                    self.receipt['final_stable_capture'] = {'status': 'captured'}
                finally:
                    signal.setitimer(signal.ITIMER_REAL, 0); signal.signal(signal.SIGALRM, handler)
                    if alarm[0]:
                        signal.setitimer(signal.ITIMER_REAL, max(.001, alarm[0] - (time.monotonic() - started)), alarm[1])
            except Exception as error:
                self.receipt['final_stable_capture'] = {'status': 'error', 'error_type': type(error).__name__,
                    'reason': str(error), 'directory': str(self.evidence / 'stable-final-before-delete')}
        if self.receipt.get('final_stable_capture', {}).get('status') != 'captured':
            values.append('final-stable-evidence-capture-failed')
        return values

    def _emit_cleanup_receipt(self):
        # Keep the complete pre-final proof private before any stdout. This is
        # distinct from receipt.json, which records the later finally cleanup.
        path = self.evidence / 'leaf-cleanup-receipt.json'
        if self.evidence != self.evidence.resolve(strict=True):
            raise ValueError('private feedback evidence must be canonical')
        directory = os.open(self.evidence, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(directory)
            if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
                raise ValueError('private feedback evidence directory required')
            raw = self.public_fixture().canonical(self.receipt) + b'\n'
            descriptor = os.open(path.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                 0o600, dir_fd=directory)
            with os.fdopen(descriptor, 'wb') as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.fsync(directory)
        finally:
            os.close(directory)
        cleanup = self.receipt.get('cleanup', {})
        summary = {'receipt': str(path), 'sha256': digest(raw), 'bytes': len(raw),
            'stage': 'pre-final-leaf-cleanup',
            'address_removed': cleanup.get('address_removed') is True,
            'leftover_pid_count': len(cleanup.get('leftover_pids', []))}
        line = 'INSTALLED_FEEDBACK_LEAF_RECEIPT ' + json.dumps(summary, sort_keys=True)
        if len(line.encode()) > 32768:
            raise ValueError('bounded feedback cleanup summary')
        print(line, flush=True)

    def _write_receipt(self):
        path = self.evidence / 'receipt.json'
        path.write_bytes(self.public_fixture().canonical(self.receipt) + b'\n')
        print('INSTALLED_FEEDBACK_BOUNDARY_RECEIPT ' + str(path), flush=True)

    def finish(self):
        try:
            # Capture has its own 2s deadline within the existing cleanup reserve.
            # Never let an evidence error replace the original test exception.
            signal.setitimer(signal.ITIMER_REAL, 0)
            if not getattr(self, 'completed', False):
                handler = signal.getsignal(signal.SIGALRM)
                def expired(_signum, _frame):
                    raise TimeoutError('failure evidence total 2-second deadline')
                try:
                    signal.signal(signal.SIGALRM, expired)
                    signal.setitimer(signal.ITIMER_REAL, 2)
                    self.capture_failure_evidence()
                except Exception as error:
                    self.receipt['failure_capture_error'] = type(error).__name__
                finally:
                    signal.setitimer(signal.ITIMER_REAL, 0)
                    signal.signal(signal.SIGALRM, handler)
            # This is the exact F03b correction: always stop current workspace
            # owner, then signal only its reserved original direct leader.
            super().finish()
        finally:
            if getattr(self, 'short_tmp_fd', None) is not None:
                self.cleanup_short_tmp()
            if hasattr(self, 'evidence'):
                self._write_receipt()
            if hasattr(self, 'short_tmp'):
                self.case.assertIs(self.receipt['short_tmp'].get('removed'), True,
                                   'owned short TMPDIR remains; private receipt retained')
