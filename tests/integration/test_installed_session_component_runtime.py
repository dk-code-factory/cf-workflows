"""Tests that require the real agent-workflow engine."""
from test_installed_session_component import *
import contextlib
import io
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from scripts import run_test_pieces as runner
from tests.installed_session_component import Leaf
import test_installed_session_component as _offline

@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE'), 'select a verified component engine explicitly')
class InstalledSessionCodexLeaf(unittest.TestCase):
    def test_one_configuration_explain_native_leaf(self):
        leaf = Leaf(self, 'codex')
        leaf.prepare()
        leaf.execute()


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE'), 'select a verified component engine explicitly')
class InstalledSessionClaudeLeaf(unittest.TestCase):
    def test_one_configuration_explain_native_leaf(self):
        leaf = Leaf(self, 'claude')
        leaf.prepare()
        leaf.execute()
