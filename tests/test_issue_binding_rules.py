"""Issue preparation ownership comparisons using literal retained rows and read ports."""
import copy
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, call, patch

import dk_pr_fix  # noqa: F401 (exposes installed production helpers)
from prfix import core, issue_alternatives as issue
from prfix.core import digest


class IssueBindingRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('issue binding rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        self.root = Path('/unit/workspace')
        self.plan = {'logical_run': 'owned_run', 'fingerprint': 'original-plan-fingerprint',
                     'kind': 'issue-alternatives', 'instructions': 'Compare the original issue.'}
        self.reference = 'artifacts/' + 'a' * 64 + '.json'
        self.ident = digest(['issue_prepare_binding', 'owned_run'])
        self.owner = {'id': self.ident, 'kind': 'issue_prepare_binding', 'input': self.plan['fingerprint'],
                      'state': 'complete', 'result': self.reference}
        self.occupied = set()
        self.groups = False
        self.row = copy.deepcopy(self.owner)
        self.ledger = SimpleNamespace(root=self.root, db=Mock(), transaction=Mock(side_effect=nullcontext))
        self.ledger.db.execute.side_effect = self.execute
        guard = patch.object(issue, 'read_artifact', return_value=copy.deepcopy(self.plan))
        self.reader = guard.start()
        self.addCleanup(guard.stop)

    def execute(self, query, parameters=()):
        if query == 'SELECT * FROM operations WHERE id=?':
            self.assertEqual(parameters, (self.ident,))
            value = self.row
        elif query == 'SELECT 1 FROM groups LIMIT 1' and self.row is not None:
            self.assertEqual(parameters, ())
            value = (1,) if self.groups else None
        elif query.startswith('SELECT 1 FROM ') and query.endswith(' LIMIT 1'):
            self.assertEqual(parameters, ())
            self.assertIn(query, ['SELECT 1 FROM ' + table + ' LIMIT 1' for table in issue._TABLES])
            table = query.removeprefix('SELECT 1 FROM ').removesuffix(' LIMIT 1')
            value = (1,) if table in self.occupied else None
        elif query == 'INSERT INTO operations(id,kind,input,state,result) VALUES(?,?,?,?,?)':
            value = None
        else:
            raise AssertionError('unexpected issue binding SQL: ' + query)
        return SimpleNamespace(fetchone=lambda: copy.deepcopy(value))

    def test_missing_or_malformed_owner_refuses_retained_readonly_replay(self):
        self.assertEqual(issue._owner(self.ledger, self.plan, self.reference), (self.ident, self.owner))
        self.reader.assert_called_once_with(self.root, self.reference)
        original = copy.deepcopy(self.owner)
        for changes in ({'id': 'foreign'}, {'kind': 'foreign'}, {'input': 'other'},
                        {'state': 'uncertain'}, {'result': ''}, {'extra': True}):
            self.row = {**original, **changes}
            self.reader.reset_mock()
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, 'already initialized'):
                issue._owner(self.ledger, self.plan, self.reference)
            self.reader.assert_not_called()
        self.row = None
        self.assertEqual(issue._owner(self.ledger, self.plan, self.reference), (self.ident, None))

    def test_owner_requires_exact_artifact_and_no_alignment_groups(self):
        for plan in ({**self.plan, 'instructions': 'Foreign issue.'}, {**self.plan, 'extra': True}):
            self.reader.return_value = plan
            with self.subTest(plan=plan), self.assertRaisesRegex(ValueError, 'already initialized'):
                issue._owner(self.ledger, self.plan, self.reference)
        self.reader.return_value = copy.deepcopy(self.plan)
        self.groups = True
        with self.assertRaisesRegex(ValueError, 'already initialized'):
            issue._owner(self.ledger, self.plan, self.reference)
        self.groups = False
        self.assertEqual(issue._owner(self.ledger, self.plan, self.reference), (self.ident, self.owner))
        self.ledger.transaction.assert_not_called()

    def test_nonempty_unbound_and_foreign_run_cannot_be_adopted(self):
        self.row = None
        for table in issue._TABLES:
            self.occupied = {table}
            self.ledger.db.execute.reset_mock()
            with self.subTest(table=table), self.assertRaisesRegex(ValueError, 'unbound existing'):
                issue.bind(self.ledger, self.plan, self.reference, existed=False)
            self.assertFalse(any(item.args[0].startswith('INSERT') for item in self.ledger.db.execute.call_args_list))
        self.occupied = set()
        self.ledger.db.execute.reset_mock()
        with self.assertRaisesRegex(ValueError, 'unbound existing'):
            issue.bind(self.ledger, self.plan, self.reference, existed=True)
        self.assertEqual(self.ledger.db.execute.call_args_list,
                         [call('SELECT * FROM operations WHERE id=?', (self.ident,))])
        self.reader.assert_not_called()

    def test_empty_first_binding_writes_exact_owner_and_retained_binding_is_idempotent(self):
        self.row = None
        self.assertIsNone(issue.bind(self.ledger, self.plan, self.reference, existed=False))
        self.assertEqual(self.ledger.db.execute.call_args_list,
            [call('SELECT * FROM operations WHERE id=?', (self.ident,))] +
            [call('SELECT 1 FROM ' + table + ' LIMIT 1') for table in issue._TABLES] +
            [call('INSERT INTO operations(id,kind,input,state,result) VALUES(?,?,?,?,?)',
                  (self.ident, 'issue_prepare_binding', self.plan['fingerprint'], 'complete', self.reference))])
        self.ledger.transaction.assert_called_once_with()
        self.row = copy.deepcopy(self.owner)
        self.ledger.db.execute.reset_mock()
        self.assertIsNone(issue.bind(self.ledger, self.plan, self.reference, existed=True))
        self.assertEqual(self.ledger.db.execute.call_args_list,
            [call('SELECT * FROM operations WHERE id=?', (self.ident,)), call('SELECT 1 FROM groups LIMIT 1')])
        self.reader.assert_called_once_with(self.root, self.reference)

    def test_binding_verification_uses_readonly_owner_and_refuses_absence(self):
        context = MagicMock()
        context.__enter__.return_value = self.ledger
        with patch.object(core, 'Ledger', return_value=context) as ledger:
            self.assertIsNone(issue.verify_binding(self.root, self.plan, self.reference))
            ledger.assert_called_once_with(self.root, 'owned_run', None, read_only=True)
            self.row = None
            with self.assertRaisesRegex(ValueError, 'ownership missing'):
                issue.verify_binding(self.root, self.plan, self.reference)
        self.ledger.transaction.assert_not_called()
