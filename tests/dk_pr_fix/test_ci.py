import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
import git_fixture

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "cf_workflows" / "workflows" / "dk-pr-fix" / "workflows" / "helpers"))
from prfix import ci
from prfix.capture import identity
from prfix.core import Ledger


PR = identity("https://github.com/owner/repo/pull/17")
HEAD = "a" * 40


def observation(conclusion="failure"):
    return {"head": HEAD, "evidence": "original-evidence", "checks": [
        {"id": "9", "name": "Test", "status": "completed", "conclusion": conclusion,
         "run_id": "2", "job_id": "3", "attempt": 4}]}


def candidate():
    return {"check_id": "9", "run_id": "2", "job_id": "3", "attempt": 4,
            "kind": "flake", "workflow": ".github/workflows/test.yml", "job": "Test",
            "test": "TestFlaky", "signature": "intermittent gateway timeout",
            "issue": "https://github.com/owner/repo/issues/8"}


class Provider:
    def __init__(self):
        self.head = HEAD
        self.run = {"id": 2, "head_sha": HEAD, "run_attempt": 4, "path": ".github/workflows/test.yml@refs/heads/fix"}
        self.job = {"id": 3, "head_sha": HEAD, "run_id": 2, "run_attempt": 4, "name": "Test",
                    "status": "completed", "conclusion": "failure",
                    "check_run_url": "https://api.github.com/repos/owner/repo/check-runs/9",
                    "steps": [{"name": "Tests", "number": 2, "status": "completed", "conclusion": "failure"}]}
        declared = {k: candidate()[k] for k in ("workflow", "job", "test", "signature")}
        self.issue = {"state": "open", "html_url": "https://github.com/owner/repo/issues/8",
                      "title": "Known flake", "body": "```dk-flaky\n" + json.dumps(dict(declared, flaky=True)) + "\n```"}
        self.logs = "\n".join("Test\tTests\t" + line for line in (
            "=== RUN   TestFlaky", "    client.go:17: intermittent gateway timeout",
            "--- FAIL: TestFlaky (0.10s)", "FAIL", "exit status 1"))
        self.observations = 0

    def request(self, method, route, payload=None):
        if route.endswith("/actions/runs/2"):
            return copy.deepcopy(self.run)
        if route.endswith("/actions/jobs/3"):
            return copy.deepcopy(self.job)
        if route.endswith("/issues/8"):
            return copy.deepcopy(self.issue)
        raise AssertionError("unexpected route " + route)

    def pages(self, route, key=None):
        # Issue search of automatic flake learning; none is configured here.
        if not route.startswith("search/issues?q=") or key != "items":
            raise AssertionError("unexpected pages route " + route)
        return []

    def failure_logs(self, pr, run, job, attempt):
        if (pr, run, job, attempt) != (PR, "2", "3", 4):
            raise AssertionError("wrong log identity")
        return self.logs

    def capture(self, pr):
        return {"metadata": {"head": {"sha": self.head}}}

    def observe_ci(self, pr, head):
        self.observations += 1
        result = observation("success")
        result["head"] = self.head
        return result


class CITests(unittest.TestCase):
    def setUp(self):
        git_fixture.state(self)


    def test_deadline_survives_restart_head_change_and_changed_timeout(self):
        with tempfile.TemporaryDirectory(prefix="portable-pr-ci-") as temporary:
            root = Path(temporary)
            plan = {"pr": PR, "logical_run": "retained", "options": {"ci": {"timeout_seconds": 120}}}
            ledger = Ledger(root, "retained", PR["url"])
            provider = Provider()
            try:
                first = ci.observe(provider, plan, ledger, "first")
                self.assertTrue(first["ready"])
                self.assertEqual(provider.observations, 1)
            finally:
                ledger.close()
            ledger = Ledger(root, "retained", PR["url"])
            try:
                plan["options"]["ci"]["timeout_seconds"] = 3600
                provider.head = "b" * 40
                second = ci.observe(provider, plan, ledger, "second")
                self.assertEqual(second["deadline"], first["deadline"])
                self.assertEqual(second["head"], provider.head)
                ledger.db.execute("UPDATE deadlines SET value=0")
                with self.assertRaisesRegex(TimeoutError, "exhausted"):
                    ci.observe(provider, plan, ledger, "third")
                self.assertEqual(provider.observations, 2)
            finally:
                ledger.close()

    def test_repair_and_rerun_reservations_replay_without_renewing_allowance(self):
        with tempfile.TemporaryDirectory(prefix="portable-pr-ci-") as temporary:
            ledger = Ledger(Path(temporary), "retained", PR["url"])
            try:
                self.assertEqual(ci.reserve_repair(ledger, "cycle1", "op1", 1), 1)
                self.assertEqual(ci.reserve_repair(ledger, "cycle1", "op1", 1), 1)
                with self.assertRaisesRegex(ValueError, "exhausted"):
                    ci.reserve_repair(ledger, "cycle1", "op2", 1)
                self.assertEqual(ci.reserve_rerun(ledger, HEAD, "rerun1", 1), 1)
                with self.assertRaisesRegex(ValueError, "exhausted"):
                    ci.reserve_rerun(ledger, HEAD, "rerun2", 1)
            finally:
                ledger.close()


if __name__ == "__main__":
    unittest.main()
