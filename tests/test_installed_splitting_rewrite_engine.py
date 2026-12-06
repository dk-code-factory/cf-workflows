"""Original local rewrite and reassessment through real installed native handles.

Provider, GitHub and local helper/container boundaries are scripted. Only the
explicit local rewrite grant permits Git changes; remote effects are refused.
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
import sys
import time
import unittest
from unittest.mock import patch

from cf_workflows import admission, recovery
from tests import test_installed_main_engine as main
from tests import test_installed_decisions_engine as decisions
from tests.test_installed_decisions_engine import InstalledDecisionsEngine
from tests.test_installed_splitting_engine import InstalledSplittingEngine
from tests.test_installed_dispatch_engine import snapshot

INSTRUCTION = 'Reorder my independent commits locally, preserving final tree and author identities. Do not push.'
GRANT = {'request_id': 'original-local-rewrite', 'instruction': INSTRUCTION, 'source': 'fixture-user:original'}
REPORT = '''
base_report = report
def report(assignment, workspace):
    ctx = assignment['splitting']
    assert ctx['entry'] == 'dk-commit-split' and ctx['writes'] is False and ctx['publication'] is False
    assert ctx['skills'] == [] and len(ctx['context']['commits']) == 2
    assert set(ctx['context']['changes']) == {'value.py','notes.md'}
    assert all(item['owned'] for item in ctx['context']['commits'])
    records = ctx['context']['commits']
    result = {'outcome':'no_change','assessments':[{'commit':item['sha'],
        'reason':'Independent file changes; all original commits assessed.'} for item in records],
        'series':[], 'summary':'Commit boundaries hold after the original local rewrite.', 'questions':[]}
    if ctx['context']['pass'] == 1:
        assert records[0]['paths'] == ['value.py'] and records[1]['paths'] == ['notes.md']
        result.update(outcome='reorganize', summary='Put the independent notes change first.',series=[
            {'message':item['message'], 'units':[{'commit':item['sha'],'paths':item['paths']}],
             'reason':'Preserve this independent logical change and its author.'} for item in reversed(records)])
    else:
        assert ctx['context']['pass'] == 2
        assert records[0]['paths'] == ['notes.md'] and records[1]['paths'] == ['value.py']
    output = base_report(assignment, workspace)
    output['deliverables'] = json.dumps({'split':result})
    return output
'''

@unittest.skipUnless(os.environ.get('CF_MAIN_CONTROLLER') and os.environ.get('CF_PLAN_ENGINE'),
                     'set CF_MAIN_CONTROLLER and CF_PLAN_ENGINE to the source-bound fixture build')
class InstalledSplittingRewriteEngine(InstalledDecisionsEngine):
    public_skill = 'dk-commit-split'
    instruction = INSTRUCTION
    local_grant = GRANT
    test_codex_original_decisions_native_result_and_restore = None
    test_claude_original_decisions_native_result_and_restore = None
    git = InstalledSplittingEngine.git

    def setUp(self):
        if os.environ.get('CF_SUPPORT_ENGINE_TUPLE') != 'engine404398-v1':
            return super().setUp()
        # An explicit source component tuple; canonical package pin and all
        # previous component choices remain unchanged. The parent verifies
        # actual CLI, compiler/controller bytes, trusted receipt and overlay.
        joined = ('1f3c991604866064df7b1d4b0d818578b365bd68',
                  '78e0f89f0515b92ce1817b7c31ffc909c9fbac1643f2fe801f5452c55e5103d9')
        with patch.dict(os.environ, {'CF_SUPPORT_ENGINE_TUPLE': 'engine393-v1'}), \
                patch.object(decisions, 'ENGINE393', joined):
            super().setUp()
        self.component_tuple = 'engine404398-v1'

    def workspace(self, host, installed):
        workspace, spec = main.InstalledMainEngine.workspace(self, host, installed)
        (workspace / 'notes.md').write_text('Independent notes.\n')
        self.git(workspace, 'add', 'notes.md')
        self.git(workspace, 'commit', '-qm', 'Add independent notes')
        config = json.loads(spec.read_text())
        config['head'] = config['evidence']['metadata']['head']['sha'] = self.git(workspace, 'rev-parse', 'HEAD')
        spec.write_text(json.dumps(config))
        reports = workspace / '.git/cf-fixture/reports.py'
        reports.write_text(reports.read_text() + '\n' + REPORT)
        return workspace, spec

    def entry_inputs(self):
        return {'rewrite': self.local_grant, 'validation_commands': [[sys.executable, '-I', '-c',
            'import os; assert \"GH_TOKEN\" not in os.environ; assert os.path.exists(\"value.py\")']]}

    def dispatch(self, installed, workspace, request_id, *, deadline=None):
        request = self.base / (request_id + '.json')
        request.write_text(json.dumps({'inputs': {'schema_version': 1, 'kind': 'cf-workflows-admission',
            'phase': 'run', 'request': {'pr': 'https://github.com/fixture/repository/pull/7',
                'instructions': self.instruction}, 'entry_inputs': self.entry_inputs(),
            'deployment': {'controller': {'run-timeout': '2h'},
                'execution': {'mode': 'container', 'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
                'agents': {'selected': {'provider': admission.CODEX_PROVIDER, 'sandbox': 'workspace-write'}}},
            'configuration': None}}))
        remaining = deadline - time.monotonic() if deadline is not None else 60
        self.assertGreater(remaining, 0, 'rewrite root exceeded its original component deadline')
        argv = [self.cli, 'plugin', 'dispatch', '--plugin-root', str(installed), '--workspace', str(workspace),
            '--request-id', request_id, '--request-file', str(request)]
        if deadline is not None:
            argv.extend(['--caller-end-monotonic-ns', str(int(deadline * 1e9))])
        completed = subprocess.run([*argv, self.public_skill], cwd=workspace, env=self.environment,
            capture_output=True, text=True, timeout=min(60, remaining))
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
        [prepared] = [call['input']['payload'] for call in executed
                     if call['operation'] == 'invoke' and call['input']['operation'] == 'prepare']
        self.assertFalse(any(prepared['controls']['permissions'].values()))
        self.assertEqual(prepared['controls']['settings']['splitting'][self.public_skill]['rewrite'], self.local_grant)
        state = Path(config['state'])
        [ledger] = [path for path in (state / 'runs').glob('*.sqlite') if len(path.stem) == 64]
        with closing(sqlite3.connect(ledger.as_uri() + '?mode=ro', uri=True)) as db:
            claims = list(db.execute('SELECT id,task,state,agent,report,assignment FROM claims ORDER BY rowid'))
            self.assertEqual(len(claims), 2)
            self.assertTrue(all(row[2] == 'complete' for row in claims))
            self.assertEqual(len({row[3] for row in claims}), 2, 'reassessment needs its own native handle')
            self.assertEqual(db.execute('SELECT count(*) FROM local_commits').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM report_rejections').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM publication_effects').fetchone()[0], 0)
        reports = [json.loads((state / row[4]).read_text())['report']['deliverables']['split'] for row in claims]
        assignments = [json.loads((state / row[5]).read_text())['splitting'] for row in claims]
        self.assertEqual([ctx['context']['pass'] for ctx in assignments], [1, 2])
        self.assertEqual([report['outcome'] for report in reports], ['reorganize', 'no_change'])
        self.assertNotEqual([row['commit'] for row in reports[0]['assessments']],
                            [row['commit'] for row in reports[1]['assessments']])
        native = [json.loads(line) for line in (workspace / '.git/cf-fixture/native.jsonl').read_text().splitlines()]
        self.assertEqual(sum(frame['method'] == 'turn/start' for frame in native), 2)
        self.assertEqual(operations['native_accept'], 2)
        self.assertEqual(operations['claim'], 2)
        self.assertEqual(operations['split_validate'], 2)
        self.assertEqual(operations['split_apply'], 1)
        return {'helper_executions': len(executed), 'helper_operations': dict(operations),
                'claims': claims, 'accepted_reports': reports, 'native_turns': 2}

    def exercise_rewrite(self, host):
        installed = self.installed(host)
        original = snapshot(installed)
        workspace, spec = self.workspace(host, installed)
        config = json.loads(spec.read_text())
        target = config['evidence']['metadata']['base']['sha']
        old_head = self.git(workspace, 'rev-parse', 'HEAD')
        old_tree = self.git(workspace, 'rev-parse', 'HEAD^{tree}')
        old_authors = sorted(self.git(workspace, 'log', '--format=%s%x00%an <%ae> %ad', '--date=raw', target + '..HEAD').splitlines())
        controller = self.start_controller(workspace, spec)
        request_id = 'original-rewrite-' + host
        started = time.monotonic()
        deadline = started + 240
        result = self.completed(installed, workspace, request_id, deadline=deadline)
        completion_elapsed = time.monotonic() - started
        observed = self.observations(workspace, spec)
        new_head = self.git(workspace, 'rev-parse', 'HEAD')
        self.assertNotEqual(new_head, old_head)
        self.assertEqual(self.git(workspace, 'rev-parse', 'HEAD^{tree}'), old_tree)
        self.assertEqual(sorted(self.git(workspace, 'log', '--format=%s%x00%an <%ae> %ad', '--date=raw', target + '..HEAD').splitlines()), old_authors)
        self.assertEqual(self.git(workspace, 'log', '--reverse', '--format=%s', target + '..HEAD'),
                         'Add independent notes\nSet fixture value to 2')
        refs = self.git(workspace, 'for-each-ref', '--format=%(objectname) %(refname)')
        self.assertIn(old_head, refs, 'original revision needs its recovery ref')
        self.assertEqual(self.git(workspace, 'status', '--porcelain'), '')
        self.stop_controller(workspace, controller)
        state_home = Path(self.environment['XDG_STATE_HOME'])
        backup = self.base / 'rewrite backup'
        recovery.backup(state_home, backup)
        shutil.rmtree(state_home)
        recovery.restore(backup, state_home)
        controller = self.start_controller(workspace, spec)
        self.assertEqual(self.dispatch(installed, workspace, request_id), result)
        self.assertEqual(self.observations(workspace, spec), observed)
        self.assertEqual(self.git(workspace, 'rev-parse', 'HEAD'), new_head)
        self.assertEqual(self.git(workspace, 'for-each-ref', '--format=%(objectname) %(refname)'), refs)
        self.assertEqual(snapshot(installed), original)
        self.assertFalse(self.forbidden.exists())
        self.stop_controller(workspace, controller)
        evidence = {'host': host, 'skill': self.public_skill, 'root': result['run_id'],
            'component_tuple': self.component_tuple, 'original_root_bound_seconds': 240,
            'original_end_monotonic_ns': int(deadline * 1e9), 'completion_elapsed_seconds': completion_elapsed,
            'engine_sha256': hashlib.sha256(Path(self.cli).read_bytes()).hexdigest(),
            'controller_sha256': hashlib.sha256(self.controller.read_bytes()).hexdigest(),
            'original_head': old_head, 'rewritten_head': new_head, 'preserved_tree': old_tree,
            'outputs': result['workflow_result']['outputs'], **observed,
            'cleanup': 'owned_controller_stopped', 'release_qualification': False,
            'boundaries': 'scripted provider, GitHub and local helper/container boundary'}
        (self.base / ('rewrite qualification ' + host + '.json')).write_text(json.dumps(evidence, indent=2))
        print('splitting_rewrite_evidence ' + json.dumps(evidence, sort_keys=True))

    def test_codex_native_rewrite_reassesses_preserved_tree_and_restores_original_handles(self):
        self.exercise_rewrite('codex')

    def test_claude_native_rewrite_reassesses_preserved_tree_and_restores_original_handles(self):
        self.exercise_rewrite('claude')
