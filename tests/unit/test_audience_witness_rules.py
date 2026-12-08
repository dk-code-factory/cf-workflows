"""Finite witness derivation and schedule guards on explicit in-memory rows."""
import copy
import hashlib
from types import SimpleNamespace
import unittest

from tests import audience_current_witness as current
from tests.ci_grant_witness import closed_schedule


def witness_values(full=False):
    # Seven distinct metadata/viewer/branch positions. Repetition represents
    # separate capture epochs, never a transcript loaded from an old workflow.
    capture = [(['api', name], None) for name in
        ('metadata', 'viewer', 'comments', 'reviews', 'inline', 'threads', 'metadata')]
    epochs = 16 if full else 14
    commands = [copy.deepcopy(row) for _ in range(epochs) for row in capture]
    schedule = [{'capture': {'prefix': [start, start + 1],
        'branches': [[start + offset] for offset in (2, 3, 4, 5)], 'suffix': [start + 6]}}
        for start in range(0, epochs * 7, 7)]
    if full:
        commands.extend((['serial', str(index)], None) for index in range(112, 233))
        schedule.append({'serial': list(range(112, 233))})
    return commands, schedule


class AudienceWitnessRules(unittest.TestCase):
    def test_literal_prefix_and_full_derivations_remove_only_complete_designated_epochs(self):
        for full, count, removed in ((False, 91, set(range(91, 98))),
                (True, 219, set(range(91, 98)) | set(range(105, 112)))):
            commands, schedule = witness_values(full)
            original = copy.deepcopy((commands, schedule))
            result, derived = current._derive(commands, schedule, full=full)
            with self.subTest(full=full):
                self.assertEqual(result, [row for index, row in enumerate(commands) if index not in removed])
                self.assertEqual(len(result), count)
                self.assertEqual(len(derived), len(schedule) - (2 if full else 1))
                closed_schedule(result, result, derived)
                self.assertEqual((commands, schedule), original)

    def test_missing_extra_changed_and_reordered_current_requests_refuse(self):
        old, original_schedule = witness_values()
        expected, schedule = current._derive(old, original_schedule, full=False)
        injuries = [expected[:-1], expected + expected[-1:], copy.deepcopy(expected), copy.deepcopy(expected)]
        injuries[2][0] = (['api', '--method', 'DELETE', 'foreign'], None)
        injuries[3][0], injuries[3][1] = injuries[3][1], injuries[3][0]
        for rows in injuries:
            with self.subTest(rows=len(rows)), self.assertRaises(ValueError): closed_schedule(rows, expected, schedule)

    def test_changed_designated_duplicate_cannot_be_discarded(self):
        old, schedule = witness_values()
        current._derive(old, schedule, full=False)
        old[91] = (['foreign'], None)
        with self.assertRaisesRegex(ValueError, 'same-operation duplicate'):
            current._derive(old, schedule, full=False)

    def test_serial_or_partial_replacement_of_designated_epoch_refuses(self):
        old, schedule = witness_values()
        current._derive(old, schedule, full=False)
        schedule[-1] = {'serial': list(range(91, 98))}
        with self.assertRaisesRegex(ValueError, 'designated complete capture'):
            current._derive(old, schedule, full=False)

    def test_wrong_count_case_and_nonboolean_selection_refuse(self):
        with self.assertRaisesRegex(ValueError, 'fixed original Reply case'): current.full('other')
        old, schedule = witness_values()
        for rows, selected in ((old[:-1], False), (old, 0), (old, True)):
            with self.subTest(selected=selected), self.assertRaisesRegex(ValueError, 'fixed historical'):
                current._derive(rows, schedule, full=selected)

    def test_changed_historical_bytes_refuse_before_derivative(self):
        raw = b'{"historical":"original"}'
        digest = hashlib.sha256(raw).hexdigest()
        self.assertEqual(current._load(SimpleNamespace(read_bytes=lambda: raw), digest), {'historical': 'original'})
        with self.assertRaisesRegex(ValueError, 'unchanged historical'):
            current._load(SimpleNamespace(read_bytes=lambda: b'{}'), digest)
