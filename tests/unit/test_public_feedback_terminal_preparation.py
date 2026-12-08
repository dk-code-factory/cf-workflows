"""Prepared generated-host drivers refuse before all runtime prerequisites exist."""
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from tests.public_feedback_terminal_preparation import (BINDING, ReadClaudeTerminal,
    ReplyCodexTerminal,ReplyClaudeTerminal,require_qualification)
from tests.public_entry_read_component import ReadCodexTerminal
from tests.public_entry_reply_component import ReplyCodexAudienceHeld


class TerminalPreparation(unittest.TestCase):
    def test_exact_three_original_pending_cases_and_limits(self):
        value=json.loads(BINDING.read_bytes())
        self.assertEqual(set(value['cases']),{'read-claude','reply-codex','reply-claude'})
        self.assertIsNone(value['engine_tuple'])
        self.assertTrue(all(row['runtime_binding'] is None and row['status']=='source_prepared_not_run'
                            for row in value['cases'].values()))
        self.assertEqual(value['original_limits'],{'work_seconds':45,'dispatch_seconds':30,'cleanup_seconds':15})
        self.assertEqual((ReadClaudeTerminal.host_target,ReplyCodexTerminal.host_target,ReplyClaudeTerminal.host_target),
                         ('claude','codex','claude'))
        self.assertIs(ReadClaudeTerminal.execute,ReadCodexTerminal.execute)
        self.assertIsNot(ReplyCodexTerminal.execute,ReplyCodexAudienceHeld.execute)
        self.assertIs(ReplyClaudeTerminal.terminal_evidence,ReplyCodexTerminal.terminal_evidence)





def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
