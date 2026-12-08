"""Actual capsule wrapper entry rules before the separately tested storage boundary."""
import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from tests import dk_pr_fix  # noqa: F401 (installed helper imports)
from tests.fixtures import ordinary_input_capsule_consumer as consumer
from prfix import runtime_controls as rc


class StateCreationReached(BaseException):
    """Entry validation reached the owned state-directory creation port."""


class MemoryState:
    def __init__(self): self.calls = []
    def mkdir(self, **options):
        self.calls.append(options)
        raise StateCreationReached


def envelope():
    return {'input': {'payload': {'component': {'request': {'instructions': 'Original request.'},
        'controls': {'reviewers': [{'agent': {'reasoning_effort': 'high'}},
            {'agent': {'reasoning_effort': 'low'}}]},
        'snapshot': {'head': 'a' * 40, 'local_tree': 'b' * 40},
        'snapshot_reference': 'artifacts/' + 'c' * 64 + '.json', 'capsule_receipt': {'key': 'd' * 64}}}}}


class OrdinaryCapsuleSourceRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('capsule entry rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)

    def invoke(self, value, state, mode):
        with patch.object(sys, 'path', list(sys.path)):
            return consumer.execute(value, actions=Path('/unit/actions'), socket='/unit/task-state.sock',
                state=state, workspace=Path('/unit/workspace'), mode=mode)

    def test_known_wrapper_modes_validate_before_state_creation_without_changing_input(self):
        expected = ('prepare', 'reentry', 'checkpoint', 'changed-checkpoint', 'changed-input', 'foreign-request',
            'stale-owner', 'expired', 'changed-mount', 'final-revoked')
        self.assertEqual(consumer.MODES, expected)
        for mode in expected:
            value = envelope(); before = copy.deepcopy(value); state = MemoryState()
            with self.subTest(mode=mode), self.assertRaises(StateCreationReached): self.invoke(value, state, mode)
            self.assertEqual(state.calls, [{'mode': 0o700, 'exist_ok': True}])
            self.assertEqual(value, before)
        for mode in ('foreign', '', None, True):
            state = MemoryState()
            with self.subTest(mode=mode), self.assertRaises(rc.RuntimeUnavailable): self.invoke(envelope(), state, mode)
            self.assertEqual(state.calls, [])

    def test_component_schema_is_closed_before_any_state_creation(self):
        for injury in ('request', 'controls', 'snapshot', 'snapshot_reference', 'capsule_receipt', 'extra', 'type'):
            value = envelope(); component = value['input']['payload']['component']; state = MemoryState()
            if injury == 'extra': component['foreign'] = True
            elif injury == 'type': value['input']['payload']['component'] = []
            else: component.pop(injury)
            before = copy.deepcopy(value)
            with self.subTest(injury=injury), self.assertRaises(rc.RuntimeUnavailable): self.invoke(value, state, 'prepare')
            self.assertEqual(state.calls, []); self.assertEqual(value, before)
