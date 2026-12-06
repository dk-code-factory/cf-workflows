"""Original public description with genuine helpers/native lifecycle; offline ports.

The closed 1f3 source tuple is a component input, not a released engine pin.
The unchanged reviewed controller runs installed helpers locally. Provider and
GitHub responses are scripted; no image, stock host or live conformance is proved.
"""
from collections import Counter
from contextlib import closing
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import time
import unittest
from unittest.mock import patch

from cf_workflows import admission, dk_pr_fix, drafting, installed_recovery, installed_workflow_state, recovery, runtime_package
from scripts import check_package_build as build
from tests import test_installed_main_engine as main
from tests.test_installed_dispatch_engine import read_only, snapshot

COMMIT = '1f3c991604866064df7b1d4b0d818578b365bd68'
FINGERPRINT = '78e0f89f0515b92ce1817b7c31ffc909c9fbac1643f2fe801f5452c55e5103d9'
ENTRY = 'dk-pr-description'
DESCRIPTION_FIXTURES = Path(__file__).resolve().parent / 'fixtures/description'
FIXTURE = DESCRIPTION_FIXTURES / 'manifest.json'


def controller_identity(cli, binary):
    expected = json.loads(FIXTURE.read_text())['controller']
    return {'commit': COMMIT, 'source_fingerprint': FINGERPRINT,
        'fixture_sources': expected['fixture_sources'],
        'cli_sha256': hashlib.sha256(Path(cli).read_bytes()).hexdigest(),
        'binary_sha256': hashlib.sha256(Path(binary).read_bytes()).hexdigest()}



def completed_observation_end(record, snapshot, original_deadline, now_ns):
    """A new read-only caller action cannot renew an incomplete original run."""
    assert record['status'] == 'succeeded', 'only an already-completed original root may be observed anew'
    assert snapshot['caller_deadline'] == original_deadline, 'original execution deadline changed'
    return math.nextafter((now_ns + 30_000_000_000) / 1e9, -math.inf)


class DescriptionFixtureIdentity(unittest.TestCase):
    def test_closed_sources_and_original_native_draft_shape(self):
        manifest = json.loads(FIXTURE.read_text())
        self.assertEqual(manifest['engine'], {'commit': COMMIT, 'source_fingerprint': FINGERPRINT, 'version': '0.2.19'})
        for name, digest in manifest['sources'].items():
            self.assertEqual(hashlib.sha256((main.FIXTURES / name).read_bytes()).hexdigest(), digest, name)
        self.assertEqual(hashlib.sha256((DESCRIPTION_FIXTURES / 'helper.py').read_bytes()).hexdigest(),
                         manifest['driver_sha256'])
        self.assertEqual(manifest['controller']['sha256'],
                         'fc55e53522cbaaa6ee18bb2fdac976983ba5e30494a12434181fab21e260cadf')
        self.assertEqual(manifest['controller']['receipt_sha256'],
                         'ba9f91a4fada446b27d4f80889cc88ebc242f92b97167da7b63ef7b2bf18ae82')
        import runpy
        report = runpy.run_path(str(main.FIXTURES / 'reports.py'))['report']
        with __import__('tempfile').TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'AGENTS.md').write_text('Read the original diff.\n')
            result = report({'task': {'kind': 'description', 'checklist': []},
                'drafting': {'entry': ENTRY}}, root)
        draft = json.loads(result['deliverables'])['draft']
        self.assertEqual(draft['title'], 'Set fixture value to 2')
        self.assertEqual(draft['claims'][0]['sources'], ['diff'])
        self.assertEqual(result['operations'], [])
        self.assertEqual(result['changes'], [])
        self.assertEqual(drafting.preset(ENTRY)['tasks'], ['describe-pr', {'stage': 'publication'}])


    def test_completed_observation_is_new_bounded_action_without_incomplete_resume(self):
        original = {'version': 1, 'clock': 'linux-clock-monotonic-v1', 'end_ns': 100, 'boot_id': 'original-boot'}
        snapshot = {'caller_deadline': original}
        end = completed_observation_end({'status': 'succeeded'}, snapshot, original, 1000)
        self.assertGreater(end, 1e-6)
        self.assertLessEqual(int(end * 1e9), 30_000_001_000)
        self.assertEqual(snapshot['caller_deadline'], original)
        for status in ('running', 'needs_attention', 'queued', 'failed', 'canceled'):
            with self.subTest(status=status), self.assertRaises(AssertionError):
                completed_observation_end({'status': status}, snapshot, original, 1000)
        with self.assertRaises(AssertionError):
            completed_observation_end({'status': 'succeeded'}, {'caller_deadline': {
                **original, 'end_ns': 101}}, original, 1000)

    def test_carrier_scope_joins_only_original_action_identity_and_owner(self):
        import copy
        import runpy
        check = runpy.run_path(str(DESCRIPTION_FIXTURES / 'helper.py'))['check_scope']
        context = {'run_id': 'a' * 32, 'job_id': 'action', 'step_id': 'action',
            'iteration': 1, 'attempt_id': 'attempt', 'attempt': 1, 'generation': 1,
            'operation_key': 'original', 'execution_fingerprint': 'b' * 64, 'credential_refs': 'private'}
        owner = {'run_id': 'c' * 32, 'generation': 1}
        request = {'phase': 'bindings', 'context': context, 'runtime_owner': owner,
            'caller_deadline': {'scope': {'phase': 'bindings', 'context': {
                key: value for key, value in context.items()
                if key not in ('execution_fingerprint', 'credential_refs')}, 'runtime_owner': owner}}}
        check(request)
        for mutation in ('credential', 'action', 'phase', 'owner'):
            injured = copy.deepcopy(request)
            scope = injured['caller_deadline']['scope']
            if mutation == 'credential':
                scope['context']['credential_refs'] = context['credential_refs']
            elif mutation == 'action':
                scope['context']['operation_key'] = 'foreign'
            elif mutation == 'phase':
                scope['phase'] = 'execute'
            else:
                scope['runtime_owner'] = {**owner, 'generation': 2}
            with self.subTest(mutation=mutation), self.assertRaises(AssertionError):
                check(injured)


@unittest.skipUnless(os.environ.get('CF_DESCRIPTION_ENGINE_COMPONENT') == '1' and
                     os.environ.get('CF_MAIN_CONTROLLER') and os.environ.get('CF_PLAN_ENGINE'),
                     'requires the closed source-bound 1f3 CLI/controller component tuple')
class InstalledDescriptionEngine(unittest.TestCase):
    command = main.InstalledMainEngine.command
    stop_controller = main.InstalledMainEngine.stop_controller
    workspace = main.InstalledMainEngine.workspace

    def setUp(self):
        with patch.object(build, 'TOOLCHAIN_COMMIT', COMMIT), patch.object(main, 'SOURCE_FINGERPRINT', FINGERPRINT), \
                patch.object(main, 'controller_identity', controller_identity):
            main.InstalledMainEngine.setUp(self)
        manifest = json.loads(FIXTURE.read_text())
        self.assertEqual(manifest['engine'], {'commit': COMMIT, 'source_fingerprint': FINGERPRINT, 'version': '0.2.19'})
        for name, digest in manifest['sources'].items():
            self.assertEqual(hashlib.sha256((main.FIXTURES / name).read_bytes()).hexdigest(), digest, name)
        self.assertEqual(hashlib.sha256((DESCRIPTION_FIXTURES / 'helper.py').read_bytes()).hexdigest(),
                         manifest['driver_sha256'])
        self.assertEqual(manifest['controller']['sha256'],
                         'fc55e53522cbaaa6ee18bb2fdac976983ba5e30494a12434181fab21e260cadf')
        self.assertEqual(manifest['controller']['receipt_sha256'],
                         'ba9f91a4fada446b27d4f80889cc88ebc242f92b97167da7b63ef7b2bf18ae82')
        self.assertEqual(hashlib.sha256(self.controller.read_bytes()).hexdigest(), manifest['controller']['sha256'])
        self.assertEqual(os.environ['CF_MAIN_CONTROLLER_RECEIPT_SHA256'], manifest['controller']['receipt_sha256'])
        if os.environ.get('CF_MAIN_ARTIFACTS'):
            self._cleanups = [item for item in self._cleanups if not (
                item[0] is main.writable and item[1] == (self.base,))]

    def installed(self, host):
        staged = runtime_package.stage(self.base / ('staged ' + host))
        descriptor = staged / 'plugin.yaml'
        original = descriptor.read_text()
        self.assertEqual(original.count('engine-version: 0.2.15'), 1)
        descriptor.write_text(original.replace('engine-version: 0.2.15', 'engine-version: 0.2.19'))
        # Deliberate component-only opt-in, before package build. Preserve both
        # authored originals and exact projected bytes as qualification inputs.
        for name in ('helper.yml', 'native.yml'):
            path = staged / 'workflows' / name
            raw = path.read_bytes()
            self.assertEqual(raw.count(b'protocol: action-v1'), 1)
            (self.base / (host + ' original ' + name)).write_bytes(raw)
            path.write_bytes(raw.replace(b'protocol: action-v1',
                b'protocol: action-v1\n      caller-deadline: original-context-v1'))
            (self.base / (host + ' projected ' + name)).write_bytes(path.read_bytes())
        source_path = staged / runtime_package.MODULES / 'source-installation.json'
        source = json.loads(source_path.read_text())
        source['descriptor'] = descriptor.read_text()
        for name in ('helper.yml', 'native.yml'):
            source['files']['workflows/' + name] = hashlib.sha256((staged / 'workflows' / name).read_bytes()).hexdigest()
        source_path.write_text(json.dumps(source, sort_keys=True, indent=2) + '\n')
        dk_pr_fix.write_closure(staged)
        output = self.base / ('built ' + host)
        built = subprocess.run([self.cli, 'plugin', 'build', '--target', host, '--output', str(output), str(staged)],
                               capture_output=True, text=True, timeout=60)
        self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
        installed = self.base / ('relocated package ' + host)
        shutil.copytree(output / 'cf-workflows/plugins/cf-workflows', installed)
        read_only(installed)
        return installed

    def start_controller(self, workspace, spec):
        started = time.monotonic()
        with patch.object(main, 'FIXTURES', DESCRIPTION_FIXTURES):
            process = main.InstalledMainEngine.start_controller(self, workspace, spec, ready_timeout=30)
        fields = (Path('/proc') / str(process.pid) / 'stat').read_text().rsplit(')', 1)[1].split()
        cpu = (int(fields[11]) + int(fields[12])) / os.sysconf('SC_CLK_TCK')
        record = {'elapsed_seconds': time.monotonic() - started, 'controller_cpu_seconds': cpu,
                  'pid': process.pid, 'owner': process.cf_owner, 'ready_allowance_seconds': 30}
        self.startup = getattr(self, 'startup', []) + [record]
        (self.base / 'controller startups.json').write_text(json.dumps(self.startup, indent=2))
        return process

    def dispatch(self, installed, workspace, request_id, deadline):
        request = self.base / (request_id + '.json')
        request.write_text(json.dumps({'inputs': {'schema_version': 1, 'kind': 'cf-workflows-admission',
            'phase': 'run', 'request': {'pr': 'https://github.com/fixture/repository/pull/7',
                'instructions': 'Draft a private PR title and body from this exact final diff.'},
            'deployment': {'controller': {'run-timeout': '2h'},
                'execution': {'mode': 'container', 'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
                'agents': {'selected': {'provider': admission.CODEX_PROVIDER, 'sandbox': 'read-only'}}},
            'configuration': None}}))
        remaining = deadline - time.monotonic()
        self.assertGreater(remaining, 0, 'description original caller deadline')
        completed = subprocess.run([self.cli, 'plugin', 'dispatch', '--plugin-root', str(installed),
            '--workspace', str(workspace), '--request-id', request_id, '--request-file', str(request),
            '--caller-end-monotonic-ns', str(int(deadline * 1e9)), ENTRY], cwd=workspace,
            env=self.environment, capture_output=True, text=True, timeout=min(45, remaining))
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertNotIn(self.environment['INSTALLED_FIXTURE_TOKEN'], completed.stdout + completed.stderr)
        (self.base / ('latest ' + workspace.name + '.json')).write_text(completed.stdout)
        return json.loads(completed.stdout)

    def original(self, workspace, request_id):
        scope = {'workspace': str(workspace), 'request_id': request_id, 'skill': ENTRY}
        key = installed_recovery.request_key(scope)
        retained = Path(self.environment['XDG_STATE_HOME']) / 'cf-workflows/installed-sessions' / key
        saved = json.loads((retained / 'workflows' / (key + '.json')).read_text())
        installed_workflow_state.validate(saved, retained, saved['binding']['scope'])
        self.assertIs(saved['attempted'], True)
        self.assertEqual(saved['binding']['scope']['skill'], ENTRY)
        return saved

    def observed(self, workspace, spec, deadline):
        config = json.loads(spec.read_text())
        calls = [json.loads(line) for line in Path(config['log']).read_text().splitlines()]
        executed = [item for item in calls if item['phase'] == 'execute']
        keys = [item['context']['operation_key'] for item in executed]
        self.assertEqual(len(keys), len(set(keys)), 'helper operation replayed')
        for item in executed:
            self.assertLessEqual(item['caller_deadline']['end_ns'], int(deadline * 1e9))
        operations = Counter(item['input']['operation'] if item['operation'] == 'invoke'
                             else item['operation'] for item in executed)
        [preparation] = [item['input']['payload'] for item in executed
                        if item['operation'] == 'invoke' and item['input']['operation'] == 'prepare']
        self.assertEqual(preparation['controls']['tasks'], drafting.preset(ENTRY)['tasks'])
        self.assertEqual(preparation['controls']['finalizers'], [])
        self.assertEqual(preparation['controls']['reviewers'], [])
        self.assertFalse(any(preparation['controls']['permissions'].values()))
        state = Path(config['state'])
        [ledger] = [path for path in (state / 'runs').glob('*.sqlite') if len(path.stem) == 64]
        with closing(sqlite3.connect(ledger.as_uri() + '?mode=ro', uri=True)) as db:
            [claim] = list(db.execute('SELECT task,state,agent,report FROM claims'))
            self.assertEqual(claim[1], 'complete')
            self.assertEqual(db.execute('SELECT count(*) FROM report_rejections').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM publication_effects').fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM operations WHERE state!='complete'").fetchone()[0], 0)
            [report] = db.execute('SELECT report FROM accepted_reports').fetchall()
        accepted = json.loads(report[0])
        # The accepted deliverable, rather than an envelope echo, carries the
        # actual draft derived from the controlled repository diff.
        draft = accepted['deliverables']['draft']
        self.assertEqual(draft['title'], 'Set fixture value to 2')
        self.assertEqual(draft['claims'][0]['sources'], ['diff'])
        native = [json.loads(line) for line in (workspace / '.git/cf-fixture/native.jsonl').read_text().splitlines()]
        self.assertEqual(sum(item['method'] == 'turn/start' for item in native), 1)
        self.assertEqual(operations['native_accept'], 1)
        self.assertEqual(operations['claim'], 1)
        return {'helper_executions': len(executed), 'helper_operations': dict(operations),
                'native_turns': 1, 'claim': claim, 'draft': draft}

    def durable_original(self, workspace, root):
        database = workspace / '.agent-workflow/state.db'
        with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as db:
            [row] = db.execute('SELECT record,snapshot FROM runs WHERE id=?', (root,)).fetchall()
            count = db.execute('SELECT count(*) FROM runs').fetchone()[0]
        return json.loads(row[0]), json.loads(row[1]), count

    def exercise(self, host):
        installed = self.installed(host)
        original_package = snapshot(installed)
        for name in ('workflows/description.yml', 'workflows/main.yml'):
            self.assertEqual((installed / name).read_bytes(), (dk_pr_fix.INSTALL / name).read_bytes())
        workspace, spec = self.workspace(host, installed)
        before = {name: (workspace / name).read_bytes() for name in ('AGENTS.md', 'agents.yml', 'value.py')}
        controller = self.start_controller(workspace, spec)
        deadline = time.monotonic() + 120
        request_id = 'description-' + host
        root = binding = None
        while True:
            result = self.dispatch(installed, workspace, request_id, deadline)
            self.assertIn(result['status'], ('waiting', 'complete'), result)
            self.assertIn('run_id', result, result)
            if root is None:
                root, binding = result['run_id'], self.original(workspace, request_id)
            self.assertEqual(result['run_id'], root)
            self.assertEqual(self.original(workspace, request_id), binding)
            status = result.get('engine_status', {})
            self.assertNotIn(status.get('workflow', {}).get('status'), ('needs_attention', 'failed', 'canceled'), result)
            if result['status'] == 'complete' and status['terminal'] and status['succeeded']:
                break
            self.assertLess(time.monotonic(), deadline, result)
            time.sleep(.1)
        self.assertTrue(result['complete'])
        self.assertFalse(result['provisional'])
        self.assertEqual(result['workflow_result']['outputs'],
                         {key: result[key] for key in ('complete', 'ready', 'provisional')})
        observed = self.observed(workspace, spec, deadline)
        durable_record, durable_snapshot, root_count = self.durable_original(workspace, root)
        original_deadline = durable_snapshot['caller_deadline']
        self.assertLessEqual(original_deadline['end_ns'], int(deadline * 1e9))
        self.assertEqual(durable_record['status'], 'succeeded')
        self.assertEqual(self.dispatch(installed, workspace, request_id, deadline), result)
        self.stop_controller(workspace, controller)
        state = Path(self.environment['XDG_STATE_HOME'])
        backup = self.base / 'description backup'
        recovery.backup(state, backup)
        shutil.rmtree(state)
        recovery.restore(backup, state)
        controller = self.start_controller(workspace, spec)
        restored_record, restored_snapshot, restored_count = self.durable_original(workspace, root)
        self.assertEqual(restored_count, root_count)
        observation_end = completed_observation_end(restored_record, restored_snapshot,
                                                     original_deadline, time.monotonic_ns())
        self.assertEqual(self.dispatch(installed, workspace, request_id, observation_end), result)
        after_record, after_snapshot, after_count = self.durable_original(workspace, root)
        self.assertEqual(after_count, root_count)
        self.assertEqual(after_record['status'], 'succeeded')
        self.assertEqual(after_snapshot['caller_deadline'], original_deadline)
        self.assertEqual(self.original(workspace, request_id), binding)
        self.assertEqual(self.observed(workspace, spec, deadline), observed)
        self.assertEqual(snapshot(installed), original_package)
        self.assertEqual({name: (workspace / name).read_bytes() for name in before}, before)
        self.assertFalse(self.forbidden.exists())
        self.stop_controller(workspace, controller)
        evidence = {'host': host, 'skill': ENTRY, 'root': root, 'outputs': result['workflow_result']['outputs'],
            'engine_commit': COMMIT, 'engine_source_fingerprint': FINGERPRINT,
            'engine_sha256': hashlib.sha256(Path(self.cli).read_bytes()).hexdigest(),
            'controller_sha256': hashlib.sha256(self.controller.read_bytes()).hexdigest(),
            'package_snapshot_sha256': admission.digest(original_package), 'original_end_ns': int(deadline * 1e9),
            'durable_original_deadline': original_deadline, 'completed_observation_end_ns': int(observation_end * 1e9),
            'run_count_before_restore': root_count, 'run_count_after_observation': after_count,
            'startup': self.startup, **observed, 'cleanup': 'owned_controller_stopped',
            'release_qualification': False, 'boundaries': 'scripted provider, GitHub and local helper/container boundary'}
        (self.base / ('description qualification ' + host + '.json')).write_text(json.dumps(evidence, indent=2))
        print('description_component_evidence ' + json.dumps(evidence, sort_keys=True), flush=True)

    def test_codex_original_description_native_result_and_restore(self):
        self.exercise('codex')

    def test_claude_original_description_native_result_and_restore(self):
        self.exercise('claude')
