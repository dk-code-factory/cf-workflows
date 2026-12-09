"""Original no-change Git policy assessments survive actual suite recovery.

Git repositories, authors/trailers, dirty work, SQLite and suite recovery are
real. Session delivery and engine backup/bundle ports are SCRIPTED fixture
snapshots; neither entry qualifies a native/provider/host or live remote.
"""
import copy
from collections import Counter

from test_recovery import SplittingRecovery, EngineAdapter, recover
import test_splitting as original
from cf_workflows import splitting


class AssessmentRestore(SplittingRecovery):
    test_interrupted_rewrite_reconciles_its_original_refs_after_restore = None

    def retained_rows(self, ledger):
        return {table: [tuple(row) for row in ledger.db.execute('SELECT * FROM ' + table + ' ORDER BY rowid')]
                for table in ('meta', 'results', 'rejections', 'operations')}

    def git_evidence(self):
        return {'refs': original.git(self.repo, 'for-each-ref'),
                'head': original.git(self.repo, 'rev-parse', 'HEAD'),
                'tree': original.git(self.repo, 'rev-parse', 'HEAD^{tree}'),
                'objects': original.git(self.repo, 'count-objects', '-v'),
                'history': original.git(self.repo, 'log', '--format=fuller', '--date=raw', 'main..HEAD'),
                'dirty': self.status(),
                'untracked_bytes': (self.repo / 'scratch.txt').read_bytes(),
                'remote': original.git(self.remote, 'for-each-ref')}

    def exercise(self, name):
        self.dirty()
        admitted = self.admit(name)
        ledger = self.ledger(admitted)
        before = self.git_evidence()
        if name == 'dk-commit-split':
            first = self.organize(admitted, ledger, original.session(original.unchanged))
            self.assertEqual(first['status'], 'no_op', first)
            self.assertEqual(len(first['passes'][0]['assessments']), 3)
            report = lambda: self.organize(admitted, ledger)
        else:
            first = self.partition(admitted, ledger, original.session(lambda task: original.scope(task, 'keep')))
            self.assertEqual(first['status'], 'kept', first)
            self.assertEqual({item['path'] for item in first['assessments']},
                             {'lib/helper.py', 'src/feature.py', 'docs/notes.md'})
            report = lambda: self.partition(admitted, ledger)
        self.assertEqual(self.git_evidence(), before)
        rows = self.retained_rows(ledger)
        self.assertEqual((len(rows['results']), rows['rejections'], rows['operations']), (1, [], []))
        self.assertEqual(self.engine.sessions, Counter({name: 1}))
        expected = copy.deepcopy(first)
        if name == 'dk-commit-split':
            expected['passes'][0]['session'] = False
        else:
            expected['session'] = False
        task = self.fake.tasks[0]
        self.assertEqual((task['tools'], task['writes'], task['publication'], task['skills']),
                         ('read-only', False, False, []))

        for _ in range(2):
            ledger.close()
            recover(self, self.base / 'xdg state', EngineAdapter(self.engine))
            ledger = self.ledger(admitted)
            self.assertEqual(self.retained_rows(ledger), rows)
            self.assertEqual(report(), expected)
            self.calls()  # No fresh claim, native dispatch, lookup or gate.
            self.assertEqual(self.engine.sessions, Counter({name: 1}))
            self.assertEqual(self.retained_rows(ledger), rows)
            self.assertEqual(self.git_evidence(), before)
            self.assertEqual(self.github.counts['write'], 0)
            self.assertEqual(self.remote_head('feature'), self.head)
        self.assertIn('Bob Builder <bob@example.invalid>', before['history'])
        self.assertIn('Signed-off-by: Bob Builder <bob@example.invalid>', before['history'])
        self.assertEqual(original.git(self.repo, 'rev-parse', 'HEAD^{tree}'), self.tree)

    def test_commit_policy_no_change_reuses_original_assessment_after_loss_restore(self):
        self.exercise('dk-commit-split')

    def test_pr_policy_keep_reuses_original_assessment_after_loss_restore(self):
        self.exercise('dk-pr-split')
