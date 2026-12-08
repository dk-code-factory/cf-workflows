import hashlib
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import git_fixture

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "cf_workflows" / "workflows" / "dk-pr-fix" / "workflows" / "helpers"))
from prfix import core
from prfix.prepare import prepare, TASK_ALIASES
from prepared_fixture import DEFAULT_ADAPTERS
from test_capture import Fixture, PR, git


class PrepareTests(unittest.TestCase):
    def setUp(self):
        git_fixture.isolate(self)
        self.temp = tempfile.TemporaryDirectory(prefix="portable-pr-prepare-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.fixture = Fixture(self.root)
        (self.root / "roles").mkdir()
        roles = {}
        for name in ("leaf", "reviewer", "verifier", "fixer", "audience"):
            path = self.root / "roles" / (name + ".yaml")
            path.write_text('name: "' + name + '"\ndescription: "Fixture task"\n'
                            'instructions: "Retain evidence and follow assigned scope."\n')
            roles[name] = path.relative_to(self.root).as_posix()
        git(self.root, "add", "roles")
        git(self.root, "commit", "-m", "Declare native roles")
        self.fixture.metadata["head"]["sha"] = git(self.root, "rev-parse", "HEAD")
        self.request = {"pr": PR["url"], "instructions": "Fix the selected issue.",
                        "image": "ghcr.io/fixture/python-git-gh@sha256:" + "a" * 64,
                        "roles": roles, "options": {"tasks": [], "finalizers": []},
                        "settings": {"scope": "selected issue only"}, "authorizations": {}}

    def prepare(self, request=None, controls=None, fingerprint="fixture-execution"):
        original = request or {key: value for key, value in self.request.items()
                               if key in {"pr", "instructions", "authorizations", "logical_run"}}
        selected = {"adapters": DEFAULT_ADAPTERS, **(controls if controls is not None else
                    {**self.request["options"], "settings": self.request["settings"]})}
        from prfix.prepare import _definition
        definitions = {key: _definition(self.root, value) for key, value in self.request["roles"].items()}
        result = prepare(self.root, original, selected, fingerprint, self.fixture, definitions)
        return result, core.read_artifact(self.root, result["plan"])

    def test_empty_selections_prepare_only_immutable_data(self):
        before = {path.relative_to(self.root): path.read_bytes() for path in self.root.rglob("*")
                  if path.is_file() and ".git" not in path.parts}
        result, plan = self.prepare()
        self.assertEqual(plan["tasks"], [])
        self.assertEqual(result["stages"], [])
        self.assertEqual(plan["fingerprint"], core.digest({k: v for k, v in plan.items() if k != "fingerprint"}))
        self.assertEqual(set(result), {"logical_run", "plan", "stages", "limits", "turns", "merge_authorized",
                                       "findings_authorized", "approval_authorized", "fork_ci_authorized",
                                       "recovery_authorized"})
        self.assertFalse((self.root / core.GENERATED).exists())
        after = {path.relative_to(self.root): path.read_bytes() for path in self.root.rglob("*")
                 if path.is_file() and ".git" not in path.parts}
        self.assertEqual(before, after)


    def test_managed_stages_preserve_outer_settings_and_resources(self):
        controls = {"tasks": ["dk-workflows:dk-pr-publish", "dk-workflows:dk-ci"],
                    "finalizers": [], "settings": {"scope": "retained configuration"},
                    "resources": ["roles/leaf.yaml"]}
        _, plan = self.prepare(controls=controls)
        self.assertEqual(plan["settings"], controls["settings"])
        self.assertEqual(plan["resources"], {"roles/leaf.yaml":
                         hashlib.sha256((self.root / "roles/leaf.yaml").read_bytes()).hexdigest()})


    def test_writing_tasks_require_repository_local_git_identity(self):
        for key in ("user.name", "user.email"):
            original = git(self.root, "config", "--local", "--get", key)
            git(self.root, "config", "--local", "--unset", key)
            try:
                with self.subTest(key=key), self.assertRaisesRegex(ValueError, "repository-local Git"):
                    self.prepare(controls={"tasks": ["dk-workflows:dk-pr-feedback-address"]})
                self.prepare()  # Read-only plans do not require commit identity.
            finally:
                git(self.root, "config", "--local", key, original)

    def test_changed_inputs_and_configuration_preserve_budgets(self):
        first, plan = self.prepare()
        with core.Ledger(self.root, first["logical_run"], PR["url"]) as ledger:
            ledger.reserve("review_cycles", "original", 1)
        second, _ = self.prepare(fingerprint="changed-admitted-config")
        third, _ = self.prepare(request={"pr": PR["url"], "instructions": "Changed exact instruction"})
        self.assertEqual(first["logical_run"], second["logical_run"])
        self.assertEqual(second["logical_run"], third["logical_run"])
        self.assertEqual(len({first["plan"], second["plan"], third["plan"]}), 3)
        with core.Ledger(self.root, third["logical_run"], PR["url"]) as ledger:
            with self.assertRaisesRegex(ValueError, "exhausted"):
                ledger.reserve("review_cycles", "replacement", 1)


    def test_unknown_state_files_remain_untouched(self):
        self.prepare()
        sentinel = Path(self.state_dir) / "unrelated.txt"
        sentinel.write_text("Preserve this")
        self.prepare()
        self.assertEqual(sentinel.read_text(), "Preserve this")

class PreparationOperationTests(unittest.TestCase):
    def setUp(self):
        git_fixture.isolate(self)
        self.temp = tempfile.TemporaryDirectory(prefix="prfix-preparation-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.provider = Fixture(self.root)
        self.original = {"pr": PR["url"], "instructions": "Original exact request"}
        self.request = git_fixture.stage_request(self, self.original)
        self.request_path = Path(self.state_dir) / self.request

    def handle(self, operation, phase, inputs, checkpoint=None, execution="fixture-admission"):
        import action
        request = {"protocol": "action-v1", "phase": phase, "input": inputs,
                   "context": {"operation_key": operation + ":fixture", "execution_fingerprint": execution}}
        if checkpoint is not None:
            request["checkpoint"] = {"result": checkpoint}
        return action.handle(operation, request, self.root, self.provider)

    def test_snapshot_survives_response_loss_and_request_replacement(self):
        inputs = {"request": self.request}
        self.handle("snapshot_request", "bindings", inputs)
        self.assertEqual(sorted(os.listdir(self.state_dir)), [core.STATE_MARKER, "requests"])
        self.assertEqual(self.handle("snapshot_request", "reconcile", inputs)["outcome"], "no_effect")
        result = self.handle("snapshot_request", "execute", inputs)["result"]
        self.request_path.write_text(json.dumps({**self.original, "instructions": "Changed later"}))
        self.assertEqual(self.handle("snapshot_request", "reconcile", inputs)["result"], result)
        self.assertTrue(self.handle("snapshot_request", "validate_checkpoint", inputs, result)["valid"])
        self.assertEqual(core.read_artifact(self.root, result["output"]["snapshot"]), self.original)
        with self.assertRaisesRegex(ValueError, "identity conflict"):
            self.handle("snapshot_request", "execute", inputs, execution="changed-config")

    def test_request_is_read_only_from_a_content_named_state_file(self):
        (self.root / "request.json").write_text(json.dumps(self.original))
        for invalid in ("request.json", ".git/request.json", "requests/../request.json",
                        "requests/" + "0" * 64 + ".json"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.handle("snapshot_request", "execute", {"request": invalid})
        self.request_path.write_text(json.dumps({**self.original, "instructions": "Edited after staging"}))
        with self.assertRaisesRegex(ValueError, "content name"):
            self.handle("snapshot_request", "execute", {"request": self.request})
        self.assertFalse((Path(self.state_dir) / "artifacts").exists())

    def test_plan_preparation_retains_result_without_generated_definitions(self):
        snapshot = self.handle("snapshot_request", "execute", {"request": self.request})["result"]["output"]["snapshot"]
        inputs = {"snapshot": snapshot, "controls": {"tasks": [], "finalizers": []}}
        result = self.handle("prepare", "execute", inputs)["result"]
        self.assertEqual(self.handle("prepare", "reconcile", inputs)["result"], result)
        self.assertTrue(self.handle("prepare", "validate_checkpoint", inputs, result)["valid"])
        plan = core.read_artifact(self.root, result["output"]["plan"])
        self.assertEqual(plan["execution_fingerprint"], "fixture-admission")
        self.assertFalse((self.root / core.GENERATED).exists())
        self.assertFalse(any(self.root.rglob("*.yml")))

    def completed_pair(self):
        inputs = {"request": self.request}
        snapshot = self.handle("snapshot_request", "execute", inputs)["result"]
        plan_inputs = {"snapshot": snapshot["output"]["snapshot"], "controls": {"tasks": [], "finalizers": []}}
        prepared = self.handle("prepare", "execute", plan_inputs)["result"]
        return [("snapshot_request", inputs, snapshot), ("prepare", plan_inputs, prepared)]

    def invoke(self, operation, phase, inputs, result=None, execution="fixture-admission"):
        import action
        request = {"protocol": "action-v1", "phase": phase,
                   "input": {"operation": operation, "payload": inputs},
                   "context": {"operation_key": operation + ":fixture", "execution_fingerprint": execution}}
        if result is not None:
            request["checkpoint"] = {"result": result}
        return action.handle("invoke", request, self.root, self.provider)

    def test_completed_snapshot_and_prepare_validators_overlap_without_writes(self):
        pair = self.completed_pair()
        def state():
            return {str(path.relative_to(self.state_dir)): (path.read_bytes(), path.stat().st_mode,
                    path.stat().st_mtime_ns) for path in Path(self.state_dir).rglob('*') if path.is_file()}
        before = state()
        barrier = threading.Barrier(2, timeout=3)
        def validate(item):
            operation, inputs, result = item
            barrier.wait()
            bindings = self.invoke(operation, "bindings", inputs)
            barrier.wait()
            valid = self.invoke(operation, "validate_checkpoint", inputs, result)
            return bindings, valid
        # Join every worker before temporary state teardown, including exceptions.
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(validate, item) for item in pair]
            observed = [future.result(timeout=5) for future in futures]
        for bindings, checked in observed:
            self.assertEqual(bindings["read_only_phases"], ["bindings", "validate_checkpoint", "reconcile"])
            self.assertTrue(checked["valid"])
        self.assertNotEqual(observed[0][0]["bindings"]["input"], observed[1][0]["bindings"]["input"])
        self.assertEqual(state(), before)

    def test_completed_pair_keeps_original_inputs_capture_and_independent_receipts(self):
        pair = self.completed_pair()
        self.request_path.write_text(json.dumps({**self.original, "instructions": "Replaced current request"}))
        for index, (operation, inputs, result) in enumerate(pair):
            with self.subTest(operation=operation):
                self.assertTrue(self.invoke(operation, "validate_checkpoint", inputs, result)["valid"])
                self.assertFalse(self.invoke(operation, "validate_checkpoint", inputs, pair[1-index][2])["valid"])
                for arguments in ({"inputs": {**inputs, "unknown": True}}, {"execution": "different-capture"}):
                    with self.assertRaisesRegex(ValueError, "identity conflict"):
                        self.invoke(operation, "bindings", **{"inputs": inputs, **arguments})
        # Damaging one independently keyed receipt cannot invalidate the peer by order.
        receipt = Path(self.state_dir) / 'preparations' / (core.digest(["snapshot_request", "snapshot_request:fixture"]) + '.json')
        saved = receipt.read_bytes()
        record = json.loads(saved)
        receipt.write_bytes(core.canonical({**record, "input": "different"}))
        with self.assertRaisesRegex(ValueError, "identity conflict"):
            self.invoke("snapshot_request", "bindings", pair[0][1])
        self.assertTrue(self.invoke("prepare", "validate_checkpoint", pair[1][1], pair[1][2])["valid"])
        receipt.write_bytes(saved)
        artifact = Path(self.state_dir) / record['artifact']
        artifact.write_bytes(core.canonical({"changed": True}))
        with self.assertRaisesRegex(ValueError, "artifact identity differs"):
            self.invoke("snapshot_request", "validate_checkpoint", pair[0][1], pair[0][2])
        self.assertTrue(self.invoke("prepare", "validate_checkpoint", pair[1][1], pair[1][2])["valid"])

    def test_interrupted_preparation_can_retry_only_local_immutable_work(self):
        import prfix.preparation as module
        real = module.atomic_json
        failed = False
        def interrupted(path, value):
            nonlocal failed
            if "preparations" in Path(path).parts and not str(path).endswith(".request.json") and not failed:
                failed = True
                raise OSError("lost receipt checkpoint")
            return real(path, value)
        inputs = {"request": self.request}
        with patch.object(module, "atomic_json", side_effect=interrupted), self.assertRaisesRegex(OSError, "lost receipt"):
            self.handle("snapshot_request", "execute", inputs)
        self.assertEqual(self.handle("snapshot_request", "reconcile", inputs)["outcome"], "no_effect")
        self.request_path.write_text(json.dumps({**self.original, "instructions": "Changed during interruption"}))
        result = self.handle("snapshot_request", "execute", inputs)["result"]
        self.assertEqual(core.read_artifact(self.root, result["output"]["snapshot"]), self.original)
        self.assertTrue(self.handle("snapshot_request", "validate_checkpoint", inputs, result)["valid"])


if __name__ == "__main__":
    unittest.main()
