"""Canonical snapshot evidence accepts the source's two exact payload shapes."""
import json
import sqlite3
import tempfile
import time
import unittest

from tests import installed_feedback_evidence as evidence
from tests import test_installed_feedback_component as original


class SnapshotRequestEntryEvidence(unittest.TestCase):
    def fixture(self, directory, *, entry=None):
        factory = original.FeedbackBoundaryContract()
        component = factory.component(directory)
        value = factory.production_snapshot_fixture(component, snapshot_entry=entry)
        return component, value

    def capture(self, component, value):
        # The original collector's complete SQLite/reference cut and 1.5s
        # absolute budget apply; this is not just a payload-parser exercise.
        return evidence.Closure(component.base, component.namespace,
            component.evidence / 'closure', time.monotonic() + 1.5).capture(
                value['engine'], value['root']['id'])

    def replace_payload(self, value, payload):
        with sqlite3.connect(value['engine']) as database:
            record = json.loads(database.execute(
                'SELECT record FROM action_attempts WHERE attempt_id=?',
                ('snapshot-attempt',)).fetchone()[0])
            record['input']['payload'] = payload
            database.execute('UPDATE action_attempts SET record=? WHERE attempt_id=?',
                (json.dumps(record), 'snapshot-attempt'))

    def test_actual_optional_entry_and_legacy_snapshot_capture(self):
        # Both outputs are produced by the unchanged action.handle entrypoint.
        # The second shape is the one emitted by workflows/main.yml.
        for entry in (None, 'dk-ci', ''):
            with self.subTest(entry=entry), tempfile.TemporaryDirectory() as directory:
                component, value = self.fixture(directory, entry=entry)
                captured = self.capture(component, value)
                payload = captured['action_records'][0]['input']['payload']
                self.assertEqual(payload, {'request': value['reference'],
                    **({'entry': entry} if entry is not None else {})})
                self.assertEqual(captured['ledgers'], [])
                self.assertEqual(len(captured['preparation_receipts']), 2)
                self.assertIn(value['reference'], captured['references'])
                self.assertIn(value['snapshot'], captured['references'])
                self.assertEqual(len(captured['references']), 3)
                self.assertEqual(captured['ledger_not_created_yet'], [{
                    'logical_run': 'snapshot-only',
                    'ledger': original.fixture.digest(b'snapshot-only') + '.sqlite',
                    'proof': 'owned snapshot_request input; no completed prepare/plan/downstream creation promise'}])

    def test_payload_shape_and_entry_type_refusals(self):
        injuries = ({'entry': 'dk-ci'}, {}, [],
            {'request': None, 'entry': 'dk-ci'},
            {'request': 'REFERENCE', 'entry': None},
            {'request': 'REFERENCE', 'entry': 1},
            {'request': 'REFERENCE', 'entry': True},
            {'request': 'REFERENCE', 'entry': []},
            {'request': 'REFERENCE', 'entry': {}},
            {'request': 'REFERENCE', 'entry': 'dk-ci', 'extra': True})
        for injury in injuries:
            with self.subTest(injury=injury), tempfile.TemporaryDirectory() as directory:
                component, value = self.fixture(directory, entry='dk-ci')
                payload = {key: value['reference'] if item == 'REFERENCE' else item
                           for key, item in injury.items()} if isinstance(injury, dict) else injury
                self.replace_payload(value, payload)
                with self.assertRaisesRegex(ValueError, 'snapshot request requires its literal owned request reference'):
                    self.capture(component, value)

    def test_retained_ci_request_and_two_field_payload_capture(self):
        # Fixed, non-secret request bytes from the failed E613 fixture. Re-run
        # only snapshot preparation locally; no workflow or GitHub is invoked.
        request = {'authorizations': {},
            'instructions': 'Observe exact-head fixture CI within its original retained windows. '
                'Do not repair, rerun, approve, publish, push or merge.',
            'logical_run': 'pr_73b57294c2fbcfb95caadde62c06f478',
            'pr': 'https://github.com/fixture/one-leaf/pull/17'}
        with tempfile.TemporaryDirectory() as directory:
            factory = original.FeedbackBoundaryContract()
            component = factory.component(directory)
            value = factory.production_snapshot_fixture(component,
                snapshot_entry='dk-ci', **request)
            self.assertEqual(value['reference'],
                'requests/9e0dfa7e59009b90bcc8d45c8166626f76d98fb5cd08d96e8577881c372886c1.json')
            captured = self.capture(component, value)
            self.assertEqual(captured['action_records'][0]['input']['payload'],
                {'request': value['reference'], 'entry': 'dk-ci'})
            self.assertIn(value['reference'], captured['references'])
            self.assertEqual(captured['ledgers'], [])
            self.assertEqual(len(captured['preparation_receipts']), 2)
            self.assertEqual(captured['ledger_not_created_yet'][0]['logical_run'],
                request['logical_run'])

    def test_foreign_and_malformed_literal_references_refuse(self):
        for reference in ('/tmp/requests/' + 'a' * 64 + '.json',
                'requests/../' + 'a' * 64 + '.json', 'requests/not-a-digest.json',
                'artifacts/' + 'a' * 64 + '.json', 'requests/' + 'a' * 64 + '.json'):
            with self.subTest(reference=reference), tempfile.TemporaryDirectory() as directory:
                component, value = self.fixture(directory, entry='dk-ci')
                self.replace_payload(value, {'request': reference, 'entry': 'dk-ci'})
                with self.assertRaises((ValueError, FileNotFoundError)):
                    self.capture(component, value)

    def test_optional_entry_does_not_relax_canonical_request_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            component, value = self.fixture(directory, entry='dk-ci')
            (component.namespace / value['reference']).write_bytes(b'{"foreign":true}')
            with self.assertRaisesRegex(ValueError, 'content-addressed evidence body differs'):
                self.capture(component, value)

    def test_optional_entry_does_not_relax_physical_request_ownership(self):
        for injury in ('symlink', 'hardlink'):
            with self.subTest(injury=injury), tempfile.TemporaryDirectory() as directory:
                component, value = self.fixture(directory, entry='dk-ci')
                path = component.namespace / value['reference']
                foreign = component.base / 'foreign.json'; foreign.write_bytes(path.read_bytes())
                if injury == 'symlink':
                    path.unlink(); path.symlink_to(foreign)
                else:
                    foreign.unlink(); foreign.hardlink_to(path)
                with self.assertRaises(ValueError):
                    self.capture(component, value)

    def test_optional_entry_does_not_forgive_completed_prepare_ledger(self):
        with tempfile.TemporaryDirectory() as directory:
            factory = original.FeedbackBoundaryContract()
            component = factory.component(directory)
            value = factory.production_prepare_fixture(component)
            self.replace_payload(value, {'request': value['reference'], 'entry': 'dk-ci'})
            value['ledger'].unlink()
            with self.assertRaisesRegex(ValueError, 'application ledger missing'):
                self.capture(component, value)

    def test_optional_entry_does_not_relax_original_limits_or_deadline(self):
        self.assertEqual((evidence.MAX_BODY, evidence.MAX_BYTES, evidence.MAX_ROWS,
            evidence.MAX_NODES, evidence.MAX_DEPTH, evidence.MAX_FILES),
            (1 << 20, 8 << 20, 512, 50000, 32, 128))
        with tempfile.TemporaryDirectory() as directory:
            component, value = self.fixture(directory, entry='dk-ci')
            collector = evidence.Closure(component.base, component.namespace,
                component.evidence / 'closure', time.monotonic() - 1)
            with self.assertRaises(TimeoutError):
                collector.capture(value['engine'], value['root']['id'])
