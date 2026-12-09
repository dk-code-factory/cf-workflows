"""Tests that require the real agent-workflow engine."""
from test_public_entry_reply_runtime import *
import copy
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from cf_workflows import dk_pr_feedback
from tests import public_entry_reply_fixture as fixture
from tests import installed_feedback_fixture as original
from tests import public_entry_address_fixture as address
from tests.installed_feedback_component import FeedbackBoundary
from tests.public_entry_address_component import AddressCodexTerminal
from tests.public_entry_reply_component import ReplyCodexAudienceHeld
from tests.ci_grant_witness import identity
from tests.test_ci_grant_fixture import Fixture, AGENT, DEPLOYMENT, FakeTransport, entry_controls, stub
import action
from prfix import app
from prfix.core import Ledger, read_artifact
from prfix.publication import PublicationError
import test_public_entry_reply_runtime as _offline


def endpoint_module(base):
    bridge=base / 'protocol';bridge.mkdir()
    for name,source in fixture.provider_files().items(): (bridge / name).write_bytes(source.read_bytes())
    def load(name,path):
        spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
    hold=load('hold_protocol',bridge / 'hold_protocol.py')
    with patch.dict(sys.modules,{'hold_protocol':hold}):
        read=load('read_terminal',bridge / 'read_terminal.py')
        with patch.dict(sys.modules,{'read_terminal':read}): return load('reply_endpoint',bridge / 'hold_codex.py')


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_F03F_RUN_BOUNDARIES')=='1',
                     'separate exact runtime proposal and compatibility bindings required')
class InstalledPublicReplyRuntime(unittest.TestCase):
    def test_codex_granted_reply_independent_audience_held_and_lookup(self):
        component=ReplyCodexAudienceHeld(self)
        try:component.prepare();component.execute()
        except BaseException:component.work_failed=True;component.deny('reply-work-failed');raise
