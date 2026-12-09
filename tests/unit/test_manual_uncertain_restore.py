"""Unresolved original split publication survives actual suite loss and restore.

Git, ledgers, immutable artifacts and backup/restore are real. Gate answers,
session delivery and remote responses are SCRIPTED. This is no engine/native,
live GitHub, provider or released-runtime qualification.
"""
import copy
import json
from collections import Counter

from test_installed_manual_split_restore import ManualSplitRestore
from prfix import publishing, splitting


class UncertainPublicationRestore(ManualSplitRestore):
    test_pending_proposal_and_decline_restore_original_authority_without_new_assessment = None
    test_applied_split_and_uncertain_publication_restore_without_rebuild_or_resend = None

    def test_not_landed_original_publication_stays_uncertain_after_restore_without_resend(self):
        plan, ledger, first = self.proposal()
        answer = self.answer(first)
        built = splitting.build(self.root, self.github, ledger, plan, answer)
        for item in built['items']:
            splitting.validate(self.root, self.github, ledger, plan,
                               {'operation': built['operation'], 'commit': item['commit']})
        applied = splitting.apply(self.root, self.github, ledger, plan, {})
        self.assertEqual(applied['report']['approval'], answer)
        items = self.listed(plan, ledger)['items']
        self.assertEqual([item['kind'] for item in items], ['split_push', 'split_pr', 'push'])
        ledger.reserve('original-publication', 'original-assessment', 1)
        original_end = ledger.deadline('original-publication', 300)
        original_claim = self.claim(plan, ledger)
        proposal_bytes = (self.namespace / first['proposal']).read_bytes()
        self.published(plan, ledger, items[0])
        self.github.fault = 'before'
        with self.assertRaisesRegex(OSError, 'fixture response lost before effect'):
            self.published(plan, ledger, items[1])
        self.github.fault = None
        self.assertEqual((self.writes(), self.pushes(), len(self.github.pulls)), (1, 1, 1))
        self.assertEqual(self.remote_head('change'), self.commit)
        self.assertEqual(self.remote_head('split/notes'), applied['report']['splits'][0]['commit'])
        original = dict(ledger.db.execute('SELECT * FROM publication_intents WHERE id=?',
                                         (items[1]['id'],)).fetchone())
        self.assertEqual(original['state'], 'pending')
        frozen_effects = self.effects()

        # Two fresh helper sessions encounter the same unanswered original;
        # neither suite restore nor a read-only negative result proves failure.
        for _ in range(2):
            tables = [r['name'] for r in ledger.db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            rows = {name: [tuple(r) for r in ledger.db.execute('SELECT * FROM ' + name + ' ORDER BY rowid')]
                    for name in tables}
            ledger = self.restored(plan, ledger)
            for name, saved in rows.items():
                self.assertEqual([tuple(r) for r in ledger.db.execute('SELECT * FROM ' + name + ' ORDER BY rowid')], saved)
            self.assertEqual((self.namespace / first['proposal']).read_bytes(), proposal_bytes)
            self.assertEqual(ledger.deadline('original-publication', 10000), original_end)
            self.assertEqual(ledger.reserve('original-publication', 'original-assessment', 100), 1)
            with self.assertRaisesRegex(ValueError, 'retained allowance exhausted'):
                ledger.reserve('original-publication', 'replacement-assessment', 100)
            with self.assertRaisesRegex(publishing.PublicationError, 'original publication remains unresolved'):
                publishing.publication_recover(self.root, self.github, ledger, plan, {'id': items[1]['id']})
            with self.assertRaisesRegex(publishing.PublicationError, 'until every split pull request is applied'):
                publishing.publication_prepare(self.root, self.github, ledger, plan, {'proposal': items[2]})
            retained = dict(ledger.db.execute('SELECT * FROM publication_intents WHERE id=?',
                                            (items[1]['id'],)).fetchone())
            self.assertEqual(retained, original)
            self.assertEqual(self.effects(), frozen_effects)
            self.assertEqual(self.claim(plan, ledger), original_claim)
            self.assertFalse(original_claim['invoke'])
            self.assertEqual(self.sessions, Counter({'assess-scope': 1}))

        # Deliver the exact original SCRIPTED remote request late. This explicit
        # fixture event is not a workflow resend and is counted independently.
        self.github.request('POST', 'repos/owner/repo/pulls', copy.deepcopy(json.loads(original['value'])['payload']))
        self.assertEqual((self.writes(), self.pushes(), len(self.github.pulls)), (2, 1, 2))
        recovered = publishing.publication_recover(self.root, self.github, ledger, plan, {'id': items[1]['id']})
        self.assertEqual(recovered['receipt']['result']['number'], 8)
        self.assertEqual(self.remote_head('change'), self.commit)
        self.published(plan, ledger, items[2])
        self.assertEqual((self.remote_head('change'), self.pushes(), self.writes()),
                         (applied['report']['source']['head'], 2, 2))
        done = self.effects()
        for item in items:
            self.published(plan, ledger, item)
        self.assertEqual(self.effects(), done)
        self.assertEqual(self.sessions, Counter({'assess-scope': 1}))
