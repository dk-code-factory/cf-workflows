"""Tests that require the real agent-workflow engine."""
from test_public_read_codex_settled import *
from test_public_read_codex_settled import _ObservationClock
import copy
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from cf_workflows import admission, runtime_package
from tests import installed_feedback_fixture as original
from tests import public_read_codex_settled as driver
from tests.public_read_codex_settled import COUNTS
from tests.public_entry_read_component import ReadCodexTerminal
import test_public_read_codex_settled as _offline

@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_F03F_RUN_BOUNDARIES') == '1',
                     'one separately approved original Codex Read terminal attempt required')
class CurrentReadCodexRuntime(unittest.TestCase):
    def test_original_terminal_warm_and_cold_same_attempt(self):
        component=driver.CurrentReadCodexTerminal(self);component.prepare();component.execute()
