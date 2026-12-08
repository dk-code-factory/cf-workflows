"""Opt-in actual installed helper RPC; never build/pull engine or image.

Short scratch, reserved leader cleanup, and bounded failure capture are adapted
from the separately retained F03c1 96fe6fb fixture. No old module is imported.
"""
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
import subprocess
import tempfile
import time

import yaml

from cf_workflows import dk_pr_fix
from scripts import check_package_build as build_check
from scripts import run_test_pieces as runner
from tests import installed_component_rpc_fixture as fixture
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


def verify_no_native(case, attempts):
    # Workflow-call wrapper attempts are allowed; no agent/run task is allowed.
    for attempt in attempts:
        case.assertNotEqual(attempt.get('workflow'), 'workflows/native.yml')
        case.assertFalse(attempt.get('agent_task'))
        case.assertFalse(attempt.get('task_attempt_id'))
        case.assertFalse(attempt.get('conversation'))
        case.assertFalse(attempt.get('worker_id'))
        case.assertFalse(attempt.get('result', {}).get('session_id'))


def verify_invocations(case, invocations, execute_count, root_run_id):
    """Recognize only actual helper hooks and their exact container wrappers."""
    seen, inner, wrappers = set(), {}, {}
    for record in invocations:
        logical = record['logical_invocation_id']
        case.assertNotIn(logical, seen)
        seen.add(logical)
        hook = re.fullmatch(r'helper-(bindings|execute|validate_checkpoint|reconcile)-([0-9a-f]{32})', logical)
        wrapper = re.fullmatch(r'job-container/helper-execute-([0-9a-f]{32})', logical)
        case.assertTrue(hook or wrapper, 'unknown helper invocation domain')
        case.assertEqual(record['cleanup_state'], 'cleaned')
        case.assertEqual(record['run_id'], root_run_id)
        case.assertIs(type(record['execution_generation']), int)
        case.assertGreater(record['execution_generation'], 0)
        if wrapper:
            case.assertEqual(record['kind'], 'container-api')
            wrappers[wrapper[1]] = record
        elif hook[1] == 'execute':
            case.assertEqual(record['kind'], 'container-exec')
            inner[hook[2]] = record
        else:
            case.assertEqual(record['kind'], 'container-api')
    case.assertEqual(set(inner), set(wrappers), 'helper execute wrapper/inner identities differ')
    for identity in inner:
        case.assertEqual(inner[identity]['execution_generation'], wrappers[identity]['execution_generation'])
    case.assertEqual(len(inner), execute_count)


def verify_assignment(case, workspace, namespace, claim, claim_action, installed, retained, run_id):
    """Read the real assignment and content-addressed original evidence artifact."""
    import dk_pr_fix  # Registers the unchanged installed-helper test import path.
    from prfix import app, initial_candidate, initial_runtime, runtime_controls as rc
    from prfix.core import read_artifact, digest as app_digest
    from unittest.mock import patch
    with patch.dict(os.environ, {'CF_WORKFLOWS_STATE': str(namespace)}), \
            patch.object(initial_runtime, '_ACTIONS', installed / 'workflows'):
        assignment = read_artifact(workspace, claim['assignment'])
        plan_reference = claim_action['input']['payload']['plan']
        plan = app.load_plan(workspace, plan_reference)
        candidate = initial_candidate.render({key: value for key, value in assignment.items()
                                              if key != 'initial_candidate'}, turns=8)
        case.assertIsNotNone(candidate)
        initial_runtime.validate(workspace, assignment, candidate, plan)
        marker = assignment['runtime_component']
        record = read_artifact(workspace, marker['reference'])
    output = claim_action['result']['output']
    case.assertIs(output['invoke'], True)
    case.assertEqual((claim['id'], assignment['claim']), (output['claim'], output['claim']))
    case.assertEqual(record['candidate_digest'], app_digest(candidate))
    native = initial_runtime.call(plan_reference, claim['id'], candidate)
    case.assertEqual(record['native_inputs_json'].encode('utf-8'), rc.go_json(native))
    for key in ('definition', 'prompt', 'task_input'):
        case.assertEqual(native[key], output[key])
    evidence = rc.strict_json(record['runtime_evidence_json'].encode('utf-8'))
    current = evidence['current_run']
    case.assertEqual(current['root_run_id'], run_id)
    case.assertEqual(current['native_plan_identity'], retained['workflow']['expected_identity'])
    case.assertEqual(current['provenance'], retained['projection']['provenance'])
    case.assertEqual(current['package'], retained['projection']['package'])
    verify_owner(case, current, retained['owners'])
    original = current['original_action']
    for key in ('run_id', 'job_id', 'step_id', 'iteration', 'attempt_id', 'attempt', 'generation'):
        case.assertEqual(original[key], claim_action['context'][key])
    case.assertEqual(original['workflow'], 'workflows/helper.yml')
    case.assertEqual(evidence['controls']['status'], 'controls_admitted')
    case.assertEqual(evidence['controls']['effective_controls']['turn_ceiling'], 8)
    case.assertEqual(evidence['controls']['effective_controls']['turns'], 8)
    encoded = rc.go_json(record)
    case.assertNotIn(b'/engine-task-state', encoded)
    case.assertNotIn(b'"token"', encoded)
    return {'claim': claim['id'], 'assignment': claim['assignment'], 'marker': marker,
            'record': record, 'candidate': candidate, 'native_inputs': native, 'evidence': evidence}


def verify_owner(case, current, owners):
    owner = current['runtime_owner']
    case.assertIn(owner['run_id'], owners)
    row = owners[owner['run_id']]
    case.assertEqual(row['generation'], owner['generation'])
    case.assertEqual(row['origin_id'], current['root_run_id'])


def verify_refusal(case, probe, association, context, owners):
    from prfix import runtime_controls as rc
    from tests.installed_component_rpc_fixture import probe_module
    verifier = probe_module()
    case.assertEqual(probe['claim'], association['claim'])
    case.assertEqual(probe['assignment'], association['assignment'])
    native = rc.strict_json(probe['native_inputs_json'].encode('utf-8'))
    case.assertEqual(native, {**association['native_inputs'], 'turns': 9})
    before = probe['before']
    case.assertEqual(before, probe['after'])
    for key in ('root_run_id', 'native_plan_identity', 'package', 'provenance'):
        case.assertEqual(before[key], association['evidence']['current_run'][key])
    case.assertEqual(before['original_action']['workflow'], verifier.WORKFLOW)
    case.assertNotEqual(before['original_action'], association['evidence']['current_run']['original_action'])
    for key in ('run_id', 'job_id', 'step_id', 'iteration', 'attempt_id', 'attempt', 'generation'):
        case.assertEqual(before['original_action'][key], context[key])
    verify_owner(case, before, owners)
    contract = json.loads((fixture.package.ROOT / 'workflows/helpers/prfix/native_contract.json').read_bytes())
    verifier.refused(probe['evidence'], native, before, contract)
    case.assertNotIn(b'/engine-task-state', rc.go_json(probe))
    case.assertNotIn(b'"token"', rc.go_json(probe))



class ComponentRPC(Leaf):
    """Reuse the reviewed owned-leader and replacement-owner cleanup unchanged."""
    def __init__(self, case, *, negative=False):
        super().__init__(case, 'codex')
        self.negative = negative
        self.receipt['contract'] = fixture.check_contract()
        self.receipt['piece'] = 'installed-component-rpc-' + ('unsupported-turns' if negative else 'positive')
        self.receipt['transport'] = 'actual configured codex-app-server@0.172.0; zero provider turns'
        self.evidence = Path(tempfile.mkdtemp(prefix='installed-component-rpc-receipt-',
            dir=os.environ.get('CF_F04G2C_RECEIPTS'))).resolve()
        self.receipt['evidence_directory'] = str(self.evidence)
        self.configure_short_tmp()
        self.podman = None
        self.runtime_ready = False
        self.completed = False

    def configure_short_tmp(self):
        # a9 uses TMPDIR/aw-task-state-<uint32 decimal>/rpc.sock. Keep this
        # component's allocation independent of the piece runner's long path.
        self.short_tmp = Path(tempfile.mkdtemp(prefix='g2c-', dir='/tmp'))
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
        # This dependency is intentionally explicit. No old CLI/no-guardian or
        # cross-worktree module fallback is permitted before F03c0 is present.
        from scripts import container_component_artifacts as artifacts
        bundle = Path(os.environ['CF_F04G2C_BUNDLE']).resolve(strict=True)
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
        image_receipt_path = Path(os.environ['CF_F04G2C_IMAGE_RECEIPT']).resolve(strict=True)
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
        runtime_dir = Path(os.environ['CF_F04G2C_RUNTIME_DIR'])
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
                'limits': {'max-turns': 8},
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
        request = {'fixture_version': 1, 'case': 'unsupported-turns' if self.negative else 'positive'}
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
        # Completion shares the original work alarm; staging and readiness have
        # already consumed part of it. No independent shorter polling window.
        until = self.deadline
        count = 0
        while True:
            self.budget(0)
            count += 1
            result = self.command('plugin', 'dispatch', '--plugin-root', str(self.installed),
                '--workspace', str(self.workspace), '--request-id', fixture.SKILL,
                '--request-file', str(self.request_path), fixture.SKILL, limit=3)
            self.receipt['last_dispatch'] = result
            self.receipt['dispatch_observations'] = count
            if result.get('engine_status', {}).get('workflow', {}).get('status') == 'needs_attention':
                self.case.fail('success-only minigraph needs_attention; private failure evidence retained')
            if result['status'] == 'terminal':
                break
            self.case.assertEqual(result['status'], 'waiting', result)
            self.case.assertLess(time.monotonic(), until, 'one minigraph completion deadline')
            time.sleep(self.budget(.04))
        self.receipt.update(dispatch_observations=count, result=result)
        retained = self.retain_claim_artifacts(self.evidence / 'retained-claim', self.deadline)
        self.receipt['retained_claim_artifacts'] = retained
        self.case.assertIs(retained['complete'], True, 'actual assignment/runtime/plan capture incomplete')
        self.case.assertIs(result['engine_status']['succeeded'], True)
        self.verify(result['run_id'])
        self.case.assertEqual(snapshot(self.installed), self.original)
        self.case.assertFalse(self.forbidden.exists())
        self.completed = True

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

    def retain_claim_artifacts(self, target, deadline):
        """Read only three known content-addressed refs before any observers.

        The fixed fixture permits one claim. Each file is <=1MiB, never follows
        symlinks, and is hash-checked before a private byte-identical copy. Missing
        evidence is recorded explicitly; it never causes fabrication/backfill.
        This capture shares the existing useful/failure deadline.
        """
        import dk_pr_fix  # Registers the unchanged helper import path.
        from prfix import runtime_controls as rc
        from prfix.core import ARTIFACT, bounded_json, digest as app_digest
        target.mkdir(mode=0o700)
        index = {'version': 1, 'files': {name: {'status': 'missing'}
            for name in ('assignment', 'plan', 'runtime')}, 'complete': False}
        def check():
            if time.monotonic() >= deadline:
                raise TimeoutError('known artifact capture deadline')
        def database(path, query):
            check()
            path = Path(path)
            if path != path.resolve() or not path.is_relative_to(self.base) or not stat.S_ISREG(path.stat().st_mode):
                raise ValueError('known artifact database is not an owned regular file')
            connection = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=0)
            try:
                connection.set_progress_handler(lambda: int(time.monotonic() >= deadline), 100)
                return connection.execute(query).fetchall()
            finally:
                connection.close()
        def capture(name, reference):
            check()
            if type(reference) is not str or not ARTIFACT.fullmatch(reference):
                raise ValueError('known artifact reference differs')
            raw = rc._read_file(self.namespace, reference)
            check()
            value = bounded_json(raw)
            if reference != 'artifacts/' + app_digest(value) + '.json':
                raise ValueError('known artifact hash differs')
            with (target / (name + '.json')).open('xb') as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(raw)
            index['files'][name] = {'status': 'captured', 'reference': reference,
                'sha256': digest(raw), 'bytes': len(raw)}
            return value
        try:
            if not hasattr(self, 'namespace'):
                raise FileNotFoundError('known namespace unavailable')
            if self.namespace != self.namespace.resolve() or not self.namespace.is_relative_to(self.base):
                raise ValueError('known namespace must be owned and canonical')
            rows = database(self.namespace / 'runs' / (digest(fixture.REQUEST['logical_run'].encode()) + '.sqlite'),
                            'SELECT id,assignment FROM claims LIMIT 2')
            index['observed_claim_count'] = len(rows)
            if len(rows) != 1:
                raise ValueError('known artifact capture requires exactly one claim')
            index['claim'] = rows[0][0]
            assignment = capture('assignment', rows[0][1])
            actions = database(self.workspace / '.agent-workflow/state.db',
                               'SELECT record FROM action_attempts LIMIT 5')
            claims = []
            for row in actions:
                check()
                if len(row[0]) > 1048576:
                    raise ValueError('known claim action record exceeds byte bound')
                action = bounded_json(row[0])
                if action['input'].get('operation') == 'claim':
                    claims.append(action)
            if len(claims) != 1:
                raise ValueError('known artifact capture requires exact original claim action')
            capture('plan', claims[0]['input']['payload']['plan'])
            marker = assignment.get('runtime_component')
            if type(marker) is not dict or set(marker) != {'version', 'reference'}:
                index['files']['runtime'] = {'status': 'missing'}
                return index
            capture('runtime', marker['reference'])
            index['complete'] = True
        except Exception as error:
            index['error_type'] = type(error).__name__
        finally:
            (target / 'index.json').write_bytes(fixture.canonical(index) + b'\n')
        return index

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
            save('retained-claim', lambda: self.retain_claim_artifacts(target / 'retained-claim', deadline))
            # Capture exact known local paths only; no discovered PID/container
            # cleanup and no recursive log search through another workspace.
            if getattr(self, 'controller_log', None):
                self.controller_log.flush()
            copy(self.base / 'controller.log', 'controller.log')
            copy(self.workspace / '.fixture-observations/codex-turns.jsonl', 'codex-turns.jsonl')
            state = Path(self.environment['XDG_STATE_HOME']) / 'f04g2c-dispatch'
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
                    if isinstance(worker_id, str) and re.fullmatch('[0-9a-f]{32}', worker_id):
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
        self.case.assertEqual(self.http('/runs/' + run_id + '/workers'), [])
        self.case.assertFalse((self.workspace / '.fixture-observations/codex-turns.jsonl').exists())
        ledger = self.namespace / 'runs' / (digest(fixture.REQUEST['logical_run'].encode()) + '.sqlite')
        with sqlite3.connect(ledger.as_uri() + '?mode=ro', uri=True, timeout=1) as database:
            database.row_factory = sqlite3.Row
            [claim] = [dict(row) for row in database.execute('SELECT * FROM claims')]
            self.case.assertEqual(claim['state'], 'claimed')
            for table in ('reservations', 'submissions', 'accepted_reports', 'publication_intents',
                          'publication_events', 'publication_effects', 'local_commits',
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
            owners = {row[0]: {'generation': row[1], 'origin_id': row[2]}
                      for row in database.execute('SELECT id,generation,origin_id FROM runs')}
            for table in ('workers', 'messages'):
                self.case.assertEqual(database.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0], 0)
            self.case.assertEqual(database.execute('SELECT COUNT(*) FROM admission_requests').fetchone()[0], 1)
            target = sqlite3.connect(self.evidence / 'engine.sqlite')
            try:
                database.backup(target)
            finally:
                target.close()
        verify_no_native(self.case, attempts)
        verify_invocations(self.case, invocations, 3 + int(self.negative), run_id)
        original_actions = [record for record in actions if record['input'].get('operation')]
        self.case.assertEqual(Counter(record['input']['operation'] for record in original_actions),
                              Counter(fixture.identity()['execute_operations']))
        self.case.assertTrue(all(record['state'] == 'completed' for record in actions))
        claim_action = next(record for record in original_actions if record['input']['operation'] == 'claim')
        [reservation] = list((Path(self.environment['XDG_STATE_HOME']) / 'f04g2c-dispatch').glob('*/reservation.json'))
        retained = json.loads(reservation.read_bytes())
        retained['projection'] = self.receipt['result']['engine_status']['workflow']
        retained['owners'] = owners
        association = verify_assignment(self.case, self.workspace, self.namespace, claim, claim_action,
                                        self.installed, retained, run_id)
        probes = [record for record in actions if not record['input'].get('operation')]
        self.case.assertEqual(len(probes), int(self.negative))
        if self.negative:
            probe = probes[0]['result']['output']
            verify_refusal(self.case, probe, association, probes[0]['context'], owners)
            self.receipt['unsupported'] = probe
        self.receipt.update(claim=claim, association=association, actions=actions, invocations=invocations,
            attempts=attempts, counts={'root_runs': 1, 'claims': 1, 'reservations': 0,
                'workers': 0, 'messages': 0, 'native_attempts': 0, 'provider_turns': 0,
                'helper_execute': 3 + int(self.negative), 'publications': 0})
        (self.evidence / 'association.json').write_bytes(fixture.canonical(association) + b'\n')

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
            state = Path(self.environment['XDG_STATE_HOME']) / 'f04g2c-dispatch'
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
                print('INSTALLED_COMPONENT_RPC_RECEIPT ' + str(path), flush=True)
            if hasattr(self, 'short_tmp'):
                self.case.assertIs(self.receipt['short_tmp'].get('removed'), True,
                                   'owned short TMPDIR remains; private receipt retained')
