"""One private exact-ID preference update fixture; source preparation is held.

Only the SDK protocol peer is scripted. The future selected case uses the stock
recorded CLI/controller/native workflow, canonical preference CAS and suite
recovery. No current release, live-provider or mounted-source claim is made.
"""
from contextlib import closing
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest

from cf_workflows import acceptance, admission, configuration, dk_pr_fix, package, recovery, runtime_package, writes
from tests import test_installed_configuration_engine_runtime as changes
from tests import test_installed_preferences_engine_runtime as original
from tests.test_installed_dispatch_engine_runtime import read_only, snapshot, writable

ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / 'tests/fixtures/preferences_update/profile.json'
COMMIT = 'e6130f84ef893bff105eed467641ff18b46e50af'
FINGERPRINT = 'dd287d8f114b29f004fe0724ca7c51f67b7b697adfdbd83dd067345d05f82127'
REPOSITORY = 'github.com/fixture/repository'
INSTRUCTION = 'UPDATE_SAVED_PREFERENCE'
SAVED_ID = 'saved-review'
OLD_TEXT = 'Use unittest setup methods.'
NEW_TEXT = 'Use unittest setup methods for shared test setup.'
INCLUDE = [{'type': 'directory', 'path': 'tests'}]
EXCLUDE = [{'type': 'directory', 'path': 'tests/generated'}]
BOUNDS = {'catalog': 900, 'local_alarm': 300, 'initial_observation': 90,
          'settle': 120, 'readiness': 30, 'command': 30, 'dispatch': 60,
          'plugin_build': 60, 'shutdown': 30}
SOURCES = (
    'tests/preferences_update_component.py',
    'tests/unit/test_preferences_update_source.py',
    'tests/unit/test_preferences_update_engine.py',
    'tests/unit/test_installed_preferences_engine.py',
    'tests/unit/test_installed_configuration_engine.py',
    'tests/unit/test_installed_session_engine.py',
    'tests/unit/test_installed_dispatch_engine.py',
    'cf_workflows/runtime_package.py',
    'cf_workflows/installed_configuration.py',
    'cf_workflows/configuration.py',
    'cf_workflows/writes.py',
    'cf_workflows/recovery.py',
    'cf_workflows/installed_semantics.py',
    'cf_workflows/workflows/dk-pr-fix/closure.json',
    'tests/integration/test_preferences_update_engine_runtime.py',
    'tests/integration/test_installed_preferences_engine_runtime.py',
    'tests/integration/test_installed_configuration_engine_runtime.py',
    'tests/integration/test_installed_session_engine_runtime.py',
    'tests/integration/test_installed_dispatch_engine_runtime.py',
)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def contract():
    value = json.loads(PROFILE.read_bytes())
    require(type(value) is dict and set(value) == {'version', 'kind', 'engine_commit',
        'engine_source_fingerprint', 'source_files', 'artifacts', 'bounds', 'runtime_approved',
        'release_qualified'}, 'preference update profile fields differ')
    require(type(value['version']) is int and value['version'] == 1 and
        value['kind'] == 'preferences-exact-id-update-e613-v1' and
        value['engine_commit'] == COMMIT and value['engine_source_fingerprint'] == FINGERPRINT,
        'preference update identity differs')
    require(value['bounds'] == BOUNDS and all(type(value['bounds'][k]) is int for k in BOUNDS),
        'preference update original bounds differ')
    require(value['runtime_approved'] is False and value['release_qualified'] is False,
        'preference update SOURCE hold differs')
    require(type(value['source_files']) is dict and set(value['source_files']) == set(SOURCES) and
        value['source_files'] == {name: sha(ROOT / name) for name in SOURCES},
        'preference update source closure differs')
    return value


def qualified_inputs():
    value = contract()
    artifacts = value['artifacts']
    require(type(artifacts) is dict and set(artifacts) == {'six_tuple', 'tuple', 'cli',
        'cli_receipt', 'root_verification'}, 'preference update artifacts differ')
    paths = {}
    for key, row in artifacts.items():
        require(type(row) is dict and set(row) == {'path', 'sha256'} and
            type(row['path']) is str and Path(row['path']).is_absolute() and
            type(row['sha256']) is str and len(row['sha256']) == 64,
            'preference update artifact descriptor differs')
        path = Path(row['path'])
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and path.resolve() == path and
            sha(path) == row['sha256'], 'preference update artifact bytes differ')
        paths[key] = path
    six = json.loads(paths['six_tuple'].read_bytes())
    tuple_ = json.loads(paths['tuple'].read_bytes())
    receipt = json.loads(paths['cli_receipt'].read_bytes())
    expected = (COMMIT, FINGERPRINT)
    require(all((record['commit'], record['source_fingerprint']) == expected
        for record in (six, tuple_, receipt, tuple_['version_output'])),
        'preference update engine source differs')
    require(tuple_['version_output']['dirty'] == 'false' and
        six['cli'] == tuple_['cli'] == str(paths['cli']) and
        receipt['binary_sha256'] == artifacts['cli']['sha256'] and
        all(record['sha256'][str(paths[key])] == artifacts[key]['sha256']
            for record in (six, tuple_) for key in ('cli', 'cli_receipt')),
        'preference update CLI receipt association differs')
    return value, paths, tuple_['version_output']


def require_runtime():
    qualified_inputs()
    raise ValueError('preference update SOURCE-only: actual runtime remains held')


def seed_document():
    value = configuration.empty_configuration()
    value['scopes'] = [
        {'id': 'personal', 'selector': {'kind': 'personal', 'id': 'me'}, 'options': {},
         'permissions': {}, 'skills': [], 'prompts': [], 'preferences': []},
        {'id': 'repo', 'selector': {'kind': 'repository', 'id': REPOSITORY}, 'options': {},
         'permissions': {}, 'skills': [], 'prompts': [], 'preferences': [{
             'id': SAVED_ID, 'text': OLD_TEXT, 'applies_to': ['review'],
             'include': copy.deepcopy(INCLUDE), 'exclude': copy.deepcopy(EXCLUDE), 'condition': None}]}]
    admission.check_configuration(value)
    return value


def update_bridge():
    replacements = {
        "task.skill !== 'cf-workflows:dk-config'": "task.skill !== 'cf-workflows:dk-preferences'",
        "task.instructions !== 'SAVE_SETTINGS' && task.instructions !== 'ASK_QUESTION'":
            "task.instructions !== 'UPDATE_SAVED_PREFERENCE'",
        "    const question = task.instructions === 'ASK_QUESTION' && task.clarifications.length === 0;":
            "    const saved = task.context.configuration;\n"
            "    if (!saved || saved.scopes.length !== 2 || saved.scopes[1].id !== 'repo' ||\n"
            "        saved.scopes[1].selector.id !== 'github.com/fixture/repository' ||\n"
            "        saved.scopes[1].preferences.length !== 1) process.exit(72);\n"
            "    const record = saved.scopes[1].preferences[0];\n"
            "    if (JSON.stringify(Object.keys(record).sort()) !== '[\"applies_to\",\"condition\",\"exclude\",\"id\",\"include\",\"text\"]' ||\n"
            "        JSON.stringify([record.id,record.text,record.applies_to,record.include.map(v=>[v.type,v.path]),\n"
            "          record.exclude.map(v=>[v.type,v.path]),record.condition]) !== " +
            json.dumps(json.dumps([SAVED_ID, OLD_TEXT, ['review'], [['directory','tests']],
                [['directory','tests/generated']], None], separators=(',', ':'))) + ") process.exit(72);\n"
            "    const question = false;",
        "    if (task.context.configuration === null)\n"
        "      operations.push({op:'add_scope',scope:'repo',selector:{kind:'repository',id:'github.com/fixture/repository'}});\n"
        "    operations.push({op:'set_permission',scope:'repo',action:'push',value:task.instructions === 'SAVE_SETTINGS'});\n"
        "    operations.push({op:'set_prompt',scope:'repo',record:{id:'focused',slot:'additional',text:'Keep changes focused.'}});":
            "    operations.push(" + json.dumps({'op': 'set_preference', 'scope': 'repo', 'record': {
                'id': SAVED_ID, 'text': NEW_TEXT, 'include': INCLUDE, 'exclude': EXCLUDE}}, separators=(',', ':')) + ");",
        "task.input.custom.prompts[0].text !== 'Keep changes focused.'":
            "task.input.custom.prompts[0].text !== " + json.dumps(NEW_TEXT) +
            " || JSON.stringify(task.input.custom.prompts[0].scope.applies_to) !== '[\"review\"]'",
        "task.instructions === 'SAVE_SETTINGS')\n    while":
            "task.instructions === 'UPDATE_SAVED_PREFERENCE')\n    while",
    }
    result = changes.CONFIGURATION_BRIDGE
    for old, new in replacements.items():
        require(result.count(old) == 1, 'original configuration bridge changed')
        result = result.replace(old, new)
    return result


UPDATE_BRIDGE = update_bridge()


def recorded_run(base, label, argv, **options):
    """Keep actual raw return/timeout receipt before the original assertions."""
    directory = Path(base) / 'raw-commands'
    directory.mkdir(mode=0o700, exist_ok=True)
    index = len(list(directory.glob('*.json')))
    stem = f'{index:04d}-{label}'
    started = time.monotonic()
    def save(stdout, stderr, returncode, timed_out):
        def exclusive(path, raw):
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            try:
                view = memoryview(raw)
                while view:
                    written = os.write(fd, view)
                    if written <= 0:
                        raise OSError('retained command write did not advance')
                    view = view[written:]
                os.fsync(fd)
            finally:
                os.close(fd)
        for name, raw in [('stdout', stdout), ('stderr', stderr)]:
            exclusive(directory / (stem + '.' + name), raw.encode() if isinstance(raw, str) else raw or b'')
        exclusive(directory / (stem + '.json'), (json.dumps({'argv': list(argv),
            'returncode': returncode, 'timed_out': timed_out, 'timeout': options.get('timeout'),
            'elapsed_seconds': time.monotonic() - started}, sort_keys=True) + '\n').encode())
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    try:
        result = subprocess.run(argv, **options)
    except subprocess.TimeoutExpired as error:
        save(error.stdout, error.stderr, None, True)
        raise
    save(result.stdout, result.stderr, result.returncode, False)
    return result


class RetainedUpdateDirectory:
    """Fixed component-owned empty private namespace, preserved on every exit."""
    def __init__(self):
        raw = os.environ.get('CF_PREFERENCES_UPDATE_ARTIFACTS')
        require(type(raw) is str and raw, 'preference update retained artifacts required')
        root = Path(raw)
        require(root.is_absolute() and root.resolve() == root, 'canonical preference artifacts required')
        for parent in (root, *root.parents):
            info = parent.lstat()
            require(stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode), 'real preference artifacts ancestry required')
        info = root.lstat()
        require(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700 and
            not list(root.iterdir()), 'empty owned0700 preference artifacts required')
        self.name = tempfile.mkdtemp(prefix='original-update-', dir=root)

    def cleanup(self):
        # Controller cleanup remains inherited; retain all raw case artifacts.
        pass


class PreferenceUpdateFixture(original.InstalledPreferencesEngine):
    # Preserve the original lifecycle methods, never inherit sibling cases.
    test_codex_preferences_result_restart_restore_and_idempotent_upgrade = None
    test_claude_preferences_result_restart_restore_and_idempotent_upgrade = None

    def setUp(self):
        require_runtime()  # Before temp/files, subprocess, controller or plugin build.
        # SOURCE hold is removed only by a separately reviewed activation successor.
        self.temp = RetainedUpdateDirectory()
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
        identity_result = recorded_run(self.base, 'version', [self.cli, 'version'], capture_output=True,
                                       text=True, timeout=30)
        identity_result.check_returncode()
        identity = json.loads(identity_result.stdout)
        _, artifacts, expected = qualified_inputs()
        self.assertEqual(self.cli, str(artifacts['cli']))
        self.assertEqual(identity, expected)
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
        for key in ('HOME', 'XDG_CONFIG_HOME', 'XDG_STATE_HOME', 'XDG_CACHE_HOME'):
            Path(self.environment[key]).mkdir(mode=0o700)

    def workspace(self, host):
        workspace = super().workspace(host)
        (workspace / 'bridge/bridge.mjs').write_text(UPDATE_BRIDGE)
        return workspace

    def installed(self, host):
        _, _, version = qualified_inputs()
        staged = runtime_package.stage(self.base / ('staged ' + host))
        descriptor = staged / 'plugin.yaml'
        text = descriptor.read_text()
        self.assertEqual(text.count('engine-version: 0.2.15'), 1)
        descriptor.write_text(text.replace('engine-version: 0.2.15', 'engine-version: ' + version['version']))
        index = staged / runtime_package.MODULES / 'source-installation.json'
        record = json.loads(index.read_bytes())
        record['descriptor'] = descriptor.read_text()
        index.write_text(json.dumps(record, sort_keys=True, indent=2) + '\n')
        dk_pr_fix.write_closure(staged)
        dk_pr_fix.verify_installation(staged)
        output = self.base / ('built ' + host)
        completed = recorded_run(self.base, 'plugin-build', [self.cli, 'plugin', 'build', '--target', host, '--output', str(output), str(staged)],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        installed = self.base / ('relocated package ' + host)
        shutil.copytree(output / 'cf-workflows/plugins/cf-workflows', installed)
        read_only(installed)
        binding = next(row for row in package.parse_descriptor(descriptor.read_bytes())['skills'] if row['name'] == self.public_skill)
        self.assertEqual(json.loads((installed / ('dispatchers/' + binding['name'] + '.json')).read_bytes()),
                         package.dispatcher_manifest(staged, binding, build_modes=True))
        return installed

    def dispatch(self, installed, workspace, request_id):
        request = self.base / (request_id + '.json')
        request.write_text(json.dumps(self.request()))
        before = snapshot(installed)
        completed = recorded_run(self.base, 'dispatch', [self.cli, 'plugin', 'dispatch', '--plugin-root', str(installed),
            '--workspace', str(workspace), '--request-id', request_id, '--request-file', str(request), getattr(self, 'public_skill', 'dk-config')],
            cwd=workspace, env=self.environment, capture_output=True, text=True, timeout=60)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertNotIn(self.environment['INSTALLED_FIXTURE_TOKEN'], completed.stdout + completed.stderr)
        self.assertEqual(snapshot(installed), before)
        self.assertEqual(stat.S_IMODE(installed.stat().st_mode), 0o555)
        self.assertFalse(self.forbidden.exists())
        return json.loads(completed.stdout)

    def request(self):
        self.instruction = INSTRUCTION
        value = super().request()
        value['inputs']['input']['options'] = {'default_applies_to': ['implementation']}
        return value

    def exercise_update(self):
        installed, workspace = self.installed('codex'), self.workspace('codex')
        before_package = snapshot(installed)
        configuration_path = acceptance.locations(self.environment)['configuration']
        configuration_path.parent.mkdir(parents=True, exist_ok=True)
        store = writes.FileStore(configuration_path)
        store.write(None, seed_document())
        before_document, before_bytes = store.read(), configuration_path.read_bytes()
        controller = self.start_controller(workspace)
        request_id = 'original-exact-id-preference-update-codex'
        deadline = time.monotonic() + 90
        while not self.observed(workspace):
            waiting = self.dispatch(installed, workspace, request_id)
            self.assertEqual(waiting['status'], 'waiting', waiting)
            self.assertLess(time.monotonic(), deadline, waiting)
            time.sleep(.05)
        [actor] = self.assert_slots(1)
        self.assertEqual(configuration_path.read_bytes(), before_bytes)
        self.assertEqual(self.dispatch(installed, workspace, request_id)['status'], 'waiting')
        self.assertEqual(self.slots(), [actor])
        (workspace / 'release-configuration').touch()
        applied = self.settle(installed, workspace, request_id, {'applied'})
        (self.base / 'actual-applied-response.json').write_text(json.dumps(applied, indent=2) + '\n')
        self.assertEqual(applied['write']['status'], 'applied', applied)
        [saved] = applied['readback']['preferences']
        expected = {**before_document['scopes'][1]['preferences'][0], 'text': NEW_TEXT}
        self.assertEqual(saved, {'scope': before_document['scopes'][1]['id'],
                                 'owner': before_document['scopes'][1]['selector'], **expected})
        after = store.read()
        self.assertEqual(after['scopes'][0], before_document['scopes'][0])
        self.assertEqual(after['scopes'][1], {**before_document['scopes'][1], 'preferences': [expected]})
        self.assertNotEqual(after['revision'], before_document['revision'])
        observed, slots = self.observed(workspace), self.assert_slots(2)
        self.assertEqual([row['kind'] for row in observed], ['configuration', 'validation'])
        self.assertEqual([slot['session']['purpose'] for slot in slots], ['configuration', 'validation'])
        self.assertEqual(len({slot['run_id'] for slot in slots}), 2)
        self.assertEqual(len({slot['session']['correlation_key'] for slot in slots}), 2)
        self.assertEqual(observed[0]['task']['context']['configuration'], before_document)
        self.assertEqual(observed[1]['task']['input']['custom']['prompts'][0]['scope']['applies_to'], ['review'])
        saved_bytes = configuration_path.read_bytes()
        reopened = self.dispatch(installed, workspace, request_id)
        self.assertEqual(reopened['write']['intent_id'], applied['write']['intent_id'])
        self.assertEqual((configuration_path.read_bytes(), self.observed(workspace), self.slots()), (saved_bytes, observed, slots))
        self.stop_controller(workspace, controller)
        state_home = Path(self.environment['XDG_STATE_HOME'])
        backup = self.base / 'preferences update suite backup'
        manifest = recovery.backup(state_home, backup, configuration=configuration_path)
        self.assertIsNone(manifest['engine'])
        recovery.verify(backup)
        shutil.rmtree(state_home / recovery.SUITE_DIR)
        configuration_path.unlink()
        recovery.restore(backup, state_home, configuration=configuration_path)
        self.assertEqual(configuration_path.read_bytes(), saved_bytes)
        controller = self.start_controller(workspace)
        restored = self.dispatch(installed, workspace, request_id)
        self.assertEqual(restored['status'], 'applied', restored)
        self.assertEqual(restored['write']['intent_id'], applied['write']['intent_id'])
        self.assertEqual((configuration_path.read_bytes(), self.observed(workspace), self.slots()), (saved_bytes, observed, slots))
        self.finish(installed, workspace, before_package, controller, slots=2)
        (self.base / 'preference-update-result.json').write_text(json.dumps({
            'host': 'codex', 'entry': self.public_skill, 'operation': 'set_preference',
            'seed_was_fixture_input': True, 'original': before_document, 'applied': applied,
            'readback': after, 'native_slots': slots, 'provider_observed': observed,
            'configuration_sha256': hashlib.sha256(saved_bytes).hexdigest(),
            'suite_restore': True, 'reentry_native_turns': 0, 'release_qualified': False}, indent=2) + '\n')


def perform(case):
    fixture = PreferenceUpdateFixture('runTest')
    fixture.runTest = fixture.exercise_update
    result = unittest.TestResult()
    fixture.run(result)
    case.assertEqual(result.skipped, [], 'selected exact-ID case cannot skip')
    case.assertTrue(result.wasSuccessful(), repr(result.errors + result.failures))
