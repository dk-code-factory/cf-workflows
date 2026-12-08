"""Decisions publication uncertainty survives real suite backup/loss/restore.

The remote service and native session delivery use the existing SCRIPTED
fixtures. These checks run no engine, provider or real GitHub operation. Every
database is created by this disposable test; no retained runtime DB is opened.
"""
import copy
import os
import shutil
from unittest.mock import patch

from test_decisions import API, PR, Fixture, Publish
from cf_workflows import decisions, recovery
from prfix.core import Ledger as RunLedger
from prfix.publication import Publication


class PublicationRestore(Fixture):
    def setUp(self):
        super().setUp()
        self.home = self.base / 'suite-home'
        self.state = self.home / recovery.SUITE_DIR / 'repositories' / ('0' * 32)
        self.state.mkdir(parents=True, mode=0o700)
        environment = patch.dict(os.environ, {'CF_WORKFLOWS_STATE': str(self.state)})
        environment.start()
        self.addCleanup(environment.stop)

    def open_publication(self, admitted):
        run = admitted['snapshot']['request']['logical_run']
        runs = RunLedger(self.repo, run, PR)
        self.addCleanup(runs.close)
        ledger = decisions.Ledger(decisions.ledger_path(self.state, run), logical_run=run, pr=PR)
        self.addCleanup(ledger.close)
        publisher = Publication(runs, self.github, self.repo, decisions.publication_plan(admitted),
                                source_validator=decisions.source_validator(ledger))
        return runs, ledger, publisher

    @staticmethod
    def rows(ledger):
        tables = [row[0] for row in ledger.db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {table: [tuple(row) for row in ledger.db.execute('SELECT * FROM "' + table + '" ORDER BY rowid')]
                for table in tables}

    def exercise_lost_ack(self, fault):
        admitted = self.admit(authorize=True, run='decision-publication-' + fault)
        self.assertEqual(admitted['preflight'], 'admitted', admitted)
        original_admission = copy.deepcopy(admitted['snapshot'])
        runs, ledger, publisher = self.open_publication(admitted)
        report = Publish.settled(self, admitted, ledger, API)
        runs.reserve('decision-publication', 'original-write', 1)
        end = runs.deadline('decision-publication', 120)
        original_body = self.github.ev['metadata']['body']
        self.github.fault = fault
        first = decisions.publish(admitted, report, publisher=publisher, audience=Publish.audience)
        self.assertEqual(first['status'], 'pending', first)
        self.assertEqual(self.github.counts['write'], 1)
        events = [item['event'] for item in publisher.events(first['intent'])]
        self.assertEqual(events.count('dispatch'), 1)
        self.assertEqual(events[-1], 'error')
        self.assertNotIn('response', events)
        self.assertNotIn('applied', events)
        before = {'run': self.rows(runs), 'decisions': self.rows(ledger)}
        sessions = dict(self.engine.sessions)
        observed_body = self.github.ev['metadata']['body']
        if fault == 'after':
            self.assertIn('decision api-compat', observed_body)
            self.assertEqual(observed_body[:len(original_body)], original_body)
            self.assertTrue(observed_body[len(original_body):].startswith('\n\n## Decisions\n\n'))
        else:
            self.assertEqual(observed_body, original_body)
        runs.close()
        ledger.close()

        destination = self.base / 'backup'
        manifest = recovery.backup(self.home, destination)
        self.assertIsNone(manifest['engine'])
        self.assertEqual({record['store'] for record in manifest['stores'].values()}, {'run', 'decisions'})
        shutil.rmtree(self.home / recovery.SUITE_DIR)
        self.assertFalse(self.state.exists())
        restored = recovery.restore(destination, self.home)
        self.assertIsNone(restored['engine'])
        self.assertEqual([entry['publications'] for entry in restored['runs'].values()], [[first['intent']]])
        runs, ledger, publisher = self.open_publication(admitted)
        self.assertEqual({'run': self.rows(runs), 'decisions': self.rows(ledger)}, before)
        self.assertEqual(runs.deadline('decision-publication', 10000), end)
        self.assertEqual(runs.reserve('decision-publication', 'original-write', 100), 1)
        with self.assertRaisesRegex(ValueError, 'retained allowance exhausted'):
            runs.reserve('decision-publication', 'new-write', 100)
        self.github.fault = None

        for _ in range(2):
            reused = self.reconcile(admitted, ledger)
            self.assertEqual((reused['session'], reused['claim'], reused['result_ref']),
                             (False, report['claim'], report['result_ref']))
            settled = decisions.publish(admitted, reused, publisher=publisher, audience=Publish.audience)
            self.assertEqual((settled['status'], settled['intent']),
                             ('applied' if fault == 'after' else 'pending', first['intent']), settled)
            self.assertEqual(self.github.counts['write'], 1, 'uncertain publication is never resent')
            self.assertEqual(dict(self.engine.sessions), sessions, 'restore reuses the original session result')
            self.assertEqual(admitted['snapshot'], original_admission)
            self.assertEqual(self.github.ev['metadata']['body'], observed_body)
        row = runs.db.execute('SELECT state FROM publication_intents WHERE id=?', (first['intent'],)).fetchone()
        self.assertEqual(row[0], 'applied' if fault == 'after' else 'pending')
        self.assertEqual(runs.deadline('decision-publication', 10000), end)
        self.assertEqual(len(runs.db.execute('SELECT * FROM publication_intents').fetchall()), 1)

    def test_lost_write_ack_is_read_back_after_backup_loss_and_restore(self):
        self.exercise_lost_ack('after')

    def test_unobserved_write_remains_uncertain_after_backup_loss_and_restore(self):
        self.exercise_lost_ack('before')
