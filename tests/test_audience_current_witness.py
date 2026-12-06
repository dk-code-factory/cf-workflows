"""Exact CURRENT witness derivative; no engine, provider, image or workflow."""
import copy
import hashlib
import json
import unittest
from unittest.mock import patch

from tests import audience_current_witness as current
from tests import public_entry_reply_fixture as historical
from tests.ci_grant_witness import closed_schedule


class AudienceCurrentWitness(unittest.TestCase):
    def original_prefix(self):
        old = current._load(current.ROOT / 'public_entry_reply/expected-gh.json', current.PREFIX_SHA)
        return [(row['argv'], None if row['body'] is None else historical.canonical(row['body']))
                for phase in old['phases'] for _ in range(phase['captures']) for row in old['capture']]

    def test_prefix_removes_only_second_capture_of_the_original_audience_claim(self):
        old = self.original_prefix()
        expected, schedule = current.prefix()
        self.assertEqual(len(old), 98)
        self.assertEqual(expected, old[:91])
        self.assertEqual(len(schedule), 13)
        closed_schedule(expected, expected, schedule)

    def test_both_full_cases_omit_only_the_two_fixed_duplicate_epochs(self):
        old = current._load(current.ROOT / 'public_entry_reply_full/expected-gh-full.json', current.FULL_SHA)
        for case in ('success', 'lost-ack'):
            with self.subTest(case=case):
                before = old['cases'][case]
                value = current.full(case)
                self.assertEqual(before['call_count'], 233)
                self.assertEqual(value['call_count'], 219)
                self.assertEqual(value['commands'], before['commands'][:91]
                                 + before['commands'][98:105] + before['commands'][112:])
                self.assertEqual({k: v for k, v in value.items() if k not in {'commands', 'schedule', 'call_count'}},
                                 {k: v for k, v in before.items() if k not in {'commands', 'schedule', 'call_count'}})

    def test_historical_bytes_and_original_effect_permissions_stay_unchanged(self):
        prefix = current.ROOT / 'public_entry_reply/expected-gh.json'
        full = current.ROOT / 'public_entry_reply_full/expected-gh-full.json'
        self.assertEqual(hashlib.sha256(prefix.read_bytes()).hexdigest(), current.PREFIX_SHA)
        self.assertEqual(hashlib.sha256(full.read_bytes()).hexdigest(), current.FULL_SHA)
        self.assertEqual(sum(row['captures'] for row in json.loads(prefix.read_bytes())['phases']), 14)
        self.assertEqual(current.full('success')['post_count'], 1)
        self.assertEqual(current.full('lost-ack')['original_obligations'], ['comment:400'])

    def test_missing_extra_changed_and_reordered_current_requests_refuse(self):
        expected, schedule = current.prefix()
        injuries = [expected[:-1], expected + expected[-1:], copy.deepcopy(expected), copy.deepcopy(expected)]
        injuries[2][0] = (['api', '--method', 'DELETE', 'foreign'], None)
        injuries[3][0], injuries[3][1] = injuries[3][1], injuries[3][0]
        for rows in injuries:
            with self.subTest(rows=len(rows)), self.assertRaises(ValueError):
                closed_schedule(rows, expected, schedule)

    def test_changed_designated_duplicate_cannot_be_discarded(self):
        old = self.original_prefix()
        old[91] = (['foreign'], None)
        with self.assertRaisesRegex(ValueError, 'same-operation duplicate'):
            current._derive(old, historical.witness_schedule(), full=False)

    def test_serial_or_partial_replacement_of_designated_epoch_refuses(self):
        old = self.original_prefix()
        schedule = historical.witness_schedule()
        schedule[-1] = {'serial': list(range(91, 98))}
        with self.assertRaisesRegex(ValueError, 'designated complete capture'):
            current._derive(old, schedule, full=False)

    def test_wrong_count_case_and_nonboolean_selection_refuse(self):
        with self.assertRaisesRegex(ValueError, 'fixed original Reply case'):
            current.full('other')
        for old, selected in [(self.original_prefix()[:-1], False), (self.original_prefix(), 0)]:
            with self.subTest(selected=selected), self.assertRaisesRegex(ValueError, 'fixed historical'):
                current._derive(old, historical.witness_schedule(), full=selected)

    def test_changed_historical_bytes_refuse_before_derivative(self):
        with patch.object(current.Path, 'read_bytes', return_value=b'{}'):
            with self.assertRaisesRegex(ValueError, 'unchanged historical'):
                current.full('success')


if __name__ == '__main__':
    unittest.main()
