"""Stock-native file and catalog gates; never execute a probe or create a packet.

Opt-in/profile/value permutations run in test_stock_native_gate_rules.
"""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_selected_stock_native_component_runtime as component


class StockNativeComponentGate(unittest.TestCase):
    def case(self):
        return component.SelectedStockNative(
            'test_codex_original_invocation_continuation_sibling_verifier_and_recovery')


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


class StockNativeSingleSlotComponentGate(unittest.TestCase):
    def case(self):
        return component.SelectedStockNativeSingleSlot(
            'test_codex_original_invocation_continuation_sibling_verifier_and_recovery')


    def test_single_slot_requires_exact_profile_before_packet_or_dispatch(self):
        profile = 'single-slot-v1'
        with self.subTest(profile=profile), tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            probe = root / 'probe'
            probe.write_text('never executed\n')
            probe.chmod(0o700)
            path = root / 'tuple.json'
            path.write_text(json.dumps({'version': 1,
                'kind': 'cf-selected-stock-native-component-tuple-v1',
                'component_files': component.ENGINE_COMPONENT_FILES,
                'capacity_profile': profile, 'engine': {'dirty': False},
                'bounds': {'native_seconds': 45, 'parent_turns': 8, 'child_turns': 2,
                    'child_calls': 1, 'reader_seconds': 2, 'caller_seconds': 15},
                'probe': {'path': str(probe), 'sha256': component.digest(probe)}}))
            with patch.dict(os.environ, {'CF_PLAN_ENGINE': str(probe),
                    'CF_SELECTED_NATIVE_TUPLE': str(path),
                    'CF_SELECTED_NATIVE_TUPLE_SHA256': component.digest(path)}, clear=True), \
                    patch.object(component, 'freeze', side_effect=AssertionError('unexpected packet')), \
                    patch.object(component.subprocess, 'run', side_effect=AssertionError('unexpected execution')):
                case = self.case()
                case.setUp()
                # This actual file tuple clears the profile fence and reaches
                # the next immutable asset requirement. The rejection matrix is pure.
                with self.assertRaisesRegex(KeyError, 'assets'):
                    component.SelectedStockNative.qualify(case, False, False, single_slot=True)

    def test_single_slot_has_only_two_finite_lifecycle_cases(self):
        names = unittest.defaultTestLoader.getTestCaseNames(component.SelectedStockNativeSingleSlot)
        self.assertEqual(names, [
            'test_claude_required_child_continuation_sibling_verifier_and_recovery',
            'test_codex_original_invocation_continuation_sibling_verifier_and_recovery'])
        pieces = json.loads((Path(__file__).parents[1].joinpath('selected_stock_native_pieces.json')).read_text())
        selected = [row for row in pieces['pieces'] if row['id'].startswith('selected-stock-native-single-slot-')]
        self.assertEqual(len(selected), 2)
        for row in selected:
            self.assertEqual(row['capacity_profile'], 'single-slot-v1')
            self.assertEqual(row['timeout_seconds'], 60)
            self.assertIs(row['requires_engine'], True)
            self.assertEqual(len(row['selectors']), 1)
