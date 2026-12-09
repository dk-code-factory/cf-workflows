"""Tests that require the real agent-workflow engine."""
from test_public_entry_read_runtime import *
import copy
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import yaml
from cf_workflows import admission, package
from tests import installed_feedback_fixture as original
from tests import public_entry_read_fixture as fixture
from tests.installed_feedback_component import FeedbackBoundary
from tests.installed_session_component import Leaf
from tests.public_entry_read_component import ReadClaudeIngress, ReadCodexTerminal, verify_native_input
from tests import test_installed_feedback_component_runtime as existing
import test_public_entry_read_runtime as _offline


def endpoint_module():
    def load(name, path):
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    hold = load('hold_protocol', original.FIXTURE / 'hold_codex.py')
    with patch.dict(sys.modules, {'hold_protocol': hold}):
        return hold, load('terminal_read', fixture.FIXTURE / 'terminal_codex.py')


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_F03F_RUN_BOUNDARIES') == '1',
                     'explicit reviewed public-boundary execution authorization required')
class InstalledPublicReadRuntime(unittest.TestCase):
    def test_codex_original_read_terminal_and_lookup_reentry(self):
        component = ReadCodexTerminal(self)
        component.prepare(); component.execute()

    def test_claude_original_read_ingress_and_lookup_reentry(self):
        component = ReadClaudeIngress(self)
        component.prepare(); component.execute()
