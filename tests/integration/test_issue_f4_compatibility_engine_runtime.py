"""Tests that require the real agent-workflow engine."""
from test_issue_f4_compatibility_engine import *
import os
import unittest
from tests import issue_f4_runtime as fixed
import test_issue_f4_compatibility_engine as _offline

@unittest.skipUnless(os.environ.get('CF_ISSUE_F4_COMPONENT')=='1' and os.environ.get('CF_PLAN_ENGINE') and
                     os.environ.get('CF_ISSUE_CONTROLLER'),
                     'requires separately reviewed qualified F4 artifacts; SOURCE HOLD')
class CompatibilityF4Engine(unittest.TestCase):
    def test_codex_original_whole_problem_compatibility_and_recovery(self):
        fixed.compatibility(self,'codex')

    def test_claude_original_whole_problem_compatibility_and_recovery(self):
        fixed.compatibility(self,'claude')
