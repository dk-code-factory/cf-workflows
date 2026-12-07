"""Installed Decisions question/answer retention with real suite backup/restore.

GitHub and input-gate deliveries are SCRIPTED, as in the existing installed
helper fixture. These checks run no engine, native session or real input gate.
All databases belong to this disposable test; no retained runtime DB is opened.
"""
import os
import shutil
from unittest.mock import patch

from test_dk_pr_fix_decisions import Fixture, contradiction, decision, result
from cf_workflows import admission, dk_pr_fix, recovery
from prfix import decisions


class QuestionRestore(Fixture):
    def setUp(self):
        super().setUp()
        self.ledger.close()
        self.home = self.root.parent / (self.root.name + '-suite-home')
        self.addCleanup(shutil.rmtree, self.home, True)
        namespace = self.home / recovery.SUITE_DIR / 'repositories' / ('0' * 32)
        namespace.mkdir(parents=True, mode=0o700)
        marker = namespace / dk_pr_fix.STATE_MARKER
        marker.write_bytes(admission.canonical({'format': dk_pr_fix.STATE_FORMAT}))
        marker.chmod(0o600)
        self.state_dir = str(namespace)
        environment = patch.dict(os.environ, {'CF_WORKFLOWS_STATE': self.state_dir})
        environment.start()
        self.addCleanup(environment.stop)
        self.ledger = self.open()
        self.restores = 0

    def restored(self):
        # These are real helper rows, not a snapshot of a scripted engine.
        tables = ('reservations', 'deadlines', 'extensions')
        retained = {table: [tuple(row) for row in self.ledger.db.execute('SELECT * FROM ' + table)]
                    for table in tables}
        self.ledger.close()
        self.restores += 1
        destination = self.home.parent / (self.home.name + '-backup-' + str(self.restores))
        self.addCleanup(shutil.rmtree, destination, True)
        manifest = recovery.backup(self.home, destination)
        shutil.rmtree(self.home / recovery.SUITE_DIR)
        self.assertFalse((self.home / recovery.SUITE_DIR).exists())
        recovery.restore(destination, self.home)
        self.ledger = self.open()
        self.assertTrue(manifest['stores'])
        self.assertIsNone(manifest['engine'])
        for table, rows in retained.items():
            self.assertEqual([tuple(row) for row in self.ledger.db.execute('SELECT * FROM ' + table)], rows)

    def test_pending_question_and_lost_answer_ack_keep_original_authority_after_restore(self):
        claimed = self.claim()
        contested = result([
            decision('cache-memory', 'settled', ['comment:50'], subject='cache'),
            decision('cache-sqlite', 'settled', ['comment:51'], subject='cache')], [
            contradiction('cache', ['cache-memory', 'cache-sqlite'], ['comment:50', 'comment:51'])])
        accepted = self.submit(claimed, contested)
        self.assertTrue(accepted['complete'], accepted)
        gate = self.helper('gate', {'task': 'task_decisions'})
        self.assertTrue(gate['ask'])
        self.assertEqual(gate['evidence_id'], claimed['claim'])
        self.assertEqual([item['id'] for item in gate['payload']['contradictions']], ['cache'])
        self.ledger.reserve('decisions-answer', 'original-delivery', 1)
        end = self.ledger.deadline('decisions-question', 120)

        # Pending suite loss preserves the same report and question; no fresh
        # reconciliation or downstream writing claim becomes available.
        self.restored()
        self.assertEqual(self.helper('gate', {'task': 'task_decisions'}), gate)
        reused = self.claim()
        self.assertEqual((reused['invoke'], reused['claim'], reused['report']),
                         (False, claimed['claim'], accepted['report']))
        with self.assertRaisesRegex(ValueError, 'blocked by unresolved decisions'):
            self.claim('task_address')
        self.assertEqual(self.sessions, 1)

        answer = {'answer': 'Keep it in memory.', 'answer_id': 'original-delivery',
                  'gate_id': 'SCRIPTED-original-gate', 'evidence_id': gate['evidence_id']}
        with self.assertRaisesRegex(decisions.DecisionError, 'another reconciliation result'):
            self.helper('answer', {**answer, 'evidence_id': 'claim_foreign'})

        # Lose only the delivery ACK after the real helper committed its answer.
        # No gate/engine response or native authority is manufactured here.
        def deliver_then_lose_ack():
            self.helper('answer', answer)
            raise OSError('SCRIPTED answer acknowledgment lost')

        with self.assertRaisesRegex(OSError, 'answer acknowledgment lost'):
            deliver_then_lose_ack()
        self.restored()
        self.assertEqual(self.helper('answer', answer)['evidence_id'], claimed['claim'])
        with self.assertRaisesRegex(decisions.DecisionError, 'already holds another answer'):
            self.helper('answer', {**answer, 'answer': 'Use SQLite.'})
        with self.assertRaisesRegex(decisions.DecisionError, 'already holds another answer'):
            self.helper('answer', {**answer, 'evidence_id': 'claim_foreign'})
        self.assertFalse(self.helper('gate')['ask'])
        self.assertEqual(self.ledger.deadline('decisions-question', 10000), end)
        self.assertEqual(self.ledger.reserve('decisions-answer', 'original-delivery', 100), 1)
        with self.assertRaisesRegex(ValueError, 'retained allowance exhausted'):
            self.ledger.reserve('decisions-answer', 'new-delivery', 100)

        refreshed = self.claim()
        context = refreshed['task_input']['decisions']
        self.assertNotEqual(refreshed['claim'], claimed['claim'])
        self.assertEqual([source['id'] for source in context['sources']].count('answer:original-delivery'), 1)
        self.assertEqual(context['subjects']['contradictions'], ['cache'])
        with self.assertRaisesRegex(ValueError, 'blocked by unresolved decisions'):
            self.claim('task_address')
        resolved = result([
            decision('cache-memory', 'settled', ['comment:50', 'answer:original-delivery'], subject='cache'),
            decision('cache-sqlite', 'excluded', ['answer:original-delivery'], subject='cache')], [
            contradiction('cache', ['cache-memory', 'cache-sqlite'], ['comment:50', 'comment:51'],
                          {'direction': 'memory', 'decision': 'cache-memory',
                           'sources': ['answer:original-delivery']})])
        final = self.submit(refreshed, resolved)
        self.assertTrue(final['complete'], final)
        self.assertEqual(self.helper('status')['dependent_work'], 'released')
        handed = self.claim('task_address')['task_input']['decisions']
        self.assertEqual([item['id'] for item in handed['commitments']], ['cache-memory'])
        self.assertEqual([item['id'] for item in handed['exceptions']], ['cache-sqlite'])
        self.assertEqual(handed['unresolved'], [])
        again = self.claim()
        self.assertEqual((again['invoke'], again['claim'], again['report']),
                         (False, refreshed['claim'], final['report']))
        self.assertEqual((self.sessions, self.restores, self.github.counts['write']), (2, 2, 0))
