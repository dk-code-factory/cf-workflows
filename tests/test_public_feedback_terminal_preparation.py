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

    def test_each_driver_refuses_before_provider_image_engine_or_start(self):
        for cls in (ReadClaudeTerminal,ReplyCodexTerminal,ReplyClaudeTerminal):
            c=cls.__new__(cls)
            with self.subTest(host=cls.__name__), patch.object(cls,'prepare_provider',side_effect=AssertionError('provider touched')):
                with self.assertRaisesRegex(ValueError,'exact reviewed engine/image/package terminal qualification binding pending'):
                    c.prepare()
        with self.assertRaisesRegex(ValueError,'one original generated-host terminal case'):
            require_qualification('arbitrary-host')


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_F03F_RUN_BOUNDARIES') == '1',
                     'explicit separately approved generated-host terminal component inputs required')
class TerminalPreparedRuntime(unittest.TestCase):
    def test_read_claude_terminal_and_original_lookup(self):
        c=ReadClaudeTerminal(self);c.prepare();c.execute()

    def test_reply_codex_terminal_exact_reply_and_original_lookup(self):
        c=ReplyCodexTerminal(self);c.prepare();c.execute()

    def test_reply_claude_terminal_exact_reply_and_original_lookup(self):
        c=ReplyClaudeTerminal(self);c.prepare();c.execute()
