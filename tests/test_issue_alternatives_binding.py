"""Finite ownership negatives using real local protocol Ledgers, never accepted claims."""
from unittest.mock import patch

from test_dk_pr_review_findings import Fixture
import test_issue_alternatives_prepare as source
from prfix import preparation
from prfix.core import Ledger, digest, read_artifact


class IssueOwnership(Fixture):
    request = source.IssueCompiler.request
    controls = source.IssueCompiler.controls
    call = source.IssueCompiler.call
    snapshot = source.IssueCompiler.snapshot
    # unittest only collects these two methods; keep original compiler cases in their own group.
    def test_nonempty_unbound_and_foreign_run_cannot_be_adopted(self):
        request = self.request(logical_run='unbound_run')
        with Ledger(self.root, 'unbound_run', None) as ledger:
            ledger.reserve('fixture', 'actual-existing-reservation', 1)
        with self.assertRaisesRegex(ValueError, 'unbound'):
            self.call(self.snapshot(request), key='unbound')
        request = self.request(logical_run='owned_run')
        result = self.call(self.snapshot(request), key='owner')['result']
        plan = read_artifact(self.root, result['output']['plan'])
        with Ledger(self.root, 'owned_run', None, read_only=True) as ledger:
            row = ledger.db.execute('SELECT * FROM operations WHERE id=?',
                (digest(['issue_prepare_binding', 'owned_run']),)).fetchone()
            self.assertEqual((row['kind'], row['input'], row['state'], row['result']),
                ('issue_prepare_binding', plan['fingerprint'], 'complete', result['output']['plan']))
            self.assertEqual(ledger.db.execute('SELECT count(*) FROM groups').fetchone()[0], 0)
        with self.assertRaisesRegex(ValueError, 'already initialized'):
            self.call(self.snapshot({**request, 'instructions': 'A foreign issue.'}), key='foreign')

    def test_missing_or_malformed_owner_refuses_retained_readonly_replay(self):
        result = self.call(self.snapshot(self.request()), key='replay')['result']
        plan = read_artifact(self.root, result['output']['plan'])
        ident = digest(['issue_prepare_binding', plan['logical_run']])
        # These are negative corruptions of the helper's own ownership row, never positive accepted SQL.
        with Ledger(self.root, plan['logical_run'], None) as ledger:
            original = dict(ledger.db.execute('SELECT * FROM operations WHERE id=?', (ident,)).fetchone())
            for field, value in [('kind', 'foreign'), ('input', 'other'), ('state', 'uncertain'), ('result', '')]:
                with ledger.transaction():
                    ledger.db.execute('UPDATE operations SET ' + field + '=? WHERE id=?', (value, ident))
                with self.subTest(field=field), self.assertRaises(ValueError):
                    self.call(self.snapshot(self.request()), key='replay', phase='reconcile')
                with ledger.transaction():
                    ledger.db.execute('UPDATE operations SET kind=?,input=?,state=?,result=? WHERE id=?',
                        (original['kind'], original['input'], original['state'], original['result'], ident))
            with ledger.transaction():
                ledger.db.execute('DELETE FROM operations WHERE id=?', (ident,))
            with self.assertRaisesRegex(ValueError, 'ownership'):
                self.call(self.snapshot(self.request()), key='replay', phase='validate_checkpoint', checkpoint={'result': result})
