"""Tests that require the real agent-workflow engine."""
from test_public_entry_address_image_claude_terminal_binding import *
import ast
import hashlib
import inspect
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
from cf_workflows import admission
from tests import public_entry_address_fixture as original
from tests.ci_grant_witness import WitnessBoundary
from tests.installed_feedback_component import FeedbackBoundary
from tests.installed_session_component import Leaf
from tests.public_entry_address_component import AddressCodexTerminal
from tests.public_entry_address_image_component import AddressImageCodexTerminal, AddressImageFixture
from tests.public_entry_address_image_claude_terminal_component import AddressImageClaudeTerminal
from tests.public_entry_read_component import ReadCodexTerminal
import test_public_entry_address_image_claude_terminal_binding as _offline


def contract():
    raw = MANIFEST.read_bytes()
    if len(raw) > 131072 or hashlib.sha256(raw).hexdigest() != MANIFEST_SHA256:
        raise ValueError('frozen terminal manifest differs')
    value = admission.load_json(raw)
    expected = {'schema_version': 1, 'kind': 'generated-claude-original-address-terminal',
        'source_base': '6ac985a3286387a9514106718047493391a2761d',
        'host_target': 'claude', 'provider': 'SCRIPTED Codex MODEL; real engine native sessions',
        'entry': original.ENTRY, 'skills': original.SKILLS, 'execute_helpers': 16, 'native_sessions': 3,
        'witness_rows': 156, 'witness_accepted': 155, 'witness_final_refused': 1,
        'work_seconds': 45, 'cleanup_seconds': 15, 'cap_seconds': 60,
        'generation_subcap_seconds': 8, 'status': 'ALARM_JOINED_CHECKPOINT_WITNESS_REQUIRED',
        'accepted_alarm_parent': '76942716fbebc80c90d169017147709b6461f677',
        'accepted_checkpoint_witness_parent': None, 'actual_runtime': None, 'live_claude_sdk': None}
    if type(value) is not dict or set(value) != set(expected) | {'files', 'original_contract_sha256'}:
        raise ValueError('closed terminal manifest required')
    if any(value[key] != wanted for key, wanted in expected.items()):
        raise ValueError('terminal scope differs')
    if type(value['files']) is not dict or set(value['files']) != set(SOURCES):
        raise ValueError('exact terminal source set required')
    for name in SOURCES:
        source = ROOT / name
        if source.is_symlink() or not source.is_file() or hashlib.sha256(source.read_bytes()).hexdigest() != value['files'][name]:
            raise ValueError('original terminal source differs')
    if original.digest(original.canonical(original.check_contract())) != value['original_contract_sha256']:
        raise ValueError('original full graph contract differs')
    return value


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_F03F_RUN_BOUNDARIES') == '1',
                     'separate exact generated-Claude terminal runtime authorization required')
class InstalledPublicAddressImageClaudeTerminalRuntime(unittest.TestCase):
    def test_claude_original_three_roles_terminal_and_lookup_with_address_image(self):
        self.assertIsNotNone(contract()['accepted_alarm_parent'], 'runtime held until independently reviewed alarm integration')
        self.assertIsNotNone(contract()['accepted_checkpoint_witness_parent'],
            'runtime held until independently reviewed checkpoint-aware witness integration')
        component = AddressImageClaudeTerminal(self); component.prepare(); component.execute()
