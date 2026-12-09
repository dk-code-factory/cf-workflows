"""Tests that require the real agent-workflow engine."""
from test_preferences_update_engine import *
import os
import unittest
from tests import preferences_update_component as component
import test_preferences_update_engine as _offline

class PreferencesUpdateArtifacts(unittest.TestCase):
    def test_actual_E613_artifact_chain_is_required_without_execution(self):
        value, paths, version = component.qualified_inputs()
        self.assertEqual(str(paths['cli']), os.environ['CF_PLAN_ENGINE'])
        self.assertEqual(version['commit'], component.COMMIT)
        self.assertEqual(value['artifacts']['cli']['sha256'], component.sha(paths['cli']))


@unittest.skipUnless(os.environ.get('CF_AGENT_WORKFLOW') and os.environ.get('CF_PLAN_ENGINE'),
                     'requires the original explicit full installed engine opt-in')
class PreferencesUpdateEngine(unittest.TestCase):
    def test_codex_exact_saved_id_update_readback_and_cold_suite_restore(self):
        component.perform(self)
