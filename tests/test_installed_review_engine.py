"""Original review-family native components; offline provider/GitHub boundaries.

Each entry retains its own observable native/claim result. These fixtures reuse
only the previously closed authenticated 1f3 controller; no runtime is implicit.
"""
from collections import Counter
from contextlib import closing
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import time
import unittest

from cf_workflows import admission, dk_pr_fix, installed_recovery, installed_review, installed_workflow_state, recovery
from tests import test_installed_description_engine as description
from tests import test_installed_main_engine as main
from tests.test_installed_dispatch_engine import snapshot

ENTRIES = {'dk-pr-review': {'native_turns': 4, 'tasks': ['read-feedback', {'stage': 'reviews'}]},
    'dk-code-simplify': {'native_turns': 2, 'tasks': [{'stage': 'reviews', 'reviewers': ['simplify']}]},
    'dk-pr-reviewers-run': {'native_turns': 3, 'tasks': [{'stage': 'reviews'}],
                          'options': {'reviewers': ['review', 'review']}}}
FIXTURE = Path(__file__).resolve().parent / 'fixtures/review/manifest.json'


class ReviewFixtureIdentity(unittest.TestCase):
    def test_closed_original_pr_and_independent_verifier_counts_are_per_entry(self):
        manifest = json.loads(FIXTURE.read_bytes())
        self.assertEqual(manifest['engine_commit'], description.COMMIT)
        self.assertEqual(manifest['engine_source_fingerprint'], description.FINGERPRINT)
        self.assertEqual(manifest['entries'], ENTRIES)
        self.assertEqual(manifest['description_manifest_sha256'],
                         hashlib.sha256(description.FIXTURE.read_bytes()).hexdigest())
        self.assertEqual(set(ENTRIES), set(installed_review.WORKFLOWS))
        self.assertEqual({entry: value['native_turns'] for entry, value in ENTRIES.items()},
                         {'dk-pr-review': 4, 'dk-code-simplify': 2, 'dk-pr-reviewers-run': 3})
        self.assertEqual(manifest['original_root_seconds'], 120)
        self.assertEqual(manifest['controller_setup_seconds'], 30)
        self.assertEqual(manifest['completed_only_observation_seconds'], 30)

    def test_original_native_no_findings_reports_have_no_mutation_or_publication(self):
        import runpy
        import tempfile
        report = runpy.run_path(str(main.FIXTURES / 'reports.py'))['report']
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'AGENTS.md').write_text('Read original evidence.\n')
            for kind in ('inspection', 'review', 'verification'):
                with self.subTest(kind=kind):
                    result = report({'task': {'kind': kind, 'checklist': []}}, root)
                    self.assertTrue(result['complete'])
                    self.assertEqual(result['findings'], [])
                    self.assertEqual(result['operations'], [])
                    self.assertEqual(result['changes'], [])


@unittest.skipUnless(os.environ.get('CF_REVIEW_ENGINE_COMPONENT') == '1' and
                     os.environ.get('CF_MAIN_CONTROLLER') and os.environ.get('CF_PLAN_ENGINE'),
                     'requires the closed authenticated 1f3 CLI/controller review component tuple')
class InstalledReviewEngine(unittest.TestCase):
    command = description.InstalledDescriptionEngine.command
    stop_controller = description.InstalledDescriptionEngine.stop_controller
    workspace = description.InstalledDescriptionEngine.workspace
    installed = description.InstalledDescriptionEngine.installed
    start_controller = description.InstalledDescriptionEngine.start_controller
    durable_original = description.InstalledDescriptionEngine.durable_original

    def setUp(self):
        description.InstalledDescriptionEngine.setUp(self)
        manifest = json.loads(FIXTURE.read_bytes())
        self.assertEqual(manifest['entries'], ENTRIES)
        self.assertEqual(manifest['description_manifest_sha256'],
                         hashlib.sha256(description.FIXTURE.read_bytes()).hexdigest())

    def dispatch(self, installed, workspace, request_id, deadline):
        request = self.base / (request_id + '.json')
        inputs = {'schema_version': 1, 'kind': 'cf-workflows-admission', 'phase': 'run',
            'request': {'pr': 'https://github.com/fixture/repository/pull/7',
                        'instructions': 'Review the exact PR diff and retain independent verification; change nothing.'},
            'deployment': {'controller': {'run-timeout': '2h'},
                'execution': {'mode': 'container', 'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
                'agents': {'selected': {'provider': admission.CODEX_PROVIDER, 'sandbox': 'read-only'}}},
            'configuration': None}
        if 'options' in ENTRIES[self.entry]:
            inputs['entry_inputs'] = {'options': copy.deepcopy(ENTRIES[self.entry]['options'])}
        request.write_text(json.dumps({'inputs': inputs}))
        remaining = deadline - time.monotonic()
        self.assertGreater(remaining, 0, 'review original caller deadline')
        completed = subprocess.run([self.cli, 'plugin', 'dispatch', '--plugin-root', str(installed),
            '--workspace', str(workspace), '--request-id', request_id, '--request-file', str(request),
            '--caller-end-monotonic-ns', str(int(deadline * 1e9)), self.entry], cwd=workspace,
            env=self.environment, capture_output=True, text=True, timeout=min(45, remaining))
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertNotIn(self.environment['INSTALLED_FIXTURE_TOKEN'], completed.stdout + completed.stderr)
        (self.base / ('latest ' + workspace.name + '.json')).write_text(completed.stdout)
        return json.loads(completed.stdout)

    def original(self, workspace, request_id):
        key = installed_recovery.request_key({'workspace': str(workspace), 'request_id': request_id, 'skill': self.entry})
        retained = Path(self.environment['XDG_STATE_HOME']) / 'cf-workflows/installed-sessions' / key
        saved = json.loads((retained / 'workflows' / (key + '.json')).read_text())
        installed_workflow_state.validate(saved, retained, saved['binding']['scope'])
        self.assertIs(saved['attempted'], True)
        self.assertEqual(saved['binding']['scope']['skill'], self.entry)
        return saved

    def observed(self, workspace, spec, deadline):
        config = json.loads(spec.read_text())
        calls = [json.loads(line) for line in Path(config['log']).read_text().splitlines()]
        executed = [item for item in calls if item['phase'] == 'execute']
        keys = [item['context']['operation_key'] for item in executed]
        self.assertEqual(len(keys), len(set(keys)), 'review helper operation replayed')
        for item in executed:
            self.assertLessEqual(item['caller_deadline']['end_ns'], int(deadline * 1e9))
        operations = Counter(item['input']['operation'] if item['operation'] == 'invoke'
                             else item['operation'] for item in executed)
        [preparation] = [item['input']['payload'] for item in executed
                        if item['operation'] == 'invoke' and item['input']['operation'] == 'prepare']
        self.assertEqual(preparation['controls']['tasks'], ENTRIES[self.entry]['tasks'])
        self.assertEqual(preparation['controls']['finalizers'], [])
        self.assertFalse(any(preparation['controls']['permissions'].values()))
        state = Path(config['state'])
        [ledger] = [path for path in (state / 'runs').glob('*.sqlite') if len(path.stem) == 64]
        with closing(sqlite3.connect(ledger.as_uri() + '?mode=ro', uri=True)) as db:
            claims = list(db.execute('SELECT task,state,agent,report FROM claims ORDER BY task'))
            reports = list(db.execute('SELECT task,kind,agent,report FROM accepted_reports ORDER BY task'))
            self.assertEqual(len(claims), ENTRIES[self.entry]['native_turns'])
            self.assertTrue(all(claim[1] == 'complete' for claim in claims))
            self.assertEqual(len({claim[2] for claim in claims}), len(claims), 'independent occurrence session missing')
            self.assertEqual(len(reports), len(claims))
            self.assertEqual(sum(report[1] == 'verification' for report in reports), 1)
            verifier = next(report[2] for report in reports if report[1] == 'verification')
            self.assertTrue(all(report[2] != verifier for report in reports if report[1] == 'review'))
            self.assertEqual(db.execute('SELECT count(*) FROM report_rejections').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM publication_effects').fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM operations WHERE state!='complete'").fetchone()[0], 0)
        native = [json.loads(line) for line in (workspace / '.git/cf-fixture/native.jsonl').read_text().splitlines()]
        self.assertEqual(sum(item['method'] == 'turn/start' for item in native), ENTRIES[self.entry]['native_turns'])
        self.assertEqual(operations['native_accept'], len(claims))
        self.assertEqual(operations['claim'], len(claims))
        return {'helper_executions': len(executed), 'helper_operations': dict(operations),
                'native_turns': len(claims), 'claims': claims,
                'accepted_reports_sha256': admission.digest(reports),
                'max_helper_end_minus_original_ns': max(item['caller_deadline']['end_ns'] for item in executed) - int(deadline * 1e9)}

    def exercise_review(self, entry, host):
        self.entry = entry
        installed = self.installed(host)
        original_package = snapshot(installed)
        for name in (installed_review.WORKFLOWS[entry], 'workflows/main.yml'):
            self.assertEqual((installed / name).read_bytes(), (dk_pr_fix.INSTALL / name).read_bytes())
        workspace, spec = self.workspace(host, installed)
        before = {name: (workspace / name).read_bytes() for name in ('AGENTS.md', 'agents.yml', 'value.py')}
        controller = self.start_controller(workspace, spec)
        deadline = time.monotonic() + 120
        request_id = entry + '-' + host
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
        if entry == 'dk-code-simplify':
            self.assertFalse(result['clean_review'])
        if entry != 'dk-pr-review':
            self.assertFalse(result['ready'])
        self.assertEqual(result['workflow_result']['outputs'],
                         {key: result[key] for key in ('complete', 'clean_review', 'ready', 'provisional')})
        observed = self.observed(workspace, spec, deadline)
        durable_record, durable_snapshot, root_count = self.durable_original(workspace, root)
        original_deadline = durable_snapshot['caller_deadline']
        self.assertLessEqual(original_deadline['end_ns'], int(deadline * 1e9))
        self.assertEqual(durable_record['status'], 'succeeded')
        self.assertEqual(self.dispatch(installed, workspace, request_id, deadline), result)
        self.stop_controller(workspace, controller)
        state = Path(self.environment['XDG_STATE_HOME'])
        backup = self.base / 'review backup'
        recovery.backup(state, backup)
        shutil.rmtree(state)
        recovery.restore(backup, state)
        controller = self.start_controller(workspace, spec)
        restored_record, restored_snapshot, restored_count = self.durable_original(workspace, root)
        self.assertEqual(restored_count, root_count)
        observation_end = description.completed_observation_end(restored_record, restored_snapshot,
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
        evidence = {'host': host, 'skill': entry, 'root': root, 'outputs': result['workflow_result']['outputs'],
            'engine_commit': description.COMMIT, 'engine_source_fingerprint': description.FINGERPRINT,
            'engine_sha256': hashlib.sha256(Path(self.cli).read_bytes()).hexdigest(),
            'controller_sha256': hashlib.sha256(self.controller.read_bytes()).hexdigest(),
            'package_snapshot_sha256': admission.digest(original_package), 'original_end_ns': int(deadline * 1e9),
            'durable_original_deadline': original_deadline, 'completed_observation_end_ns': int(observation_end * 1e9),
            'run_count_before_restore': root_count, 'run_count_after_observation': after_count,
            'startup': self.startup, **observed, 'cleanup': 'owned_controller_stopped',
            'release_qualification': False, 'boundaries': 'scripted provider, GitHub and local helper/container boundary'}
        (self.base / (entry + ' qualification ' + host + '.json')).write_text(json.dumps(evidence, indent=2))
        print('review_component_evidence ' + json.dumps(evidence, sort_keys=True), flush=True)

    def test_codex_incoming_review_original_native_verifier_and_restore(self):
        self.exercise_review('dk-pr-review', 'codex')

    def test_claude_incoming_review_original_native_verifier_and_restore(self):
        self.exercise_review('dk-pr-review', 'claude')

    def test_codex_simplification_original_native_verifier_and_restore(self):
        self.exercise_review('dk-code-simplify', 'codex')

    def test_claude_simplification_original_native_verifier_and_restore(self):
        self.exercise_review('dk-code-simplify', 'claude')

    def test_codex_selected_reviewers_original_native_verifier_and_restore(self):
        self.exercise_review('dk-pr-reviewers-run', 'codex')

    def test_claude_selected_reviewers_original_native_verifier_and_restore(self):
        self.exercise_review('dk-pr-reviewers-run', 'claude')
