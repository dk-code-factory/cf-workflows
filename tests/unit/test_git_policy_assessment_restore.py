"""Installed no-change Git policy assessments survive actual suite recovery.

Git, helper ledgers/artifacts and backup/loss/restore are real. Assessment
reports and GitHub are SCRIPTED; no native/provider or live remote is qualified.
"""
from collections import Counter

from test_installed_manual_split_restore import ManualSplitRestore
from test_dk_pr_fix_splitting import unchanged, scoped, git
from prfix import splitting


class AssessmentRestore(ManualSplitRestore):
    test_pending_proposal_and_decline_restore_original_authority_without_new_assessment = None
    test_applied_split_and_uncertain_publication_restore_without_rebuild_or_resend = None

    def evidence(self):
        return {'effects': self.effects(), 'tree': git(self.root, 'rev-parse', 'HEAD^{tree}'),
                'history': git(self.root, 'log', '--format=fuller', '--date=raw', self.target + '..HEAD'),
                'untracked': ((self.root / 'scratch.txt').read_bytes() if (self.root / 'scratch.txt').exists() else None),
                'remote': git(self.remote, 'for-each-ref')}

    def rows(self, ledger):
        names = [row[0] for row in ledger.db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        return {name: [tuple(row) for row in ledger.db.execute('SELECT * FROM ' + name + ' ORDER BY rowid')]
                for name in names}

    def exercise(self, entry):
        plan = self.splitting_plan(entry)
        ledger = self.ledger(plan)
        output = unchanged if entry == 'dk-commit-split' else lambda ctx: {
            'outcome': 'keep', 'assessments': scoped(ctx, path=None), 'splits': [],
            'source_message': None, 'summary': 'One change.', 'questions': []}
        claim = self.assessed(plan, ledger, output)
        expected = {'operation': None, 'items': [], 'status': 'no_op' if entry == 'dk-commit-split' else 'kept'}
        self.assertEqual(splitting.build(self.root, self.github, ledger, plan, {}), expected)
        claim = self.claim(plan, ledger)
        self.assertFalse(claim['invoke'])
        before = self.evidence()
        adapter = 'inspect-commits' if entry == 'dk-commit-split' else 'assess-scope'
        self.assertEqual(self.sessions, Counter({adapter: 1}))
        for _ in range(2):
            original = self.rows(ledger)
            ledger = self.restored(plan, ledger)
            self.assertEqual(self.rows(ledger), original)
            self.assertEqual(splitting.build(self.root, self.github, ledger, plan, {}), expected)
            reused = self.claim(plan, ledger)
            self.assertFalse(reused['invoke'])
            self.assertEqual((reused['claim'], reused['report']), (claim['claim'], claim['report']))
            self.assertEqual(self.evidence(), before)
            self.assertEqual(self.sessions, Counter({adapter: 1}))
            self.assertEqual(self.listed(plan, ledger)['items'], [])
        self.write('scratch.txt', 'Untracked work remains untouched.\n')
        self.write('lib/helper.py', (self.root / 'lib/helper.py').read_text() + '# Dirty work remains.\n')
        dirty = self.evidence()
        ledger = self.restored(plan, ledger)
        self.assertEqual(splitting.build(self.root, self.github, ledger, plan, {})['status'], 'no_current_result')
        self.assertEqual(self.evidence(), dirty)
        self.assertEqual(self.sessions, Counter({adapter: 1}))
        self.assertEqual(self.listed(plan, ledger)['items'], [])
        self.assertIn('Bob Builder <bob@example.invalid>', before['history'])
        self.assertIn('Signed-off-by: Bob Builder <bob@example.invalid>', before['history'])

    def test_commit_policy_no_change_reuses_original_assessment_after_loss_restore(self):
        self.exercise('dk-commit-split')

    def test_pr_policy_keep_reuses_original_assessment_after_loss_restore(self):
        self.exercise('dk-pr-split')
