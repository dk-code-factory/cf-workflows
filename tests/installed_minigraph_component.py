"""One opt-in stock-CLI/Podman minigraph; never build or pull an image here."""
from collections import Counter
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

from cf_workflows import dk_pr_fix
from scripts import check_package_build as build_check
from scripts import run_test_pieces as runner
from tests import installed_minigraph_fixture as fixture
from tests.installed_session_component import Leaf, digest
from tests.test_installed_dispatch_engine_runtime import read_only, snapshot
from tests.test_plan_admission_engine_runtime import SOURCE_FINGERPRINT


# Exact local Podman selection keys retained by a9 containerapi.Resolve.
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


def verify_report_association(case, worker, message, attempt, turn):
    """Stock message text, typed native output and provider observation agree."""
    case.assertEqual(message['status'], 'succeeded')
    case.assertEqual(attempt['status'], 'succeeded')
    case.assertEqual(message['worker_id'], worker['id'])
    case.assertEqual(message['task_attempt_id'], attempt['id'])
    case.assertEqual(worker['session_id'], turn['session'])
    case.assertEqual(message['result']['session_id'], turn['session'])
    case.assertEqual(attempt['result']['outputs']['agent'], worker['id'])
    # Stock messages retain provider JSON text. The schema-validated structure
    # belongs to the actual native task attempt, not the worker message.
    response = json.loads(message['result']['outputs']['response'])
    case.assertEqual(response, attempt['result']['outputs']['structured'])
    case.assertEqual(response, turn['report'])


class Minigraph(Leaf):
    """Reuse the reviewed owned-leader and replacement-owner cleanup unchanged."""
    fixture_source = fixture
    def __init__(self, case):
        super().__init__(case, 'codex')
        self.receipt['contract'] = fixture.check_contract()
        self.receipt['piece'] = 'installed-native-accept-codex-four-helper'
        self.receipt['transport'] = 'SCRIPTED codex-app-server@0.172.0 deterministic fixture'
        self.evidence = Path(tempfile.mkdtemp(prefix='installed-minigraph-receipt-',
            dir=os.environ.get('CF_F03C_RECEIPTS'))).resolve()
        self.receipt['evidence_directory'] = str(self.evidence)
        self.configure_short_tmp()
        self.podman = None
        self.runtime_ready = False
        self.completed = False
        self.capture_only = os.environ.get('CF_F03C_ADMISSION_ONLY') == '1'
        if self.capture_only:
            import signal
            self.deadline = self.started + 20
            signal.setitimer(signal.ITIMER_REAL, max(.001, self.deadline - time.monotonic()))

    def configure_short_tmp(self):
        # a9 uses TMPDIR/aw-task-state-<uint32 decimal>/rpc.sock. Keep this
        # component's allocation independent of the piece runner's long path.
        self.short_tmp = Path(tempfile.mkdtemp(prefix='f3-', dir='/tmp'))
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

    def prepare(self):
        fixture = self.fixture_source
        # This dependency is intentionally explicit. No old CLI/no-guardian or
        # cross-worktree module fallback is permitted before F03c0 is present.
        from scripts import container_component_artifacts as artifacts
        bundle = Path(os.environ['CF_F03C_BUNDLE']).resolve(strict=True)
        self.cli = str(artifacts.stage_bundle(bundle, self.base / 'engine'))
        self.case.assertEqual(digest(Path(self.cli).read_bytes()),
                              digest(Path(os.environ['CF_PLAN_ENGINE']).resolve().read_bytes()))
        actual = self.command('version', limit=3)
        self.case.assertEqual({k: actual[k] for k in ('commit', 'version', 'dirty', 'source_fingerprint')},
            {'commit': build_check.TOOLCHAIN_COMMIT, 'version': '0.2.15', 'dirty': 'false',
             'source_fingerprint': SOURCE_FINGERPRINT})
        self.receipt.update(source=runner.source_identity(Path(__file__).resolve().parents[1]),
            helper_sha256=digest(Path(__file__).read_bytes()),
            fixture_helper_sha256=digest(Path(fixture.__file__).read_bytes()),
            provider_fixture_sha256=digest((fixture.FIXTURE / 'codex_app_server.py').read_bytes()),
            engine={'version': actual, 'sha256': digest(Path(self.cli).read_bytes()),
                    'bundle': json.loads((self.base / 'engine/bundle.json').read_bytes())})
        image_receipt_path = Path(os.environ['CF_F03C_IMAGE_RECEIPT']).resolve(strict=True)
        image_receipt = json.loads(image_receipt_path.read_bytes())
        context = json.loads((fixture.FIXTURE / 'image-context.json').read_bytes())
        self.case.assertIs(image_receipt['passed'], True)
        self.case.assertEqual(image_receipt['context'], context)
        self.case.assertEqual(image_receipt['leftover_containers'], [])
        self.image = image_receipt['image_id']
        self.case.assertRegex(self.image, r'^sha256:[0-9a-f]{64}$')
        self.receipt['image_prerequisite'] = {'path': str(image_receipt_path),
            'sha256': digest(image_receipt_path.read_bytes()), 'image_id': self.image}
        self.podman = shutil.which('podman')
        self.case.assertIsNotNone(self.podman, 'explicit rootless Podman prerequisite')
        self.podman = str(Path(self.podman).resolve(strict=True))
        store = image_receipt['podman_info']['store']
        self.case.assertTrue(image_receipt['podman_info']['host']['security']['rootless'])
        self.case.assertEqual(store['graphDriverName'], 'overlay')
        self.case.assertEqual(store['graphOptions'], {})
        # The piece runner deliberately replaces XDG_RUNTIME_DIR. The reviewed
        # rootless runtime directory therefore needs its own explicit input.
        runtime_dir = Path(os.environ['CF_F03C_RUNTIME_DIR'])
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
        self.case.assertEqual(current_image['Id'].removeprefix('sha256:'), self.image.removeprefix('sha256:'))
        self.case.assertEqual(current_image['Config'], image_receipt['image']['Config'])
        self.receipt['storage_config_sha256'] = digest(storage.read_bytes())
        self.receipt['storage_config_path'] = str(storage)
        self.runtime_ready = True
        self.case.assertEqual(self.owned_containers(), [])
        commits = fixture.seed(self.workspace)
        self.case.assertEqual(commits, context['commits'])
        self.receipt['git'] = commits
        (self.workspace / '.fixture-observations').mkdir()
        bridge = self.workspace / 'bridge/codex_app_server.py'
        bridge.parent.mkdir()
        bridge.write_bytes((fixture.FIXTURE / 'codex_app_server.py').read_bytes())
        bridge.chmod(0o700)
        configuration = {'agent-runtime': 'native', 'execution': {'mode': 'container',
            'runtime': 'podman', 'image': self.image, 'network': 'none', 'writable': False, 'cleanup': 'strict'},
            'agents': {'native': {'provider': 'codex-app-server', 'command': str(bridge),
                'model': 'configured-model', 'sandbox': 'read-only', 'execution': {'mode': 'local'},
                'authentication': {'mode': 'api-key', 'credential-env': 'INSTALLED_FIXTURE_TOKEN'}}}}
        agents = self.workspace / 'agents.yml'
        agents.write_text(yaml.safe_dump(configuration, sort_keys=False))
        self.namespace = dk_pr_fix.state_namespace(Path(self.environment['XDG_STATE_HOME']), self.workspace)
        project = fixture.stage(self.base / 'project', self.namespace)
        self.command('plugin', 'build', '--target', 'codex', '--output', str(self.base / 'built'),
                     str(project), limit=8)
        self.installed = self.base / 'relocated installation'
        shutil.copytree(self.base / 'built/cf-workflows/plugins/cf-workflows', self.installed)
        read_only(self.installed)
        self.original = snapshot(self.installed)
        self.receipt['installation'] = self.original
        self.receipt['agents_sha256'] = digest(agents.read_bytes())
        self.request_path = self.base / 'request.json'
        request = {'fixture_version': 1}
        if self.capture_only:
            request['capture_only'] = True
        self.request_path.write_bytes(fixture.canonical(request))

    def execute(self):
        self.controller_log = (self.base / 'controller.log').open('wb')
        self.controller = subprocess.Popen([self.cli, 'controller', '--workspace', str(self.workspace)],
            cwd=self.workspace, env=self.environment, stdin=subprocess.DEVNULL,
            stdout=self.controller_log, stderr=self.controller_log, start_new_session=True)
        until = time.monotonic() + self.budget(4)
        while True:
            self.case.assertFalse(runner._leader_exited(self.controller), 'foreground controller exited')
            try:
                self.http('/health')
                break
            except (OSError, ValueError):
                self.case.assertLess(time.monotonic(), until, 'controller readiness deadline')
                time.sleep(.03)
        result = self.wait_for_terminal()
        if self.capture_only:
            return
        self.verify(result['run_id'])
        self.case.assertEqual(snapshot(self.installed), self.original)
        self.case.assertFalse(self.forbidden.exists())
        self.completed = True

    def dispatch_once(self):
        started = time.monotonic()
        stamp = time.time()
        result = self.command('plugin', 'dispatch', '--plugin-root', str(self.installed),
            '--workspace', str(self.workspace), '--request-id', 'f03c-native-accept',
            '--request-file', str(self.request_path), fixture.SKILL, limit=3)
        self.receipt.setdefault('dispatch_timing', []).append({'started_monotonic': started,
            'started_unix': stamp, 'finished_monotonic': time.monotonic()})
        self.receipt['last_dispatch'] = result
        self.receipt['dispatch_observations'] = len(self.receipt['dispatch_timing'])
        return result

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

    def observe_run(self, expected):
        # Linux Unix permissions plus kernel peer credentials authenticate the
        # existing owner. The stock controller has no HTTP bearer-token API.
        owner = self.observer_identity()
        self.observer_owner = owner
        self.receipt['observer_owner'] = owner
        started, stamp = time.monotonic(), time.time()
        deadline = started + self.budget(1)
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
            connection.request('GET', '/runs/' + expected['id'])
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
        if not isinstance(value.get('jobs'), dict) or not isinstance(value.get('status'), str):
            raise ValueError('observer run schema')
        if time.monotonic() >= deadline:
            raise TimeoutError('observer request deadline')
        self.receipt.setdefault('run_observations', []).append({'started_monotonic': started,
            'started_unix': stamp, 'finished_monotonic': time.monotonic(),
            'id': value['id'], 'status': value['status'], 'bytes': len(data), 'sha256': digest(data)})
        return value

    def wait_for_terminal(self):
        self.budget(0)
        first = self.dispatch_once()
        if self.capture_only:
            self.case.assertEqual(first['status'], 'captured')
            self.case.assertEqual(self.command('list', '--workspace', str(self.workspace))['items'], [])
            self.receipt.update(result=first, counts={'root_runs': 0, 'workers': 0,
                'messages': 0, 'native_attempts': 0, 'provider_turns': 0, 'helper_execute': 0})
            self.completed = True
            return None
        status = first.get('engine_status', {})
        workflow = status.get('workflow', {})
        if workflow.get('status') == 'needs_attention':
            self.case.fail('success-only minigraph needs_attention; private failure evidence retained')
        run_id = first.get('run_id')
        if (first.get('status') not in ('waiting', 'terminal') or first.get('uncertain')
                or not isinstance(run_id, str) or not re.fullmatch('[0-9a-f]{32}', run_id)
                or workflow.get('run_id') != run_id or type(status.get('version')) is not int
                or status['version'] != 1 or type(status.get('terminal')) is not bool
                or type(status.get('succeeded')) is not bool
                or status['terminal'] != (first['status'] == 'terminal')
                or not isinstance(status.get('plan_identity'), str)
                or not re.fullmatch('[0-9a-f]{64}', status['plan_identity'])
                or not isinstance(workflow.get('package'), dict)
                or workflow['package'].get('workflow') != 'workflows/f03c-minigraph.yml'
                or not isinstance(workflow.get('provenance'), dict)):
            raise ValueError('observer requires known dispatcher-bound root; no replacement start')
        expected = {'version': 1, 'id': run_id, 'origin_run_id': run_id, 'execution_generation': 1,
            'native_plan_sha': status['plan_identity'], 'workflow_ref': workflow['package']['workflow']}
        for _query in range(225):
            self.budget(0)
            run = self.observe_run(expected)
            if run['status'] == 'succeeded':
                break
            if run['status'] not in ('queued', 'running', 'waiting', 'interrupted'):
                self.case.fail('success-only minigraph ' + run['status'] + '; private failure evidence retained')
            time.sleep(self.budget(.2))
        else:
            raise TimeoutError('observer 225-query bound')
        # GET is an observation only. The original dispatcher remains the sole
        # authority for start/reconciliation and the final application receipt.
        final = self.dispatch_once()
        self.case.assertEqual(final['status'], 'terminal')
        self.case.assertEqual(final['run_id'], run_id)
        final_status = final['engine_status']
        self.case.assertEqual(final_status['plan_identity'], status['plan_identity'])
        self.case.assertEqual(final_status['workflow']['package'], workflow['package'])
        self.case.assertEqual(final_status['workflow']['provenance'], workflow['provenance'])
        self.case.assertEqual(final_status['workflow']['run_id'], run_id)
        self.case.assertEqual(final_status['workflow']['status'], 'succeeded')
        self.case.assertIs(final_status['terminal'], True)
        self.case.assertIs(final_status['succeeded'], True)
        self.budget(0)
        self.receipt['result'] = final
        return final

    def evidence_http(self, path, deadline):
        """GET existing owner only; absolute deadline and response size bound."""
        connection = http.client.HTTPConnection('localhost')
        connection.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        def remaining():
            value = deadline - time.monotonic()
            if value <= 0:
                raise TimeoutError('failure evidence HTTP deadline')
            connection.sock.settimeout(value)
        try:
            remaining()
            address = (self.workspace / '.agent-workflow/controller.address').read_text().strip()
            connection.sock.connect(address)
            remaining()
            connection.request('GET', path)
            remaining()
            response = connection.getresponse()
            if response.status != 200:
                raise ValueError('failure evidence HTTP status')
            data = bytearray()
            while True:
                remaining()
                block = response.read1(min(65536, 1048577 - len(data)))
                if not block:
                    return json.loads(data)
                data.extend(block)
                if len(data) > 1048576:
                    raise ValueError('failure evidence HTTP size')
        finally:
            connection.close()

    def capture_failure_evidence(self, limit=2):
        """Private read-only evidence before stop/deletion, total deadline 2s."""
        started = time.monotonic()
        deadline = started + min(limit, 2)
        target = self.evidence / 'failure'
        target.mkdir(mode=0o700)
        records = {}
        def check():
            if time.monotonic() >= deadline:
                raise TimeoutError('failure evidence total deadline')
        def owned(path):
            check()
            path = Path(path)
            if not path.is_relative_to(self.base) or path != path.resolve():
                raise ValueError('failure evidence must be an owned regular file')
            if not stat.S_ISREG(path.stat().st_mode):
                raise ValueError('failure evidence must be an owned regular file')
            return path
        def save(name, operation):
            try:
                check()
                operation()
                records[name] = {'status': 'captured'}
            except Exception as error:
                records[name] = {'status': 'missing' if isinstance(error, FileNotFoundError) else 'error',
                                 'error_type': type(error).__name__}
        def copy(path, name):
            def operation():
                source = owned(path)
                with source.open('rb') as stream:
                    data = stream.read(1048577)
                check()
                if len(data) > 1048576:
                    raise ValueError('failure evidence file size')
                (target / name).write_bytes(data)
            save(name, operation)
        def backup(path, name):
            def operation():
                source = owned(path)
                local_deadline = min(deadline, time.monotonic() + .4)
                def progress(_status, _remaining, _total):
                    if time.monotonic() >= local_deadline:
                        raise TimeoutError('failure evidence SQLite deadline')
                database = sqlite3.connect(source.as_uri() + '?mode=ro', uri=True, timeout=0)
                try:
                    destination = sqlite3.connect(target / name, timeout=0)
                    try:
                        database.backup(destination, pages=64, progress=progress, sleep=.01)
                    finally:
                        destination.close()
                finally:
                    database.close()
            save(name, operation)
        try:
            # Capture exact known local paths only; no discovered PID/container
            # cleanup and no recursive log search through another workspace.
            if getattr(self, 'controller_log', None):
                self.controller_log.flush()
            copy(self.base / 'controller.log', 'controller.log')
            copy(self.workspace / '.fixture-observations/codex-turns.jsonl', 'codex-turns.jsonl')
            state = Path(self.environment['XDG_STATE_HOME']) / 'f03c-dispatch'
            if state.exists() and state == state.resolve() and state.is_relative_to(self.base):
                directories = list(state.iterdir())
                if len(directories) != 1 or not re.fullmatch('[0-9a-f]{64}', directories[0].name):
                    records['dispatch'] = {'status': 'error', 'error_type': 'UnexpectedScope'}
                else:
                    for name in ('pure.json', 'configured.json', 'reservation.json', 'latest-status.json'):
                        copy(directories[0] / name, 'dispatch-' + name)
            else:
                records['dispatch'] = {'status': 'missing'}
            backup(self.workspace / '.agent-workflow/state.db', 'engine.sqlite')
            if hasattr(self, 'namespace'):
                backup(self.namespace / 'runs' / (digest(fixture.REQUEST['logical_run'].encode()) + '.sqlite'),
                       'ledger.sqlite')
            else:
                records['ledger.sqlite'] = {'status': 'missing'}
            run_id = self.receipt.get('last_dispatch', {}).get('run_id')
            if isinstance(run_id, str) and re.fullmatch('[0-9a-f]{32}', run_id):
                http_deadline = min(deadline, time.monotonic() + 1)
                values = {}
                def get(suffix, name):
                    def operation():
                        value = self.evidence_http('/runs/' + run_id + suffix, http_deadline)
                        check()
                        (target / name).write_bytes(fixture.canonical(value) + b'\n')
                        values[name] = value
                    save(name, operation)
                for suffix, name in (('', 'run.json'), ('/events', 'events.json'),
                        ('/attempts', 'attempts.json'), ('/invocations?all=true', 'invocations.json'),
                        ('/workers', 'workers.json')):
                    get(suffix, name)
                workers = values.get('workers.json', [])
                if isinstance(workers, list) and len(workers) == 1 and isinstance(workers[0], dict):
                    worker_id = workers[0].get('id')
                    if isinstance(worker_id, str) and re.fullmatch('agent_[0-9a-f]{32}', worker_id):
                        get('/workers/' + worker_id + '/messages', 'messages.json')
                    else:
                        records['messages.json'] = {'status': 'missing', 'reason': 'invalid_worker_identity'}
                else:
                    records['messages.json'] = {'status': 'missing', 'reason': 'no_single_observed_worker'}
            else:
                records['http'] = {'status': 'missing', 'reason': 'no_observed_run_identity'}
        finally:
            self.receipt['failure_capture'] = {'seconds': time.monotonic() - started,
                'limit_seconds': min(limit, 2), 'records': records, 'directory': str(target)}
            (target / 'index.json').write_bytes(fixture.canonical(self.receipt['failure_capture']) + b'\n')

    def verify(self, run_id):
        [worker] = self.http('/runs/' + run_id + '/workers')
        [message] = self.http('/runs/' + run_id + '/workers/' + worker['id'] + '/messages')
        [turn] = [json.loads(line) for line in (self.workspace / '.fixture-observations/codex-turns.jsonl').read_text().splitlines()]
        self.case.assertEqual(message['status'], 'succeeded')
        self.case.assertEqual(worker['session_id'], turn['session'])
        self.case.assertTrue(message['task_attempt_id'])
        self.case.assertFalse(message.get('repair_only', False))
        self.case.assertEqual(digest(worker['agent_definition']['bytes'].encode()),
                              digest((self.installed / 'workflows/agents/leaf.yaml').read_bytes()))
        ledger = self.namespace / 'runs' / (digest(fixture.REQUEST['logical_run'].encode()) + '.sqlite')
        with sqlite3.connect(ledger.as_uri() + '?mode=ro', uri=True, timeout=1) as database:
            database.row_factory = sqlite3.Row
            [claim] = [dict(row) for row in database.execute('SELECT * FROM claims')]
            [accepted] = [dict(row) for row in database.execute('SELECT * FROM accepted_reports')]
            self.case.assertEqual(claim['state'], 'complete')
            self.case.assertEqual(claim['id'], turn['claim'])
            self.case.assertEqual(claim['task'], turn['task'])
            self.case.assertEqual(claim['agent'], worker['id'])
            self.case.assertEqual(accepted['agent'], worker['id'])
            self.case.assertEqual(accepted['reference'], claim['report'])
            # Ledger report is an immutable artifact reference, never fixture input.
            wrapper = json.loads((self.namespace / claim['report']).read_bytes())
            self.case.assertEqual(wrapper['agent'], worker['id'])
            decoded = {key: value for key, value in turn['report'].items()
                       if key not in ('commit_message', 'audience')}
            decoded['deliverables'] = json.loads(decoded['deliverables'])
            self.case.assertEqual(wrapper['report'], decoded)
            self.case.assertEqual(json.loads(accepted['report']), decoded)
            self.case.assertEqual(Path(claim['report']).name, digest(fixture.canonical(wrapper)) + '.json')
            for table in ('publication_intents', 'publication_events', 'publication_effects', 'local_commits',
                          'report_rejections', 'native_failures'):
                self.case.assertEqual(database.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0], 0)
            target = sqlite3.connect(self.evidence / 'ledger.sqlite')
            try:
                database.backup(target)
            finally:
                target.close()
        with sqlite3.connect((self.workspace / '.agent-workflow/state.db').as_uri() + '?mode=ro', uri=True, timeout=1) as database:
            actions = [json.loads(row[0]) for row in database.execute('SELECT record FROM action_attempts')]
            invocations = [json.loads(row[0]) for row in database.execute('SELECT record FROM invocations')]
            attempts = [json.loads(row[0]) for row in database.execute('SELECT record FROM attempts')]
            native = [record for record in attempts if record['id'] == message['task_attempt_id']]
            self.case.assertEqual(database.execute('SELECT COUNT(*) FROM workers').fetchone()[0], 1)
            self.case.assertEqual(database.execute('SELECT COUNT(*) FROM messages').fetchone()[0], 1)
            self.case.assertEqual(database.execute('SELECT COUNT(*) FROM admission_requests').fetchone()[0], 1)
            target = sqlite3.connect(self.evidence / 'engine.sqlite')
            try:
                database.backup(target)
            finally:
                target.close()
        operations = [record['input'].get('operation', 'native_accept') for record in actions]
        self.case.assertEqual(Counter(operations), Counter(fixture.identity()['execute_operations']))
        self.case.assertTrue(all(record['state'] == 'completed' for record in actions))
        accepted_output = next(record['result']['output'] for record in actions
                               if record['input'].get('operation', 'native_accept') == 'native_accept')
        self.case.assertIs(accepted_output['complete'], True)
        self.case.assertIs(accepted_output['settled'], True)
        self.case.assertIs(accepted_output['retry'], False)
        self.case.assertIs(accepted_output['checklist'], False)
        self.case.assertEqual((accepted_output['agent'], accepted_output['claim'], accepted_output['report']),
                              (worker['id'], claim['id'], claim['report']))
        phases = Counter()
        for invocation in invocations:
            logical = invocation['logical_invocation_id']
            if logical.startswith('helper-'):
                phases[logical.split('-', 2)[1]] += 1
        self.case.assertEqual(phases['execute'], 4)
        self.case.assertEqual(len(native), 1)
        self.case.assertEqual((native[0]['step_id'], native[0]['status']), ('task', 'succeeded'))
        verify_report_association(self.case, worker, message, native[0], turn)
        self.case.assertEqual(native[0].get('repair_count', 0), 0)
        self.receipt.update(worker=worker, message=message, provider_turn=turn, claim=claim,
            accepted=accepted, accepted_report=wrapper, actions=actions,
            invocations=invocations, native_attempt=native[0], helper_phases=dict(phases),
            native_accept_output=accepted_output,
            counts={'root_runs': 1, 'workers': 1, 'messages': 1, 'native_attempts': 1,
                    'provider_turns': 1, 'helper_execute': 4, 'publications': 0})

    def owned_containers(self, *, cleanup=False):
        workspace_hash = digest(str(self.workspace).encode())
        return self.runtime('ps', '-a', '--filter', 'label=agent-workflow.workspace=' +
                            workspace_hash, '--format', 'json', cleanup=cleanup)

    def leftovers(self):
        result = super().leftovers()
        if getattr(self, 'runtime_ready', False):
            try:
                containers = self.owned_containers(cleanup=True)
                self.receipt['cleanup_containers'] = containers
                result.extend('container:' + item['Id'] for item in containers)
            except Exception as error:
                result.append('container-inspection-failed:' + type(error).__name__)
        if hasattr(self, 'evidence'):
            log = self.base / 'controller.log'
            if log.exists():
                shutil.copyfile(log, self.evidence / 'controller.log')
            state = Path(self.environment['XDG_STATE_HOME']) / 'f03c-dispatch'
            target = self.evidence / 'dispatch-evidence'
            if state.exists() and not target.exists():
                shutil.copytree(state, target)
        return result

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
                path = self.evidence / 'receipt.json'
                path.write_bytes(fixture.canonical(self.receipt) + b'\n')
                print('INSTALLED_MINIGRAPH_RECEIPT ' + str(path), flush=True)
            if hasattr(self, 'short_tmp'):
                self.case.assertIs(self.receipt['short_tmp'].get('removed'), True,
                                   'owned short TMPDIR remains; private receipt retained')
