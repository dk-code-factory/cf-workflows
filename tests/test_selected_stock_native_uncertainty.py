"""Finite opt-in consumers of the original default-four uncertain-effect cases."""
import json
import os
from pathlib import Path
import unittest

from test_selected_stock_native_component import SelectedStockNative, digest

SELECTORS = {
    False: 'TestCFSelectedStockNativeCodexConsumedAttemptRecoveryHold',
    True: 'TestCFSelectedStockNativeClaudeConsumedChildRecoveryHold',
}
BOUNDS = {'native_seconds': 45, 'parent_turns': 8, 'child_turns': 2,
          'child_calls': 1, 'reader_seconds': 2, 'caller_seconds': 15}
HARNESS = {'go_seconds': 47, 'subprocess_seconds': 49, 'piece_seconds': 60}


def validate_scope(record, child):
    """Reject another capacity or execution scenario before packet creation."""
    if record.get('capacity_profile') != '':
        raise ValueError('uncertainty requires the omitted original default-four profile')
    if record.get('bounds') != BOUNDS or record.get('harness_bounds') != HARNESS:
        raise ValueError('original uncertainty bounds differ')
    scope = record.get('consumed_effect_scope', {})
    if scope != {'version': 1, 'kind': 'original-consumed-effect-default-four-v1',
                 'captured_capacity': 4, 'capacity_profile': '',
                 'allowed_engine_selectors': list(SELECTORS.values())}:
        raise ValueError('finite original uncertainty scope differs')
    if type(child) is not bool:
        raise ValueError('unknown selected profile')
    return SELECTORS[child]


class SelectedStockNativeConsumedEffect(unittest.TestCase):
    def setUp(self):
        engine = os.environ.get('CF_PLAN_ENGINE')
        if not engine:
            self.skipTest('requires the frozen original uncertainty component probe')
        self.engine = Path(engine).resolve()
        self.assertTrue(self.engine.is_file() and os.access(self.engine, os.X_OK))

    def qualify_uncertainty(self, child):
        name = os.environ.get('CF_SELECTED_NATIVE_TUPLE')
        if not name:
            self.skipTest('requires the closed default-four uncertainty tuple')
        path = Path(name)
        self.assertEqual(digest(path), os.environ.get('CF_SELECTED_NATIVE_TUPLE_SHA256'))
        validate_scope(json.loads(path.read_bytes()), child)
        SelectedStockNative.qualify(self, child, True)

    def test_codex_consumed_attempt_preserves_original_uncertainty(self):
        self.qualify_uncertainty(False)

    def test_claude_consumed_child_preserves_original_uncertainty(self):
        self.qualify_uncertainty(True)
