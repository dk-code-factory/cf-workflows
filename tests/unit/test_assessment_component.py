"""One internal assessment leaf; full fixture/recovery coverage stays separate.

The real CLI case is opt-in. Its synthetic native boundary does not qualify an
installed host, provider, or production semantic acceptance receipt.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cf_workflows import semantic, validator_binding
from scripts.check_package_build import TOOLCHAIN_COMMIT
from test_admission import Fixture
from test_plan_admission_engine_runtime import SOURCE_FINGERPRINT, request
from test_validator_binding_runtime import ACCEPTED, FakeEngine, policy_receipt, succeeded

CASE = 'assessment-validator-leaf'


def stage_leaf(root, inputs):
    """Keep one positive fixture in a disposable copy, never the shipped suite."""
    shutil.copytree(validator_binding.INSTALL, root,
                    ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    shutil.rmtree(root / 'fixtures')
    (root / 'fixtures').mkdir()
    descriptor = root / 'plugin.yaml'
    document = yaml.safe_load(descriptor.read_text())
    skill = root / 'skills' / CASE / 'SKILL.md'
    skill.parent.mkdir()
    skill.write_text('---\nname: ' + CASE + '\ndescription: Internal leaf fixture only.\n---\n'
                     'Exercise the internal static assessment validator.\n')
    document['skills'] = [{'name': CASE, 'path': str(skill.relative_to(root)),
                           'workflow': validator_binding.VALIDATION}]
    descriptor.write_text(yaml.safe_dump(document, sort_keys=False))
    grant = {'mode': 'read-only', 'provider': 'claude-sdk',
             'profile': 'fixture-local-claude-read-only-v1', 'native-tools': []}
    case = {'name': CASE, 'skill': CASE, 'runtime': 'claude-sdk',
            'native-policy-profile': grant['profile'], 'inputs': inputs,
            'operations': [{'uses': 'agent/run', 'call': 1,
                'result': {'text': json.dumps(ACCEPTED), 'provider': 'claude-sdk'},
                'task-policy': {'grant': grant, 'agent': 'current', 'invocation-id': 'current',
                                'session': 'current', 'formatting-tool': True}}],
            'expect': {'state': 'succeeded', 'invocation-count': 1, 'sessions': 1}}
    (root / 'fixtures' / 'assessment-leaf.yaml').write_text(json.dumps(
        {'schema-version': 1, 'cases': [case]}))
    return root


def source_bytes():
    return {str(path.relative_to(validator_binding.INSTALL)): path.read_bytes()
            for path in validator_binding.INSTALL.rglob('*')
            if path.is_file() and '__pycache__' not in path.parts}


class AssessmentFixtureSelection(Fixture):
    def test_only_one_case_is_staged_without_changing_shipped_fixtures(self):
        original = source_bytes()
        shipped = [path for path in original if path.startswith('fixtures/')]
        self.assertTrue(shipped)
        root = stage_leaf(self.base / 'selected leaf', {'prompt': 'fixture input', 'input': {}})
        paths = sorted((root / 'fixtures').rglob('*'))
        self.assertEqual([path.relative_to(root).as_posix() for path in paths],
                         ['fixtures/assessment-leaf.yaml'])
        [case] = yaml.safe_load(paths[0].read_text())['cases']
        self.assertEqual((case['name'], case['skill']), (CASE, CASE))
        descriptor = yaml.safe_load((root / 'plugin.yaml').read_text())
        self.assertEqual(descriptor['skills'], [{'name': case['skill'],
            'path': 'skills/' + CASE + '/SKILL.md', 'workflow': validator_binding.VALIDATION}])
        original_descriptor = yaml.safe_load(original['plugin.yaml'])
        self.assertEqual(descriptor['resources'], original_descriptor['resources'])
        self.assertIn(validator_binding.VALIDATION, descriptor['resources'])
        self.assertEqual(case['expect'],
                         {'state': 'succeeded', 'invocation-count': 1, 'sessions': 1})
        self.assertEqual(len(case['operations']), 1)
        self.assertNotIn('controls', case)
        self.assertEqual(source_bytes(), original)




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
