from concurrent.futures import ThreadPoolExecutor
import os
import re
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "cf_workflows" / "workflows" / "dk-pr-fix" / "workflows" / "helpers"))
from prfix import core
import git_fixture  # noqa: E402


PR = "https://github.com/owner/repo/pull/17"
AUTH = {"request_id": "user-continue", "instruction": "Allow one more review cycle.", "source": "chat:17"}


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="portable-pr-core-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state = Path(git_fixture.state(self))


    def test_owned_directories_preserve_unrelated_files_and_reject_symlinks(self):
        (self.state / "keep.txt").write_text("unrelated")
        with self.assertRaisesRegex(ValueError, "nonempty"):
            core.state_directory(self.root, create=True)
        self.assertEqual((self.state / "keep.txt").read_text(), "unrelated")
        (self.state / "keep.txt").unlink()
        with tempfile.TemporaryDirectory(prefix="portable-pr-owned-") as outside:
            link = Path(outside) / "link"
            link.symlink_to(self.state, target_is_directory=True)
            with patch.dict(os.environ, {"CF_WORKFLOWS_STATE": str(link)}), self.assertRaises(ValueError):
                core.state_directory(self.root, create=True)
        self.assertEqual(list(self.state.iterdir()), [])

    def test_interrupted_marker_staging_does_not_block_claiming_the_namespace(self):
        # code-scan #9: the marker is staged as .staged-* inside the directory being claimed.
        (self.state / ".staged-interrupted").write_bytes(b"")
        self.assertEqual(core.state_directory(self.root, create=True), self.state.resolve())
        self.assertTrue((self.state / core.STATE_MARKER).is_file())

    def test_state_namespace_is_mounted_absolute_and_outside_the_checkout(self):
        inside = self.root / "state"
        inside.mkdir()
        for value, message in (("", "not mounted"), ("relative/state", "not mounted"),
                               (str(inside), "disjoint"), (str(self.root), "disjoint"),
                               (str(self.state / "missing"), "existing directory")):
            with self.subTest(value=value), patch.dict(os.environ, {"CF_WORKFLOWS_STATE": value}):
                with self.assertRaisesRegex(ValueError, message):
                    core.state_directory(self.root, create=True)
        self.assertEqual(list(inside.iterdir()), [])
        nested = self.state / "checkout"
        nested.mkdir()
        with self.assertRaisesRegex(ValueError, "disjoint"):
            core.state_directory(nested, create=True)
        nested.rmdir()
        with self.assertRaisesRegex(ValueError, "not been prepared"):
            core.state_directory(self.root)
        self.assertEqual(core.state_directory(self.root, create=True), self.state.resolve())
        (self.state / core.STATE_MARKER).write_text('{"format":"portable-pr-fix-v1"}')
        with self.assertRaisesRegex(ValueError, "marker differs"):
            core.state_directory(self.root)

    def test_artifacts_are_immutable_hash_addressed_and_scoped(self):
        core.state_directory(self.root, create=True)
        value = {"original": [1, "literal ${{ value }}"]}
        reference = core.artifact(self.root, value)
        self.assertEqual(core.artifact(self.root, value), reference)
        self.assertEqual(core.read_artifact(self.root, reference), value)
        self.assertRegex(reference, r"^artifacts/[0-9a-f]{64}\.json$")
        self.assertEqual(list(self.root.iterdir()), [])
        path = self.state / reference
        path.write_text('{"changed":true}')
        with self.assertRaisesRegex(ValueError, "identity"):
            core.read_artifact(self.root, reference)
        with self.assertRaisesRegex(ValueError, "conflict"):
            core.artifact(self.root, value)
        for invalid in ("../outside.json", str(path), "artifacts/../ledger.sqlite", ".pr-fix-state/" + reference):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                core.read_artifact(self.root, invalid)

    def test_artifact_parent_cannot_escape_owned_storage_through_symlink(self):
        core.state_directory(self.root, create=True)
        with tempfile.TemporaryDirectory(prefix="portable-pr-artifact-") as outside:
            parent = self.state / "artifacts"
            parent.symlink_to(outside, target_is_directory=True)
            value = {"source": "original"}
            with self.assertRaises(ValueError):
                core.artifact(self.root, value)
            external = Path(outside) / (core.digest(value) + ".json")
            external.write_bytes(core.canonical(value))
            with self.assertRaises(ValueError):
                core.read_artifact(self.root, "artifacts/" + external.name)

    def test_ledgers_are_keyed_by_a_digest_of_the_logical_run(self):
        for run in ("Fix", "fix"):
            with core.Ledger(self.root, run, PR) as ledger:
                ledger.reserve("reviews", "original-" + run, 1)
        names = sorted(path.name for path in (self.state / "runs").iterdir() if path.suffix == ".sqlite")
        self.assertEqual(len(names), 2)
        self.assertTrue(all(re.fullmatch(r"[0-9a-f]{64}\.sqlite", name) for name in names))
        self.assertFalse(any(path.name.startswith(("Fix", "fix")) for path in self.state.rglob("*")))
        with core.Ledger(self.root, "fix", PR) as ledger:
            with self.assertRaisesRegex(ValueError, "exhausted"):
                ledger.reserve("reviews", "replacement", 1)

    def test_writer_lease_whose_claim_row_was_lost_resumes_only_under_its_own_claim(self):
        # code-scan #8: the lease commits before the run ledger's claim transaction.
        core.Ledger(self.root, "run", PR).close()
        core.writer_lease(self.root, "run", "claim_lost", acquire=True)
        with self.assertRaisesRegex(ValueError, "unfinished original writer"):
            core.writer_lease(self.root, "run", "claim_other")
        core.writer_lease(self.root, "run", "claim_lost")
        core.writer_lease(self.root, "run", "claim_lost", acquire=True)
        core.verify_writer_lease(self.root, "run", "claim_lost")
        core.writer_lease(self.root, "run", "claim_lost", release=True)
        core.writer_lease(self.root, "run", "claim_other")

    def test_reservation_response_loss_replays_after_restart_without_consuming_twice(self):
        with core.Ledger(self.root, "retained", PR) as ledger:
            self.assertEqual(ledger.reserve("reviews", "original", 1), 1)
        with core.Ledger(self.root, "retained", PR) as ledger:
            self.assertEqual(ledger.reserve("reviews", "original", 1), 1)
            with self.assertRaisesRegex(ValueError, "exhausted"):
                ledger.reserve("reviews", "replacement", 1)

    def test_concurrent_replayed_reservation_has_one_transactional_effect(self):
        with core.Ledger(self.root, "concurrent", PR):
            pass
        ready = threading.Barrier(6, timeout=10)
        def reserve():
            with core.Ledger(self.root, "concurrent", PR) as ledger:
                ready.wait()
                return ledger.reserve("reviews", "same-operation", 1)
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda _: reserve(), range(6)))
        self.assertEqual(results, [1] * 6)
        with core.Ledger(self.root, "concurrent", PR) as ledger:
            rows = ledger.db.execute("SELECT operation,amount FROM reservations").fetchall()
            self.assertEqual([(row[0], row[1]) for row in rows], [("same-operation", 1)])

    def test_concurrent_distinct_reservations_cannot_exceed_allowance(self):
        with core.Ledger(self.root, "concurrent", PR):
            pass
        ready = threading.Barrier(6, timeout=10)
        def reserve(number):
            with core.Ledger(self.root, "concurrent", PR) as ledger:
                ready.wait()
                try:
                    ledger.reserve("reviews", "operation-" + str(number), 2)
                    return True
                except ValueError as error:
                    if "exhausted" not in str(error):
                        raise
                    return False
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(reserve, range(6)))
        self.assertEqual(sum(results), 2)

    def test_explicit_continuation_is_deduplicated_and_retains_consumption(self):
        with core.Ledger(self.root, "retained", PR) as ledger:
            ledger.reserve("reviews", "first", 1)
            first = ledger.extend(AUTH["request_id"], "reviews", 1, AUTH)
        with core.Ledger(self.root, "retained", PR) as ledger:
            self.assertEqual(ledger.extend(AUTH["request_id"], "reviews", 1, AUTH), first)
            self.assertEqual(ledger.reserve("reviews", "second", 1), 2)
            with self.assertRaisesRegex(ValueError, "exhausted"):
                ledger.reserve("reviews", "third", 1)

    def test_extension_batch_persists_validated_grants_and_refuses_read_only_updates(self):
        first = {"name": "reviews", "amount": 1, "authorization": AUTH}
        with core.Ledger(self.root, "retained", PR) as ledger:
            self.assertEqual(ledger.extend_many([]), [])
            self.assertEqual(ledger.extend_many([first] * 64), [first] * 64)
            self.assertEqual(ledger.granted("reviews"), 1)
            self.assertEqual(ledger.db.execute("SELECT count(*) FROM extensions").fetchone()[0], 1)
        with core.Ledger(self.root, "retained", PR, read_only=True) as ledger:
            with self.assertRaisesRegex(ValueError, "read-only"):
                ledger.extend_many([first])


    def test_extension_batch_rolls_back_when_a_later_insert_fails(self):
        batch = [{"name": "reviews", "amount": 1, "authorization": {**AUTH, "request_id": ident}}
                 for ident in ("fresh", "later")]
        with core.Ledger(self.root, "retained", PR) as ledger:
            ledger.extend(AUTH["request_id"], "repairs", 1, AUTH)
            original = [tuple(row) for row in ledger.db.execute("SELECT * FROM extensions")]
            ledger.db.execute("""CREATE TEMP TRIGGER fail_later BEFORE INSERT ON extensions
                WHEN NEW.id='later' BEGIN SELECT RAISE(ABORT, 'fixture insert failure'); END""")
            changes = ledger.db.total_changes
            with self.assertRaisesRegex(sqlite3.IntegrityError, "fixture insert failure"):
                ledger.extend_many(batch)
            self.assertGreater(ledger.db.total_changes, changes, "the earlier insert ran before the injected failure")
            self.assertFalse(ledger.db.in_transaction)
            self.assertEqual([tuple(row) for row in ledger.db.execute("SELECT * FROM extensions")], original)
            self.assertEqual(ledger.granted("reviews"), 0)
            ledger.db.execute("DROP TRIGGER fail_later")
            self.assertEqual(ledger.extend_many(batch), batch)
            self.assertEqual(ledger.granted("reviews"), 2)

    def test_extension_batch_replay_preserves_original_grants_and_consumption(self):
        original = {"name": "reviews", "amount": 1, "authorization": AUTH}
        added = {"name": "reviews", "amount": 2, "authorization": {**AUTH, "request_id": "second"}}
        batch = [original, added, added]
        with core.Ledger(self.root, "retained", PR) as ledger:
            ledger.reserve("reviews", "first", 1)
            ledger.extend(AUTH["request_id"], "reviews", 1, AUTH)
            retained = tuple(ledger.db.execute("SELECT * FROM reservations").fetchone())
            original_row = tuple(ledger.db.execute("SELECT * FROM extensions").fetchone())
            self.assertEqual(ledger.extend_many(batch), batch)
        with core.Ledger(self.root, "retained", PR) as ledger:
            self.assertEqual(ledger.extend_many(batch), batch)
            self.assertEqual(ledger.extend_many(list(reversed(batch))), list(reversed(batch)))
            self.assertEqual(ledger.granted("reviews"), 3)
            self.assertEqual(tuple(ledger.db.execute("SELECT * FROM extensions WHERE id=?", (AUTH["request_id"],)).fetchone()),
                             original_row)
            self.assertEqual(tuple(ledger.db.execute("SELECT * FROM reservations WHERE operation='first'").fetchone()), retained)
            self.assertEqual(ledger.reserve("reviews", "remaining", 99, amount=3), 4)
            self.assertEqual(ledger.reserve("reviews", "first", 99), 4)
            with self.assertRaisesRegex(ValueError, "exhausted"):
                ledger.reserve("reviews", "extra", 99)
            self.assertEqual(ledger.db.execute("SELECT count(*) FROM extensions").fetchone()[0], 2)

    def test_concurrent_extension_batch_replay_has_one_effect(self):
        batch = [{"name": "reviews", "amount": 1, "authorization": AUTH},
                 {"name": "repairs", "amount": 2, "authorization": {**AUTH, "request_id": "repairs"}}]
        with core.Ledger(self.root, "concurrent", PR):
            pass
        ready = threading.Barrier(2, timeout=5)

        def extend():
            with core.Ledger(self.root, "concurrent", PR) as ledger:
                ready.wait()
                return ledger.extend_many(batch)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: extend(), range(2)))
        self.assertEqual(results, [batch, batch])
        with core.Ledger(self.root, "concurrent", PR) as ledger:
            self.assertEqual(ledger.granted("reviews"), 1)
            self.assertEqual(ledger.granted("repairs"), 2)
            self.assertEqual(ledger.db.execute("SELECT count(*) FROM extensions").fetchone()[0], 2)

    def test_absolute_deadline_reopens_without_reset_or_duplicate_record(self):
        with core.Ledger(self.root, "retained", PR) as ledger:
            deadline = ledger.deadline("ci", 30)
            self.assertGreater(deadline, time.time())
        with core.Ledger(self.root, "retained", PR) as ledger:
            self.assertEqual(ledger.deadline("ci", 300), deadline)
            self.assertEqual(ledger.db.execute("SELECT count(*) FROM deadlines").fetchone()[0], 1)

    def test_read_only_hooks_and_group_binding_cannot_mutate_state(self):
        with core.Ledger(self.root, "retained", PR):
            pass
        with core.Ledger(self.root, "retained", PR, read_only=True) as ledger:
            with self.assertRaises(ValueError):
                ledger.reserve("reviews", "write", 1)
            with self.assertRaises(ValueError):
                ledger.deadline("ci", 30)
            with self.assertRaises(sqlite3.OperationalError):
                ledger.db.execute("DELETE FROM groups")
        with self.assertRaisesRegex(ValueError, "another PR"):
            core.Ledger(self.root, "retained", "https://github.com/owner/repo/pull/18")


if __name__ == "__main__":
    unittest.main()
