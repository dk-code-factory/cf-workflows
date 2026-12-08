"""Tests that require the real agent-workflow engine."""
from test_installed_prose_engine import *
from collections import Counter
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import time
import unittest
from cf_workflows import admission, dk_pr_fix, prose, recovery
from tests import test_installed_decisions_engine_runtime as decisions
from tests import test_installed_main_engine_runtime as main
from tests.test_installed_dispatch_engine_runtime import snapshot
import test_installed_prose_engine as _offline

@unittest.skipUnless(os.environ.get('CF_MAIN_CONTROLLER') and os.environ.get('CF_PLAN_ENGINE'),
                     'set CF_MAIN_CONTROLLER and CF_PLAN_ENGINE to the source-bound fixture build')
class InstalledProseEngine(decisions.InstalledDecisionsEngine):
    public_skill = 'dk-plain-english'
    test_codex_original_decisions_native_result_and_restore = None
    test_claude_original_decisions_native_result_and_restore = None

    def git(self, workspace, *arguments):
        completed = subprocess.run(['git', '-c', 'core.hooksPath=' + os.devnull, *arguments],
            cwd=workspace, env=self.environment, capture_output=True, text=True, timeout=15)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stdout.strip()

    def workspace(self, host, installed):
        workspace, spec = main.InstalledMainEngine.workspace(self, host, installed)
        (workspace / 'guide.md').write_text(BEFORE)
        self.git(workspace, 'add', 'guide.md')
        self.git(workspace, 'commit', '-qm', 'Add setup guidance')
        head = self.git(workspace, 'rev-parse', 'HEAD')
        metadata = json.loads(spec.read_text())
        metadata['head'] = metadata['evidence']['metadata']['head']['sha'] = head
        spec.write_text(json.dumps(metadata))
        reports = workspace / '.git/cf-fixture/reports.py'
        reports.write_text(reports.read_text() + '\nBEFORE = ' + repr(BEFORE) + '\nAFTER = ' + repr(AFTER) + '\n' + REPORT)
        return workspace, spec

    def dispatch(self, installed, workspace, request_id, *, deadline=None):
        request = self.base / (request_id + '.json')
        request.write_text(json.dumps({'inputs': {'schema_version': 1, 'kind': 'cf-workflows-admission',
            'phase': 'run', 'request': {'pr': 'https://github.com/fixture/repository/pull/7',
                'instructions': 'Clarify only changed prose while preserving requirements and commands.'},
            'deployment': {'controller': {'run-timeout': '2h'},
                'execution': {'mode': 'container', 'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
                'agents': {'selected': {'provider': admission.CODEX_PROVIDER, 'sandbox': 'workspace-write'}}},
            'configuration': None}}))
        remaining = deadline - time.monotonic() if deadline is not None else 60
        self.assertGreater(remaining, 0, 'prose root exceeded its original component deadline')
        completed = subprocess.run([self.cli, 'plugin', 'dispatch', '--plugin-root', str(installed),
            '--workspace', str(workspace), '--request-id', request_id, '--request-file', str(request), self.public_skill],
            cwd=workspace, env=self.environment, capture_output=True, text=True, timeout=min(60, remaining))
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertNotIn(self.environment['INSTALLED_FIXTURE_TOKEN'], completed.stdout + completed.stderr)
        (self.base / ('latest ' + workspace.name + '.json')).write_text(completed.stdout)
        return json.loads(completed.stdout)

    def observations(self, workspace, spec):
        config = json.loads(spec.read_text())
        calls = [json.loads(line) for line in Path(config['log']).read_text().splitlines()]
        executed = [call for call in calls if call['phase'] == 'execute']
        keys = [call['context']['operation_key'] for call in executed]
        self.assertEqual(len(keys), len(set(keys)), 'helper execution replayed')
        operations = Counter(call['input']['operation'] if call['operation'] == 'invoke'
                             else call['operation'] for call in executed)
        [preparation] = [call['input']['payload'] for call in executed
                        if call['operation'] == 'invoke' and call['input']['operation'] == 'prepare']
        self.assertEqual(preparation['controls']['tasks'], [])
        self.assertEqual(preparation['controls']['reviewers'], [])
        self.assertEqual(preparation['controls']['finalizers'], [prose.ENTRIES[self.public_skill]['adapter']])
        self.assertFalse(any(preparation['controls']['permissions'].values()))
        state = Path(config['state'])
        ledgers = [path for path in (state / 'runs').glob('*.sqlite') if len(path.stem) == 64]
        self.assertEqual(len(ledgers), 1)
        with closing(sqlite3.connect(ledgers[0].as_uri() + '?mode=ro', uri=True)) as db:
            claims = list(db.execute('SELECT id,task,state,agent,report FROM claims'))
            self.assertEqual(len(claims), 1)
            self.assertEqual(claims[0][2], 'complete')
            [commit] = db.execute('SELECT state,head FROM local_commits').fetchall()
            self.assertEqual(commit[0], 'completed')
            self.assertEqual(commit[1], self.git(workspace, 'rev-parse', 'HEAD'))
            self.assertEqual(db.execute('SELECT count(*) FROM report_rejections').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM publication_effects').fetchone()[0], 0)
        native = [json.loads(line) for line in (workspace / '.git/cf-fixture/native.jsonl').read_text().splitlines()]
        self.assertEqual(sum(frame['method'] == 'turn/start' for frame in native), 1)
        self.assertEqual(operations['native_accept'], 1)
        self.assertEqual((workspace / 'guide.md').read_text(), AFTER)
        self.assertEqual(self.git(workspace, 'log', '-1', '--format=%s'), 'Clarify the setup guide')
        self.assertEqual(self.git(workspace, 'show', '--format=', '--name-only', 'HEAD'), 'guide.md')
        self.assertEqual(self.git(workspace, 'status', '--porcelain'), '')
        return {'helper_executions': len(executed), 'helper_operations': dict(operations),
                'native_turns': 1, 'claims': claims, 'local_commit': commit[1]}

    def exercise_prose(self, host):
        installed = self.installed(host)
        original = snapshot(installed)
        for name in (prose.WORKFLOWS[self.public_skill], 'workflows/main.yml'):
            self.assertEqual((installed / name).read_bytes(), (dk_pr_fix.INSTALL / name).read_bytes())
        workspace, spec = self.workspace(host, installed)
        original_head = self.git(workspace, 'rev-parse', 'HEAD')
        original_code = (workspace / 'value.py').read_bytes()
        controller = self.start_controller(workspace, spec)
        request_id = 'prose-' + host
        result = self.completed(installed, workspace, request_id, deadline=time.monotonic() + 120)
        observed = self.observations(workspace, spec)
        self.assertNotEqual(observed['local_commit'], original_head)
        self.assertEqual(self.git(workspace, 'rev-list', '--count', original_head + '..HEAD'), '1')
        self.assertEqual(self.dispatch(installed, workspace, request_id), result)
        self.stop_controller(workspace, controller)
        state_home = Path(self.environment['XDG_STATE_HOME'])
        backup = self.base / 'prose backup'
        recovery.backup(state_home, backup)
        shutil.rmtree(state_home)
        recovery.restore(backup, state_home)
        controller = self.start_controller(workspace, spec)
        self.assertEqual(self.dispatch(installed, workspace, request_id), result)
        self.assertEqual(self.observations(workspace, spec), observed)
        self.assertEqual((workspace / 'value.py').read_bytes(), original_code)
        self.assertEqual(snapshot(installed), original)
        self.assertFalse(self.forbidden.exists())
        self.stop_controller(workspace, controller)
        evidence = {'host': host, 'skill': self.public_skill, 'root': result['run_id'],
            'component_tuple': self.component_tuple, 'outputs': result['workflow_result']['outputs'],
            'engine_sha256': hashlib.sha256(Path(self.cli).read_bytes()).hexdigest(),
            'controller_sha256': hashlib.sha256(self.controller.read_bytes()).hexdigest(),
            'package_snapshot_sha256': admission.digest(original), **observed,
            'cleanup': 'owned_controller_stopped', 'release_qualification': False,
            'boundaries': 'scripted provider, GitHub and local helper/container boundary'}
        (self.base / ('prose qualification ' + host + '.json')).write_text(json.dumps(evidence, indent=2))
        print('prose_component_evidence ' + json.dumps(evidence, sort_keys=True))

    def test_plain_english_codex_native_edit_commit_and_restore(self):
        self.exercise_prose('codex')

    def test_plain_english_claude_native_edit_commit_and_restore(self):
        self.exercise_prose('claude')

    def test_ste_codex_native_edit_commit_and_restore(self):
        self.public_skill = 'dk-asd-ste100'
        self.exercise_prose('codex')

    def test_ste_claude_native_edit_commit_and_restore(self):
        self.public_skill = 'dk-asd-ste100'
        self.exercise_prose('claude')
