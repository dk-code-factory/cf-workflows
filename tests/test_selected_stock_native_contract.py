"""Pure engine-gating checks; never execute a probe or generate a native packet."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_selected_stock_native_component as component


class StockNativeComponentGate(unittest.TestCase):
    def case(self):
        return component.SelectedStockNative(
            'test_codex_original_invocation_continuation_sibling_verifier_and_recovery')

    def test_missing_component_opt_in_skips_before_any_probe_or_tuple_access(self):
        with patch.dict(os.environ, {}, clear=True), \
                patch.object(component, 'digest', side_effect=AssertionError('unexpected read')), \
                patch.object(component.subprocess, 'run', side_effect=AssertionError('unexpected execution')):
            with self.assertRaises(unittest.SkipTest):
                self.case().setUp()

    def test_piece_runner_engine_must_match_tuple_before_packet_or_native_dispatch(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            actual, expected = root / 'actual-probe', root / 'tuple-probe'
            for probe in (actual, expected):
                probe.write_text('fixture bytes never executed\n')
                probe.chmod(0o700)
            tuple_path = root / 'tuple.json'
            tuple_path.write_text(json.dumps({'version': 1,
                'kind': 'cf-selected-stock-native-component-tuple-v1',
                'component_files': component.ENGINE_COMPONENT_FILES,
                'engine': {'dirty': False},
                'bounds': {'native_seconds': 45, 'parent_turns': 8, 'child_turns': 2,
                    'child_calls': 1, 'reader_seconds': 2, 'caller_seconds': 15},
                'probe': {'path': str(expected), 'sha256': component.digest(expected)}}))
            with patch.dict(os.environ, {'CF_PLAN_ENGINE': str(actual),
                    'CF_SELECTED_NATIVE_TUPLE': str(tuple_path),
                    'CF_SELECTED_NATIVE_TUPLE_SHA256': component.digest(tuple_path)}, clear=True), \
                    patch.object(component, 'freeze', side_effect=AssertionError('unexpected packet')), \
                    patch.object(component.subprocess, 'run', side_effect=AssertionError('unexpected execution')):
                case = self.case()
                case.setUp()
                with self.assertRaisesRegex(AssertionError, 'piece runner --engine'):
                    case.qualify(False, False)
