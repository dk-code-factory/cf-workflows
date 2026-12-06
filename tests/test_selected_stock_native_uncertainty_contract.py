"""Pure finite scenario and pre-dispatch injury controls; no native calls."""
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_selected_stock_native_uncertainty as component


def scope():
    return {'capacity_profile': '', 'bounds': component.BOUNDS,
            'harness_bounds': component.HARNESS,
            'consumed_effect_scope': {'version': 1,
                'kind': 'original-consumed-effect-default-four-v1',
                'captured_capacity': 4, 'capacity_profile': '',
                'allowed_engine_selectors': list(component.SELECTORS.values())}}


class ConsumedEffectContract(unittest.TestCase):
    def test_two_original_profiles_select_exact_consumed_effect_methods(self):
        self.assertEqual(component.validate_scope(scope(), False),
            'TestCFSelectedStockNativeCodexConsumedAttemptRecoveryHold')
        self.assertEqual(component.validate_scope(scope(), True),
            'TestCFSelectedStockNativeClaudeConsumedChildRecoveryHold')
        self.assertEqual(unittest.defaultTestLoader.getTestCaseNames(
            component.SelectedStockNativeConsumedEffect), [
            'test_claude_consumed_child_preserves_original_uncertainty',
            'test_codex_consumed_attempt_preserves_original_uncertainty'])

    def test_foreign_capacity_scope_selectors_and_bounds_refuse(self):
        injuries = [('profile', 'single-slot-v1'), ('profile', None),
            ('capacity', 1), ('selector', 'TestCFSelectedStockNativeCodexLifecycle'),
            ('turns', 9), ('seconds', 46), ('harness', 50), ('kind', 'foreign')]
        for kind, value in injuries:
            with self.subTest(kind=kind, value=value):
                row = copy.deepcopy(scope())
                if kind == 'profile': row['capacity_profile'] = value
                elif kind == 'capacity': row['consumed_effect_scope']['captured_capacity'] = value
                elif kind == 'selector': row['consumed_effect_scope']['allowed_engine_selectors'][0] = value
                elif kind == 'turns': row['bounds']['parent_turns'] = value
                elif kind == 'seconds': row['bounds']['native_seconds'] = value
                elif kind == 'harness': row['harness_bounds']['subprocess_seconds'] = value
                else: row['consumed_effect_scope']['kind'] = value
                with self.assertRaises(ValueError): component.validate_scope(row, False)
        with self.assertRaises(ValueError): component.validate_scope(scope(), 'claude')

    def test_missing_optin_skips_without_tuple_or_native_access(self):
        case = component.SelectedStockNativeConsumedEffect(
            'test_codex_consumed_attempt_preserves_original_uncertainty')
        with patch.dict(os.environ, {}, clear=True), patch.object(component,
                'digest', side_effect=AssertionError('unexpected tuple access')):
            with self.assertRaises(unittest.SkipTest): case.setUp()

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
        root = Path(__file__).parent
        indexed = index_tests(root)
        selected = {key: value for key, value in indexed.items()
                    if key.startswith(('test_selected_stock_native_uncertainty.',
                                       'test_selected_stock_native_uncertainty_contract.'))}
        self.assertEqual(len(selected), 10)
        catalog = json.loads((root / 'selected_stock_native_uncertainty_pieces.json').read_text())
        validate(catalog, selected)
        runtime = [row for row in catalog['pieces'] if row['tier'] == 'component']
        self.assertEqual(len(runtime), 2)
        self.assertTrue(all(row['requires_engine'] and row['timeout_seconds'] == 60
                            for row in runtime))

    def test_terminal_failure_without_public_retry_ledger_keeps_original_hold(self):
        report = self.report()
        self.assertNotIn('uncertain_attempts', report['original_worker']['skill_evidence'])
        component.validate_report(report)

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

    def test_report_identity_allowance_generation_requests_and_usage_injuries_refuse(self):
        for injury in ('message', 'attempt', 'session', 'flag', 'budget',
                       'generation', 'requests', 'usage', 'ledger'):
            with self.subTest(injury=injury):
                row = self.report()
                if injury == 'message': row['fresh_message']['id'] = 'foreign'
                elif injury == 'attempt': row['fresh_message']['task_attempt_id'] = 'foreign'
                elif injury == 'session': row['fresh_worker']['session_id'] = 'foreign'
                elif injury == 'flag': row['original_worker']['skill_turn_uncertain'] = False
                elif injury == 'budget': row['fresh_worker']['remaining_turns'] = 8
                elif injury == 'generation': row['generation_after'] = 2
                elif injury == 'requests': row['gateway_after_retry']['counts']['selected'] = 2
                elif injury == 'usage': row['usage']['summary']['complete'] = True
                else: row['fresh_worker']['skill_evidence']['uncertain_attempts'] = ['invented']
                with self.assertRaises(ValueError): component.validate_report(row)
