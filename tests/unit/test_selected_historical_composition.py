"""Actual retained source guards survive historical inverse composition."""
from pathlib import Path
import unittest

from tests import current_main_aggregate_inverse as inverse

ROOT = Path(__file__).resolve().parents[2]


class HistoricalComposition(unittest.TestCase):
    def test_retained_audit_composition_refuses_changed_guard_and_unrelated_statement(self):
        name = 'cf_workflows/installed_selected_state.py'
        raw = (ROOT / name).read_bytes()
        changed = raw.replace(b'archive=False', b'archive=True', 1)
        self.assertNotEqual(changed, raw)
        for injury in (changed, raw + b'\npass\n'):
            with self.assertRaises(ValueError):
                inverse.restore('component', name, injury)
