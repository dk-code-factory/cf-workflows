"""Genuine original graph/native5/finalizer2 component; requires exact supplied artifacts."""
import os
import unittest
from tests import issue_finalizer_original_runtime as original

@unittest.skipUnless(os.environ.get('CF_ISSUE_CONTROLLER') and os.environ.get('CF_PLAN_ENGINE'),
                     'requires closed original I3 common AUTH tuple')
class OriginalFinalizer(unittest.TestCase):
    def test_codex_original_two_step_finalization_receipt_and_recovery(self):
        original.perform(self)
