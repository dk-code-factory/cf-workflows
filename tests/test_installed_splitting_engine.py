"""Original splitting entry assessments through genuine helper/native lifecycle.

The reviewed source-bound controller runs actual installed helpers, native
claims and results. Provider, GitHub and local helper/container boundaries are
scripted. No rewriting or publication is authorized by these default cases.
"""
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
from unittest.mock import patch

from cf_workflows import admission, dk_pr_fix, recovery, splitting
from tests import test_installed_decisions_engine as decisions
from tests import test_installed_main_engine as main
from tests.test_installed_dispatch_engine import snapshot


INSTRUCTION = 'Assess every original commit and changed path without rewriting or publication.'
REPORT = '''
base_report = report
def report(assignment, workspace):
    assert assignment['task']['writes'] is False
    ctx = assignment['splitting']
    assert ctx['writes'] is False and ctx['publication'] is False and ctx['skills'] == []
    assert len(ctx['context']['commits']) == 1 and ctx['context']['changes'] == ['value.py']
    assert all(item['owned'] for item in ctx['context']['commits'])
    if ctx['entry'] == 'dk-commit-split':
        assert assignment['task']['skill'] == 'inspect-commits'
        result = {'outcome':'no_change','assessments':[{'commit':item['sha'],
            'reason':'One original logical change; its final tree is preserved.'}
            for item in ctx['context']['commits']], 'series':[],
            'summary':'The original commit boundary holds.', 'questions':[]}
    else:
        assert ctx['entry'] == 'dk-pr-split' and assignment['task']['skill'] == 'assess-scope'
        result = {'outcome':'keep','assessments':[{'path':path,'scope':'core',
            'reason':'The changed path implements the one original PR change.'}
            for path in ctx['context']['changes']], 'splits':[], 'source_message':None,
            'summary':'The original PR scope holds.', 'questions':[]}
    output = base_report(assignment, workspace)
    output['deliverables'] = json.dumps({'split':result})
    return output
'''


@unittest.skipUnless(os.environ.get('CF_MAIN_CONTROLLER') and os.environ.get('CF_PLAN_ENGINE'),
                     'set CF_MAIN_CONTROLLER and CF_PLAN_ENGINE to the source-bound fixture build')
class InstalledSplittingEngine(decisions.InstalledDecisionsEngine):
    public_skill = 'dk-commit-split'
    test_codex_original_decisions_native_result_and_restore = None
    test_claude_original_decisions_native_result_and_restore = None

    def git(self, workspace, *arguments):
        completed = subprocess.run(['git', '-c', 'core.hooksPath=' + os.devnull, *arguments],
            cwd=workspace, env=self.environment, capture_output=True, text=True, timeout=15)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stdout.strip()

    def workspace(self, host, installed):
        workspace, spec = main.InstalledMainEngine.workspace(self, host, installed)
        reports = workspace / '.git/cf-fixture/reports.py'
        reports.write_text(reports.read_text() + '\n' + REPORT)
        return workspace, spec

    def dispatch(self, installed, workspace, request_id, *, deadline=None):
        # Change the fixture ask only; the original public admission envelope,
        # original reservation and exact engine/public graph remain untouched.
        with patch.object(decisions, 'INSTRUCTION', INSTRUCTION):
            return super().dispatch(installed, workspace, request_id, deadline=deadline)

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
        adapter = splitting.ENTRIES[self.public_skill]['adapter']
        self.assertEqual(preparation['controls']['tasks'], [adapter, {'stage': 'publication'}])
        self.assertEqual(preparation['controls']['finalizers'], [])
        self.assertEqual(preparation['controls']['reviewers'], [])
        self.assertEqual(preparation['controls']['settings'], {})
        self.assertFalse(any(preparation['controls']['permissions'].values()))
        state = Path(config['state'])
        ledgers = [path for path in (state / 'runs').glob('*.sqlite') if len(path.stem) == 64]
        self.assertEqual(len(ledgers), 1)
        with closing(sqlite3.connect(ledgers[0].as_uri() + '?mode=ro', uri=True)) as db:
            claims = list(db.execute('SELECT id,task,state,agent,report,assignment FROM claims'))
            self.assertEqual(len(claims), 1)
            self.assertEqual(claims[0][2], 'complete')
            self.assertEqual(db.execute('SELECT count(*) FROM local_commits').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM report_rejections').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM publication_effects').fetchone()[0], 0)
        assignment = json.loads((state / claims[0][5]).read_text())
        report = json.loads((state / claims[0][4]).read_text())['report']['deliverables']['split']
        self.assertEqual(set(assignment['splitting']['evidence']['owners']), {'fixture@example.invalid'})
        self.assertEqual(assignment['splitting']['evidence']['tree'], self.git(workspace, 'rev-parse', 'HEAD^{tree}'))
        if self.public_skill == 'dk-commit-split':
            self.assertEqual(report['outcome'], 'no_change')
            self.assertEqual([item['commit'] for item in report['assessments']], [config['head']])
        else:
            self.assertEqual(report['outcome'], 'keep')
            self.assertEqual([item['path'] for item in report['assessments']], ['value.py'])
        native = [json.loads(line) for line in (workspace / '.git/cf-fixture/native.jsonl').read_text().splitlines()]
        self.assertEqual(sum(frame['method'] == 'turn/start' for frame in native), 1)
        self.assertEqual(operations['native_accept'], 1)
        self.assertEqual(operations['claim'], 1)
        return {'helper_executions': len(executed), 'helper_operations': dict(operations),
                'native_turns': 1, 'claims': claims, 'accepted_assessment': report,
                'original_owners': assignment['splitting']['evidence']['owners']}

    def exercise_splitting(self, host):
        installed = self.installed(host)
        original = snapshot(installed)
        for name in (splitting.ENTRY_WORKFLOWS[self.public_skill], 'workflows/main.yml', 'workflows/splitting.yml'):
            self.assertEqual((installed / name).read_bytes(), (dk_pr_fix.INSTALL / name).read_bytes())
        workspace, spec = self.workspace(host, installed)
        original_head = self.git(workspace, 'rev-parse', 'HEAD')
        original_tree = self.git(workspace, 'rev-parse', 'HEAD^{tree}')
        original_history = self.git(workspace, 'log', '--format=%H %an <%ae> %ad', '--date=raw')
        controller = self.start_controller(workspace, spec)
        request_id = 'splitting-' + host
        result = self.completed(installed, workspace, request_id, deadline=time.monotonic() + 120)
        observed = self.observations(workspace, spec)
        self.assertEqual(self.dispatch(installed, workspace, request_id), result)
        self.stop_controller(workspace, controller)
        state_home = Path(self.environment['XDG_STATE_HOME'])
        backup = self.base / 'splitting backup'
        recovery.backup(state_home, backup)
        shutil.rmtree(state_home)
        recovery.restore(backup, state_home)
        controller = self.start_controller(workspace, spec)
        self.assertEqual(self.dispatch(installed, workspace, request_id), result)
        self.assertEqual(self.observations(workspace, spec), observed)
        self.assertEqual(self.git(workspace, 'rev-parse', 'HEAD'), original_head)
        self.assertEqual(self.git(workspace, 'rev-parse', 'HEAD^{tree}'), original_tree)
        self.assertEqual(self.git(workspace, 'log', '--format=%H %an <%ae> %ad', '--date=raw'), original_history)
        self.assertEqual(self.git(workspace, 'status', '--porcelain'), '')
        self.assertEqual(snapshot(installed), original)
        self.assertFalse(self.forbidden.exists())
        self.stop_controller(workspace, controller)
        evidence = {'host': host, 'skill': self.public_skill, 'root': result['run_id'],
            'component_tuple': self.component_tuple, 'outputs': result['workflow_result']['outputs'],
            'engine_sha256': hashlib.sha256(Path(self.cli).read_bytes()).hexdigest(),
            'controller_sha256': hashlib.sha256(self.controller.read_bytes()).hexdigest(),
            'package_snapshot_sha256': admission.digest(original), **observed,
            'original_head': original_head, 'original_tree': original_tree,
            'cleanup': 'owned_controller_stopped', 'release_qualification': False,
            'boundaries': 'scripted provider, GitHub and local helper/container boundary'}
        (self.base / ('splitting qualification ' + host + '.json')).write_text(json.dumps(evidence, indent=2))
        print('splitting_component_evidence ' + json.dumps(evidence, sort_keys=True))

    def test_commit_codex_native_assessment_original_history_and_restore(self):
        self.exercise_splitting('codex')

    def test_commit_claude_native_assessment_original_history_and_restore(self):
        self.exercise_splitting('claude')

    def test_pr_codex_native_assessment_original_scope_and_restore(self):
        self.public_skill = 'dk-pr-split'
        self.exercise_splitting('codex')

    def test_pr_claude_native_assessment_original_scope_and_restore(self):
        self.public_skill = 'dk-pr-split'
        self.exercise_splitting('claude')
