"""Internal staged controls only; no semantic acceptance or native eligibility."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'cf_workflows/workflows/dk-pr-fix/workflows/helpers')]
from prfix import prepare


class NativeControlProjection(unittest.TestCase):
    def test_original_selection_preserves_closed_agent_and_identity_inputs(self):
        # This targets the actual original parser, not an absent new stage API.
        call = {'task': 'review', 'instructions': 'Check the original scope',
                'required': False, 'options': {},
                'agent': {'model': 'requested-model', 'reasoning_effort': 'low'}}
        self.assertEqual(prepare._selection(call), call)
        for agent in ({}, {'model': 'requested-model'}, {'reasoning_effort': 'high'}):
            selected = {'task': 'review', 'agent': agent}
            self.assertEqual(prepare._selection(selected), selected)
        self.assertEqual(prepare._selection('review'), {'task': 'review'})
