"""Application ledger rules with scripted retained rows and no database.

These tests call production Ledger methods with explicit read/write ports.
Persistence, transactions, concurrency and reopen behavior stay in test_core.
"""
from contextlib import nullcontext
import copy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

import tests.dk_pr_fix  # Install the helper import path without test fixtures.
from prfix import core

AUTH = {"request_id": "user-continue", "instruction": "Allow one more review cycle.", "source": "chat:17"}


def row(value):
    """One retained-row response, without a SQLite cursor or connection."""
    return SimpleNamespace(fetchone=lambda: value)


def ledger_with_reads(*reads):
    ledger = object.__new__(core.Ledger)
    ledger.db = Mock()
    # Reads are supplied in call order; writes return no result and are recorded.
    pending = iter(reads)
    def execute(statement, arguments=()):
        return next(pending) if statement.startswith("SELECT") else None
    ledger.db.execute.side_effect = execute
    ledger.transaction = Mock(return_value=nullcontext())
    return ledger


def reservation_ledger(used=0, previous=None, original=None, grants=()):
    return ledger_with_reads(row((used,)), row(previous), row(original),
                             [(core.canonical(grant).decode(),) for grant in grants])


class JSONRules(unittest.TestCase):
    def test_json_bounds_count_bytes_and_reject_ambiguous_inputs(self):
        for raw in ('{"id":1,"id":2}', '{"n":NaN}', '{"n":Infinity}', '{} trailing'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                core.bounded_json(raw)
        raw = json.dumps({"value": "é" * 10}, ensure_ascii=False)
        self.assertGreater(len(raw.encode()), len(raw))
        with self.assertRaisesRegex(ValueError, "byte limit"):
            core.bounded_json(raw, len(raw))
        self.assertEqual(core.bounded_json(raw, len(raw.encode())), {"value": "é" * 10})
        number = 9007199254740993
        self.assertEqual(core.bounded_json('{"id":' + str(number) + '}')["id"], number)

    def test_json_nesting_beyond_the_recursion_limit_is_malformed_json(self):
        for raw in ("[" * 100000 + "]" * 100000, '{"x":' * 10000 + "0" + "}" * 10000):
            with self.subTest(kind=raw[0]), self.assertRaisesRegex(ValueError, "depth"):
                core.bounded_json(raw)

    def test_json_depth_budget_counts_containers_without_counting_strings_or_width(self):
        with patch.object(core, "sys", SimpleNamespace(getrecursionlimit=lambda: 32)):
            for opening, closing in (("[", "]"), ('{"x":', "}")):
                for depth in (1, 32):
                    raw = opening * depth + "0" + closing * depth
                    for encoded in (raw, raw.encode("utf-16"), raw.encode("utf-32")):
                        self.assertEqual(core.bounded_json(encoded), json.loads(raw))
                raw = opening * 33 + "0" + closing * 33
                for encoded in (raw, raw.encode("utf-16"), raw.encode("utf-32")):
                    with self.assertRaisesRegex(ValueError, "depth"):
                        core.bounded_json(encoded)
        with patch.object(core, "sys", SimpleNamespace(getrecursionlimit=lambda: 1)):
            for value in ([], {}, [0] * 4096, "[" * 4096 + r'\"{}\\'):
                self.assertEqual(core.bounded_json(json.dumps(value)), value)
            for raw in ("[[]]", '{"x":{}}'):
                with self.assertRaisesRegex(ValueError, "depth"):
                    core.bounded_json(raw)

    def test_json_depth_uses_decoded_value_for_subclasses_and_mutable_input(self):
        deep = "[" * 33 + "0" + "]" * 33
        class MiscountingText(str):
            def count(self, *args):
                return 0
        class DecodingBytes(bytes):
            def decode(self, *args, **kwargs):
                return deep
        with patch.object(core, "sys", SimpleNamespace(getrecursionlimit=lambda: 32)):
            for raw in (MiscountingText(deep), DecodingBytes(b"0")):
                with self.assertRaisesRegex(ValueError, "depth"):
                    core.bounded_json(raw)
            raw = bytearray(deep.encode())
            decode = json.loads
            def decode_then_mutate(*args, **kwargs):
                value = decode(*args, **kwargs)
                raw[:] = b"0"  # Change the caller's input after the decoder's snapshot.
                return value
            with patch.object(core.json, "loads", side_effect=decode_then_mutate):
                with self.assertRaisesRegex(ValueError, "depth"):
                    core.bounded_json(raw)
            self.assertEqual(raw, b"0")

    def test_json_encodings_and_malformed_inputs_remain_strict(self):
        value = {"text": 'é [ ] { } " \\', "nested": [{"id": 9007199254740993}]}
        raw = json.dumps(value, ensure_ascii=False)
        inputs = [("str", raw), ("bytearray", bytearray(raw.encode()))]
        inputs.extend((encoding, raw.encode(encoding)) for encoding in (
            "utf-8", "utf-8-sig", "utf-16", "utf-16-le", "utf-16-be", "utf-32", "utf-32-le", "utf-32-be"))
        for encoding, encoded in inputs:
            with self.subTest(encoding=encoding):
                self.assertEqual(core.bounded_json(encoded), value)
        for invalid in ('{"x":-Infinity}', "{", b"\xff"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                core.bounded_json(invalid)


class ReservationRules(unittest.TestCase):
    def test_new_reservation_consumes_the_requested_amount(self):
        ledger = reservation_ledger(used=2, original=(4,))
        self.assertEqual(ledger.reserve("reviews", "next", 4, amount=2), 4)
        ledger.transaction.assert_called_once_with()
        ledger.db.execute.assert_called_with("INSERT INTO reservations VALUES(?,?,?,?)", ("reviews", "next", 2, 4))

    def test_replayed_reservation_never_consumes_again_under_changed_limits(self):
        for limit in (0, 1, 99):
            with self.subTest(limit=limit):
                ledger = reservation_ledger(used=3, previous={"amount": 1})
                self.assertEqual(ledger.reserve("reviews", "original", limit), 3)
                self.assertEqual(ledger.db.execute.call_count, 2)
                self.assertTrue(all(args[0].startswith("SELECT") for args, _ in ledger.db.execute.call_args_list))

    def test_replayed_operation_cannot_change_its_original_amount(self):
        ledger = reservation_ledger(used=1, previous={"amount": 1})
        with self.assertRaisesRegex(ValueError, "identity conflict"):
            ledger.reserve("reviews", "original", 1, amount=2)
        self.assertEqual(ledger.db.execute.call_count, 2)

    def test_later_limit_changes_cannot_replenish_the_original_ceiling(self):
        for original, current, used in ((1, 99, 1), (5, 1, 1)):
            with self.subTest(original=original, current=current):
                ledger = reservation_ledger(used=used, original=(original,))
                with self.assertRaisesRegex(ValueError, "exhausted"):
                    ledger.reserve("reviews", "next", current)
                self.assertTrue(all(args[0].startswith("SELECT") for args, _ in ledger.db.execute.call_args_list))

    def test_only_matching_continuation_grants_add_capacity(self):
        grants = [{"name": "reviews", "amount": 1}, {"name": "repairs", "amount": 2}]
        ledger = reservation_ledger(used=1, original=(1,), grants=grants)
        self.assertEqual(ledger.reserve("reviews", "next", 1), 2)
        ledger.db.execute.assert_called_with("INSERT INTO reservations VALUES(?,?,?,?)", ("reviews", "next", 1, 1))
        ledger = reservation_ledger(used=2, original=(1,), grants=grants)
        with self.assertRaisesRegex(ValueError, "exhausted"):
            ledger.reserve("reviews", "extra", 1)

    def test_invalid_reservations_reject_before_any_retained_read_or_write(self):
        for changes in ({"name": ""}, {"operation": ""}, {"name": "a\0b"},
                        *[{"limit": limit} for limit in (True, -1, 1.0, None)],
                        *[{"amount": amount} for amount in (True, 0, -1, 1.0, None)]):
            with self.subTest(changes=changes):
                ledger = ledger_with_reads()
                with self.assertRaises(ValueError):
                    ledger.reserve(**{"name": "reviews", "operation": "next", "limit": 1, **changes})
                ledger.transaction.assert_not_called()
                ledger.db.execute.assert_not_called()


class DeadlineRules(unittest.TestCase):
    def test_new_deadline_uses_the_current_time_once(self):
        ledger = ledger_with_reads(row(None))
        with patch.object(core.time, "time", return_value=100) as clock:
            self.assertEqual(ledger.deadline("ci", 30), 130)
        clock.assert_called_once_with()
        ledger.db.execute.assert_called_with("INSERT INTO deadlines(name,value,started) VALUES(?,?,?)", ("ci", 130, 100))

    def test_existing_deadlines_never_restart_when_the_clock_or_duration_changes(self):
        ledger = ledger_with_reads(row({"value": 130, "started": 100}))
        with patch.object(core.time, "time", side_effect=AssertionError("retained end must not sample a new start")):
            self.assertEqual(ledger.deadline("ci", 300), 130)
        self.assertEqual(ledger.db.execute.call_count, 1)

    def test_shorter_duration_is_measured_from_the_original_start(self):
        ledger = ledger_with_reads(row({"value": 130, "started": 100}))
        with patch.object(core.time, "time", return_value=1000):
            self.assertEqual(ledger.deadline("ci", 10), 110)
        ledger.db.execute.assert_called_with("UPDATE deadlines SET value=? WHERE name=?", (110, "ci"))

    def test_a_legacy_end_without_a_known_start_is_preserved(self):
        ledger = ledger_with_reads(row({"value": 130, "started": None}))
        self.assertEqual(ledger.deadline("ci", 1), 130)
        self.assertEqual(ledger.db.execute.call_count, 1)

    def test_an_explicit_retained_start_never_mints_a_fresh_window(self):
        ledger = ledger_with_reads(row(None))
        with patch.object(core.time, "time", return_value=100):
            self.assertEqual(ledger.deadline("ci", 30, start=80), 110)
        ledger.db.execute.assert_called_with("INSERT INTO deadlines(name,value,started) VALUES(?,?,?)", ("ci", 110, 80))

    def test_invalid_durations_reject_before_opening_a_transaction(self):
        for seconds in (None, True, 0, -1, 86401, "30"):
            with self.subTest(seconds=seconds):
                ledger = ledger_with_reads()
                with self.assertRaisesRegex(ValueError, "duration out of bounds"):
                    ledger.deadline("ci", seconds)
                ledger.transaction.assert_not_called()
                ledger.db.execute.assert_not_called()

    def test_future_or_untyped_starts_cannot_create_a_window(self):
        for start in (True, "100", 101):
            with self.subTest(start=start):
                ledger = ledger_with_reads(row(None))
                with patch.object(core.time, "time", return_value=100):
                    with self.assertRaisesRegex(ValueError, "retained past instant"):
                        ledger.deadline("ci", 30, start=start)
                self.assertEqual(ledger.db.execute.call_count, 1)


class ContinuationRules(unittest.TestCase):
    def test_extension_batch_validates_all_grants_before_any_write(self):
        first = {"name": "reviews", "amount": 1, "authorization": AUTH}
        invalid = [None, {}, {**first, "extra": True}, {**first, "name": ""},
                   *[{**first, "amount": amount} for amount in (True, 0, 11, 1.0)],
                   {**first, "authorization": {**AUTH, "source": ""}},
                   {**first, "authorization": {**AUTH, "extra": "unsupported"}},
                   {**first, "amount": 2}]
        for later in invalid:
            with self.subTest(later=later):
                ledger = ledger_with_reads()
                with self.assertRaises(ValueError):
                    ledger.extend_many([first, later])
                ledger.transaction.assert_not_called()
                ledger.db.execute.assert_not_called()
                ledger.db.executemany.assert_not_called()
        for batch in (None, {}, (first,), [first] * 65):
            with self.subTest(batch_type=type(batch)):
                with self.assertRaises(ValueError):
                    core.continuations(batch)
        self.assertEqual(core.continuations([]), [])
        self.assertEqual(core.continuations([first] * 64), [first] * 64)

    def test_extension_batch_retained_conflict_preserves_the_whole_batch(self):
        first = {"name": "reviews", "amount": 1, "authorization": AUTH}
        fresh = {"name": "repairs", "amount": 2, "authorization": {**AUTH, "request_id": "fresh"}}
        retained = core.canonical(first).decode()
        ledger = ledger_with_reads(row(None), row((retained,)))
        with self.assertRaisesRegex(ValueError, "identity conflict"):
            ledger.extend_many([fresh, {**first, "amount": 2}])
        ledger.db.executemany.assert_not_called()
        self.assertEqual(ledger.db.execute.call_args_list, [
            call("SELECT value FROM extensions WHERE id=?", ("fresh",)),
            call("SELECT value FROM extensions WHERE id=?", (AUTH["request_id"],))])

    def test_duplicate_grants_keep_input_order_but_write_each_identity_once(self):
        first = {"name": "reviews", "amount": 1, "authorization": AUTH}
        second = {"name": "repairs", "amount": 2, "authorization": {**AUTH, "request_id": "second"}}
        ledger = ledger_with_reads(row(None), row(None))
        self.assertEqual(ledger.extend_many([second, first, second]), [second, first, second])
        ledger.db.executemany.assert_called_once()
        statement, values = ledger.db.executemany.call_args.args
        self.assertEqual(statement, "INSERT OR IGNORE INTO extensions VALUES(?,?)")
        self.assertEqual(list(values), [("second", core.canonical(second).decode()),
                                      (AUTH["request_id"], core.canonical(first).decode())])

    def test_replayed_grant_requires_the_exact_original_amount_and_authorization(self):
        first = {"name": "reviews", "amount": 1, "authorization": AUTH}
        retained = core.canonical(first).decode()
        for changed in ({**first, "amount": 2},
                        {**first, "authorization": {**AUTH, "instruction": "Changed authorization text"}}):
            with self.subTest(changed=changed):
                ledger = ledger_with_reads(row((retained,)))
                with self.assertRaisesRegex(ValueError, "identity conflict"):
                    ledger.extend_many([changed])
                ledger.db.executemany.assert_not_called()
        ledger = ledger_with_reads(row((retained,)))
        self.assertEqual(ledger.extend_many([first]), [first])

    def test_request_identity_must_match_its_own_authorization(self):
        ledger = ledger_with_reads()
        with self.assertRaisesRegex(ValueError, "identity differs"):
            ledger.extend("foreign-request", "reviews", 1, AUTH)
        ledger.transaction.assert_not_called()
        ledger.db.execute.assert_not_called()

    def test_normalized_grants_are_detached_from_the_supplied_authorization(self):
        original = {"name": "reviews", "amount": 1, "authorization": copy.deepcopy(AUTH)}
        normalized = core.continuations([original])[0]
        original["authorization"]["instruction"] = "Changed after validation"
        self.assertEqual(normalized["authorization"], AUTH)
