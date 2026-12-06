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


def validate_report(record):
    """Inspect the original durable effect hold without inventing retry events."""
    before, fresh = record['original_worker'], record['fresh_worker']
    message, restored = record['original_message'], record['fresh_message']
    if before != fresh or message != restored:
        raise ValueError('restored original uncertainty identity changed')
    if not before['skill_turn_uncertain'] or before['remaining_turns'] != 7 or before['task_turns'] != 8:
        raise ValueError('original uncertainty or allowance differs')
    if (not before['skill_active_message_id'] or message['id'] != before['skill_active_message_id']
            or message['worker_id'] != before['id'] or not message['task_attempt_id']
            or message['execution_generation'] != record['generation_before']
            or message['result']['session_id'] != before['session_id']
            or message['status'] not in ('failed', 'interrupted')):
        raise ValueError('original uncertain message provenance differs')
    if record['generation_after'] != record['generation_before'] or not record['retry_error']:
        raise ValueError('uncertain retry acquired new authority')
    if record['gateway_after_retry'] != record['gateway'] or record['usage']['summary']['complete']:
        raise ValueError('uncertain effects replayed or usage was settled')
    if not record['usage_incomplete']:
        raise ValueError('unknown usage was represented as complete')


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
        report = SelectedStockNative.qualify(self, child, True)
        validate_report(report)

    def test_codex_consumed_attempt_preserves_original_uncertainty(self):
        self.qualify_uncertainty(False)

    def test_claude_consumed_child_preserves_original_uncertainty(self):
        self.qualify_uncertainty(True)
