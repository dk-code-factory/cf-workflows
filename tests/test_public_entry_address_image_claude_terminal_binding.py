"""Finite binding/protocol ports only; actual generated-Claude terminal stays held."""
import ast
import copy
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

ROOT = Path(__file__).parents[1]
MANIFEST = ROOT / 'tests/fixtures/public_entry_address_image_claude_terminal/manifest.json'
MANIFEST_SHA256 = '0e6ae48e8400fd1d7937cefd75e1fea0bfaad10b8954e25f09c488ced7a8c671'
SOURCES = (
    'tests/public_entry_address_image_claude_terminal_component.py',
    'tests/public_entry_address_image_component.py',
    'tests/public_entry_address_component.py',
    'tests/public_entry_read_component.py',
    'tests/public_entry_address_fixture.py',
    'tests/public_entry_read_fixture.py',
    'tests/installed_feedback_fixture.py',
    'tests/installed_feedback_component.py',
    'tests/installed_feedback_evidence.py',
    'tests/installed_minigraph_component.py',
    'tests/installed_session_component.py',
    'tests/ci_grant_witness.py',
    'tests/public_entry_address_image_prerequisite.py',
    'tests/fixtures/public_entry_address/manifest.json',
    'tests/fixtures/public_entry_read/manifest.json',
    'tests/fixtures/f03f_feedback_read/manifest.json',
    'tests/fixtures/public_entry_address_image/manifest.json',
)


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


class AddressImageClaudeTerminalBinding(unittest.TestCase):
    def test_generated_claude_preserves_original_method_origins_and_default_host(self):
        frozen = contract()
        self.assertEqual(frozen['accepted_alarm_parent'], '76942716fbebc80c90d169017147709b6461f677')
        self.assertEqual(AddressImageClaudeTerminal.__mro__[:-1],
            (AddressImageClaudeTerminal, AddressImageCodexTerminal, AddressCodexTerminal,
             ReadCodexTerminal, WitnessBoundary, FeedbackBoundary, Leaf))
        for name in ('__init__', 'prepare', 'execute', 'terminal_result', 'terminal_evidence',
                     'prepare_provider', 'image_prerequisite', 'verdict', 'finish'):
            with self.subTest(method=name):
                self.assertIs(getattr(AddressImageClaudeTerminal, name), getattr(AddressImageCodexTerminal, name))
        self.assertIs(AddressImageClaudeTerminal.execute, AddressImageCodexTerminal.execute)
        image_tree = ast.parse(inspect.getsource(AddressImageCodexTerminal))
        image_execute = next(n for n in image_tree.body[0].body
            if isinstance(n, ast.FunctionDef) and n.name == 'execute')
        delegates = [n for n in ast.walk(image_execute) if isinstance(n, ast.Call)
            and ast.unparse(n.func) == 'AddressCodexTerminal.execute']
        self.assertEqual(len(delegates), 1)
        self.assertEqual([ast.unparse(n) for n in delegates[0].args], ['self'])
        self.assertIs(AddressImageClaudeTerminal.terminal_result, ReadCodexTerminal.terminal_result)
        self.assertIs(AddressImageClaudeTerminal.public_fixture, AddressImageCodexTerminal.public_fixture)
        self.assertIs(AddressImageClaudeTerminal.__init__, AddressImageCodexTerminal.__init__)
        hosts = []
        # SCRIPTED low-level constructor port: no CLI, timer, cleanup lifecycle or engine starts.
        # The actual Witness/Feedback constructors still propagate the selected host to Leaf.
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[2]) as directory:
            root = Path(directory)
            def leaf(component, case, host):
                hosts.append(host)
                component.case, component.host = case, host
                component.base = root / host; component.base.mkdir()
                component.workspace = component.base / 'workspace'; component.workspace.mkdir()
                component.receipt = {'host_target': host}
                component.environment = {'INSTALLED_FIXTURE_TOKEN': 'SCRIPTED-not-a-credential',
                    'XDG_STATE_HOME': str(component.base / 'state')}
            with patch.dict(os.environ, {'CF_F03F_RECEIPTS': str(root), 'TMPDIR': str(root)}), patch.object(Leaf, '__init__', leaf):
                for cls, host in ((AddressImageClaudeTerminal, 'claude'), (AddressImageCodexTerminal, 'codex')):
                    component = cls(self)
                    try:
                        self.assertEqual((component.host, component.receipt['host_target']), (host, host))
                        self.assertIs(component.public_fixture(), AddressImageFixture)
                        self.assertIn('SCRIPTED Codex MODEL', component.receipt['transport'])
                        self.assertFalse(component.completed)
                    finally:
                        os.close(component.short_tmp_fd)
                        shutil.rmtree(component.short_tmp)
            self.assertEqual(hosts, ['claude', 'codex'])
        tree = ast.parse(inspect.getsource(FeedbackBoundary))
        prepare = next(n for n in tree.body[0].body if isinstance(n, ast.FunctionDef) and n.name == 'prepare')
        builds = [n for n in ast.walk(prepare) if isinstance(n, ast.Call) and len(n.args) > 3
            and isinstance(n.args[0], ast.Constant) and n.args[0].value == 'plugin'
            and isinstance(n.args[1], ast.Constant) and n.args[1].value == 'build']
        self.assertEqual(len(builds), 1)
        self.assertEqual(ast.unparse(builds[0].args[3]), 'self.host')
        self.assertEqual(builds[0].args[2].value, '--target')
        self.assertEqual(AddressImageCodexTerminal.host_target, 'codex')

    def test_inherited_terminal_protocol_refuses_partial_or_changed_binding(self):
        contract()
        component = AddressImageClaudeTerminal.__new__(AddressImageClaudeTerminal)
        component.case = self
        # SCRIPTED public protocol values, not engine/native/helper/accepted-Ledger evidence.
        value = {'run_id': 'SCRIPTED-original-root', 'status': 'complete', 'target_execution': 'requested',
            'complete': True, 'provisional': False}
        for key in ('engine_status', 'workflow_result'):
            value[key] = {'plan_identity': 'SCRIPTED-original-plan',
                'workflow': {'run_id': value['run_id']}, 'terminal': True, 'succeeded': True}
        value['workflow_result'].update(ready=True, outputs={'complete': True, 'provisional': False})
        component.terminal_result(value, 'SCRIPTED-original-root', 'SCRIPTED-original-plan')
        injuries = [(('status',), 'waiting'), (('run_id',), 'SCRIPTED-replacement-root'),
            (('target_execution',), 'not_requested'), (('complete',), False), (('provisional',), True),
            (('workflow_result', 'ready'), False), (('workflow_result', 'outputs'), {}),
            (('workflow_result', 'outputs', 'complete'), False),
            (('workflow_result', 'outputs', 'provisional'), True)]
        for key in ('engine_status', 'workflow_result'):
            injuries.extend([((key, 'plan_identity'), 'SCRIPTED-new-plan'),
                ((key, 'workflow', 'run_id'), 'SCRIPTED-new-root'),
                ((key, 'terminal'), False), ((key, 'succeeded'), False)])
        for path, replacement in injuries:
            with self.subTest(injury=path):
                injured = copy.deepcopy(value); target = injured
                for key in path[:-1]: target = target[key]
                target[path[-1]] = replacement
                with self.assertRaises(AssertionError):
                    component.terminal_result(injured, 'SCRIPTED-original-root', 'SCRIPTED-original-plan')
        # Original full execution/reentry body is inherited, not a local approximation.
        self.assertIs(AddressImageClaudeTerminal.start_original, ReadCodexTerminal.start_original)
        self.assertIs(AddressImageClaudeTerminal.capture_provider_witness, ReadCodexTerminal.capture_provider_witness)
        original_execute = inspect.getsource(ReadCodexTerminal.execute)
        self.assertIn("dispatch_public('lookup-only-terminal-reentry')", original_execute)
        self.assertIn("self.terminal_evidence('reentry-proof', run_id), before", original_execute)


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_F03F_RUN_BOUNDARIES') == '1',
                     'separate exact generated-Claude terminal runtime authorization required')
class InstalledPublicAddressImageClaudeTerminalRuntime(unittest.TestCase):
    def test_claude_original_three_roles_terminal_and_lookup_with_address_image(self):
        self.assertIsNotNone(contract()['accepted_alarm_parent'], 'runtime held until independently reviewed alarm integration')
        self.assertIsNotNone(contract()['accepted_checkpoint_witness_parent'],
            'runtime held until independently reviewed checkpoint-aware witness integration')
        component = AddressImageClaudeTerminal(self); component.prepare(); component.execute()
