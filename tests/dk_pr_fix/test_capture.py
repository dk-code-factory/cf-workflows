import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import git_fixture

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "cf_workflows" / "workflows" / "dk-pr-fix" / "workflows" / "helpers"))
from prfix import capture as module
from prfix.core import GENERATED, LEGACY_FORMAT, canonical, state_directory


PR = module.identity("https://github.com/owner/repo/pull/17")


def git(root, *args):
    return subprocess.run(git_fixture.command(*args), cwd=root, check=True, timeout=15,
                          env=git_fixture.environment(),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.decode().strip()


class Fixture:
    def __init__(self, root):
        self.root = root
        git(root, "init", "-b", "main")
        git(root, "config", "user.email", "fixture@example.invalid")
        git(root, "config", "user.name", "Fixture")
        git(root, "config", "commit.gpgsign", "false")
        (root / "file.txt").write_text("base\n")
        (root / "AGENTS.md").write_text("Keep evidence.\n")
        git(root, "add", ".")
        git(root, "commit", "-m", "Initial")
        self.target = git(root, "rev-parse", "HEAD")
        git(root, "switch", "-c", "fix")
        (root / "file.txt").write_text("change\n")
        git(root, "commit", "-am", "Change")
        self.head = git(root, "rev-parse", "HEAD")
        self.metadata = {"html_url": PR["url"], "number": 17, "state": "open", "merged": False,
                         "draft": False, "title": "Fix", "body": "Fix a problem", "updated_at": "now",
                         "user": {"id": 1, "login": "owner"},
                         "head": {"sha": self.head, "ref": "fix", "repo": {"full_name": "owner/repo"}},
                         "base": {"sha": self.target, "ref": "main", "repo": {"full_name": "owner/repo"}}}
        self.evidence = {"metadata": self.metadata, "viewer": {"id": 1, "login": "owner"},
                         "comments": [], "reviews": [], "inline": [], "threads": []}
        self.plan = {"pr": PR, "logical_run": "fixture", "instructions": "Fix issue.",
                     "options": {}, "resources": {}, "definitions": {}}

    def capture(self, identity):
        if identity != PR:
            raise AssertionError("wrong PR")
        self.last_capture = copy.deepcopy(self.evidence)
        return self.last_capture

    def pull_ref(self, identity):
        # The service's Git ref agrees with the metadata: no metadata lag.
        return {"ref": "refs/pull/17/head", "object": {"type": "commit", "sha": self.metadata["head"]["sha"]}}


class CaptureTests(unittest.TestCase):
    def setUp(self):
        git_fixture.isolate(self)
        self.temp = tempfile.TemporaryDirectory(prefix="portable-pr-capture-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.fixture = Fixture(self.root)

    def capture(self, **kwargs):
        return module.capture(self.root, self.fixture, self.fixture.plan, **kwargs)


    def test_clean_capture_and_untracked_bytes_invalidate_review(self):
        first = self.capture(clean=True)
        self.assertEqual(first["paths"], ["file.txt"])
        self.assertFalse(first["dirty"])
        (self.root / "new.txt").write_text("one")
        second = self.capture()
        (self.root / "new.txt").write_text("two")
        third = self.capture()
        self.assertIn("new.txt", third["paths"])
        self.assertNotEqual(first["diff"], second["diff"])
        self.assertNotEqual(second["diff"], third["diff"])
        with self.assertRaisesRegex(ValueError, "clean worktree"):
            self.capture(clean=True)


    def test_tree_preserving_history_cleanup_reuses_content_only(self):
        task = {"id": "review", "definition_digest": "definition"}
        first = self.capture()
        git(self.root, "commit", "--amend", "-m", "Changed history only")
        self.fixture.metadata["head"]["sha"] = git(self.root, "rev-parse", "HEAD")
        self.fixture.metadata["updated_at"] = "later"
        second = self.capture()
        self.assertNotEqual(first["head"], second["head"])
        self.assertEqual(module.fingerprint(first, task), module.fingerprint(second, task))

    def test_only_selected_resource_file_changes_invalidate_review(self):
        task = {"id": "review", "definition_digest": "definition", "resources": ["rules"]}
        (self.root / ".gitignore").write_text("rules\nother\n")
        (self.root / "rules").write_text("a")
        (self.root / "other").write_text("a")
        self.fixture.plan["resources"] = {"rules": "prepared", "other": "prepared"}
        first = self.capture()
        (self.root / "other").write_text("b")
        self.fixture.plan["options"]["tasks"] = ["another"]
        sibling = self.capture()
        self.assertEqual(module.fingerprint(first, task), module.fingerprint(sibling, task))
        (self.root / "rules").write_text("b")
        self.assertNotEqual(module.fingerprint(first, task), module.fingerprint(self.capture(), task))

    def test_local_head_mismatch_requires_exact_retained_commit(self):
        git(self.root, "commit", "--allow-empty", "-m", "Local")
        local = git(self.root, "rev-parse", "HEAD")
        with self.assertRaisesRegex(ValueError, "retained local commit"):
            self.capture()
        self.fixture.plan["allow_local_head"] = local
        with self.assertRaisesRegex(ValueError, "retained local commit"):
            self.capture()  # The retained commits must build on the PR head.
        self.fixture.plan["local_chain"] = [local, self.fixture.head]
        self.assertEqual(self.capture()["local_head"], local)
        self.fixture.plan["allow_local_head"] = True
        with self.assertRaises(ValueError):
            self.capture()

    def legacy_generated(self):
        path = self.root / GENERATED
        path.mkdir(parents=True)
        (path / ".owned-by-portable-pr-fix").write_bytes(canonical({"format": LEGACY_FORMAT}))
        return path

    def test_state_exclusions_require_application_marker(self):
        (self.legacy_generated() / "private.json").write_text("private")
        (state_directory(self.root, create=True) / "private.json").write_text("private")
        self.assertFalse(self.capture(clean=True)["dirty"])
        (self.root / GENERATED / ".owned-by-portable-pr-fix").write_text("{}")
        with self.assertRaisesRegex(ValueError, "ownership marker"):
            self.capture()

    def test_legacy_in_checkout_state_is_ordinary_workspace_content(self):
        legacy = self.root / ".pr-fix-state"
        legacy.mkdir()
        (legacy / ".owned-by-portable-pr-fix").write_bytes(canonical({"format": LEGACY_FORMAT}))
        self.assertTrue(self.capture()["dirty"])

    def test_owned_marker_cannot_hide_tracked_source(self):
        path = self.legacy_generated()
        (path / "source.py").write_text("tracked = True")
        git(self.root, "add", GENERATED)
        with self.assertRaisesRegex(ValueError, "tracked files"):
            self.capture()









class CaptureBoundaries(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='capture boundary ')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_untracked_special_files_and_aggregate_bound_fail_closed(self):
        path = self.root / "pipe"
        os.mkfifo(path)
        try:
            with self.assertRaisesRegex(ValueError, "regular files"):
                module._untracked(self.root, b"pipe\0")
        finally:
            path.unlink()
        (self.root / "oversized").write_bytes(b"a" * 17)
        with patch.object(module, "MAX_FILE_BYTES", 16):
            with self.assertRaisesRegex(ValueError, "64 MiB"):
                module._untracked(self.root, b"oversized\0")

    def test_transport_bounds_output_and_timeout(self):
        with self.assertRaisesRegex(ValueError, "output exceeds"):
            module.run(self.root, [sys.executable, "-c", "import sys;sys.stdout.write('x'*10000)"], limit=32)
        with self.assertRaises(TimeoutError):
            module.run(self.root, [sys.executable, "-c", "import time;time.sleep(5)"], timeout=.05)
        with patch.object(module, "MAX_STDERR", 32):
            with self.assertRaisesRegex(ValueError, "output exceeds"):
                module.run(self.root, [sys.executable, "-c", "import sys;sys.stderr.write('x'*10000)"])
        data = b"x" * (512 << 10)
        self.assertEqual(module.run(self.root, [sys.executable, "-c",
            "import sys;sys.stdout.buffer.write(sys.stdin.buffer.read())"], data), data)
        with self.assertRaisesRegex(RuntimeError, "exited with status") as failed:
            module.run(self.root, [sys.executable, "-c",
                "import sys;sys.stderr.write('SECRET_CREDENTIAL');sys.exit(1)"])
        self.assertNotIn("SECRET_CREDENTIAL", str(failed.exception))

    def test_exited_group_permission_race_preserves_output_limit_failure(self):
        launch = subprocess.Popen
        children = []

        def start(*args, **kwargs):
            child = launch(*args, **kwargs)
            children.append(child)
            return child

        def exited_group(*args):
            children[-1].wait(timeout=5)
            raise PermissionError("exited process group")

        with patch.object(module.subprocess, "Popen", side_effect=start), \
                patch.object(module.os, "killpg", side_effect=exited_group):
            with self.assertRaisesRegex(ValueError, "output exceeds"):
                module.run(self.root, [sys.executable, "-c",
                    "import sys;sys.stdout.write('x'*10000)"], limit=32)

if __name__ == "__main__":
    unittest.main()
