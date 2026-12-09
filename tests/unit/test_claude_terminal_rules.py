"""Inherited terminal protocol assertions with literal public result values."""
import copy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests.public_entry_address_image_claude_terminal_component import AddressImageClaudeTerminal


def terminal_result():
    return {'run_id': 'SCRIPTED-original-root', 'status': 'complete', 'target_execution': 'requested',
        'complete': True, 'provisional': False,
        'engine_status': {'plan_identity': 'SCRIPTED-original-plan',
            'workflow': {'run_id': 'SCRIPTED-original-root'}, 'terminal': True, 'succeeded': True},
        'workflow_result': {'plan_identity': 'SCRIPTED-original-plan',
            'workflow': {'run_id': 'SCRIPTED-original-root'}, 'terminal': True, 'succeeded': True,
            'ready': True, 'outputs': {'complete': True, 'provisional': False}}}


def replace(value, path, replacement):
    changed = copy.deepcopy(value)
    target = changed
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = replacement
    return changed


class ClaudeTerminalRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('Claude terminal rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        self.component = SimpleNamespace(case=self)

    def check(self, value):
        # Run the actual inherited method; no terminal fixture is allocated.
        AddressImageClaudeTerminal.terminal_result(self.component, value,
            'SCRIPTED-original-root', 'SCRIPTED-original-plan')

    def test_inherited_terminal_protocol_refuses_partial_or_changed_binding(self):
        value = terminal_result()
        before = copy.deepcopy(value)
        self.check(value)
        self.assertEqual(value, before)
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
            with self.subTest(injury=path), self.assertRaises(AssertionError):
                self.check(replace(value, path, replacement))

    def test_terminal_flags_are_exact_booleans_and_output_fields_are_closed(self):
        value = terminal_result()
        self.check(value)
        paths = [(('complete',), 1), (('provisional',), 0),
            (('engine_status', 'terminal'), 1), (('engine_status', 'succeeded'), 1),
            (('workflow_result', 'terminal'), 1), (('workflow_result', 'succeeded'), 1),
            (('workflow_result', 'ready'), 1), (('workflow_result', 'outputs', 'complete'), 1),
            (('workflow_result', 'outputs', 'provisional'), 0)]
        for path, number in paths:
            for replacement in (number, None):
                with self.subTest(path=path, value=replacement), self.assertRaises(AssertionError):
                    self.check(replace(value, path, replacement))
        with self.assertRaises(AssertionError):
            self.check(replace(value, ('workflow_result', 'outputs'),
                {'complete': True, 'provisional': False, 'extra': True}))
