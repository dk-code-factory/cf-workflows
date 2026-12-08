"""Original review-family native components; offline provider/GitHub boundaries.

Each entry retains its own observable native/claim result. These fixtures reuse
only the previously closed authenticated 1f3 controller; no runtime is implicit.
"""
from collections import Counter
from contextlib import closing
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import time
import unittest

from cf_workflows import admission, dk_pr_fix, installed_recovery, installed_review, installed_workflow_state, recovery
from tests import test_installed_description_engine_runtime as description
from tests import test_installed_main_engine_runtime as main
from tests.test_installed_dispatch_engine_runtime import snapshot

ENTRIES = {'dk-pr-review': {'native_turns': 4, 'tasks': ['read-feedback', {'stage': 'reviews'}]},
    'dk-code-simplify': {'native_turns': 2, 'tasks': [{'stage': 'reviews', 'reviewers': ['simplify']}]},
    'dk-pr-reviewers-run': {'native_turns': 3, 'tasks': [{'stage': 'reviews'}],
                          'options': {'reviewers': ['review', 'review']}}}
FIXTURE = Path(__file__).resolve().parents[1] / 'fixtures/review/manifest.json'


class ReviewFixtureIdentity(unittest.TestCase):
    def test_closed_original_pr_and_independent_verifier_counts_are_per_entry(self):
        manifest = json.loads(FIXTURE.read_bytes())
        self.assertEqual(manifest['engine_commit'], description.COMMIT)
        self.assertEqual(manifest['engine_source_fingerprint'], description.FINGERPRINT)
        self.assertEqual(manifest['entries'], ENTRIES)
        self.assertEqual(manifest['description_manifest_sha256'],
                         hashlib.sha256(description.FIXTURE.read_bytes()).hexdigest())
        self.assertEqual(set(ENTRIES), set(installed_review.WORKFLOWS))
        self.assertEqual({entry: value['native_turns'] for entry, value in ENTRIES.items()},
                         {'dk-pr-review': 4, 'dk-code-simplify': 2, 'dk-pr-reviewers-run': 3})
        self.assertEqual(manifest['original_root_seconds'], 120)
        self.assertEqual(manifest['controller_setup_seconds'], 30)
        self.assertEqual(manifest['completed_only_observation_seconds'], 30)





def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
