"""Finite uncertainty scope and report validation without engine execution or files."""
import copy
import os
import unittest
from unittest.mock import patch

import test_selected_stock_native_uncertainty_runtime as component
import test_selected_stock_native_uncertainty_contract as fixture

scope = fixture.scope


class UncertaintyRules(unittest.TestCase):
    report = fixture.ConsumedEffectContract.report

    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('uncertainty rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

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


    def test_terminal_failure_without_public_retry_ledger_keeps_original_hold(self):
        report = self.report()
        self.assertNotIn('uncertain_attempts', report['original_worker']['skill_evidence'])
        component.validate_report(report)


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
