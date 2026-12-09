"""Approved manual split survives real suite backup/loss/restore before apply.

Git, immutable artifacts, ledgers, validation commands and suite recovery are real.
Gate answers, session delivery and GitHub responses are SCRIPTED; this does not
qualify an engine input gate, native/provider session or live remote publication.
"""
import copy
from collections import Counter
from unittest import mock

from test_installed_manual_split_restore import ManualSplitRestore
from prfix import app, publishing, splitting


class ApprovedBeforeApply(ManualSplitRestore):
    test_pending_proposal_and_decline_restore_original_authority_without_new_assessment = None
    test_applied_split_and_uncertain_publication_restore_without_rebuild_or_resend = None

    def test_approved_build_restores_original_evidence_and_validation_barriers(self):
        plan, ledger, first = self.proposal()
        answer = self.answer(first)
        foreign = copy.deepcopy(answer)
        foreign['evidence_id'] = 'SCRIPTED-foreign-attempt'
        before = self.effects()
        with self.assertRaises(ValueError):
            splitting.build(self.root, self.github, ledger, plan, foreign)
        self.assertEqual(self.effects(), before)
        built = self.invoke_build(plan, 'original-approved-answer', answer)
        self.assertEqual((built['status'], built['approval']), ('built', answer))
        self.assertEqual(self.effects()[:3], before[:3])
        self.assertEqual(self.listed(plan, ledger)['items'], [])
        proposal_bytes = (self.namespace / first['proposal']).read_bytes()
        original_claim = self.claim(plan, ledger)
        ledger.reserve('original-approval', 'original-assessment', 1)
        original_end = ledger.deadline('original-approval', 300)
        with splitting.Store(self.root, plan) as store:
            operation = store.get(built['operation'])
            retained = {table: [tuple(row) for row in store.db.execute('SELECT * FROM ' + table)]
                        for table in ('meta', 'operations', 'validations')}
        self.assertEqual(operation['state'], 'built')
        self.assertEqual(operation['value']['report']['approval'], answer)
        self.assertEqual(retained['validations'], [])
        after_build = self.effects()

        ledger = self.restored(plan, ledger)
        self.assertEqual((self.namespace / first['proposal']).read_bytes(), proposal_bytes)
        self.assertEqual(ledger.deadline('original-approval', 10000), original_end)
        self.assertEqual(ledger.reserve('original-approval', 'original-assessment', 100), 1)
        with self.assertRaisesRegex(ValueError, 'retained allowance exhausted'):
            ledger.reserve('original-approval', 'another-assessment', 100)
        with splitting.Store(self.root, plan) as store:
            self.assertEqual(store.get(built['operation']), operation)
            for table, rows in retained.items():
                self.assertEqual([tuple(row) for row in store.db.execute('SELECT * FROM ' + table)], rows)
        self.assertEqual(self.invoke_build(plan, 'original-approved-answer', answer), built)
        # Original pending lookup precedes a new answer and a fresh assessment.
        # A foreign replacement cannot overwrite the already retained approval.
        with mock.patch.object(app, '_snapshot', side_effect=AssertionError('fresh assessment after restore')):
            resumed = splitting.build(self.root, self.github, ledger, plan, foreign)
        self.assertEqual((resumed['status'], resumed['operation'], resumed['items'], resumed['approval']),
                         ('pending', built['operation'], built['items'], answer))
        self.assertEqual(self.effects(), after_build)  # No rebuilt Git objects or remote write.
        self.assertEqual(self.claim(plan, ledger), original_claim)
        self.assertFalse(original_claim['invoke'])
        self.assertEqual(self.sessions, Counter({'assess-scope': 1}))

        with self.assertRaisesRegex(ValueError, 'no validation result; nothing was moved'):
            splitting.apply(self.root, self.github, ledger, plan, {})
        with self.assertRaisesRegex(ValueError, 'new intermediate commits'):
            splitting.validate(self.root, self.github, ledger, plan,
                               {'operation': built['operation'], 'commit': self.commit})
        self.assertEqual(self.effects(), after_build)
        self.assertEqual(self.listed(plan, ledger)['items'], [])
        for item in resumed['items']:
            result = splitting.validate(self.root, self.github, ledger, plan,
                                        {'operation': built['operation'], 'commit': item['commit']})
            self.assertEqual(result['state'], 'passed')
        applied = splitting.apply(self.root, self.github, ledger, plan, {})
        self.assertEqual((applied['status'], applied['operation'], applied['report']['approval']),
                         ('prepared', built['operation'], answer))
        items = self.listed(plan, ledger)['items']
        self.assertEqual([item['kind'] for item in items], ['split_push', 'split_pr', 'push'])
        with self.assertRaisesRegex(Exception, 'until every split pull request is applied'):
            publishing.publication_prepare(self.root, self.github, ledger, plan, {'proposal': items[2]})
        self.assertEqual((self.writes(), self.pushes()), (0, 0))
        for item in items:
            self.published(plan, ledger, item)
        self.assertEqual((self.remote_head('change'), self.pushes(), self.writes(), self.sessions),
                         (applied['report']['source']['head'], 2, 1, Counter({'assess-scope': 1})))
