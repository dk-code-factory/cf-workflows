"""Intrinsic current-source HOLD runs before inherited runtime setup."""
import os
import unittest
from unittest.mock import patch
from tests.fixtures.repository_current import binding
from tests import test_repository_drafting_current_engine_runtime as current_engine
from tests import original_repository_git_fresh_engine as fresh_engine


class CurrentRepositoryHoldRules(unittest.TestCase):
    def test_inert_construction_and_setup_hold_precedes_parent_even_with_environment_optins(self):
        for name in ('command', 'workspace', 'start_controller', 'stop_controller',
                     'installed', 'dispatch', 'completed_git_fault'):
            self.assertIs(getattr(current_engine.CurrentRepositoryDraft, name), getattr(fresh_engine.FreshRepositoryGit, name))
        with patch.dict(os.environ, {'CF_REPOSITORY_CURRENT_COMPONENT': binding.PROFILE,
                'CF_REPOSITORY_GIT_COMPONENT': 'codex-original-reader-git-f4-v1',
                'CF_PLAN_ENGINE': '/untrusted/cli', 'CF_MAIN_CONTROLLER': '/untrusted/controller'}), \
                patch.object(fresh_engine.FreshRepositoryGit, 'setUp', side_effect=AssertionError('setup before HOLD')) as setup:
            method = 'test_codex_current_original_root_reentry_restart_restore_and_git_end'
            with patch.object(binding, 'require_runtime', wraps=binding.require_runtime) as gate:
                case = current_engine.CurrentRepositoryDraft(method)
                self.assertIsInstance(case, unittest.TestCase)
                self.assertEqual(case._testMethodName, method)
                gate.assert_not_called()
            with self.assertRaisesRegex(ValueError, 'runtime HOLD'):
                case.setUp()
        setup.assert_not_called()
