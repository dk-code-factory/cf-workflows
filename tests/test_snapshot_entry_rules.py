"""Snapshot action grammar uses literal records before any evidence acquisition."""
import unittest

from tests import installed_feedback_evidence as evidence


class SnapshotEntryRules(unittest.TestCase):
    def collector(self):
        collector = evidence.Closure.__new__(evidence.Closure)
        collector.snapshot_requests = set()
        collector.logical_runs = set()
        collector.ledger_producer_seen = False
        return collector

    def observe(self, payload):
        collector = self.collector()
        collector.action_producers([{'input': {'operation': 'snapshot_request', 'payload': payload}}])
        return collector

    def test_optional_entry_and_legacy_payloads_keep_exact_request_identity(self):
        for entry in (None, '', 'dk-ci', 'dk-pr-fix'):
            payload = {'request': 'requests/' + 'a' * 64 + '.json'}
            if entry is not None:
                payload['entry'] = entry
            with self.subTest(entry=entry):
                collector = self.observe(payload)
                self.assertEqual(collector.snapshot_requests, {'a' * 64})
                self.assertEqual(collector.logical_runs, set())
                self.assertIs(collector.ledger_producer_seen, False)

    def test_payload_shape_and_entry_type_refusals(self):
        reference = 'requests/' + 'a' * 64 + '.json'
        injuries = ({'entry': 'dk-ci'}, {}, [], {'request': None, 'entry': 'dk-ci'},
            *({'request': reference, 'entry': entry} for entry in (None, 1, True, [], {})),
            {'request': reference, 'entry': 'dk-ci', 'extra': True})
        for injury in injuries:
            with self.subTest(injury=injury), self.assertRaisesRegex(ValueError,
                    'snapshot request requires its literal owned request reference'):
                self.observe(injury)

    def test_foreign_and_malformed_literal_references_refuse(self):
        for reference in ('/tmp/requests/' + 'a' * 64 + '.json',
                'requests/../' + 'a' * 64 + '.json', 'requests/not-a-digest.json',
                'artifacts/' + 'a' * 64 + '.json', 'requests/' + 'A' * 64 + '.json'):
            with self.subTest(reference=reference), self.assertRaisesRegex(ValueError,
                    'snapshot request requires its literal owned request reference'):
                self.observe({'request': reference, 'entry': 'dk-ci'})

    def test_distinct_request_limit_and_repeated_original_identity(self):
        collector = self.collector()
        def action(number):
            return {'input': {'operation': 'snapshot_request',
                'payload': {'request': 'requests/' + format(number, '064x') + '.json'}}}
        collector.action_producers([action(i) for i in range(evidence.MAX_FILES)])
        collector.action_producers([action(0)])
        self.assertEqual(len(collector.snapshot_requests), evidence.MAX_FILES)
        with self.assertRaisesRegex(ValueError, 'evidence snapshot request limit'):
            collector.action_producers([action(evidence.MAX_FILES)])
