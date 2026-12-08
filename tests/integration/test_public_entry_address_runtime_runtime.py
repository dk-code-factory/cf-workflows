"""Tests that require the real agent-workflow engine."""
from test_public_entry_address_runtime import *
from contextlib import closing
import copy
import hashlib
import importlib.util
import json
import os
import shutil
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from cf_workflows import admission, package
from tests import dk_pr_fix as _helpers
from tests import installed_feedback_fixture as original
from tests import public_entry_address_fixture as fixture
from tests import public_entry_read_fixture as read
from tests.installed_feedback_evidence import Closure
import action
from prfix import capture, decisions
from prfix.core import STATE_ENV, read_artifact, state_directory
import test_public_entry_address_runtime as _offline


def endpoint_module():
    def load(name, path):
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        return module
    with tempfile.TemporaryDirectory(prefix='address-model-source-') as directory:
        staged = Path(directory)
        for name, source in fixture.provider_files().items():
            (staged / name).write_bytes(source.read_bytes())
        hold = load('hold_protocol', staged / 'hold_protocol.py')
        with patch.dict(sys.modules, {'hold_protocol': hold}):
            terminal = load('read_terminal', staged / 'read_terminal.py')
        with patch.dict(sys.modules, {'hold_protocol': hold, 'read_terminal': terminal}):
            address = load('address_terminal', staged / 'hold_codex.py')
    return address, terminal, hold


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_F03F_RUN_BOUNDARIES')=='1',
                     'explicit reviewed public-boundary authorization required')
class InstalledPublicAddressRuntime(unittest.TestCase):
    def test_codex_original_three_task_terminal_and_lookup_reentry(self):
        from tests.public_entry_address_component import AddressCodexTerminal
        component=AddressCodexTerminal(self);component.prepare();component.execute()

    def test_claude_original_address_ingress_and_lookup_reentry(self):
        from tests.public_entry_address_component import AddressClaudeIngress
        component=AddressClaudeIngress(self);component.prepare();component.execute()
