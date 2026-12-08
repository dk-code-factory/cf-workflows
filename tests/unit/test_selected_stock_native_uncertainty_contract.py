"""Pure finite scenario and pre-dispatch injury controls; no native calls."""
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_selected_stock_native_uncertainty_runtime as component


def scope():
    return {'capacity_profile': '', 'bounds': component.BOUNDS,
            'harness_bounds': component.HARNESS,
            'consumed_effect_scope': {'version': 1,
                'kind': 'original-consumed-effect-default-four-v1',
                'captured_capacity': 4, 'capacity_profile': '',
                'allowed_engine_selectors': list(component.SELECTORS.values())}}


class ConsumedEffectContract(unittest.TestCase):



    def test_injured_profile_refuses_before_original_consumer(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'tuple.json'
            row = scope(); row['capacity_profile'] = 'single-slot-v1'
            path.write_text(json.dumps(row))
            case = component.SelectedStockNativeConsumedEffect(
                'test_codex_consumed_attempt_preserves_original_uncertainty')
            with patch.dict(os.environ, {'CF_SELECTED_NATIVE_TUPLE': str(path),
                    'CF_SELECTED_NATIVE_TUPLE_SHA256': component.digest(path)}, clear=True), \
                    patch.object(component.SelectedStockNative, 'qualify',
                        side_effect=AssertionError('unexpected original consumer')):
                with self.assertRaises(ValueError): case.qualify_uncertainty(False)

    def test_original_cases_forward_only_child_and_unknown_flags(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'tuple.json'; path.write_text(json.dumps(scope()))
            for child in (False, True):
                with self.subTest(child=child), patch.dict(os.environ,
                        {'CF_SELECTED_NATIVE_TUPLE': str(path),
                         'CF_SELECTED_NATIVE_TUPLE_SHA256': component.digest(path)}, clear=True), \
                        patch.object(component.SelectedStockNative, 'qualify') as original, \
                        patch.object(component, 'validate_report') as validate:
                    case = component.SelectedStockNativeConsumedEffect(
                        'test_codex_consumed_attempt_preserves_original_uncertainty')
                    case.qualify_uncertainty(child)
                    original.assert_called_once_with(case, child, True)
                    validate.assert_called_once_with(original.return_value)

    def test_catalog_matches_finite_classes_and_engine_gates(self):
        from scripts.test_piece_catalog import index_tests, validate
        root = Path(__file__).parents[1]
        indexed = index_tests(root)
        selected = {key: value for key, value in indexed.items()
                    if key.startswith(('test_selected_stock_native_uncertainty_runtime.',
                                       'test_selected_stock_native_uncertainty_contract.',
                                       'test_stock_uncertainty_rules.'))}
        self.assertEqual(len(selected), 10)
        catalog = json.loads((root / 'selected_stock_native_uncertainty_pieces.json').read_text())
        validate(catalog, selected)
        runtime = [row for row in catalog['pieces'] if row['tier'] == 'component']
        self.assertEqual(len(runtime), 2)
        self.assertTrue(all(row['requires_engine'] and row['timeout_seconds'] == 60
                            for row in runtime))


    def report(self):
        worker = {'id': 'worker', 'session_id': 'session', 'skill_turn_uncertain': True,
            'skill_active_message_id': 'message', 'remaining_turns': 7, 'task_turns': 8,
            'skill_evidence': {'plan_id': 'skill', 'observations': []}}
        message = {'id': 'message', 'worker_id': 'worker', 'task_attempt_id': 'attempt',
            'execution_generation': 1, 'result': {'session_id': 'session'}, 'status': 'failed'}
        return {'original_worker': worker, 'fresh_worker': copy.deepcopy(worker),
            'original_message': message, 'fresh_message': copy.deepcopy(message),
            'generation_before': 1, 'generation_after': 1, 'retry_error': 'original effect hold',
            'gateway': {'counts': {'selected': 1}},
            'gateway_after_retry': {'counts': {'selected': 1}},
            'usage': {'summary': {'complete': False}}, 'usage_incomplete': True}
