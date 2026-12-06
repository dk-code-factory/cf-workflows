"""Installed helper/Git contract only; session and gate-answer ports are SCRIPTED.

Actual claims, canonical acceptance, immutable artifacts, split store and Git are real.
No engine input gate, native/provider, live GitHub or runtime qualification is implied.
"""
import copy
import json
import sqlite3
from collections import Counter
from unittest import mock

import yaml

from test_dk_pr_fix_splitting import Fixture, PrSplit, split, splitting, git, ROOT, PASS
from prfix.core import read_artifact
from prfix import app


class Case(Fixture):
    split_plan = PrSplit.split_plan

    def proposal(self, run='manual', **options):
        plan = self.split_plan(run=run, evacuate_unrelated='manual', **options)
        ledger = self.ledger(plan)
        self.assessed(plan, ledger, split)
        first = splitting.build(self.root, self.github, ledger, plan, {})
        self.assertEqual(first['status'], 'proposed')
        return plan, ledger, first

    def answer(self, first, decision='approve'):
        return {'proposal': first.get('proposal'), 'evidence_id': first.get('evidence_id'),
                'gate_id': 'SCRIPTED-original-gate', 'answer_id': 'SCRIPTED-original-answer',
                'answer': {'decision': decision, 'plan_digest': first.get('plan_digest')}}

    def effects(self):
        return (self.head(), git(self.root, 'for-each-ref', '--format=%(refname) %(objectname)'),
                git(self.root, 'status', '--porcelain'), git(self.root, 'count-objects', '-v'),
                self.writes(), self.pushes())


class ManualApproval(Case):
    def test_exact_approval_builds_validates_applies_original_assessment(self):
        plan, ledger, first = self.proposal()
        before = self.effects()
        built = splitting.build(self.root, self.github, ledger, plan, self.answer(first))
        # The unchanged OLD helper ignores the answer and remains proposed here.
        self.assertEqual(built['status'], 'built', 'exact manual approval must reach the original builder')
        self.assertTrue(first['ask'])
        proposal = read_artifact(self.root, first['proposal'])
        self.assertEqual(first['plan_digest'], splitting.plan_digest(proposal['value']))
        self.assertEqual(proposal['value']['splits'][0]['paths'], ['notes file.md'])
        self.assertEqual(before[:3], self.effects()[:3])  # Objects only, no moved refs/index/worktree.
        self.assertEqual(self.sessions, Counter({'assess-scope': 1}))
        for item in built['items']:
            self.assertEqual(splitting.validate(self.root, self.github, ledger, plan,
                {'operation': built['operation'], 'commit': item['commit']})['state'], 'passed')
        applied = splitting.apply(self.root, self.github, ledger, plan, {})
        self.assertEqual(applied['status'], 'prepared')
        report = applied['report']
        self.assertEqual(report['approval']['answer'], self.answer(first)['answer'])
        self.assertEqual(report['approval']['proposal'], first['proposal'])
        self.assertEqual(report['splits'][0]['paths'], ['notes file.md'])
        self.assertEqual(self.head('HEAD~1'), self.commit)
        self.assertEqual(self.head('refs/heads/split/notes'), report['splits'][0]['commit'])
        self.assertEqual(git(self.root, 'diff', '--name-only', self.target, self.head()), 'lib/helper.py\nsrc/feature.py')
        self.assertIn('Bob Builder <bob@example.invalid>', '\n'.join(self.authors(self.target, self.head())))
        self.assertEqual((self.writes(), self.pushes()), (0, 0))
        self.assertEqual([x['kind'] for x in self.listed(plan, ledger)['items']], ['split_push', 'split_pr', 'push'])

    def test_decline_and_missing_rewrite_do_not_create_objects_or_grants(self):
        plan, ledger, first = self.proposal()
        before = self.effects()
        declined = splitting.build(self.root, self.github, ledger, plan, self.answer(first, 'decline'))
        self.assertEqual((declined['status'], declined['approval'], declined['operation'], declined['items']),
                         ('proposed', 'declined', None, []))
        self.assertEqual(declined['approval_evidence'], self.answer(first, 'decline'))
        self.assertFalse(declined.get('ask', False))
        self.assertEqual(before, self.effects())
        self.assertEqual(self.listed(plan, ledger)['items'], [])
        # A separate genuine admitted plan lacks rewrite; approval never adds it.
        plan = self.splitting_plan('dk-pr-split', run='no_rewrite', settings={
            'splitting': {'dk-pr-split': {'evacuate_unrelated': 'manual'}}})
        ledger = self.ledger(plan)
        self.assessed(plan, ledger, split)
        first = splitting.build(self.root, self.github, ledger, plan, {})
        before = self.effects()
        result = splitting.build(self.root, self.github, ledger, plan, self.answer(first))
        self.assertEqual((result['status'], result['operation']), ('assessed', None))
        self.assertEqual(before, self.effects())


class ApprovalCurrentness(Case):
    def test_closed_answer_and_proposal_currentness_refuse_before_git_effects(self):
        plan, ledger, first = self.proposal()
        baseline = self.effects()
        original = self.answer(first)
        variants = []
        for key, value in [('evidence_id', 'foreign'), ('gate_id', ''), ('answer_id', ''),
                           ('proposal', 'artifacts/' + '0' * 64 + '.json'),
                           ('answer', {'decision': 'approve', 'plan_digest': 'foreign'}),
                           ('answer', {'decision': 'approve', 'plan_digest': first['plan_digest'], 'grant': True}),
                           ('answer', {'decision': 'yes', 'plan_digest': first['plan_digest']})]:
            v = copy.deepcopy(original); v[key] = value; variants.append(v)
        for value in variants:
            with self.subTest(value=value), self.assertRaises(ValueError):
                splitting.build(self.root, self.github, ledger, plan, value)
            self.assertEqual(baseline, self.effects())
        for key in ('fingerprint', 'logical_run'):
            altered = copy.deepcopy(plan); altered[key] += '-foreign'
            refused = sqlite3.OperationalError if key == 'logical_run' else ValueError
            with self.subTest(plan=key), self.assertRaises(refused):
                splitting.build(self.root, self.github, ledger, altered, original)
            self.assertEqual(baseline, self.effects())
        from prfix.core import state_directory
        artifact = state_directory(self.root) / first['proposal']
        saved = artifact.read_bytes()
        try:
            corrupt = json.loads(saved); corrupt['plan_digest'] = 'foreign'
            artifact.write_text(json.dumps(corrupt))
            with self.assertRaises(ValueError):
                splitting.build(self.root, self.github, ledger, plan, original)
        finally:
            artifact.write_bytes(saved)
        self.assertEqual(baseline, self.effects())
        try:
            artifact.unlink()
            with self.assertRaises(FileNotFoundError):
                splitting.build(self.root, self.github, ledger, plan, original)
            self.assertFalse(artifact.exists())
        finally:
            artifact.write_bytes(saved)
        self.assertEqual(baseline, self.effects())
        self.write('notes file.md', 'uncommitted injury\n')
        # Current captured diff invalidates the accepted claim before any build.
        injured = self.effects()
        built = splitting.build(self.root, self.github, ledger, plan, original)
        self.assertEqual((built['status'], built['operation'], built['items']), ('no_current_result', None, []))
        self.assertEqual(injured, self.effects())

    def test_graph_requires_successful_question_and_keeps_publication_barrier(self):
        base = ROOT / 'cf_workflows/workflows/dk-pr-fix/workflows'
        graph = yaml.safe_load((base / 'splitting.yml').read_text())['jobs']
        self.assertEqual(graph['question']['steps'][0]['uses'], 'input/wait')
        self.assertIn("needs.question.status == 'succeeded'", graph['approved']['if'])
        self.assertNotIn('continue-on-error', graph['question'])
        self.assertEqual(set(graph['validate']['needs']), {'build', 'question', 'approved'})
        self.assertEqual(set(graph['validate_approved']['needs']), {'build', 'question', 'approved'})
        self.assertEqual(set(graph['apply']['needs']), {'build', 'question', 'approved', 'validate', 'validate_approved'})
        for job, source in (('validate', 'build'), ('validate_approved', 'approved')):
            self.assertEqual(graph[job]['for-each']['items'], '${{ needs.' + source + '.outputs.result.items }}')
            self.assertEqual(graph[job]['with']['payload']['operation'], '${{ needs.' + source + '.outputs.result.operation }}')
            self.assertEqual(graph[job]['if'], '${{ needs.' + source + '.outputs.result.operation }}')
        for status in ('failed', 'needs_attention', 'canceled'):
            for job in ('validate', 'validate_approved'):
                self.assertIn("needs." + job + ".status != '" + status + "'", graph['apply']['if'])
        for status in ('failed', 'needs_attention', 'canceled'):
            self.assertIn("needs.question.status != '" + status + "'", graph['apply']['if'])
        stage = yaml.safe_load((base / 'stage.yml').read_text())['jobs']['publication']
        self.assertEqual(stage['needs'], 'splitting')
        for status in ('failed', 'needs_attention', 'canceled'):
            self.assertIn("needs.splitting.status != '" + status + "'", stage['if'])


class ApprovalRecovery(Case):
    def test_pending_lookup_precedes_new_proposal_and_publication_reconciles(self):
        plan, ledger, first = self.proposal()
        import action
        from prfix.core import artifact
        reference = artifact(self.root, plan)

        def invoke(key, payload):
            envelope = {'protocol': 'action-v1', 'phase': 'execute',
                        'context': {'operation_key': key, 'execution_fingerprint': plan['execution_fingerprint']},
                        'input': {'operation': 'split_build', 'payload': {'plan': reference, **payload}}}
            return action.handle('invoke', envelope, self.root, self.github)['result']['output']

        self.assertEqual(invoke('original-proposal', {}), first)
        built = invoke('original-answer', self.answer(first))
        self.assertEqual(invoke('original-answer', self.answer(first)), built)
        rows = ledger.db.execute("SELECT state,result FROM operations WHERE kind='split_build'").fetchall()
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row['state'] == 'complete' for row in rows))
        retained = [read_artifact(self.root, row['result'])['result']['output'] for row in rows]
        self.assertIn(built, retained)
        self.assertEqual(built['approval'], self.answer(first))
        with mock.patch.object(app,
                               '_snapshot', side_effect=AssertionError('fresh capture before pending lookup')):
            resumed = splitting.build(self.root, self.github, ledger, plan, {'proposal': 'foreign'})
        self.assertEqual((resumed['status'], resumed['operation']), ('pending', built['operation']))
        for item in resumed['items']:
            splitting.validate(self.root, self.github, ledger, plan,
                               {'operation': built['operation'], 'commit': item['commit']})
        applied = splitting.apply(self.root, self.github, ledger, plan, {})
        again = splitting.build(self.root, self.github, ledger, plan, {})
        self.assertEqual((again['status'], again['operation']), ('applied', built['operation']))
        self.assertFalse(self.claim(plan, ledger)['invoke'])
        items = self.listed(plan, ledger)['items']
        self.published(plan, ledger, items[0])
        self.github.fault = 'after'
        with self.assertRaises(Exception):
            self.published(plan, ledger, items[1])
        self.github.fault = None
        from prfix import publishing
        recovered = publishing.publication_recover(self.root, self.github, ledger, plan, {'id': items[1]['id']})
        self.assertEqual(recovered['receipt']['result']['number'], 8)
        self.published(plan, ledger, items[2])
        self.assertEqual((self.remote_head('change'), self.pushes(), self.writes(), self.sessions),
                         (applied['report']['source']['head'], 2, 1, Counter({'assess-scope': 1})))

    def test_answered_effect_free_proposals_do_not_reask_in_new_cycle_keys(self):
        import action
        from prfix.core import artifact, state_directory
        for decision in ('decline', 'approve'):
            with self.subTest(decision=decision):
                run = 'answered-' + decision
                settings = {'evacuate_unrelated': 'manual'}
                if decision == 'decline':
                    from test_dk_pr_fix_splitting import LOCAL
                    settings['rewrite'] = LOCAL
                plan = self.splitting_plan('dk-pr-split', run=run,
                    settings={'splitting': {'dk-pr-split': settings}})
                ledger = self.ledger(plan)
                self.assessed(plan, ledger, split)
                reference = artifact(self.root, plan)
                outputs = {}

                def invoke(key, payload, selected=plan, ref=reference):
                    envelope = {'protocol': 'action-v1', 'phase': 'execute',
                        'context': {'operation_key': key, 'execution_fingerprint': selected['execution_fingerprint']},
                        'input': {'operation': 'split_build', 'payload': {'plan': ref, **payload}}}
                    response = action.handle('invoke', envelope, self.root, self.github)['result']
                    outputs[key] = response
                    return response['output']

                first = invoke('first-proposal', {})
                before = self.effects()
                answered = invoke('original-answer', self.answer(first, decision))
                self.assertEqual(answered['status'], 'proposed' if decision == 'decline' else 'assessed')
                again = invoke('next-cycle-first-build', {})
                self.assertEqual(again, answered)
                self.assertFalse(again.get('ask', False))
                self.assertEqual(before, self.effects())
                original = state_directory(self.root) / first['proposal']
                saved = original.read_bytes()
                try:
                    original.unlink()
                    with self.assertRaises(FileNotFoundError):
                        invoke('missing-original-proposal', {})
                    self.assertFalse(original.exists())
                finally:
                    original.write_bytes(saved)
                try:
                    value = json.loads(saved); value['plan_digest'] = 'foreign'
                    original.write_text(json.dumps(value))
                    with self.assertRaises(ValueError):
                        invoke('tampered-original-proposal', {})
                finally:
                    original.write_bytes(saved)
                result = state_directory(self.root) / outputs['next-cycle-first-build']['evidence']['artifact']
                saved_result = result.read_bytes()
                try:
                    result.unlink()
                    with self.assertRaises(FileNotFoundError):
                        invoke('missing-original-journal', {})
                finally:
                    result.write_bytes(saved_result)
                self.assertEqual(before, self.effects())
                # A genuinely prepared/accepted changed policy is a new proposal,
                # so a valid old declined/assessed result must not suppress it.
                changed = self.splitting_plan('dk-pr-split', run=run,
                    settings={'splitting': {'dk-pr-split': {**settings, 'split_related': 'manual'}}})
                self.assessed(changed, ledger, split)
                fresh = invoke('changed-policy-proposal', {}, changed, artifact(self.root, changed))
                self.assertTrue(fresh['ask'])
                self.assertNotEqual(fresh['proposal'], first['proposal'])
                self.assertEqual(before, self.effects())
