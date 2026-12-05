"""Manual split recovery with real Git, ledgers, artifacts and suite backup/restore.

Gate answers and GitHub responses are SCRIPTED. No engine/native session, real
input gate, provider, public host entry or GitHub conformance is qualified here.
"""
import os
import shutil
from unittest import mock

from test_installed_manual_split_approval import Case
import action
from prfix import splitting, publishing
from prfix.core import artifact, canonical
from cf_workflows import dk_pr_fix, recovery


class ManualSplitRestore(Case):
    def setUp(self):
        super().setUp()
        self.home = self.root.parent / 'state home'
        self.namespace = self.home / recovery.SUITE_DIR / 'repositories' / ('0' * 32)
        self.namespace.mkdir(parents=True, mode=0o700)
        marker = self.namespace / dk_pr_fix.STATE_MARKER
        marker.write_bytes(canonical({'format': dk_pr_fix.STATE_FORMAT}))
        marker.chmod(0o600)
        patcher = mock.patch.dict(os.environ, {'CF_WORKFLOWS_STATE': str(self.namespace)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.restore_count = 0

    def restored(self, plan, ledger):
        """Close all helper writers, lose the original suite state and restore it."""
        budgets = {table: [tuple(row) for row in ledger.db.execute('SELECT * FROM ' + table)]
                   for table in ('reservations', 'deadlines', 'extensions')}
        for opened in self.ledgers:
            opened.close()
        self.ledgers.clear()
        self.restore_count += 1
        destination = self.root.parent / ('backup-' + str(self.restore_count))
        manifest = recovery.backup(self.home, destination)
        shutil.rmtree(self.home / recovery.SUITE_DIR)
        recovery.restore(destination, self.home)
        reopened = self.ledger(plan)
        for table, rows in budgets.items():
            self.assertEqual([tuple(row) for row in reopened.db.execute('SELECT * FROM ' + table)], rows)
        self.assertTrue(manifest['stores'])
        self.assertEqual(manifest['engine'], None)
        return reopened

    def invoke_build(self, plan, key, payload):
        envelope = {'protocol': 'action-v1', 'phase': 'execute',
                    'context': {'operation_key': key,
                                'execution_fingerprint': plan['execution_fingerprint']},
                    'input': {'operation': 'split_build',
                              'payload': {'plan': artifact(self.root, plan), **payload}}}
        return action.handle('invoke', envelope, self.root, self.github)['result']['output']

    def test_pending_proposal_and_decline_restore_original_authority_without_new_assessment(self):
        plan, ledger, first = self.proposal()
        ledger.reserve('restored-approval', 'original-proposal', 1)
        original_end = ledger.deadline('restored-approval', 300)
        before = self.effects()
        proposal_bytes = (self.namespace / first['proposal']).read_bytes()
        claim = self.claim(plan, ledger)
        self.assertEqual(self.invoke_build(plan, 'original-proposal', {}), first)
        ledger = self.restored(plan, ledger)
        self.assertEqual((self.namespace / first['proposal']).read_bytes(), proposal_bytes)
        resumed = self.invoke_build(plan, 'original-proposal', {})
        self.assertEqual(resumed, first)
        self.assertEqual(self.claim(plan, ledger)['claim'], claim['claim'])
        self.assertFalse(self.claim(plan, ledger)['invoke'])
        self.assertEqual(ledger.deadline('restored-approval', 10000), original_end)
        self.assertEqual(ledger.reserve('restored-approval', 'original-proposal', 100), 1)
        with self.assertRaisesRegex(ValueError, 'retained allowance exhausted'):
            ledger.reserve('restored-approval', 'new-proposal', 100)
        foreign = self.answer(first)
        foreign['evidence_id'] = 'SCRIPTED-foreign-attempt'
        with self.assertRaises(ValueError):
            splitting.build(self.root, self.github, ledger, plan, foreign)
        declined = self.invoke_build(plan, 'original-answer', self.answer(first, 'decline'))
        self.assertEqual((declined['status'], declined['approval'], declined.get('ask', False)),
                         ('proposed', 'declined', False))
        ledger = self.restored(plan, ledger)
        self.assertEqual(self.invoke_build(plan, 'restored-next-cycle', {}), declined)
        self.assertEqual(self.effects(), before)
        self.assertEqual(dict(self.sessions), {'assess-scope': 1})
        self.assertEqual(self.listed(plan, ledger)['items'], [])

    def test_applied_split_and_uncertain_publication_restore_without_rebuild_or_resend(self):
        plan, ledger, first = self.proposal()
        built = splitting.build(self.root, self.github, ledger, plan, self.answer(first))
        for item in built['items']:
            splitting.validate(self.root, self.github, ledger, plan,
                               {'operation': built['operation'], 'commit': item['commit']})
        applied = splitting.apply(self.root, self.github, ledger, plan, {})
        items = self.listed(plan, ledger)['items']
        self.assertEqual([item['kind'] for item in items], ['split_push', 'split_pr', 'push'])
        self.published(plan, ledger, items[0])
        self.github.fault = 'after'
        with self.assertRaisesRegex(OSError, 'fixture response lost'):
            self.published(plan, ledger, items[1])
        self.github.fault = None
        before = self.effects()
        original = ledger.db.execute('SELECT id,state FROM publication_intents WHERE id=?',
                                     (items[1]['id'],)).fetchone()
        self.assertEqual(original['state'], 'pending')
        ledger = self.restored(plan, ledger)
        resumed = splitting.build(self.root, self.github, ledger, plan, {})
        self.assertEqual((resumed['status'], resumed['operation']), ('applied', built['operation']))
        recovered = publishing.publication_recover(self.root, self.github, ledger, plan,
                                                   {'id': original['id']})
        self.assertEqual(recovered['receipt']['result']['number'], 8)
        self.assertEqual(self.effects(), before)
        self.assertEqual(self.listed(plan, ledger)['items'], items)
        self.published(plan, ledger, items[0])
        self.published(plan, ledger, items[1])
        self.assertEqual(self.effects(), before)
        self.assertEqual(self.sessions['assess-scope'], 1)
        self.published(plan, ledger, items[2])
        self.assertEqual((self.remote_head('change'), self.pushes(), self.writes()),
                         (applied['report']['source']['head'], 2, 1))
        completed = self.effects()
        for item in items:
            self.published(plan, ledger, item)
        self.assertEqual(self.effects(), completed)
