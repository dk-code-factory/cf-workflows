"""Historical revised proof bytes remain bound through their exact pure-factor inverse."""
import hashlib
import json
from pathlib import Path
import unittest

from tests.selected_revised_rules_inverse import restore

ROOT = Path(__file__).parents[1]


class RevisedRulesInverse(unittest.TestCase):
    def test_exact_factorization_restores_the_pinned_historical_source_bytes(self):
        historical = json.loads((ROOT / 'tests/fixtures/selected_current_inputs/inverses.json').read_bytes())
        path = 'cf_workflows/selected_semantic_revised.py'
        self.assertEqual(hashlib.sha256(restore((ROOT / path).read_bytes())).hexdigest(),
                         historical['whole_sources'][path])

    def test_changed_comparison_call_order_and_unrelated_bytes_refuse(self):
        raw = (ROOT / 'cf_workflows/selected_semantic_revised.py').read_bytes()
        guard = b"session['purpose']=='validation'"
        self.assertEqual(raw.count(guard), 2)
        first = b'    _check_plan_record(plan,q1,record)\n'
        second = b"    _require(plan['ledger']==str(original._ledger(transport)[1]),'revised original plan differs from Q1 compiler/source')\n"
        pair = first + second
        self.assertEqual(raw.count(pair), 1)
        for injured in (raw.replace(guard, b'False', 1), raw.replace(pair, second + first),
                        raw + b'\nUNRELATED_SOURCE_STATEMENT = None\n',
                        raw.replace(b'_SEAL = object()', b'_SEAL = None')):
            with self.subTest(injury=injured[:30]), self.assertRaises(AssertionError):
                restore(injured)

    def test_original_ledger_factors_restore_pinned_historical_source_bytes(self):
        historical = json.loads((ROOT / 'tests/fixtures/selected_current_inputs/inverses.json').read_bytes())
        path = 'cf_workflows/selected_semantic_ledger.py'
        raw = (ROOT / path).read_bytes()
        self.assertEqual(hashlib.sha256(restore(raw, 'selected_semantic_ledger')).hexdigest(),
                         historical['whole_sources'][path])

    def test_changed_ledger_comparison_order_and_unrelated_bytes_refuse(self):
        raw = (ROOT / 'cf_workflows/selected_semantic_ledger.py').read_bytes()
        guard = b"type(slot['run_id']) is str and bool(slot['run_id'])"
        self.assertEqual(raw.count(guard), 1)
        first = b'        _check_slot_run(slot,plan)\n'
        second = b'        receipt = transport._receipt(slot)\n'
        pair = first + second
        self.assertEqual(raw.count(pair), 1)
        for injured in (raw.replace(guard, b'True', 1), raw.replace(pair, second + first),
                        raw + b'\nUNRELATED_SOURCE_STATEMENT = None\n',
                        raw.replace(b'_SEAL = object()', b'_SEAL = None')):
            with self.subTest(injury=injured[:30]), self.assertRaises(AssertionError):
                restore(injured, 'selected_semantic_ledger')
