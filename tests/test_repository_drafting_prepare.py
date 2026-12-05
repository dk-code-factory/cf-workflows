"""Compiler-only local drafting; real Git, helper artifacts and nullable protocol Ledger."""
import base64
import copy
import hashlib
import os
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from test_dk_pr_review_findings import Fixture, git
import action
import git_fixture
from cf_workflows import admission
from prfix import app, drafting, preparation
from prfix import prepare as compiler
from prfix.core import Ledger, artifact, digest, read_artifact
from test_dk_pr_review import PR_URL


class RepositoryCompiler(Fixture):
    def request(self, **changes):
        return {'repository': 'github.com/owner/repo', 'instructions': 'Describe only my local changes.', **changes}

    def local_target(self, request):
        return {'version': 1, 'kind': 'repository_drafting', 'entry': 'dk-commit-message',
                'repository': request['repository'], 'request': request, 'request_digest': digest(request)}

    def controls(self):
        return {'entry': 'dk-commit-message', 'mode': 'fix', 'tasks': ['draft-commit-message'],
            'finalizers': [], 'reviewers': [], 'permissions': {}, 'accounts': [], 'turns': 8,
            'adapters': {'draft-commit-message': dict(admission.BUNDLED_ADAPTERS['draft-commit-message'])},
            'settings': {'drafting': {'dk-commit-message': {'subject_target_length': 60}}},
            'resources': ['code.py']}

    def changes(self):
        (self.root / 'code.py').write_text('staged original change\n')
        git(self.root, 'add', 'code.py')
        (self.root / 'code.py').write_text('unstaged original change\n')
        (self.root / 'new.txt').write_text('untracked original note\n')

    def snapshot(self, request):
        git_fixture.stage_request(self, request)
        return artifact(self.root, request)

    def call(self, snapshot, controls=None, *, key='compile', execution='exec-repository', phase='execute', checkpoint=None):
        request = {'protocol': 'action-v1', 'phase': phase,
            'input': {'operation': 'drafting_prepare', 'payload': {'snapshot': snapshot,
                       'controls': self.controls() if controls is None else controls}},
            'context': {'operation_key': key, 'execution_fingerprint': execution}}
        if checkpoint is not None:
            request['checkpoint'] = checkpoint
        with patch.object(action, 'GitHub', side_effect=AssertionError('PR provider forbidden')):
            return action.handle('invoke', request, self.root)

    def test_original_context_handles_a_closed_local_target_without_a_pr(self):
        self.changes()
        request = self.request()
        plan = {'pr': None, 'target': self.local_target(request), 'instructions': request['instructions'],
                'settings': self.controls()['settings']}
        before = (self.root / '.git/index').read_bytes()
        try:
            context = drafting.context(self.root, None, plan, {'skill': 'draft-commit-message'},
                                       {'paths': drafting.local_changes(self.root)['paths']})
        except TypeError as error:
            print('DRAFTING_CONTEXT_CAUSAL ' + json.dumps({'type': type(error).__name__, 'message': str(error),
                'pr': None, 'target': plan['target']['kind']}), flush=True)
            raise
        self.assertEqual(context['evidence']['references'], [])
        self.assertEqual(context['evidence']['changes']['paths'], ['code.py', 'new.txt'])
        self.assertEqual((self.root / '.git/index').read_bytes(), before)
        self.assertFalse(context['writes'])
        self.assertFalse(context['publication'])

    def test_genuine_local_request_compiles_with_complete_inputs_and_zero_acceptance(self):
        self.changes()
        (self.root / '.commit-template').write_text('A repository subject\n\nKeep the explanation.\n')
        git(self.root, 'config', 'commit.template', '.commit-template')
        request = self.request(logical_run='drafting_original')
        before = [git(self.root, *args) for args in [('rev-parse', 'HEAD'), ('status', '--porcelain=v1'), ('ls-files', '-s')]]
        result = self.call(self.snapshot(request))['result']
        plan = app.load_plan(self.root, result['output']['plan'])
        self.assertIsNone(plan['pr'])
        self.assertEqual(plan['target'], self.local_target(request))
        self.assertEqual([s['kind'] for s in plan['stages']], ['tasks'])
        self.assertEqual(plan['tasks'][0]['skill'], 'draft-commit-message')
        self.assertFalse(plan['tasks'][0]['writes'])
        local = plan['snapshot']; ctx = local['drafting']; sources = {v['id']: v for v in ctx['evidence']['sources']}
        self.assertEqual((local['head'], local['local_head']), (self.commit, self.commit))
        self.assertEqual(local['local_tree'], ctx['evidence']['changes']['content'])
        self.assertEqual(local['paths'], ['.commit-template', 'code.py', 'new.txt'])
        self.assertIn('staged original change', sources['diff:staged']['text'])
        self.assertIn('unstaged original change', sources['diff:unstaged']['text'])
        self.assertIn('new.txt', sources['untracked']['text'])
        raw = ctx['evidence']['changes']['raw']
        originals = {base64.b64decode(row['path_base64']): row for row in raw['untracked']}
        original = originals[b'new.txt']
        self.assertEqual(original['kind'], 'regular')
        self.assertEqual(base64.b64decode(original['content']['data']), b'untracked original note\n')
        self.assertEqual(original['content']['bytes'], len(b'untracked original note\n'))
        self.assertEqual(original['content']['sha256'], hashlib.sha256(b'untracked original note\n').hexdigest())
        self.assertIn('changed stuff', sources['history']['text'])
        self.assertIn('repository subject', sources['commit-template']['text'])
        self.assertIn('guidance:AGENTS.md', sources)
        self.assertEqual(ctx['evidence']['identity'], 'Fixture <fixture@example.invalid>')
        self.assertEqual(ctx['options']['subject_target_length'], 60)
        self.assertFalse(set(local) & {'pr', 'author_id', 'actor_id', 'discussion', 'identities'})
        self.assertEqual([git(self.root, *args) for args in [('rev-parse', 'HEAD'), ('status', '--porcelain=v1'), ('ls-files', '-s')]], before)
        with Ledger(self.root, plan['logical_run'], None, read_only=True) as ledger:
            row = ledger.db.execute('SELECT * FROM operations').fetchall()
            self.assertEqual(len(row), 1)
            self.assertEqual((row[0]['kind'], row[0]['input'], row[0]['state'], row[0]['result']),
                ('drafting_prepare_binding', plan['fingerprint'], 'complete', result['output']['plan']))
            for table in ('groups', 'claims', 'accepted_reports', 'publication_intents', 'reservations'):
                self.assertEqual(ledger.db.execute('SELECT count(*) FROM ' + table).fetchone()[0], 0)
        for phase in ['bindings', 'reconcile', 'validate_checkpoint', 'execute']:
            value = self.call(self.snapshot(request), phase=phase, checkpoint={'result': result})
            if phase == 'validate_checkpoint':
                self.assertTrue(value['valid'])
        with patch.object(action, 'Ledger', side_effect=AssertionError('generic Ledger forbidden')):
            for phase in ['bindings', 'execute', 'reconcile', 'validate_checkpoint']:
                with self.subTest(phase=phase), self.assertRaisesRegex(ValueError, 'compiler-only'):
                    action.handle('invoke', {'protocol': 'action-v1', 'phase': phase,
                        'input': {'operation': 'claim', 'payload': {'plan': result['output']['plan']}},
                        'context': {'operation_key': 'claim', 'execution_fingerprint': 'exec-repository'}}, self.root)
        (self.root / 'new.txt').write_bytes(b'changed after immutable preparation\n')
        (self.root / 'new.txt').unlink()
        saved = read_artifact(self.root, result['output']['plan'])
        self.assertEqual(saved, plan)
        retained = {base64.b64decode(row['path_base64']): row for row in
            saved['snapshot']['drafting']['evidence']['changes']['raw']['untracked']}
        self.assertEqual(base64.b64decode(retained[b'new.txt']['content']['data']), b'untracked original note\n')

    def test_closed_subject_controls_and_context_refuse_before_ledger(self):
        from prfix import repository_drafting as local
        self.changes(); request = self.request(); controls = self.controls()
        bad = [(key, value) for key, value in [('entry', 'dk-issue'), ('mode', 'review'),
            ('tasks', ['draft-commit-message', 'draft-commit-message']), ('permissions', {'push_commits': True}),
            ('finalizers', ['draft-commit-message']), ('reviewers', ['review']),
            ('assignment_contract', 'cf-initial-assignment-v1'), ('prompts', [{'id': 'custom'}]),
            ('supplied_bindings', {'foreign': {}})]]
        with patch.object(compiler, 'Ledger', side_effect=AssertionError('opened before validation')):
            for key, value in bad:
                with self.subTest(control=key), self.assertRaises(ValueError):
                    self.call(self.snapshot(request), {**controls, key: value}, key='bad-' + key)
            subject = local.subject(self.root, request, controls, 'exec-repository')
            for change in [{'execution_fingerprint': 'foreign'}, {'root': '/foreign'}, {'extra': True}]:
                with self.subTest(subject=change), self.assertRaises(ValueError):
                    compiler.prepare(self.root, request, controls, 'exec-repository', drafting_subject={**subject, **change})
            with self.assertRaisesRegex(ValueError, 'exclusive'):
                compiler.prepare(self.root, request, controls, 'exec-repository', issue_subject={}, drafting_subject=subject)
        for change in [{'authorizations': {}}, {'pr': PR_URL}, {'logical_run': 'not.allowed'}, {'continuations': []}]:
            with self.subTest(request=change), self.assertRaises(ValueError):
                local.subject(self.root, {**request, **change}, controls, 'exec-repository')
        for change in [{'entry': 'dk-issue'}, {'request_digest': 'foreign'}, {'extra': True}]:
            plan = {'pr': None, 'target': {**self.local_target(request), **change}, 'instructions': request['instructions'], 'settings': {}}
            with self.subTest(target=change), self.assertRaises(ValueError):
                drafting.context(self.root, None, plan, {'skill': 'draft-commit-message'}, {'paths': []})

    def test_current_inputs_and_foreign_run_refuse_retained_replay(self):
        from prfix import repository_drafting as local
        self.changes(); request = self.request(logical_run='same_original')
        reference = self.snapshot(request); result = self.call(reference)['result']; plan = read_artifact(self.root, result['output']['plan'])
        with self.assertRaisesRegex(ValueError, 'another drafting plan'):
            self.call(self.snapshot({**request, 'instructions': 'Different original ask.'}), key='foreign')
        with Ledger(self.root, 'existing_unbound', None):
            pass
        with self.assertRaisesRegex(ValueError, 'unbound'):
            self.call(self.snapshot(self.request(logical_run='existing_unbound')), key='unbound')
        for field in ['target', 'settings', 'definitions', 'helper_manifest', 'snapshot']:
            bad = copy.deepcopy(plan); bad[field] = {}; bad['fingerprint'] = digest({k: v for k, v in bad.items() if k != 'fingerprint'})
            with self.subTest(plan=field), self.assertRaises(ValueError):
                local.validate_plan(self.root, bad, 'exec-repository')
        changes = [('code.py', 'changed current input\n'), ('new.txt', 'changed untracked input\n'), ('AGENTS.md', 'different guidance\n')]
        for path, body in changes:
            f = self.root / path; old = f.read_bytes(); f.write_text(body)
            for phase in ['execute', 'reconcile', 'validate_checkpoint']:
                with self.subTest(path=path, phase=phase), self.assertRaisesRegex(ValueError, 'local drafting inputs changed'):
                    self.call(reference, phase=phase, checkpoint={'result': result})
            f.write_bytes(old)
        with Ledger(self.root, plan['logical_run'], None) as ledger:
            with ledger.transaction():
                ledger.db.execute('DELETE FROM operations WHERE kind=?', ('drafting_prepare_binding',))
        with self.assertRaisesRegex(ValueError, 'ownership missing'):
            self.call(reference, phase='reconcile')

    def test_absent_and_null_subjects_preserve_default_pr_plan(self):
        self.changes()
        self.github.evidence['metadata']['user'] = copy.deepcopy(self.github.evidence['viewer'])
        controls = self.controls(); request = {'pr': PR_URL, 'instructions': 'Describe local changes.', 'logical_run': 'pr_default'}
        a = compiler.prepare(self.root, request, controls, 'exec-pr', self.github, self.definitions)
        b = compiler.prepare(self.root, request, controls, 'exec-pr', self.github, self.definitions,
                             issue_subject=None, drafting_subject=None)
        self.assertEqual(a, b)
        plan = read_artifact(self.root, a['plan']); self.assertEqual(plan['pr']['url'], PR_URL)
        self.assertNotIn('target', plan)

    def test_concurrent_original_requests_cannot_own_the_same_run(self):
        from prfix import repository_drafting as local
        self.changes()
        git_fixture.stage_request(self, self.request())
        original = compiler.Ledger
        opening = Barrier(2)
        def ledger(*args, **kwargs):
            opening.wait(timeout=3)
            return original(*args, **kwargs)
        def compile_one(instructions):
            try:
                return local.prepare_drafting(self.root,
                    self.request(logical_run='concurrent_original', instructions=instructions),
                    self.controls(), 'exec-repository')
            except ValueError as error:
                return str(error)
            except sqlite3.OperationalError as error:
                if str(error) != 'database is locked':
                    raise
                return 'refused SQLite database is locked'
        with patch.object(compiler, 'Ledger', side_effect=ledger), ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(compile_one, text) for text in ['First original request.', 'Other original request.']]
            results = [future.result(timeout=10) for future in futures]
        winners = [r for r in results if isinstance(r, dict)]
        refused = [r for r in results if isinstance(r, str)]
        self.assertEqual((len(winners), len(refused)), (1, 1), results)
        self.assertTrue('another drafting plan' in refused[0]
                        or refused[0] == 'refused SQLite database is locked', refused[0])
        winner = read_artifact(self.root, winners[0]['plan'])
        self.assertEqual(winner['fingerprint'], digest({k: v for k, v in winner.items() if k != 'fingerprint'}))
        with Ledger(self.root, 'concurrent_original', None, read_only=True) as ledger:
            rows = ledger.db.execute('SELECT * FROM operations').fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual((rows[0]['kind'], rows[0]['input'], rows[0]['state'], rows[0]['result']),
                ('drafting_prepare_binding', winner['fingerprint'], 'complete', winners[0]['plan']))
            self.assertEqual(ledger.db.execute('SELECT count(*) FROM claims').fetchone()[0], 0)

    def test_malformed_owner_refuses_readonly_replay(self):
        self.changes()
        request = self.request(logical_run='owner_negative')
        reference = self.snapshot(request)
        result = self.call(reference)['result']
        ident = digest(['drafting_prepare_binding', 'owner_negative'])
        with Ledger(self.root, 'owner_negative', None) as ledger:
            original = dict(ledger.db.execute('SELECT * FROM operations WHERE id=?', (ident,)).fetchone())
            # Negative damage to the helper-created ownership row, never positive accepted SQL.
            for field, value in [('kind', 'issue_prepare_binding'), ('input', 'foreign'),
                                  ('state', 'uncertain'), ('result', '')]:
                with ledger.transaction():
                    ledger.db.execute('UPDATE operations SET ' + field + '=? WHERE id=?', (value, ident))
                for phase in ['bindings', 'reconcile', 'validate_checkpoint']:
                    with self.subTest(field=field, phase=phase), self.assertRaises(ValueError):
                        self.call(reference, phase=phase, checkpoint={'result': result})
                with ledger.transaction():
                    ledger.db.execute('UPDATE operations SET kind=?,input=?,state=?,result=? WHERE id=?',
                        (original['kind'], original['input'], original['state'], original['result'], ident))
