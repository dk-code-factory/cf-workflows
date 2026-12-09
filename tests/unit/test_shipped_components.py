"""Individual shipped fixture cases with scripted ports, not live provider proof.

Only four public skills have positive helper/native cases. The other 25 have
admission-only cases; the internal assessment leaf does not fill those gaps.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cf_workflows import dk_pr_fix
from scripts.check_package_build import TOOLCHAIN_COMMIT
from test_plan_admission_engine_runtime import SOURCE_FINGERPRINT

FIXTURE = 'fixtures/smoke.yaml'


def select_case(descriptor, fixtures, name):
    """Refuse unknown/ambiguous IDs and bindings before creating a scratch copy."""
    cases = [case for case in fixtures['cases'] if case['name'] == name]
    if len(cases) != 1:
        raise ValueError('expected exactly one shipped case: ' + name)
    case = cases[0]
    bindings = [skill for skill in descriptor['skills'] if skill['name'] == case['skill']]
    if len(bindings) != 1:
        raise ValueError('expected exactly one public binding: ' + case['skill'])
    return bindings[0], case


def stage_case(root, name, source=dk_pr_fix.INSTALL):
    descriptor = yaml.safe_load((source / 'plugin.yaml').read_text())
    fixtures = yaml.safe_load((source / FIXTURE).read_text())
    binding, case = select_case(descriptor, fixtures, name)
    shutil.copytree(source, root, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    shutil.rmtree(root / 'fixtures')
    (root / 'fixtures').mkdir()
    descriptor['skills'] = [binding]
    fixtures['cases'] = [case]
    (root / 'plugin.yaml').write_text(yaml.safe_dump(descriptor, sort_keys=False))
    (root / FIXTURE).write_text(yaml.safe_dump(fixtures, sort_keys=False))
    # Pruning changes descriptor and fixture hashes; this is a new scratch closure.
    dk_pr_fix.write_closure(root)
    dk_pr_fix.verify_installation(root)
    return case


class ShippedSelection(unittest.TestCase):
    def test_every_selection_keeps_exact_case_binding_resources_and_source(self):
        from test_shipped_components_runtime import ShippedCases
        source = dk_pr_fix.INSTALL
        original = dk_pr_fix.closure_digests(source)
        descriptor = yaml.safe_load((source / 'plugin.yaml').read_text())
        fixtures = yaml.safe_load((source / FIXTURE).read_text())
        self.assertEqual((len(fixtures['cases']), len(descriptor['skills'])), (41, 29))
        self.assertEqual(set(unittest.defaultTestLoader.getTestCaseNames(ShippedCases)),
                         {'test_' + case['name'].replace('-', '_') for case in fixtures['cases']})
        self.assertEqual([case['expect']['invocation-count'] for case in fixtures['cases']].count(0), 32)
        self.assertEqual(sum(case['expect'].get('state') == 'needs_attention'
                             for case in fixtures['cases']), 3)
        positives = [case for case in fixtures['cases'] if case['expect'].get('state') == 'succeeded']
        self.assertEqual({case['skill'] for case in positives},
                         {'dk-pr-approvers', 'dk-config', 'dk-preferences', 'dk-repo-onboard'})
        self.assertEqual([case['expect']['invocation-count'] for case in positives], [3, 3, 1, 1, 1, 1])
        closure_before = (source / dk_pr_fix.CLOSURE).read_bytes()
        with tempfile.TemporaryDirectory(prefix='cf-shipped-selection-') as temporary:
            for number, original_case in enumerate(fixtures['cases']):
                with self.subTest(case=original_case['name']):
                    root = Path(temporary) / str(number)
                    selected = stage_case(root, original_case['name'])
                    self.assertEqual(selected, original_case)
                    scratch = yaml.safe_load((root / 'plugin.yaml').read_text())
                    binding, _ = select_case(descriptor, fixtures, original_case['name'])
                    self.assertEqual(scratch, {**descriptor, 'skills': [binding]})
                    self.assertEqual(yaml.safe_load((root / FIXTURE).read_text()),
                                     {**fixtures, 'cases': [original_case]})
                    self.assertEqual(sorted(path.relative_to(root).as_posix()
                                            for path in (root / 'fixtures').rglob('*')), [FIXTURE])
                    # Everything except these two deliberate edits retains original bytes.
                    observed = dk_pr_fix.closure_digests(root)
                    self.assertEqual(set(observed), set(original))
                    self.assertEqual({key: value for key, value in observed.items()
                                      if key not in ('plugin.yaml', FIXTURE)},
                                     {key: value for key, value in original.items()
                                      if key not in ('plugin.yaml', FIXTURE)})
                    self.assertNotEqual((root / dk_pr_fix.CLOSURE).read_bytes(), closure_before)
                    self.assertEqual(json.loads((root / dk_pr_fix.CLOSURE).read_text())['files'], observed)
        self.assertEqual(dk_pr_fix.closure_digests(source), original)
        self.assertEqual((source / dk_pr_fix.CLOSURE).read_bytes(), closure_before)

    def test_unknown_case_refuses_before_creating_the_staged_copy(self):
        with tempfile.TemporaryDirectory(prefix='cf-shipped-unknown-') as temporary:
            root = Path(temporary) / 'must-not-exist'
            with self.assertRaises(ValueError):
                stage_case(root, 'absent-case')
            self.assertFalse(root.exists())




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
