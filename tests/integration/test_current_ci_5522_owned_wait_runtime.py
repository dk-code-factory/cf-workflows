"""Explicit real-engine scenarios, separate from offline fixture controls."""
import unittest
from test_current_ci_5522_owned_wait import *


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_F03F_RUN_BOUNDARIES') == '1',
                     'one separately approved original CI wait-observer component required')
class CurrentCIWaitRuntime(unittest.TestCase):
    def test_original_codex_success_and_lookup_reentry(self):
        component=wait.CurrentCIWaitBoundary(self,'success');component.prepare();component.execute()
