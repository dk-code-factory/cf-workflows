"""Tests that require the real agent-workflow engine."""
from test_preferences_update_stock_engine import *
import os
import unittest
from tests import preferences_update_stock_component as component
import test_preferences_update_stock_engine as _offline

@unittest.skipUnless(os.environ.get('CF_PREFERENCES_UPDATE_STOCK_COMPONENT') == '1'
                     and os.environ.get('CF_PLAN_ENGINE'),
                     'requires separately reviewed exact current-stock UPDATE component')
class StockPreferencesUpdateEngine(unittest.TestCase):
    def test_codex_exact_saved_id_update_readback_and_cold_suite_restore(self):
        component.perform(self)
