"""Actual claim-path payload contract; local Git/SQLite/fake capture, no engine."""
import copy
import unittest
from unittest.mock import patch

import dk_pr_fix  # noqa: F401
from dk_pr_fix import test_app as fixtures
import action
from prfix import app, initial_candidate
from prfix.core import artifact, canonical, digest, read_artifact
from prfix.prepare import custom_policy, custom_prompts, customize, prepare, _definition


class InitialCandidate(unittest.TestCase):
    def setUp(self):
        fixtures.AppTests.setUp(self)
        request = self.fixture.request
        self.fixture.prepared = prepare(self.root,
            {key: request[key] for key in ("pr", "instructions", "authorizations")},
            {"tasks": ["local:review"], "finalizers": [], "assignment_contract": initial_candidate.CONTRACT,
             "adapters": {"local:review": {**request["adapters"]["local:review"], "kind": "inspection"}}},
            self.plan["execution_fingerprint"], self.provider,
            {key: _definition(self.root, value) for key, value in request["roles"].items()})
        self.plan = read_artifact(self.root, self.fixture.prepared["plan"])
        self.review = self.plan["tasks"][0]

    def legacy(self):
        self.plan.pop("assignment_contract", None)
        for task in self.plan["tasks"]:
            task.pop("assignment_contract", None)
        self.plan["fingerprint"] = digest({k: v for k, v in self.plan.items() if k != "fingerprint"})
        self.fixture.prepared["plan"] = artifact(self.root, self.plan)

    def claim(self, **inputs):
        return app.prepare_claim(self.root, self.provider, self.ledger, self.plan,
                                 {"task": self.review["id"], **inputs})

    def accept(self, claimed):
        return app.accept(self.root, self.provider, self.ledger, self.plan,
                          {"claim": claimed["claim"], "agent": fixtures.REVIEWER,
                           "report": self.fixture.report(), "round": 0})

    def retained(self, claimed):
        return read_artifact(self.root, app._claim(self.ledger, claimed["claim"])["assignment"])

    def helper(self, operation, inputs, key, *, execution=None):
        request = {"protocol": "action-v1", "phase": "execute",
                   "input": {"operation": operation, "payload": {
                       "plan": self.fixture.prepared["plan"], **inputs}},
                   "context": {"operation_key": key, "execution_fingerprint":
                               execution or self.plan["execution_fingerprint"]}}
        return action.handle("invoke", request, self.root, self.provider)["result"]["output"]

    def test_real_helper_route_renders_candidate_and_compares_accepted_hit(self):
        # task.yml supplies plan; action._execute supplies _operation. Neither
        # routing value is an assignment field or part of model semantics.
        real_prepare, real_matches = app.prepare_claim, app._candidate_matches
        with patch.object(app, "prepare_claim", wraps=real_prepare) as prepared:
            claimed = self.helper("claim", {"task": self.review["id"], "payload": {"exact": True}}, "first")
        routed = prepared.call_args.args[-1]
        self.assertEqual(routed["plan"], self.fixture.prepared["plan"])
        self.assertEqual(routed["_operation"], digest([self.plan["logical_run"], "claim", "first"]))
        self.assertTrue(claimed["invoke"])
        self.assertEqual(claimed["task_input"]["payload_contract"], initial_candidate.CONTRACT)
        self.assertFalse({"plan", "_operation", "claim", "invocation"} & set(claimed["task_input"]))
        self.assertNotIn("runtime_fingerprint", claimed["task_input"]["task"])
        self.assertEqual(self.retained(claimed)["claim"], claimed["claim"])
        self.helper("accept", {"claim": claimed["claim"], "agent": fixtures.REVIEWER,
                              "report": self.fixture.report(), "round": 0}, "accepted")
        with patch.object(app, "_candidate_matches", wraps=real_matches) as matched:
            reused = self.helper("claim", {"task": self.review["id"], "payload": {"exact": True}}, "second")
        matched.assert_called_once()
        self.assertEqual(matched.call_args.args[-1]["task_input"], claimed["task_input"])
        self.assertFalse(reused["invoke"])
        self.assertEqual((reused["claim"], reused["report"]),
                         (claimed["claim"], app._claim(self.ledger, claimed["claim"])["report"]))
        self.assertEqual(len(app._claims(self.ledger)), 1)
        with self.assertRaisesRegex(ValueError, "different admitted execution/configuration"):
            self.helper("claim", {"task": self.review["id"]}, "foreign", execution="foreign")

    def test_real_helper_route_unknown_context_keeps_legacy_payload(self):
        self.legacy()
        with patch.object(initial_candidate, "render", wraps=initial_candidate.render) as rendered:
            claimed = self.helper("claim", {"task": self.review["id"], "future_context": {"unknown": True}}, "unknown")
        rendered.assert_not_called()
        self.assertTrue(claimed["invoke"])
        self.assertEqual(claimed["task_input"], self.retained(claimed))
        self.assertEqual(claimed["task_input"]["claim"], claimed["claim"])
        self.assertIn("runtime_fingerprint", claimed["task_input"]["task"])
        self.assertNotIn("payload_contract", claimed["task_input"])

    def test_one_renderer_before_lookup_delivers_exact_miss_bytes_and_retains_routing(self):
        self.plan["settings"] = {"include_summary": True, "request_changes": False,
                                 "custom": {"unknown": [None, {"exact": "  value\n"}]}}
        self.review.update(required=False, future_task_field={"keep": True}, base_assignment=self.review["assignment"])
        customize(self.review, "local:review", "tasks", custom_prompts([
            {"id": "replace", "slot": "behavior_replacement", "target": "local:review", "text": "Exact replacement prompt"},
            {"id": "custom", "slot": "task", "target": "local:review", "text": "Exact supplementary prompt"}]),
            custom_policy({"requirements": ["Exact policy"]}))
        produced = []
        real_render, real_current = initial_candidate.render, app._current
        def render(*args, **kwargs):
            result = real_render(*args, **kwargs)
            produced.append(copy.deepcopy(result))
            return result
        def current(*args):
            self.assertEqual(len(produced), 1)
            self.assertEqual(self.ledger.db.execute("SELECT count(*) FROM claims").fetchone()[0], 0)
            self.assertEqual(self.ledger.db.execute("SELECT count(*) FROM reservations").fetchone()[0], 0)
            return real_current(*args)
        with patch.object(initial_candidate, "render", side_effect=render), patch.object(app, "_current", side_effect=current):
            claimed = self.claim(payload={"all": ["payload", None], "claim": "user-visible-value"})
        self.assertTrue(claimed["invoke"])
        self.assertEqual(len(produced), 1)
        self.assertEqual(claimed["prompt"].encode(), produced[0]["prompt"].encode())
        self.assertTrue(claimed["prompt"].startswith("Exact replacement prompt\n"))
        self.assertEqual(canonical(claimed["task_input"]), canonical(produced[0]["task_input"]))
        self.assertEqual((claimed["definition"], self.plan["turns"]),
                         (produced[0]["definition"], produced[0]["turns"]))
        retained = self.retained(claimed)
        self.assertEqual(retained["claim"], claimed["claim"])
        self.assertEqual(retained["invocation"], 0)
        self.assertEqual(retained["task"]["runtime_fingerprint"], self.plan["execution_fingerprint"])
        self.assertEqual(retained.pop("initial_candidate"), {"version": initial_candidate.CONTRACT,
                         "digest": digest(produced[0]), "turns": self.plan["turns"]})
        expected = copy.deepcopy(retained)
        del expected["claim"], expected["invocation"], expected["task"]["runtime_fingerprint"]
        del expected["task"]["assignment_contract"]
        expected["payload_contract"] = initial_candidate.CONTRACT
        self.assertEqual(claimed["task_input"], expected)
        self.assertEqual(claimed["task_input"]["settings"], self.plan["settings"])
        self.assertEqual(claimed["task_input"]["payload"]["claim"], "user-visible-value")
        claimed["task_input"]["task"]["future_task_field"]["keep"] = False
        claimed["task_input"]["settings"]["custom"]["unknown"].append("mutated")
        self.assertTrue(self.review["future_task_field"]["keep"])
        self.assertEqual(len(self.plan["settings"]["custom"]["unknown"]), 2)
        self.assertEqual(self.retained(claimed)["task"], retained["task"])

    def test_exact_candidate_and_original_report_association_are_required_for_hit(self):
        claimed = self.claim(payload={"exact": "one"})
        self.accept(claimed)
        reused = self.claim(payload={"exact": "one"})
        self.assertFalse(reused["invoke"])
        self.assertEqual((reused["claim"], reused["report"]),
                         (claimed["claim"], app._claim(self.ledger, claimed["claim"])["report"]))
        self.assertEqual(len(app._claims(self.ledger)), 1)
        self.ledger.db.execute("DELETE FROM accepted_reports")
        with self.assertRaisesRegex(ValueError, "lost its original native evidence"):
            self.claim(payload={"exact": "one"})

    def test_changed_payload_required_and_full_settings_narrow_legacy_hits(self):
        self.plan["settings"] = {"include_summary": False, "request_changes": False}
        first = self.claim(payload={"exact": "one"})
        self.accept(first)
        # The old lookup ignores payload, task.required and these publication settings.
        self.assertIsNotNone(app._current(self.ledger, app._snapshot(self.root, self.provider, self.plan), self.review))
        changed = self.claim(payload={"exact": "two"})
        self.assertTrue(changed["invoke"])
        self.accept(changed)
        self.review["required"] = False
        self.assertIsNotNone(app._current(self.ledger, app._snapshot(self.root, self.provider, self.plan), self.review))
        changed = self.claim(payload={"exact": "two"})
        self.assertTrue(changed["invoke"])
        self.accept(changed)
        self.plan["settings"]["request_changes"] = True
        self.plan["settings"]["include_summary"] = True
        self.assertIsNotNone(app._current(self.ledger, app._snapshot(self.root, self.provider, self.plan), self.review))
        changed = self.claim(payload={"exact": "two"})
        self.assertTrue(changed["invoke"])
        self.assertEqual(changed["task_input"]["settings"], self.plan["settings"])
        self.assertEqual(len(app._claims(self.ledger)), 4)

    def test_every_rendered_semantic_value_remains_in_comparison(self):
        claimed = self.claim()
        self.accept(claimed)
        current = app._claim(self.ledger, claimed["claim"])
        assignment = self.retained(claimed)
        assignment.pop("initial_candidate")
        cases = [("settings", {"custom": {"future": [None, "different"]}}),
                 ("snapshot", {**assignment["snapshot"], "future": "different"}),
                 ("authorization", {"custom": {"source": "different"}}),
                 ("instructions", "Different exact instructions"), ("report_contract", "Different contract"),
                 ("findings", [{"id": "future", "exact": "different"}]),
                 ("verified_existing_fixes", {"future": "different"}),
                 ("task", {**assignment["task"], "unknown": {"exact": "different"}}),
                 ("task", {**assignment["task"], "assignment": "Different targeted prompt"}),
                 ("task", {**assignment["task"], "policy": {"requirements": ["Different policy"]}})]
        for key, value in cases:
            with self.subTest(key=key, value=value):
                changed = initial_candidate.render({**assignment, key: value}, turns=self.plan["turns"])
                self.assertFalse(app._candidate_matches(self.root, self.ledger, self.review, current, changed))
        changed = initial_candidate.render(assignment, turns=self.plan["turns"] + 1)
        self.assertFalse(app._candidate_matches(self.root, self.ledger, self.review, current, changed))

    def test_payload_json_types_cannot_compare_equal_by_python_coercion(self):
        claimed = self.claim(payload={"value": True})
        self.accept(claimed)
        changed = self.claim(payload={"value": 1})
        self.assertTrue(changed["invoke"])
        self.assertIs(type(changed["task_input"]["payload"]["value"]), int)
        self.assertNotEqual(changed["claim"], claimed["claim"])

    def test_unversioned_or_foreign_version_reports_are_not_migrated(self):
        for version in (None, "future-contract"):
            with self.subTest(version=version):
                claimed = self.claim()
                self.accept(claimed)
                assignment = self.retained(claimed)
                if version is None:
                    assignment.pop("initial_candidate")
                else:
                    assignment["initial_candidate"]["version"] = version
                reference = artifact(self.root, assignment)
                self.ledger.db.execute("UPDATE claims SET assignment=? WHERE id=?", (reference, claimed["claim"]))
                refreshed = self.claim()
                self.assertTrue(refreshed["invoke"])
                self.assertNotEqual(refreshed["claim"], claimed["claim"])
                self.accept(refreshed)

    def test_special_and_unknown_context_fall_back_without_filtering(self):
        for changed in ({"writes": True}, {"cacheable": False}, {"kind": "decisions"},
                        {"supplied_skill": {}}, {"alternatives_handoff": "other"}, {"splitting": "unknown"},
                        {"kind": "reply"}, {"kind": "description", "skill": "describe-pr"}):
            with self.subTest(task=changed):
                self.assertFalse(initial_candidate.supports(self.plan, {**self.review, **changed}, {"task": self.review["id"]}))
        self.assertFalse(initial_candidate.supports(self.plan, self.review, {"task": self.review["id"], "publication": "audience"}))
        self.legacy()
        real = app._initial_assignment
        def extended(*args, **kwargs):
            return {**real(*args, **kwargs), "future_context": {"preserve": "all"}}
        with patch.object(app, "_initial_assignment", side_effect=extended):
            claimed = self.claim()
        self.assertEqual(claimed["task_input"]["future_context"], {"preserve": "all"})
        self.assertEqual(claimed["task_input"]["claim"], claimed["claim"])
        self.assertIn("runtime_fingerprint", claimed["task_input"]["task"])
        self.assertNotIn("payload_contract", claimed["task_input"])
        self.assertNotIn("initial_candidate", self.retained(claimed))

    def test_noncacheable_legacy_delivery_and_global_guard_stay_in_force(self):
        self.legacy()
        self.review["cacheable"] = False
        claimed = self.claim()
        retained = self.retained(claimed)
        self.assertEqual(claimed["task_input"], retained)
        self.assertNotIn("initial_candidate", retained)
        with self.assertRaisesRegex(ValueError, "different admitted execution/configuration"):
            action.verify_closure(self.root, self.plan, "foreign-execution")
        self.assertIn("runtime_fingerprint", claimed["task_input"]["task"])

    def test_equal_semantic_candidate_cannot_bypass_changed_global_execution(self):
        claimed = self.claim()
        self.accept(claimed)
        old_plan = copy.deepcopy(self.plan)
        self.plan["execution_fingerprint"] = "different-admitted-execution"
        self.review["runtime_fingerprint"] = self.plan["execution_fingerprint"]
        snapshot = app._snapshot(self.root, self.provider, self.plan)
        self.assertIsNone(app._current(self.ledger, snapshot, self.review))
        refreshed = self.claim()
        self.assertTrue(refreshed["invoke"])
        self.assertEqual(canonical(refreshed["task_input"]), canonical(claimed["task_input"]))
        self.assertNotEqual(refreshed["claim"], claimed["claim"])
        with self.assertRaisesRegex(ValueError, "different admitted execution/configuration"):
            action.verify_closure(self.root, old_plan, self.plan["execution_fingerprint"])

    def test_feedback_procedure_still_receives_its_complete_legacy_context(self):
        self.legacy()
        self.review.update(kind="inspection", skill="read-feedback")
        claimed = self.claim()
        self.assertTrue(claimed["invoke"])
        self.assertIn("feedback", claimed["task_input"])
        self.assertEqual(claimed["task_input"], self.retained(claimed))
        self.assertNotIn("payload_contract", claimed["task_input"])
        self.assertNotIn("initial_candidate", claimed["task_input"])
