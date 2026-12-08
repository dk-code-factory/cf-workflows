"""Tests that require the real agent-workflow engine."""
from test_public_feedback_terminal_preparation import *
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from tests.public_feedback_terminal_preparation import (BINDING, ReadClaudeTerminal,
    ReplyCodexTerminal,ReplyClaudeTerminal,require_qualification)
from tests.public_entry_read_component import ReadCodexTerminal
from tests.public_entry_reply_component import ReplyCodexAudienceHeld
import test_public_feedback_terminal_preparation as _offline

@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_F03F_RUN_BOUNDARIES') == '1',
                     'explicit separately approved generated-host terminal component inputs required')
class TerminalPreparedRuntime(unittest.TestCase):
    def test_read_claude_terminal_and_original_lookup(self):
        c=ReadClaudeTerminal(self);c.prepare();c.execute()

    def test_reply_codex_terminal_exact_reply_and_original_lookup(self):
        c=ReplyCodexTerminal(self);c.prepare();c.execute()

    def test_reply_claude_terminal_exact_reply_and_original_lookup(self):
        c=ReplyClaudeTerminal(self);c.prepare();c.execute()
