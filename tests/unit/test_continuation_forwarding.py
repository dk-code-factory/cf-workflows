"""Public continuation plumbing with local Git, immutable requests and SQLite only."""
import copy
import hashlib
import json
from pathlib import Path
from unittest.mock import patch

from tests.test_admission import Fixture
from tests.test_dk_pr_fix_runtime import PreflightFixture
from cf_workflows import admission, dk_pr_fix
import dk_pr_fix as helper_fixtures  # noqa: F401
import action
import git_fixture
from prfix import app, preparation
from prfix.core import Ledger, artifact, digest, read_artifact
from prfix.prepare import prepare
import test_dk_pr_fix_continuation as continuation_fixture
from test_dk_pr_fix_continuation import PR_URL, AUTH, AGENTS
from prepared_fixture import DEFAULT_ADAPTERS
import unittest


def grant(name, ident, amount=1):
    return {"name": name, "amount": amount, "authorization": {**AUTH, "request_id": ident}}


class PublicContinuations(Fixture):
    """Public fixture API; isolated request/projection cases live in the rules module."""


class PublicPreflightContinuations(PreflightFixture):
    def test_public_preflight_stages_exact_authorized_grants_and_rejects_later_malformed_grant(self):
        grants = [grant("review_cycles", "public-review"), grant("native-workers", "public-workers", 2)]
        result = self.preflight(request={**self.request, "continuations": grants})
        self.assertEqual(result["preflight"], "admitted", result)
        self.assertEqual(result["state"]["request_document"]["continuations"], grants)
        self.assertEqual(result["snapshot"]["request"]["continuations"], grants)
        self.assertEqual(result["inputs"]["request"], result["state"]["request"])
        rejected = self.preflight(request={**self.request, "continuations": [grants[0], {**grants[1], "amount": 0}]})
        self.assertEqual(rejected["preflight"], "rejected", rejected)
        self.assertEqual(rejected["error"]["path"], "request.continuations[1].amount")
        self.assertNotIn("state", rejected)
        self.assertEqual(self.transport.calls["capabilities"], 0)
        reference = dk_pr_fix.stage_request(result)
        retained = Path(result["state"]["namespace"]) / reference
        self.assertEqual(json.loads(retained.read_bytes())["continuations"], grants)
        self.assertEqual(retained.read_bytes(), admission.canonical(result["state"]["request_document"]))
        self.assertEqual(dk_pr_fix.stage_request(result), reference)


class PreparedContinuations(unittest.TestCase):
    def setUp(self):
        continuation_fixture.Continuation.setUp(self)

    def request(self, grants=None):
        value = {"pr": PR_URL, "instructions": "Fix the selected issue.", "logical_run": "forwarded"}
        if grants is not None:
            value["continuations"] = grants
        return value

    def controls(self):
        return {"tasks": ["assess-scope"], "finalizers": [], "adapters": DEFAULT_ADAPTERS,
                "limits": {"review_cycles": 1}, "turns": 8}

    def operation(self, name, inputs, key, execution="execution-1"):
        return action.handle(name, {"protocol": "action-v1", "phase": "execute", "input": inputs,
            "context": {"operation_key": key, "execution_fingerprint": execution}}, self.root, self.transport)["result"]

    def prepare_operation(self, request, key="prepare-1", execution="execution-1"):
        relative = git_fixture.stage_request(self, request)
        snapshot = self.operation("snapshot_request", {"request": relative}, "snapshot:" + execution + ":" + relative,
                                  execution)["output"]["snapshot"]
        result = self.operation("prepare", {"snapshot": snapshot, "controls": self.controls()}, key, execution)
        return result, read_artifact(self.root, result["output"]["plan"])

    def retained(self):
        with Ledger(self.root, "forwarded", PR_URL) as ledger:
            return {table: [tuple(row) for row in ledger.db.execute("SELECT * FROM " + table + " ORDER BY rowid")]
                    for table in ("extensions", "reservations", "claims")}

    def accept_original(self, plan):
        task = plan["tasks"][0]
        with Ledger(self.root, "forwarded", PR_URL) as ledger:
            claimed = app.prepare_claim(self.root, self.transport, ledger, plan, {"task": task["id"]})
            app.accept(self.root, self.transport, ledger, plan, {"claim": claimed["claim"], "agent": AGENTS[0],
                "report": continuation_fixture.Continuation.report(self), "round": 0})
            ledger.reserve("test-retained-allowance", "original-operation", 1)

    def test_prepare_batch_replay_replacement_keeps_capacity_and_original_result(self):
        original, plan = self.prepare_operation(self.request())
        self.accept_original(plan)
        before = self.retained()
        grants = [grant("test-retained-allowance", "extra-one"), grant("second-allowance", "extra-two", 2)]
        request = self.request(grants + [copy.deepcopy(grants[0])])
        real = preparation.atomic_json
        def lost_receipt(path, value):
            if path.name == digest(["prepare", "continued-operation"]) + ".json":
                raise OSError("lost preparation response after grants")
            return real(path, value)
        with patch.object(preparation, "atomic_json", side_effect=lost_receipt), self.assertRaisesRegex(OSError, "after grants"):
            self.prepare_operation(request, "continued-operation")
        self.assertEqual(len(self.retained()["extensions"]), 2)
        first, continued = self.prepare_operation(request, "continued-operation")
        self.assertEqual(continued, plan, "administrative grants do not alter native assignments or plan evidence")
        self.assertEqual(self.prepare_operation(request, "continued-operation")[0], first)
        _, replaced = self.prepare_operation(request, "replacement-operation", "execution-2")
        self.assertEqual(replaced["logical_run"], plan["logical_run"])
        self.assertEqual(replaced["execution_fingerprint"], "execution-2")
        with self.assertRaisesRegex(ValueError, "different admitted execution/configuration"):
            action.verify_closure(self.root, plan, "execution-2")
        retained = self.retained()
        self.assertEqual(len(retained["extensions"]), 2)
        self.assertEqual(retained["claims"], before["claims"])
        self.assertEqual(retained["reservations"], before["reservations"])
        self.assertEqual(self.operation("prepare", {"snapshot": artifact(self.root, self.request()),
            "controls": self.controls()}, "prepare-1"), original)
        with Ledger(self.root, "forwarded", PR_URL) as ledger:
            self.assertEqual(ledger.granted("test-retained-allowance"), 1)
            self.assertEqual(ledger.granted("second-allowance"), 2)
            self.assertEqual(ledger.reserve("test-retained-allowance", "original-operation", 10), 1)
            self.assertEqual(ledger.reserve("test-retained-allowance", "continued-operation", 10), 2)
            with self.assertRaisesRegex(ValueError, "retained allowance exhausted"):
                ledger.reserve("test-retained-allowance", "third-operation", 10)
            self.assertEqual(ledger.db.execute("SELECT limit_value FROM reservations WHERE operation=?",
                ("original-operation",)).fetchone()[0], 1)

    def test_malformed_later_grant_cannot_change_grants_claims_or_capacity(self):
        _, plan = self.prepare_operation(self.request([grant("retained", "retained")]))
        self.accept_original(plan)
        before = self.retained()
        malformed = self.request([grant("new", "new"), {**grant("later", "later"), "amount": False}])
        relative = git_fixture.stage_request(self, malformed)
        with self.assertRaisesRegex(ValueError, "continuation amount out of bounds"):
            self.operation("snapshot_request", {"request": relative}, "malformed-snapshot")
        with self.assertRaisesRegex(ValueError, "continuation amount out of bounds"):
            self.operation("prepare", {"snapshot": artifact(self.root, malformed), "controls": self.controls()}, "malformed-prepare")
        with self.assertRaisesRegex(ValueError, "continuation amount out of bounds"):
            prepare(self.root, malformed, self.controls(), "direct-execution", self.transport)
        self.assertEqual(self.retained(), before)
        # A well-formed later conflict must also roll back the earlier new grant.
        conflicting = self.request([grant("new", "new"), grant("different", "retained")])
        with self.assertRaisesRegex(ValueError, "continuation request identity conflict"):
            self.prepare_operation(conflicting, "conflicting-prepare")
        self.assertEqual(self.retained(), before)
