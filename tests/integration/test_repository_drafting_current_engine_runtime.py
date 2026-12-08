"""Tests that require the real agent-workflow engine."""
from test_repository_drafting_current_engine import *
import os
import unittest
from tests.fixtures.repository_current import binding
import tests.original_repository_git_fresh_engine as original
import test_repository_drafting_current_engine as _offline

@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_MAIN_CONTROLLER'),
                     'requires a separately qualified matching tuple; intrinsic HOLD remains')
class CurrentRepositoryDraft(unittest.TestCase):
    command = original.FreshRepositoryGit.command
    workspace = original.FreshRepositoryGit.workspace
    start_controller = original.FreshRepositoryGit.start_controller
    stop_controller = original.FreshRepositoryGit.stop_controller
    installed = original.FreshRepositoryGit.installed
    dispatch = original.FreshRepositoryGit.dispatch
    completed_git_fault = original.FreshRepositoryGit.completed_git_fault

    def setUp(self):
        binding.require_runtime()
        return original.FreshRepositoryGit.setUp(self)

    def test_codex_current_original_root_reentry_restart_restore_and_git_end(self):
        original.FreshRepositoryGit.test_codex_original_completed_reader_git_same_call_then_original_recovery(self)
