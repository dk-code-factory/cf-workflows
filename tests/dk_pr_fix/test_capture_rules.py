"""Capture identity, fingerprint and API decisions using literal in-memory observations."""
import copy
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

import tests.dk_pr_fix
from prfix import capture as module

PR = module.identity('https://github.com/owner/repo/pull/17')


def snapshot_values():
    return dict(pr=PR, author_id=1, actor_id=1, head_repository='github.com/owner/repo', head_branch='fix', target_branch='main',
        target_tree='a' * 40, base_tree='b' * 40, local_tree='c' * 40, head='d' * 40, target='e' * 40, local_head='f' * 40,
        diff='diff', discussion='discussion', instructions='instructions', settings='settings', history='history',
        resource_digests={'rules': 'rules-a', 'other': 'other-a'}, definition_digests={'leaf': 'definition-a'}, ci_settings='ci')


def capture_values():
    metadata = dict(html_url=PR['url'], number=17, state='open', merged=False, draft=False, title='Fix', body='Fix a problem',
        updated_at='now', user={'id': 1, 'login': 'owner'},
        head={'sha': 'a' * 40, 'ref': 'fix', 'repo': {'full_name': 'owner/repo'}},
        base={'sha': 'b' * 40, 'ref': 'main', 'repo': {'full_name': 'owner/repo'}})
    observed = dict(metadata=metadata, viewer={'id': 1, 'login': 'owner'}, comments=[], reviews=[], inline=[], threads=[])
    plan = dict(pr=PR, logical_run='fixture', instructions='Fix issue.', options={}, resources={}, definitions={})
    return plan, observed


class CaptureRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect', 'pathlib.Path.read_bytes', 'pathlib.Path.read_text'):
            guard = patch(target, side_effect=AssertionError('capture rule crossed I/O boundary: ' + target))
            guard.start(); self.addCleanup(guard.stop)

    def captured(self, plan, observed):
        root = Path('/unit/repository')
        def git(root_arg, *args, raw=False):
            self.assertEqual(root_arg, root)
            if args[0] == 'check-ref-format':
                self.assertIn(args[1], ('refs/heads/fix', 'refs/heads/main'))
                return ''
            if args == ('rev-parse', '--verify', 'HEAD^{commit}'): return 'a' * 40
            if args == ('merge-base', 'b' * 40, 'a' * 40): return 'b' * 40
            if args[0] == 'rev-parse' and args[1] == '--verify' and args[2] in ('a' * 40 + '^{tree}', 'b' * 40 + '^{tree}'): return 'c' * 40
            if args[0] == 'status': self.assertTrue(raw); return b''
            if args[:2] == ('diff', '--name-only'): self.assertTrue(raw); return b'file.txt\0'
            if args[:2] == ('diff', '--binary'): self.assertTrue(raw); return b'diff bytes'
            if args[0] == 'ls-files': self.assertTrue(raw); return b''
            if args[0] == 'log': self.assertTrue(raw); return b'original history'
            raise AssertionError('unexpected Git read: ' + repr(args))
        provider = SimpleNamespace(capture=Mock(return_value=copy.deepcopy(observed)))
        with patch.object(Path, 'resolve', return_value=root) as resolved, \
             patch.object(Path, 'is_symlink', return_value=False), patch.object(Path, 'is_file', return_value=False), \
             patch.object(module, '_git', side_effect=git), \
             patch.object(module, '_owned_exclusions', return_value=[]) as exclusions, \
             patch.object(module, 'state_directory', return_value=None) as state, \
             patch.object(module, 'resource_digests', return_value={}) as resources:
            result = module.capture(root, provider, plan)
        resolved.assert_called_once_with(strict=True)
        provider.capture.assert_called_once_with(PR)
        exclusions.assert_called_once_with(root, plan)
        state.assert_called_once_with(root, missing_ok=True)
        resources.assert_called_once_with(root, plan.get('resources', {}))
        return result

    def test_canonical_identity_rejects_routes_and_credentials(self):
        for value in ("http://github.com/owner/repo/pull/17", PR["url"] + "?q=x", PR["url"] + "/",
                      "https://user@github.com/owner/repo/pull/17", "https://github.com/../repo/pull/17",
                      "https://github.com/owner/repo/pull/017", "https://github.com/owner%2frepo/repo/pull/17"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                module.identity(value)

    def test_live_process_group_permission_failure_is_not_suppressed(self):
        child = Mock(pid=123)
        child.poll.return_value = None
        with patch.object(module.os, "killpg", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                module._kill_process_group(child)

    def test_canonical_identity_normalizes_case_and_keeps_exact_route(self):
        self.assertEqual(module.identity('https://github.com/Owner/Repo/pull/17'), PR)
        self.assertEqual(module._identity(PR), PR)

    def test_deleted_head_fork_is_an_incomplete_head_repository(self):
        # code-scan #10: GitHub reports a deleted fork as "repo": null.
        plan, observed = capture_values()
        self.assertEqual(self.captured(plan, observed)['head_repository'], PR['repository'])
        for repository in (None, {}, {'full_name': 'owner'}, {'full_name': '../repo'}):
            observed['metadata']['head']['repo'] = repository
            with self.subTest(repository=repository), self.assertRaisesRegex(ValueError, 'complete head repository identity required'):
                self.captured(plan, observed)

    def test_content_fingerprint_ignores_history_until_task_selects_it(self):
        first = snapshot_values()
        second = {**first, 'history': 'different history', 'head': 'other head', 'target': 'other target', 'local_head': 'other local'}
        task = {'id': 'review', 'definition_digest': 'definition'}
        self.assertEqual(module.fingerprint(first, task), module.fingerprint(second, task))
        for key in ('history', 'head_sensitive', 'head-sensitive'):
            with self.subTest(key=key):
                specific = {**task, key: True}
                self.assertNotEqual(module.fingerprint(first, specific), module.fingerprint(second, specific))

    def test_only_selected_resources_and_definition_participate_in_fingerprint(self):
        snapshot = snapshot_values()
        task = {'id': 'review', 'definition': 'leaf', 'resources': ['rules']}
        baseline = module.fingerprint(snapshot, task)
        self.assertEqual(baseline, module.fingerprint({**snapshot, 'resource_digests': {'rules': 'rules-a', 'other': 'other-b'}}, task))
        self.assertNotEqual(baseline, module.fingerprint({**snapshot, 'resource_digests': {'rules': 'rules-b'}}, task))
        self.assertNotEqual(baseline, module.fingerprint({**snapshot, 'definition_digests': {'leaf': 'definition-b'}}, task))
        with self.assertRaisesRegex(ValueError, 'task resource is absent'):
            module.fingerprint({**snapshot, 'resource_digests': {}}, task)
        self.assertEqual(baseline, module.fingerprint(snapshot, {**task, 'required': False}))

    def test_analysis_inputs_and_ci_options_are_scoped_to_their_real_consumers(self):
        snapshot = snapshot_values()
        task = {'id': 'review', 'definition_digest': 'definition'}
        baseline = module.fingerprint(snapshot, task)
        for key in ('instructions', 'settings', 'discussion', 'diff', 'local_tree'):
            with self.subTest(key=key): self.assertNotEqual(baseline, module.fingerprint({**snapshot, key: 'changed'}, task))
        self.assertEqual(baseline, module.fingerprint({**snapshot, 'ci_settings': 'changed'}, task))
        for task_id in ('ci_repair', 'ci_diagnosis'):
            task = {**task, 'id': task_id}
            self.assertNotEqual(module.fingerprint(snapshot, task), module.fingerprint({**snapshot, 'ci_settings': 'changed'}, task))

    def test_actual_capture_options_projection_excludes_routing_and_publication_settings(self):
        plan, observed = capture_values()
        baseline = self.captured(plan, observed)
        plan['options'] = dict(tasks=['other'], finalizers=['other'], reviewers=['other'], limits={'rounds': 2}, merge_method='squash', ci=True)
        plan['settings'] = {'include_summary': True, 'request_changes': True}
        routed = self.captured(plan, observed)
        self.assertEqual(baseline['settings'], routed['settings'])
        self.assertNotEqual(baseline['ci_settings'], routed['ci_settings'])
        plan['options']['governing_rule'] = 'changed'
        self.assertNotEqual(baseline['settings'], self.captured(plan, observed)['settings'])
        plan['instructions'] = 'New exact user instruction.'
        self.assertNotEqual(baseline['instructions'], self.captured(plan, observed)['instructions'])


class GitHubTests(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect', 'pathlib.Path.read_bytes', 'pathlib.Path.read_text'):
            guard = patch(target, side_effect=AssertionError('capture command unit crossed I/O boundary: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        self.provider = module.GitHub(Path('/unit/repository'))

    def test_request_rejects_foreign_urls_and_option_routes(self):
        for route in ("https://evil.invalid/a", "//evil/a", "-H", "/repos/a", "repos/a/../b", "repos/%2e%2e"):
            with self.subTest(route=route), self.assertRaises(ValueError):
                self.provider.request("GET", route)

    def test_explicit_host_and_duplicate_json_key_handling(self):
        enterprise = module.identity("https://git.example.invalid/owner/repo/pull/17")
        self.provider._bind(enterprise)
        with patch.object(module, "run", return_value=b"{}") as transport:
            self.provider.request("GET", "repos/owner/repo/pulls/17")
            self.assertIn("git.example.invalid", transport.call_args.args[1])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            module._decode(b'{"id":1,"id":2}')

    def test_enterprise_token_mapping_stays_in_process_environment(self):
        enterprise = module.identity("https://git.example.invalid/owner/repo/pull/17")
        self.provider._bind(enterprise)
        with patch.dict(os.environ, {"GH_TOKEN": "runtime-secret"}, clear=True):
            with patch.object(module, "run", return_value=b"{}") as transport:
                self.provider.request("GET", "repos/owner/repo/pulls/17")
                environment = transport.call_args.kwargs["env"]
                self.assertEqual(environment["GH_ENTERPRISE_TOKEN"], "runtime-secret")
                self.assertNotIn("runtime-secret", transport.call_args.args[1])
        with patch.dict(os.environ, {"GH_TOKEN": "runtime-secret", "GH_ENTERPRISE_TOKEN": "explicit-enterprise"}, clear=True):
            self.assertIsNone(self.provider._environment())

    def test_pagination_is_exhaustive_and_rejects_overlap_or_changed_total(self):
        rows = [{"id": n} for n in range(101)]
        def request(method, route, payload=None):
            if parse_qs(urlsplit(route).query)["page"] == ["1"]:
                return {"total_count": 101, "items": rows[:100]}
            return {"total_count": 101, "items": rows[100:]}
        self.provider.request = request
        self.assertEqual(self.provider.pages("repos/owner/repo/items", key="items"), rows)
        self.provider.request = lambda *args: {"total_count": 101, "items": rows[:100]}
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.provider.pages("repos/owner/repo/items", key="items")
        self.provider.request = request
        self.assertEqual(self.provider.pages("repos/owner/repo/items?per_page=100", key="items"), rows)
        def changed_total(method, route, payload=None):
            response = request(method, route, payload)
            if parse_qs(urlsplit(route).query)["page"] == ["2"]:
                response["total_count"] = 102
            return response
        self.provider.request = changed_total
        with self.assertRaisesRegex(ValueError, "changed during"):
            self.provider.pages("repos/owner/repo/items", key="items")

    def test_thread_capture_requires_full_enumeration_and_stable_pr(self):
        metadata = {"html_url": PR["url"], "number": 17, "head": {"sha": "a" * 40},
                    "base": {"sha": "b" * 40}, "state": "open", "updated_at": "now"}
        thread = {"id": "thread", "isResolved": False, "isOutdated": False,
                  "comments": {"nodes": [{"id": "node", "databaseId": 4}]}}
        def request(method, route, payload=None):
            if route == "user":
                return {"id": 1, "login": "owner"}
            if route == "graphql":
                return {"data": {"repository": {"pullRequest": {"reviewThreads": {
                    "totalCount": 1, "nodes": [thread],
                    "pageInfo": {"hasNextPage": False, "endCursor": None}}}}}}
            return copy.deepcopy(metadata)
        self.provider.request = request
        self.provider.pages = lambda route, **kwargs: []
        result = self.provider.capture(PR)
        self.assertEqual(result["threads"], [thread])
        original = request
        def changed(method, route, payload=None):
            response = original(method, route, payload)
            if route == "graphql":
                response["data"]["repository"]["pullRequest"]["reviewThreads"]["totalCount"] = 2
            return response
        self.provider.request = changed
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.provider.capture(PR)

    def test_capture_ignores_repo_statistics_but_pins_pr_refs(self):
        metadata_reads = 0
        change_head = False
        def request(method, route, payload=None):
            nonlocal metadata_reads
            if route == "user":
                return {"id": 1, "login": "owner"}
            if route == "graphql":
                return {"data": {"repository": {"pullRequest": {"reviewThreads": {
                    "totalCount": 0, "nodes": [],
                    "pageInfo": {"hasNextPage": False, "endCursor": None}}}}}}
            metadata_reads += 1
            return {"html_url": PR["url"], "number": 17, "state": "open", "updated_at": "now",
                    "head": {"sha": "c" * 40 if change_head and metadata_reads % 2 == 0 else "a" * 40,
                             "ref": "feature", "repo": {"id": 1, "full_name": "owner/repo",
                                                        "pushed_at": str(metadata_reads)}},
                    "base": {"sha": "b" * 40, "ref": "main", "repo": {
                        "id": 1, "full_name": "owner/repo", "open_issues_count": metadata_reads}}}
        self.provider.request = request
        self.provider.pages = lambda route, **kwargs: []
        self.assertEqual(self.provider.capture(PR)["metadata"]["head"]["sha"], "a" * 40)
        change_head = True
        with self.assertRaisesRegex(ValueError, "PR changed during capture"):
            self.provider.capture(PR)

    def test_ci_checks_and_statuses_bind_exact_current_head(self):
        head = "a" * 40
        check = {"id": 9, "name": "Test", "head_sha": head, "status": "completed",
                 "conclusion": "success", "html_url": PR["url"],
                 "details_url": "https://github.com/owner/repo/actions/runs/2/job/3"}
        self.provider.pages = lambda route, **kwargs: [check] if "check-runs" in route else [
            {"id": 8, "context": "Legacy", "state": "success"},
            {"id": 7, "context": "Legacy", "state": "failure"}]
        def request(method, route, payload=None):
            if "/actions/jobs/" in route:
                return {"id": 3, "run_id": 2, "head_sha": head, "run_attempt": 4,
                        "check_run_url": "https://api.github.com/repos/owner/repo/check-runs/9"}
            return {"head": {"sha": head}}
        self.provider.request = request
        result = self.provider.observe_ci(PR, head)
        self.assertEqual(len(result["checks"]), 2)
        self.assertEqual(result["checks"][0]["attempt"], 4)
        self.provider.request = lambda *args: {"head": {"sha": "b" * 40}}
        with self.assertRaises(ValueError):
            self.provider.observe_ci(PR, head)
