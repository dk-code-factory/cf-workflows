"""Explicit real-engine scenarios, separate from offline fixture controls."""
import unittest

from test_current_ci_remaining_cases import *


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_F03F_RUN_BOUNDARIES') == '1',
                     'genuine successor artifacts and original scenario allocation required')
class RemainingCurrentCIRuntime(unittest.TestCase):
    def test_codex_five_cycle_failed_attempt_and_lookup_reentry(self):
        component = CurrentCIWaitBoundary(self, 'failure'); component.prepare(); component.execute()

    def test_codex_configured_exception_and_lookup_reentry(self):
        component = CurrentCIWaitBoundary(self, 'configured-exception'); component.prepare(); component.execute()

    def test_claude_exact_head_success_and_lookup_reentry(self):
        component = CurrentCIWaitBoundary(self, 'success', 'claude'); component.prepare(); component.execute()
