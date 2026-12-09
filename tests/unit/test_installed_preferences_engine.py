"""Own public preferences result with the exact recorded engine on both hosts.

The installed dispatcher, selected roles, controller, result receipts, CAS and
suite recovery are real. Only the local SDK protocol/provider is scripted.
These component checks grant no live-provider or released-host qualification.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import time
import unittest

from cf_workflows import acceptance, admission, recovery
from tests import test_installed_configuration_engine_runtime as changes
from tests.test_installed_dispatch_engine_runtime import snapshot


TEXT = 'Use pytest fixtures for shared test setup.'
INCLUDE = [{'type': 'directory', 'path': 'tests'}]
EXCLUDE = [{'type': 'directory', 'path': 'tests/generated'}]


def preferences_bridge():
    # Retain the existing SDK handshake and strict role/policy checks. Change
    # only the original entry and its exact typed proposal/assessment subject.
    replacements = {
        "task.skill !== 'cf-workflows:dk-config'": "task.skill !== 'cf-workflows:dk-preferences'",
        "operations.push({op:'set_permission',scope:'repo',action:'push',value:task.instructions === 'SAVE_SETTINGS'});\n"
        "    operations.push({op:'set_prompt',scope:'repo',record:{id:'focused',slot:'additional',text:'Keep changes focused.'}});":
        "operations.push({op:'set_preference',scope:'repo',record:{text:" + json.dumps(TEXT) +
        ",include:" + json.dumps(INCLUDE) + ",exclude:" + json.dumps(EXCLUDE) + "}});",
        "task.input.custom.prompts[0].text !== 'Keep changes focused.'":
        "task.input.custom.prompts[0].text !== " + json.dumps(TEXT) +
        " || JSON.stringify(task.input.custom.prompts[0].scope.applies_to) !== '[\"review\"]'",
    }
    result = changes.CONFIGURATION_BRIDGE
    for original, revised in replacements.items():
        if result.count(original) != 1:
            raise AssertionError('preferences bridge base changed: ' + original)
        result = result.replace(original, revised)
    return result


PREFERENCES_BRIDGE = preferences_bridge()


class PreferencesBridgeOracle(unittest.TestCase):
    bridge = PREFERENCES_BRIDGE
    invoke = changes.ConfigurationBridgeOracle.invoke

    @staticmethod
    def task():
        return {**changes.ConfigurationBridgeOracle.task(), 'skill': 'cf-workflows:dk-preferences'}

    def test_own_entry_emits_only_the_original_typed_preference(self):
        task = self.task()
        process, frames, records = self.invoke(task)
        self.assertEqual(process.returncode, 0, process.stderr)
        operations = [json.loads(item) for item in frames[-1]['outputs']['structured']['operations']]
        self.assertEqual(operations, [
            {'op': 'add_scope', 'scope': 'repo', 'selector': {
                'kind': 'repository', 'id': 'github.com/fixture/repository'}},
            {'op': 'set_preference', 'scope': 'repo', 'record': {
                'text': TEXT, 'include': INCLUDE, 'exclude': EXCLUDE}}])
        self.assertEqual(records, [{'kind': 'configuration', 'task': task}])

    def test_sibling_entry_or_other_assessment_subject_is_refused(self):
        process, frames, records = self.invoke(changes.ConfigurationBridgeOracle.task())
        self.assertEqual(process.returncode, 72, process.stderr)
        self.assertEqual(records, [])
        self.assertFalse(any(frame['type'] == 'result' for frame in frames))
        task = {'schema_version': 1, 'kind': 'configuration_assessment',
            'evidence_id': 'cfg_' + 'a' * 64, 'input': {'custom': {'prompts': [{
                'text': TEXT, 'scope': {'applies_to': ['review']}}]}}}
        required = ['verdict', 'summary', 'conflicts', 'uncertainties', 'resolved']
        process, frames, records = self.invoke(task, required=required)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(records, [{'kind': 'validation', 'task': task}])
        for altered in ({'text': 'foreign'}, {'scope': {'applies_to': ['implementation']}}):
            changed = copy.deepcopy(task)
            changed['input']['custom']['prompts'][0].update(altered)
            process, frames, records = self.invoke(changed, required=required)
            self.assertEqual(process.returncode, 72, process.stderr)
            self.assertEqual(records, [])




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
