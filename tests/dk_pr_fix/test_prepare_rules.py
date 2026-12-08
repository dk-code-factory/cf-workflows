"""Preparation compiler rules using literal definitions and narrow capture/storage ports."""
import copy
import hashlib
from pathlib import Path
import re
import unittest
from unittest.mock import Mock, patch

import tests.dk_pr_fix
import prfix.prepare as module
from prfix import capture, core
from .test_prepare import PR, DEFAULT_ADAPTERS, TASK_ALIASES


class PrepareRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('prepare unit crossed I/O boundary: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        self.root = Path('/unit/workspace')
        self.provider = object()
        self.request = dict(pr=PR['url'], instructions='Fix the selected issue.', authorizations={},
                            options={'tasks': [], 'finalizers': []}, settings={'scope': 'selected issue only'})
        self.definitions = {name: ('name: "' + name + '"\ndescription: "Fixture task"\n'
            'instructions: "Retain evidence and follow assigned scope."\n').encode()
            for name in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')}
        self.artifacts = {}
        self.snapshot = {'head': 'a' * 40, 'definition_digests': {
            name: hashlib.sha256(raw).hexdigest() for name, raw in self.definitions.items()}}
        guard = patch.object(module, 'state_directory', return_value=Path('/unit/state'))
        self.state_port = guard.start(); self.addCleanup(guard.stop)
        self.ledger = Mock()
        guard = patch.object(module, 'Ledger', return_value=self.ledger)
        self.ledger_port = guard.start(); self.addCleanup(guard.stop)
        def resolve(path, strict=False):
            if path == self.root: self.assertIs(strict, True)
            else: self.assertFalse(strict)
            return path
        guard = patch.object(Path, 'resolve', autospec=True, side_effect=resolve)
        guard.start(); self.addCleanup(guard.stop)
        guard = patch.object(module, '_helper_manifest', return_value={'prfix/app.py': 'a' * 64})
        self.manifest_reader = guard.start(); self.addCleanup(guard.stop)
        guard = patch.object(capture, 'capture', side_effect=lambda *args, **kwargs: copy.deepcopy(self.snapshot))
        self.capture_reader = guard.start(); self.addCleanup(guard.stop)
        guard = patch.object(capture, 'resource_digests', return_value={})
        self.resource_reader = guard.start(); self.addCleanup(guard.stop)
        def git(root, argv, *, env, limit):
            self.assertEqual(root, self.root)
            self.assertEqual(limit, 4096)
            self.assertEqual(env['GIT_CONFIG_NOSYSTEM'], '1')
            self.assertEqual(env['GIT_CONFIG_GLOBAL'], module.os.devnull)
            self.assertFalse(any(key.startswith(('GIT_AUTHOR', 'GIT_COMMITTER')) or key == 'EMAIL' for key in env))
            values = {('git', 'config', '--local', '--get', 'user.name'): b'Fixture\n',
                      ('git', 'config', '--local', '--get', 'user.email'): b'fixture@example.invalid\n',
                      ('git', '-c', 'user.useConfigOnly=true', 'var', 'GIT_AUTHOR_IDENT'): b'Fixture <fixture@example.invalid> 1 +0000\n',
                      ('git', '-c', 'user.useConfigOnly=true', 'var', 'GIT_COMMITTER_IDENT'): b'Fixture <fixture@example.invalid> 1 +0000\n'}
            self.assertIn(tuple(argv), values)
            return values[tuple(argv)]
        guard = patch.object(capture, 'run', side_effect=git)
        self.git_reader = guard.start(); self.addCleanup(guard.stop)
        def artifact(root, value):
            self.assertEqual(root, self.root)
            self.assertEqual(value['fingerprint'], core.digest({key: val for key, val in value.items() if key != 'fingerprint'}))
            reference = 'artifacts/' + core.digest(value) + '.json'
            self.artifacts[reference] = copy.deepcopy(value)
            return reference
        guard = patch.object(module, 'artifact', side_effect=artifact)
        self.writer = guard.start(); self.addCleanup(guard.stop)

    def prepare(self, request=None, controls=None, fingerprint='fixture-execution'):
        original = request or {key: value for key, value in self.request.items()
                               if key in {'pr', 'instructions', 'authorizations', 'logical_run'}}
        selected = {'adapters': DEFAULT_ADAPTERS, **(controls if controls is not None else
                    {**self.request['options'], 'settings': self.request['settings']})}
        result = module.prepare(self.root, original, selected, fingerprint, self.provider, self.definitions)
        plan = copy.deepcopy(self.artifacts[result['plan']])
        self.capture_reader.assert_called_with(self.root, self.provider, unittest.mock.ANY, clean=True)
        captured = self.capture_reader.call_args.args[2]
        self.assertEqual(captured['definitions'], self.snapshot['definition_digests'])
        self.assertEqual(captured['snapshot'], self.snapshot)
        self.manifest_reader.assert_called_with(Path(module.__file__).parent.parent)
        self.resource_reader.assert_called_with(self.root, selected.get('resources', []))
        self.state_port.assert_called_with(self.root, create=True)
        self.ledger_port.assert_called_with(self.root, result['logical_run'], PR['url'])
        self.ledger.close.assert_called_with()
        return result, plan

    def test_request_no_longer_contains_deployment_or_orchestration(self):
        for field in ("image", "runtime", "options", "roles", "settings", "adapters", "resources"):
            request = {"pr": PR["url"], "instructions": "Fix this", field: {}}
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "YAML inputs"):
                self.prepare(request)

    def test_order_occurrences_parallel_groups_and_finalizers_are_stable_data(self):
        controls = {"tasks": ["dk-workflows:dk-pr-description", ["dk-workflows:dk-pr-feedback-read", "dk-workflows:dk-pr-decisions"],
                              "dk-workflows:dk-pr-publish", "dk-workflows:dk-pr-description"],
                    "finalizers": ["dk-workflows:dk-commit-split"], "limits": {"review_cycles": 1}}
        result, plan = self.prepare(controls=controls)
        self.assertEqual([stage["kind"] for stage in result["stages"]], ["tasks", "tasks", "publication", "tasks", "tasks"])
        self.assertEqual([stage["id"] for stage in result["stages"]], ["stage_" + str(n) for n in range(1, 6)])
        self.assertEqual(result["stages"][1]["groups"][0]["concurrency"], 2)
        self.assertEqual(result["stages"][-1]["phase"], "finalizers")
        self.assertTrue(all(re.fullmatch(r"task_[0-9a-f]{24}", task["id"]) for task in plan["tasks"]))
        self.assertEqual(len({task["id"] for task in plan["tasks"]}), 5)
        self.assertEqual(plan["tasks"][0]["skill"], plan["tasks"][3]["skill"])
        self.assertNotEqual(plan["tasks"][0]["id"], plan["tasks"][3]["id"])

    def test_review_groups_declare_independent_roles_without_inserting_execution_stages(self):
        controls = {"tasks": ["dk-workflows:dk-pr-reviewers-run"], "finalizers": [],
                    "reviewers": [["local:review", "local:review"], "local:review"],
                    "adapters": {"local:review": {"kind": "review", "definition": "reviewer", "assignment": "Inspect sources"}}}
        result, plan = self.prepare(controls=controls)
        self.assertEqual(len(result["stages"]), 1)
        self.assertEqual(result["stages"][0]["kind"], "reviews")
        self.assertEqual([g["concurrency"] for g in result["stages"][0]["groups"]], [2, 1])
        self.assertEqual([t["definition"] for t in plan["tasks"]], ["reviewer"] * 3 + ["verifier", "fixer"])
        self.assertFalse(any("uses" in stage or "jobs" in stage for stage in result["stages"]))

    def test_task_and_review_stages_share_group_shape_and_preserve_verification_barriers(self):
        controls = {"tasks": ["read-feedback", ["local:review", "local:review"],
                              {"stage": "reviews", "reviewers": ["local:review", ["local:review", "local:review"]]}],
                    "finalizers": ["describe-pr"], "limits": {"review_cycles": 1},
                    "adapters": {**DEFAULT_ADAPTERS, "local:review": {"kind": "review",
                        "definition": "reviewer", "assignment": "Inspect sources"}}}
        result, plan = self.prepare(controls=controls)
        stages = result["stages"]
        self.assertEqual([stage["review"] for stage in stages], [False, True, True, False])
        self.assertEqual([[group["concurrency"] for group in stage["groups"]] for stage in stages],
                         [[1], [2], [1, 2], [1]])
        ordered = [task["id"] for stage in stages for group in stage["groups"] for task in group["tasks"]]
        self.assertEqual(ordered, [task["id"] for task in plan["tasks"] if task["id"].startswith("task_")])
        self.assertEqual(len(set(ordered)), 7)
        self.assertEqual([task["id"] for task in plan["tasks"] if not task["id"].startswith("task_")],
                         ["finding_verification", "finding_fix"])

    def test_named_tasks_and_explicit_stages_preserve_legacy_selections(self):
        adapters = {TASK_ALIASES[key]: value for key, value in DEFAULT_ADAPTERS.items()}
        adapters["review"] = {"kind": "review", "definition": "reviewer", "assignment": "Inspect sources"}
        controls = {"tasks": ["read-feedback", {"stage": "publication"},
                              {"stage": "reviews", "reviewers": [["review", "review"]]}],
                    "finalizers": [{"stage": "ci"}], "adapters": adapters}
        result, plan = self.prepare(controls=controls)
        legacy, old_plan = self.prepare(controls={**controls,
            "tasks": [{"skill": "dk-workflows:dk-pr-feedback-read"}, "dk-workflows:dk-pr-publish",
                      {"skill": "dk-workflows:dk-pr-reviewers-run", "options": {"reviewers": [["local:review", "local:review"]]}}],
            "finalizers": ["dk-workflows:dk-ci"]})
        self.assertEqual(result["stages"], legacy["stages"])
        self.assertEqual([{k: v for k, v in task.items() if k != "skill"} for task in plan["tasks"]],
                         [{k: v for k, v in task.items() if k != "skill"} for task in old_plan["tasks"]])

    def test_explicit_legacy_adapter_overrides_alias_fallback(self):
        old = "dk-workflows:dk-pr-feedback-read"
        _, plan = self.prepare(controls={"tasks": [old], "adapters": {
            "read-feedback": {"assignment": "Default assignment"},
            old: {"assignment": "Retain exact custom legacy assignment"}}})
        self.assertEqual(plan["tasks"][0]["assignment"].strip(), "Retain exact custom legacy assignment")

    def test_named_defaults_accept_legacy_adapter_maps(self):
        for legacy, adapter in DEFAULT_ADAPTERS.items():
            with self.subTest(legacy=legacy):
                _, plan = self.prepare(controls={"tasks": [TASK_ALIASES[legacy]], "adapters": DEFAULT_ADAPTERS})
                self.assertEqual(plan["tasks"][0]["assignment"].strip(), adapter["assignment"])
        _, plan = self.prepare(controls={"tasks": [{"stage": "reviews"}], "reviewers": ["review"],
            "adapters": {"local:review": {"kind": "review", "assignment": "Retain custom reviewer"}}})
        self.assertEqual(plan["tasks"][0]["assignment"].strip(), "Retain custom reviewer")

    def test_exact_named_adapter_overrides_legacy_fallback(self):
        _, plan = self.prepare(controls={"tasks": ["read-feedback"], "adapters": {
            "read-feedback": {"assignment": "Exact named assignment"},
            "dk-workflows:dk-pr-feedback-read": {"assignment": "Legacy fallback"}}})
        self.assertEqual(plan["tasks"][0]["assignment"].strip(), "Exact named assignment")

    def test_explicit_stage_controls_and_parallel_barriers_are_validated(self):
        for call in ({"stage": "unknown"}, {"stage": []}, {"task": "read-feedback", "stage": "ci"},
                     {"stage": "ci", "instructions": "ignored"}, {"stage": "publication", "required": False},
                     {"stage": "ci", "reviewers": []}, {"stage": "reviews", "options": {}},
                     {"task": "read-feedback", "skill": "read-feedback"}):
            with self.subTest(call=call), self.assertRaises(ValueError):
                self.prepare(controls={"tasks": [call]})
        with self.assertRaisesRegex(ValueError, "parallel group"):
            self.prepare(controls={"tasks": [[{"stage": "ci"}, "dk-workflows:dk-pr-feedback-read"]]})
        with self.assertRaisesRegex(ValueError, "read-only review adapters"):
            self.prepare(controls={"tasks": [{"stage": "reviews", "reviewers": [{"stage": "ci"}]}]})

    def test_parallel_writers_and_invalid_managed_controls_are_rejected(self):
        controls = {"tasks": [["dk-workflows:dk-pr-feedback-address", "dk-workflows:dk-pr-description"]]}
        with self.assertRaisesRegex(ValueError, "parallel writing"):
            self.prepare(controls=controls)
        for skill in ("dk-workflows:dk-pr-publish", "dk-workflows:dk-ci", "dk-workflows:dk-pr-reviewers-run"):
            for extras in ({"instructions": "ignored"}, {"required": False}, {"options": {"provider": "ignored"}}):
                with self.subTest(skill=skill, extras=extras), self.assertRaisesRegex(ValueError, "managed stage controls"):
                    self.prepare(controls={"tasks": [{"skill": skill, **extras}]})

    def test_invalid_limits_turns_and_adapters_fail_before_dispatch(self):
        for limits in ({"review_cycles": 0}, {"review_cycles": 11}, {"retries_per_task": 2},
                       {"ci_repairs_per_cycle": 6}, {"ci_reruns_per_head": True}, {"extra": 1}):
            with self.subTest(limits=limits), self.assertRaisesRegex(ValueError, "allowance"):
                self.prepare(controls={"limits": limits})
        for turns in (True, -1, 4, "8", 2147483648):
            with self.subTest(turns=turns), self.assertRaisesRegex(ValueError, "five retained turns"):
                self.prepare(controls={"turns": turns})
        with self.assertRaisesRegex(ValueError, "unavailable selected adapter"):
            self.prepare(controls={"tasks": ["unknown"]})
        with self.assertRaisesRegex(ValueError, "reviewers cannot write"):
            self.prepare(controls={"tasks": ["local:review"], "adapters": {"local:review":
                {"kind": "review", "writes": True, "assignment": "Bad adapter"}}})

    def test_only_explicit_merge_authorization_enables_merge_output(self):
        result, _ = self.prepare()
        self.assertFalse(result["merge_authorized"])
        request = {"pr": PR["url"], "instructions": "Fix and merge", "authorizations": {"merge":
                   {"request_id": "merge", "instruction": "Merge this PR", "source": "user:fixture"}}}
        result, _ = self.prepare(request=request)
        self.assertTrue(result["merge_authorized"])
