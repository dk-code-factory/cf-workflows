"""Pending-review preflight and conclusive rejection recovery for dk-pr-fix (#18).

Ports the dk-workflows#260 recovery scenarios against real application state.
Representative HTTP, timeout and transport failures check that publication
stays pending without a resend. Field permutations, retained-event rules and
HTTP codecs live in test_pending_review_rules without Git or a ledger.
"""
import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dk_pr_fix  # noqa: F401  (puts the installed helpers and ported fixtures on sys.path)
from prfix import capture
from prfix.capture import CommandFailed, HTTPFailure
from prfix.core import Ledger
from prfix.publication import (PENDING_REVIEW_ERROR, PendingReview, Publication, PublicationError,
                               UncertainEffect, failure_record, pending_review_rejection)
from test_dk_pr_fix_publication import REVIEW, Fixture, Transport
from test_publication import HEAD
from test_pending_review_rules import AMBIGUOUS, CONFLICT  # Preserve shared failure fixtures.

DRAFT = {"id": 77, "user": {"id": 11, "login": "maintainer"}, "state": "PENDING",
         "body": "Unrelated draft", "commit_id": HEAD}


class GitHubReviews(Transport):
    """Adds GitHub's pending-review refusal and injected review failures."""

    def __init__(self):
        super().__init__()
        self.failure = None
        self.before_send = None

    def request(self, method, path, payload=None):
        if method == "POST" and path.endswith("/reviews"):
            if self.before_send is not None:
                self.before_send(self)
            if self.failure is not None or any(
                    r["state"] == "PENDING" and r["user"]["id"] == self.ev["viewer"]["id"] for r in self.ev["reviews"]):
                self.counts["write"] += 1
                self.calls.append((method, path, copy.deepcopy(payload)))
                raise self.failure or HTTPFailure(422, copy.deepcopy(CONFLICT))
        return super().request(method, path, payload)


class PendingReviews(Fixture):
    def world(self, **kwargs):
        publisher, _, ledger = super().world(**kwargs)
        provider = GitHubReviews()
        publisher.provider = provider
        return publisher, provider, ledger

    def submission(self, ident="review"):
        return self.proposal("submit_review", copy.deepcopy(REVIEW), ident)

    def intents(self, ledger):
        return [row[0] for row in ledger.db.execute("SELECT id FROM publication_intents ORDER BY rowid")]

    def drafts(self, provider):
        return [r for r in provider.ev["reviews"] if r["state"] == "PENDING"]

    def assert_pending_without_resend(self, publisher, provider, ledger, ident):
        self.assertEqual((self.state(ledger, ident), self.lock(ledger)), ("pending", ident))
        changes = ledger.db.total_changes
        self.assertEqual(publisher.reconcile(ident)["outcome"], "unknown")
        self.assertEqual(ledger.db.total_changes, changes, "reconciliation is read-only")
        for _ in range(2):
            with self.assertRaises(UncertainEffect):
                publisher.execute(ident, self.audience(publisher.prepare(self.submission(ident))))
        self.assertEqual(self.state(ledger, ident), "pending")
        self.assertEqual(len(provider.writes), 1)

    def test_preflight_refuses_before_any_intent_and_preserves_the_draft(self):
        publisher, provider, ledger = self.world()
        provider.ev["reviews"] = [copy.deepcopy(DRAFT)]
        with self.assertRaisesRegex(PendingReview, r"\[77\].*submit or delete") as refused:
            publisher.prepare(self.submission())
        self.assertEqual(refused.exception.reviews, [77])
        self.assertEqual(self.intents(ledger), [])
        self.assertEqual(provider.writes, [])
        self.assertEqual(provider.ev["reviews"], [DRAFT])

    def test_draft_created_before_dispatch_blocks_without_writing(self):
        publisher, provider, ledger = self.world()
        prepared = publisher.prepare(self.submission())
        provider.ev["reviews"] = [copy.deepcopy(DRAFT)]
        with self.assertRaises(PendingReview):
            publisher.execute(prepared["id"], self.audience(prepared))
        self.assertEqual(self.state(ledger, "review"), "blocked")
        self.assertIsNone(self.lock(ledger))
        self.assertEqual(provider.writes, [])
        self.assertEqual(provider.ev["reviews"], [DRAFT])
        # The draft stays available; a later attempt is separately prepared.
        with self.assertRaises(PendingReview):
            publisher.prepare(self.submission())
        self.assertEqual(self.intents(ledger), ["review"])
        provider.ev["reviews"] = []
        fresh = publisher.prepare(self.submission())
        self.assertEqual((fresh["id"], fresh["intent"]["supersedes"]), ("review.r1", "review"))
        publisher.execute(fresh["id"], self.audience(fresh))
        self.assertEqual(len(provider.writes), 1)

    def test_conclusive_rejection_settles_not_applied_and_keeps_the_draft(self):
        publisher, provider, ledger = self.world()
        prepared = publisher.prepare(self.submission())
        # The draft appears after the dispatch recheck and before the request.
        provider.before_send = lambda fake: fake.ev["reviews"].append(copy.deepcopy(DRAFT))
        with self.assertRaisesRegex(PublicationError, "not_applied"):
            publisher.execute(prepared["id"], self.audience(prepared))
        provider.before_send = None
        self.assertEqual((self.state(ledger, "review"), self.lock(ledger)), ("not_applied", None))
        events = publisher.events("review")
        self.assertEqual([e["event"] for e in events], ["prepared", "dispatch", "error", "rejected"])
        self.assertEqual(events[2]["value"], {"type": "HTTPFailure", "status": 422, "body": CONFLICT})
        self.assertEqual(events[3]["value"], {"classifier": "pending_review_conflict", "intent": prepared["fingerprint"],
                                              "status": 422, "body": CONFLICT})
        self.assertEqual(provider.ev["reviews"], [DRAFT])
        self.assertEqual(len(provider.writes), 1)
        # No automatic resend, and the journal alone answers reconciliation.
        with self.assertRaisesRegex(PublicationError, "fresh preparation"):
            publisher.execute("review", self.audience(prepared))
        changes = ledger.db.total_changes
        self.assertEqual(publisher.reconcile("review")["outcome"], "no_effect")
        self.assertEqual(ledger.db.total_changes, changes)
        # While the draft remains, no fresh attempt is prepared.
        with self.assertRaises(PendingReview):
            publisher.prepare(self.submission())
        self.assertEqual(self.intents(ledger), ["review"])
        self.assertEqual(len(provider.writes), 1)
        # The actor submits the draft on GitHub; a separately prepared attempt
        # carries the original finding text with its own baseline and audience.
        provider.ev["reviews"][0]["state"] = "COMMENTED"
        fresh = publisher.prepare(self.submission())
        self.assertEqual((fresh["id"], fresh["intent"]["supersedes"]), ("review.r1", "review"))
        self.assertEqual(fresh["intent"]["payload"], REVIEW)
        self.assertEqual(fresh["intent"]["before"]["review_ids"], [77])
        with self.assertRaisesRegex(PublicationError, "audience"):
            publisher.execute(fresh["id"], self.audience(prepared))
        receipt = publisher.execute(fresh["id"], self.audience(fresh))
        self.assertEqual(len(provider.writes), 2)
        # The later success never becomes the rejected original's receipt.
        self.assertEqual(self.state(ledger, "review"), "not_applied")
        self.assertIsNone(publisher._load("review")["receipt"])
        self.assertFalse(publisher.validate("review", receipt))
        with self.assertRaisesRegex(PublicationError, "duplicate receipt|changed before receipt commit"):
            publisher._settle(publisher._load("review"), receipt)
        self.assertEqual(provider.ev["reviews"][0], {**DRAFT, "state": "COMMENTED"})

    def test_ambiguous_failures_stay_pending_even_with_a_current_draft(self):
        for name in ("generic 422", "timeout", "transport error"):
            failure = AMBIGUOUS[name]
            with self.subTest(failure=name):
                publisher, provider, ledger = self.world()
                prepared = publisher.prepare(self.submission())

                def fail(fake, failure=failure):
                    fake.failure = failure
                    # A draft observed now proves nothing about the original.
                    fake.ev["reviews"].append(copy.deepcopy(DRAFT))
                provider.before_send = fail
                with self.assertRaises(type(failure)):
                    publisher.execute(prepared["id"], self.audience(prepared))
                provider.before_send = provider.failure = None
                self.assertEqual(self.events(publisher, "review"), ["prepared", "dispatch", "error"])
                self.assert_pending_without_resend(publisher, provider, ledger, "review")
                self.assertEqual(self.drafts(provider), [DRAFT])

    def test_missing_current_draft_alone_proves_nothing(self):
        # A timeout, then no draft and no review: still pending, never resent.
        publisher, provider, ledger = self.world()
        prepared = publisher.prepare(self.submission())
        provider.failure = TimeoutError("fixture command deadline exceeded")
        with self.assertRaises(TimeoutError):
            publisher.execute(prepared["id"], self.audience(prepared))
        provider.failure = None
        self.assertEqual(provider.ev["reviews"], [])
        self.assert_pending_without_resend(publisher, provider, ledger, "review")
        # A conclusive original rejection does not depend on the draft remaining.
        publisher, provider, ledger = self.world()
        prepared = publisher.prepare(self.submission())
        provider.failure = HTTPFailure(422, copy.deepcopy(CONFLICT))
        with self.assertRaisesRegex(PublicationError, "not_applied"):
            publisher.execute(prepared["id"], self.audience(prepared))
        self.assertEqual((self.drafts(provider), self.state(ledger, "review")), ([], "not_applied"))
        self.assertEqual(len(provider.writes), 1)

    def test_resumed_recovery_settles_from_retained_original_evidence(self):
        publisher, provider, ledger = self.world()
        prepared = publisher.prepare(self.submission())
        provider.before_send = lambda fake: fake.ev["reviews"].append(copy.deepcopy(DRAFT))

        def crash(*args):
            raise SystemExit("fixture process stopped after retaining the failure")
        with patch.object(Publication, "_not_applied", crash), self.assertRaises(SystemExit):
            publisher.execute(prepared["id"], self.audience(prepared))
        provider.before_send = None
        self.assertEqual((self.state(ledger, "review"), self.lock(ledger)), ("pending", "review"))
        # A fresh helper process: the draft is gone and an identical review now
        # exists (for example, posted by hand). Neither decides the original.
        ledger.close()
        provider.ev["reviews"] = [{"id": 640, "user": {"id": 11, "login": "maintainer"}, "state": "COMMENTED",
                                   "body": REVIEW["body"], "commit_id": HEAD}]
        provider.review_comments[640] = [{"id": 940, "user": {"id": 11}, **REVIEW["comments"][0]}]
        reopened = Ledger(publisher.root, publisher.plan["logical_run"], self.pr["url"])
        self.addCleanup(reopened.close)
        again = Publication(reopened, provider, publisher.root, publisher.plan,
                            source_validator=lambda source: source.startswith("accepted:"))
        changes = reopened.db.total_changes
        observed = again.reconcile("review")
        self.assertEqual(reopened.db.total_changes, changes, "reconciliation is read-only")
        self.assertEqual(observed["outcome"], "no_effect")
        self.assertEqual(observed["proof"]["rejection"]["body"], CONFLICT)
        replay = again.prepare(self.submission())
        self.assertEqual((replay["id"], replay["state"]), ("review", "pending"))
        with self.assertRaisesRegex(PublicationError, "not_applied"):
            again.execute("review", self.audience(prepared))
        self.assertEqual((self.state(reopened, "review"), self.lock(reopened)), ("not_applied", None))
        self.assertIsNone(again._load("review")["receipt"])
        self.assertEqual([e["event"] for e in again.events("review")], ["prepared", "dispatch", "error", "rejected"])
        self.assertEqual(reopened.db.execute("SELECT count(*) FROM publication_effects").fetchone()[0], 0)
        self.assertEqual(len(provider.writes), 1)


    def test_retained_evidence_requires_a_single_unacknowledged_dispatch(self):
        publisher, provider, ledger = self.world()
        prepared = publisher.prepare(self.submission())
        provider.failure = HTTPFailure(422, copy.deepcopy(CONFLICT))
        with patch.object(Publication, "_not_applied", side_effect=SystemExit("stopped after error")), \
                self.assertRaises(SystemExit):
            publisher.execute(prepared["id"], self.audience(prepared))
        provider.failure = None
        self.assertIsNotNone(publisher._retained_rejection(publisher._load("review")))
        # Persisted contradictory response evidence must survive the journal
        # read without becoming a conclusive refusal. Event-count permutations
        # are covered directly by the rule tests.
        with ledger.transaction():
            publisher._event("review", "response", {"id": 501})
        self.assertIsNone(publisher._retained_rejection(publisher._load("review")))
        self.assertEqual(publisher.reconcile("review")["outcome"], "unknown")
        self.assertEqual(self.state(ledger, "review"), "pending")
        self.assertEqual(len(provider.writes), 1)


class TransportFailures(unittest.TestCase):
    """Keep one real command boundary check; HTTP codecs are unit tests."""


    def test_command_failure_keeps_stdout_but_not_stderr(self):
        import sys
        with self.assertRaises(CommandFailed) as failed:
            capture.run(Path.cwd(), [sys.executable, "-c",
                "import sys;sys.stdout.write('body');sys.stderr.write('SECRET_CREDENTIAL');sys.exit(3)"])
        self.assertEqual((failed.exception.code, failed.exception.stdout), (3, b"body"))
        self.assertNotIn("SECRET_CREDENTIAL", str(failed.exception))


if __name__ == "__main__":
    unittest.main()
