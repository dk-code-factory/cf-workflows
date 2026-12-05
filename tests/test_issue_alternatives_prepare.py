"""Compiler-only issue preparation; genuine Git, retained protocol and local Ledger."""
import copy
import json
from pathlib import Path
from unittest.mock import patch

from test_dk_pr_review_findings import Fixture, git
from test_dk_pr_review import PR_URL, adapters
import action
import git_fixture
from prfix import app, preparation
from prfix import prepare as compiler
from prfix.core import Ledger, digest, read_artifact, ledger_path, state_directory
from cf_workflows import admission


class IssueCompiler(Fixture):
    def request(self, **changes):
        return {'repository': 'github.com/owner/repo', 'instructions': 'Compare the complete issue.\n', **changes}

    def controls(self):
        return {'entry': 'dk-issue-alternatives', 'mode': 'review', 'tasks': ['issue-alternatives'],
            'finalizers': [], 'reviewers': [], 'permissions': {}, 'accounts': [], 'turns': 8,
            'adapters': {'issue-alternatives': dict(admission.BUNDLED_ADAPTERS['issue-alternatives'])},
            'settings': {'alternatives': {'requirements': [{'source': 'issue:27', 'text': 'Keep every constraint.'}]}},
            'resources': ['code.py']}

    def call(self, snapshot, controls=None, *, operation='prepare_issue', key='compile', execution='exec-issue', phase='execute', checkpoint=None):
        request = {'protocol': 'action-v1', 'phase': phase,
            'input': {'operation': operation, 'payload': {'snapshot': snapshot, 'controls': controls or self.controls()}},
            'context': {'operation_key': key, 'execution_fingerprint': execution}}
        if checkpoint is not None:
            request['checkpoint'] = checkpoint
        with patch.object(action, 'GitHub', side_effect=AssertionError('PR provider forbidden')):
            return action.handle('invoke', request, self.root)

    def snapshot(self, value):
        staged = git_fixture.stage_request(self, value)
        return preparation.handle('issue_alternatives_snapshot_request', {
            'phase': 'execute', 'input': {'request': staged},
            'context': {'operation_key': 'snapshot-' + digest(value), 'execution_fingerprint': 'exec-issue'}},
            self.root, None)['result']['output']['snapshot']

    def test_genuine_retained_issue_compiles_locally_and_replay_checks_current_source(self):
        snapshot = self.snapshot(self.request())
        opened = []
        original = compiler.Ledger
        def observe(root, logical_run, pr=None, **kw):
            opened.append({'logical_run': logical_run, 'pr': pr})
            return original(root, logical_run, pr, **kw)
        try:
            with patch.object(compiler, 'Ledger', side_effect=observe):
                result = self.call(snapshot)['result']
        except ValueError as error:
            print('ISSUE_COMPILER_CAUSAL ' + json.dumps({'type': type(error).__name__, 'message': str(error), 'opened': opened}), flush=True)
            raise
        plan = app.load_plan(self.root, result['output']['plan'])
        self.assertEqual(plan['kind'], 'issue-alternatives')
        self.assertIsNone(plan['pr'])
        self.assertEqual(plan['repository'], self.request()['repository'])
        self.assertEqual(plan['issue_request'], self.request())
        capture = plan['snapshot']
        self.assertEqual(capture['target'], git(self.root, 'rev-parse', 'HEAD'))
        self.assertEqual(capture['target_tree'], git(self.root, 'rev-parse', 'HEAD^{tree}'))
        self.assertEqual(capture['pins']['changed'], [])
        self.assertIsNone(capture['pins']['pr'])
        self.assertIn('git:code.py', capture['pins']['readable'])
        self.assertEqual(capture['guidance']['AGENTS.md']['text'], (self.root / 'AGENTS.md').read_text())
        self.assertEqual(plan['tasks'][0]['alternatives']['requirements'], self.controls()['settings']['alternatives']['requirements'])
        self.assertEqual([s['kind'] for s in plan['stages']], ['alternatives'])
        self.assertEqual(opened, [{'logical_run': plan['logical_run'], 'pr': None}])
        with Ledger(self.root, plan['logical_run'], None, read_only=True) as ledger:
            self.assertEqual(ledger.db.execute('SELECT count(*) FROM groups').fetchone()[0], 0)
        for phase in ['reconcile', 'validate_checkpoint']:
            observed = self.call(snapshot, phase=phase, checkpoint={'result': result})
            self.assertTrue(observed.get('valid', observed.get('outcome') == 'completed'))
        from prfix import core, issue_alternatives
        original_ledger = core.Ledger
        readonly = []
        def readonly_ledger(*args, **kwargs):
            self.assertIs(kwargs.get('read_only'), True, 'missing original owner reached writable Ledger')
            readonly.append(True)
            return original_ledger(*args, **kwargs)
        with patch.object(action, 'Ledger', side_effect=AssertionError('generic PR Ledger forbidden')), \
                patch.object(core, 'Ledger', side_effect=readonly_ledger), \
                patch.object(issue_alternatives, '_scratch', side_effect=AssertionError('missing original owner reached scratch')):
            for phase in ['bindings', 'execute', 'reconcile', 'validate_checkpoint']:
                with self.subTest(phase=phase), self.assertRaisesRegex(ValueError, 'runtime component evidence unavailable'):
                    action.handle('invoke', {'protocol': 'action-v1', 'phase': phase,
                        'input': {'operation': 'alternatives_next', 'payload': {'plan': result['output']['plan']}},
                        'context': {'operation_key': 'next', 'execution_fingerprint': 'exec-issue'}}, self.root)
        self.assertEqual(len(readonly), 8)
        (self.root / 'AGENTS.md').write_text('Changed guidance.\n')
        for phase in ['execute', 'reconcile', 'validate_checkpoint']:
            with self.subTest(drift=phase), self.assertRaisesRegex(ValueError, 'local issue capture changed'):
                self.call(snapshot, phase=phase, checkpoint={'result': result})
        print('ISSUE_COMPILER_CAUSAL ' + json.dumps({'kind': plan['kind'], 'pr': plan['pr'], 'opened': opened,
            'target': capture['target'], 'scope': 'compiler-only; no native/public dispatch'}), flush=True)

    def test_closed_controls_and_subject_refuse_before_ledger(self):
        from prfix import issue_alternatives as issue
        request = self.request(); controls = self.controls()
        cases = []
        for key, value in [('entry', 'dk-pr-alternatives'), ('mode', 'fix'), ('finalizers', ['issue-alternatives']),
                ('reviewers', ['review']), ('permissions', {'merge': True}), ('tasks', ['issue-alternatives', 'issue-alternatives']),
                ('assignment_contract', 'cf-initial-assignment-v1'), ('prompts', [{'id': 'x'}]),
                ('policy', {'requirements': ['changed']})]:
            cases.append({**controls, key: value})
        cases.append({**controls, 'settings': {'alternatives': {'requirements': controls['settings']['alternatives']['requirements'], 'route': 'branch'}}})
        with patch.object(compiler, 'Ledger', side_effect=AssertionError('Ledger opened before validation')):
            for number, bad in enumerate(cases):
                with self.subTest(control=number), self.assertRaises(ValueError):
                    self.call(self.snapshot(request), bad, key='bad-' + str(number))
            subject = issue.subject(self.root, request, controls, 'exec-issue')
            for changes in [{'repository': 'github.com/other/repo'}, {'execution_fingerprint': 'foreign'}, {'extra': True}]:
                with self.subTest(subject=changes), self.assertRaisesRegex(ValueError, 'issue subject'):
                    compiler.prepare(self.root, request, controls, 'exec-issue', definitions=self.definitions,
                                     issue_subject={**subject, **changes})
        for bad in [self.request(continuations=[]), self.request(pr=PR_URL), self.request(logical_run='a.b')]:
            with self.subTest(request=bad), self.assertRaises(ValueError):
                issue.subject(self.root, bad, controls, 'exec-issue')

    def test_request_execution_and_current_plan_inputs_cannot_share_state(self):
        from prfix import issue_alternatives as issue
        first = self.call(self.snapshot(self.request()))['result']['output']
        plan = read_artifact(self.root, first['plan'])
        for changes in [{'instructions': 'Another complete issue.'}, {}]:
            result = self.call(self.snapshot(self.request(**changes)), key='separate-' + digest(changes), execution='exec-other')['result']['output']
            other = read_artifact(self.root, result['plan'])
            self.assertNotEqual((plan['fingerprint'], plan['logical_run']), (other['fingerprint'], other['logical_run']))
        explicit = self.request(logical_run='exact_run')
        self.call(self.snapshot(explicit), key='explicit')
        with self.assertRaisesRegex(ValueError, 'already initialized'):
            self.call(self.snapshot({**explicit, 'instructions': 'Other.'}), key='collision')
        for key in ['issue_request', 'settings', 'definitions', 'helper_manifest', 'snapshot']:
            bad = copy.deepcopy(plan); bad[key] = {}
            bad['fingerprint'] = digest({k: v for k, v in bad.items() if k != 'fingerprint'})
            with self.subTest(plan=key), self.assertRaises(ValueError):
                issue.validate_plan(self.root, bad, 'exec-issue')
        git(self.root, 'commit', '--allow-empty', '-m', 'New target')
        with self.assertRaisesRegex(ValueError, 'local issue capture changed'):
            self.call(self.snapshot(self.request()), phase='reconcile')

    def test_default_pr_compiler_retains_original_plan_and_null_keyword_semantics(self):
        controls = {'tasks': ['issue-alternatives'], 'finalizers': [], 'reviewers': [], 'permissions': {},
            'adapters': {'issue-alternatives': dict(admission.BUNDLED_ADAPTERS['issue-alternatives'])},
            'entry': 'dk-issue-alternatives', 'mode': 'review', 'settings': self.controls()['settings']}
        request = {'pr': PR_URL, 'instructions': 'Original PR issue analysis.', 'logical_run': 'pr_unchanged'}
        a = compiler.prepare(self.root, request, controls, 'exec-pr', self.github, self.definitions)
        b = compiler.prepare(self.root, request, controls, 'exec-pr', self.github, self.definitions, issue_subject=None)
        self.assertEqual(a, b)
        plan = read_artifact(self.root, a['plan'])
        self.assertEqual(plan['pr']['url'], PR_URL)
        self.assertNotIn('kind', plan)
        self.assertNotIn('repository', plan)
