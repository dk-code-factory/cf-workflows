"""Explicit contract negotiation through public admission and real helper operations."""
import copy
import unittest
from unittest.mock import patch

from cf_workflows import admission, dk_pr_fix, installed_admission
import dk_pr_fix as helper_fixtures  # noqa: F401
import action
import git_fixture
from prfix import app, initial_candidate
from prfix.core import Ledger, artifact, digest, read_artifact, state_directory
from prfix.prepare import prepare
from prepared_fixture import DEFAULT_ADAPTERS
from test_admission import FakeTransport
from test_dk_pr_fix_continuation import Continuation, PR_URL, AGENTS, AUTH


class AssignmentContract(unittest.TestCase):
    def setUp(self):
        Continuation.setUp(self)
        self.request = {"pr": PR_URL, "instructions": "Fix the selected issue.", "logical_run": "contract"}
        self.controls = {"tasks": ["assess-scope"], "finalizers": [], "adapters": DEFAULT_ADAPTERS}
        self.deployment = {"execution": {"mode": "container", "image": "ghcr.io/fixture/helper@sha256:" + "a" * 64},
                           "agents": {"codex": {"provider": "fixture-provider", "sandbox": "workspace-write"}}}

    def public(self, request):
        return dk_pr_fix.preflight(request=request, configuration=None,
            invocation={"options": {"tasks": ["assess-scope"], "finalizers": []}},
            deployment=self.deployment, repository=self.root, transport=FakeTransport())

    def operation(self, name, inputs, key):
        result = action.handle("invoke", {"protocol": "action-v1", "phase": "execute",
            "input": {"operation": name, "payload": inputs},
            "context": {"operation_key": key, "execution_fingerprint": "same-execution"}},
            self.root, self.transport)
        return result["result"]["output"]

    def prepared(self, controls):
        result = prepare(self.root, self.request, controls, "same-execution", self.transport)
        return result["plan"], read_artifact(self.root, result["plan"])

    def claim(self, reference, plan, key):
        return self.operation("claim", {"plan": reference, "task": plan["tasks"][0]["id"]}, key)

    def accept(self, reference, claimed, key):
        return self.operation("accept", {"plan": reference, "claim": claimed["claim"], "agent": AGENTS[0],
            "report": Continuation.report(self), "round": 0}, key)

    def test_public_projection_declared_input_preparation_and_helper_use_explicit_v1(self):
        absent = self.public(self.request)
        self.assertEqual(absent["preflight"], "admitted", absent)
        self.assertNotIn("assignment_contract", absent["inputs"])
        explicit = self.public({**self.request, "assignment_contract": initial_candidate.CONTRACT})
        self.assertEqual(explicit["preflight"], "admitted", explicit)
        self.assertEqual(explicit["snapshot"]["request"]["assignment_contract"], initial_candidate.CONTRACT)
        self.assertEqual(explicit["inputs"]["assignment_contract"], initial_candidate.CONTRACT)
        self.assertNotIn("assignment_contract", explicit["state"]["request_document"])
        import yaml
        workflow = yaml.safe_load((dk_pr_fix.INSTALL / "workflows/main.yml").read_text())
        self.assertEqual(workflow["on"]["workflow_call"]["inputs"]["assignment_contract"],
                         {"type": "string", "default": "legacy"})
        controls = workflow["jobs"]["prepare"]["with"]["payload"]["controls"]
        self.assertEqual(controls["assignment_contract"], "${{ inputs.assignment_contract }}")
        projected = explicit["inputs"]
        staged = git_fixture.stage_request(self, explicit["state"]["request_document"])
        (state_directory(self.root) / staged).unlink()
        relative = projected["request"]
        (state_directory(self.root) / relative).write_bytes(admission.canonical(explicit["state"]["request_document"]))
        snapshot = self.operation("snapshot_request", {"request": relative}, "snapshot")["snapshot"]
        result = self.operation("prepare", {"snapshot": snapshot,
            "controls": {key: value for key, value in projected.items() if key != "request"}}, "prepare")
        reference, plan = result["plan"], read_artifact(self.root, result["plan"])
        self.assertEqual(plan["assignment_contract"], initial_candidate.CONTRACT)
        self.assertNotIn("assignment_contract", plan["settings"])
        self.assertNotIn("assignment_contract", plan["options"])
        claimed = self.claim(reference, plan, "miss")
        self.assertTrue(claimed["invoke"])
        self.assertEqual(claimed["task_input"]["payload_contract"], initial_candidate.CONTRACT)
        self.assertNotIn("assignment_contract", claimed["task_input"]["task"])
        self.accept(reference, claimed, "accept")
        with patch.object(app, "_candidate_matches", wraps=app._candidate_matches) as matched:
            reused = self.claim(reference, plan, "hit")
        matched.assert_called_once()
        self.assertFalse(reused["invoke"])
        self.assertEqual(reused["claim"], claimed["claim"])
        status = self.operation("task_status", {"plan": reference, "claim": claimed["claim"]}, "status")
        self.assertTrue(status["complete"])
        with Ledger(self.root, plan["logical_run"], PR_URL) as ledger:
            self.assertEqual(app.coverage(self.root, self.transport, ledger, plan, {})["missing"], [])

    def test_versions_isolate_both_directions_even_with_same_execution(self):
        refs = {}
        for contract in ("legacy", initial_candidate.CONTRACT):
            controls = {**self.controls, "assignment_contract": contract}
            reference, plan = self.prepared(controls)
            refs[contract] = reference, plan
            with Ledger(self.root, plan["logical_run"], PR_URL) as ledger:
                self.assertEqual(app.coverage(self.root, self.transport, ledger, plan, {})["missing"],
                                 [plan["tasks"][0]["id"]])
            claimed = self.claim(reference, plan, "miss:" + contract)
            self.assertTrue(claimed["invoke"], "a different contract cannot reuse the preceding report")
            self.accept(reference, claimed, "accept:" + contract)
        for contract, (reference, plan) in refs.items():
            self.assertFalse(self.claim(reference, plan, "hit:" + contract)["invoke"])
        absent_reference, absent_plan = self.prepared(self.controls)
        self.assertNotIn("assignment_contract", absent_plan)
        self.assertNotIn("assignment_contract", absent_plan["tasks"][0])
        self.assertFalse(self.claim(absent_reference, absent_plan, "absent-is-legacy")["invoke"])
        legacy_reference, legacy_plan = refs["legacy"]
        with Ledger(self.root, legacy_plan["logical_run"], PR_URL) as ledger:
            legacy = ledger.db.execute("SELECT * FROM claims ORDER BY rowid LIMIT 1").fetchone()
            ledger.db.execute("UPDATE claims SET coverage='retired-test-result' WHERE id=?", (legacy["id"],))
        changed = self.claim(legacy_reference, legacy_plan, "legacy-after-strict-only")
        self.assertTrue(changed["invoke"], "legacy cannot use the remaining strict accepted report")
        self.assertNotIn("payload_contract", changed["task_input"])

    def test_cross_contract_accept_and_status_reject_without_evidence_effects(self):
        for number, original in enumerate(("legacy", initial_candidate.CONTRACT)):
            other = initial_candidate.CONTRACT if original == "legacy" else "legacy"
            self.request["logical_run"] = "contract-cross-" + str(number)
            reference, plan = self.prepared({**self.controls, "assignment_contract": original})
            foreign_reference, foreign_plan = self.prepared({**self.controls, "assignment_contract": other})
            self.assertEqual(plan["tasks"][0]["id"], foreign_plan["tasks"][0]["id"])
            claimed = self.claim(reference, plan, "original:" + original)

            def evidence():
                with Ledger(self.root, plan["logical_run"], PR_URL) as ledger:
                    rows = {table: [tuple(row) for row in ledger.db.execute("SELECT * FROM " + table + " ORDER BY rowid")]
                            for table in ("claims", "accepted_reports", "submissions", "report_rejections")}
                rows["artifacts"] = {p.name: p.read_bytes() for p in
                    (state_directory(self.root) / "artifacts").iterdir()}
                rows["captures"] = self.transport.calls["capture"]
                return rows

            before = evidence()
            with self.subTest(original=original, operation="accept"), self.assertRaisesRegex(ValueError, "assignment contract"):
                self.accept(foreign_reference, claimed, "foreign-accept:" + original)
            self.assertEqual(before, evidence(), "only the invocation intent may be recorded")
            self.accept(reference, claimed, "matching-accept:" + original)
            before = evidence()
            with self.subTest(original=original, operation="status"), self.assertRaisesRegex(ValueError, "assignment contract"):
                self.operation("task_status", {"plan": foreign_reference, "claim": claimed["claim"]},
                               "foreign-status:" + original)
            self.assertEqual(before, evidence())
            self.assertTrue(self.operation("task_status", {"plan": reference, "claim": claimed["claim"]},
                                          "matching-status:" + original)["complete"])
            self.assertFalse(self.claim(reference, plan, "matching-reuse:" + original)["invoke"])

    def test_malformed_original_strict_contract_rejects_before_accept_or_status(self):
        reference, plan = self.prepared({**self.controls, "assignment_contract": initial_candidate.CONTRACT})
        claimed = self.claim(reference, plan, "strict-original")
        with Ledger(self.root, plan["logical_run"], PR_URL) as ledger:
            row = app._claim(ledger, claimed["claim"])
            original = read_artifact(self.root, row["assignment"])
            for changed in ({**original, "task": {**original["task"], "assignment_contract": "future"}},
                            {**original, "initial_candidate": {**original["initial_candidate"], "version": False}},
                            {**original, "initial_candidate": {**original["initial_candidate"], "digest": "0" * 64}}):
                retained = artifact(self.root, changed)
                ledger.db.execute("UPDATE claims SET assignment=? WHERE id=?", (retained, claimed["claim"]))
                before = {table: [tuple(row) for row in ledger.db.execute("SELECT * FROM " + table)]
                          for table in ("claims", "accepted_reports", "submissions", "report_rejections")}
                with self.subTest(changed=changed), patch.object(app, "_snapshot") as captured:
                    with self.assertRaisesRegex(ValueError, "assignment contract"):
                        self.accept(reference, claimed, "malformed-accept:" + digest(changed))
                    with self.assertRaisesRegex(ValueError, "assignment contract"):
                        self.operation("task_status", {"plan": reference, "claim": claimed["claim"]},
                                       "malformed-status:" + digest(changed))
                    captured.assert_not_called()
                self.assertEqual(before, {table: [tuple(row) for row in ledger.db.execute("SELECT * FROM " + table)]
                                          for table in before})

    def test_invalid_versions_and_other_public_entries_reject(self):
        for value in (None, False, 0, [], {}, "", "future", "LEGACY"):
            with self.subTest(value=value):
                rejected = self.public({**self.request, "assignment_contract": value})
                self.assertEqual(rejected["preflight"], "rejected", rejected)
                self.assertEqual(rejected["error"]["path"], "request.assignment_contract")
                with self.assertRaisesRegex(ValueError, "unsupported assignment contract"):
                    self.prepared({**self.controls, "assignment_contract": value})
        explicit_legacy = self.public({**self.request, "assignment_contract": "legacy"})
        self.assertEqual(explicit_legacy["inputs"]["assignment_contract"], "legacy")
        with self.assertRaisesRegex(admission.AdmissionError, "only by dk-pr-fix"):
            installed_admission.dispatch({"skill": "dk-pr-feedback-read", "scope": {"skill": "dk-pr-feedback-read"},
                "request": {"inputs": {"schema_version": 1, "kind": "cf-workflows-admission",
                    "configuration": None, "deployment": self.deployment,
                    "request": {**self.request, "assignment_contract": initial_candidate.CONTRACT}}}}, None)

    def test_unsupported_mixed_strict_plan_and_unknown_context_have_no_claim_effects(self):
        original = copy.deepcopy(self.controls)
        # Even a selected review adds a verifier and writer in fix mode; no exemption.
        adapters = {**DEFAULT_ADAPTERS, "plain-review": {"kind": "review", "writes": False,
                    "definition": "reviewer", "assignment": "Review this source."}}
        for tasks in (["read-feedback"], ["address-feedback"], ["plain-review"],
                      ["assess-scope", "read-feedback"], [{"stage": "ci"}], []):
            with self.subTest(tasks=tasks), patch("prfix.capture.capture") as captured, patch("prfix.prepare.artifact") as stored:
                with self.assertRaisesRegex(ValueError, "ordinary cacheable read-only"):
                    prepare(self.root, {**self.request, "continuations": [{"name": "more", "amount": 1,
                        "authorization": AUTH}]}, {**original, "tasks": tasks, "adapters": adapters,
                        "assignment_contract": initial_candidate.CONTRACT}, "same-execution", self.transport)
                captured.assert_not_called()
                stored.assert_not_called()
        reference, plan = self.prepared({**original, "assignment_contract": initial_candidate.CONTRACT})
        unsupported = [
            {"adapters": {"assess-scope": {"kind": "scope", "writes": False, "cacheable": False,
                "definition": "leaf", "assignment": "Inspect without caching."}}},
            {"supplied_bindings": {plan["tasks"][0]["id"]: {"binding": "a" * 64, "sha256": "b" * 64,
                "name": "selected", "definition_digest": "c" * 64}}}]
        for extra in unsupported:
            with self.subTest(extra=extra), patch("prfix.capture.capture") as captured, patch("prfix.prepare.artifact") as stored:
                with self.assertRaisesRegex(ValueError, "ordinary cacheable read-only"):
                    self.prepared({**original, "assignment_contract": initial_candidate.CONTRACT, **extra})
                captured.assert_not_called()
                stored.assert_not_called()
        with Ledger(self.root, plan["logical_run"], PR_URL) as ledger:
            self.assertEqual(ledger.db.execute("SELECT count(*) FROM extensions").fetchone()[0], 0)
            before = {t: list(ledger.db.execute("SELECT * FROM " + t)) for t in ("claims", "reservations")}
            with patch.object(app, "_snapshot") as captured, self.assertRaisesRegex(ValueError, "unsupported strict initial"):
                app.prepare_claim(self.root, self.transport, ledger, plan,
                                  {"task": plan["tasks"][0]["id"], "future_context": {"unknown": True}})
            captured.assert_not_called()
            self.assertEqual(before, {t: list(ledger.db.execute("SELECT * FROM " + t)) for t in before})
