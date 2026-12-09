"""Exact source composition retains the independently reviewed guard bytes."""
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tests import current_main_aggregate_inverse as inverse


ROOT = Path(__file__).resolve().parents[2]


class SourceComposition(unittest.TestCase):
    def test_each_target_is_the_exact_original_commit_document(self):
        witness = inverse._witness()
        for name, row in witness['files'].items():
            raw = (ROOT / name).read_bytes()
            self.assertTrue(inverse.is_current(name, raw))
            for owner, target in row['targets'].items():
                with self.subTest(name=name, owner=owner):
                    original = subprocess.check_output(
                        ['git', 'show', target['commit'] + ':' + name], cwd=ROOT)
                    self.assertEqual(inverse.restore(owner, name, raw), original)
                    self.assertEqual(inverse.restore(owner, name, original), original)

    def test_unknown_guard_mutations_or_unrelated_bytes_never_compose(self):
        guards = {
            'cf_workflows/installed_selected_state.py':
                (b'dk_pr_fix.verify_installation(package_root)', b'pass'),
            'cf_workflows/workflows/dk-pr-fix/workflows/helpers/action.py':
                (b'operation,saved=saved)', b'operation,saved=None)'),
            'cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix/runtime_controls.py':
                (b'_require(depth <= MAX_DEPTH)', b'_require(depth <= MAX_DEPTH + 1)'),
            'cf_workflows/workflows/dk-pr-fix/closure.json':
                (b'"files"', b'"changed_files"'),
        }
        witness = inverse._witness()
        for name, (before, after) in guards.items():
            raw = (ROOT / name).read_bytes()
            self.assertIn(before, raw)
            for changed in (raw.replace(before, after, 1), raw + b'\npass\n'):
                self.assertFalse(inverse.is_current(name, changed))
                for owner in witness['files'][name]['targets']:
                    with self.subTest(name=name, owner=owner), self.assertRaises(ValueError):
                        inverse.restore(owner, name, changed)

    def test_changed_data_and_unknown_owner_or_path_refuse(self):
        name = next(iter(inverse.FILES))
        raw = (ROOT / name).read_bytes()
        for owner, path in (('foreign', name), ('aggregate', 'foreign.py')):
            with self.assertRaises(ValueError):
                inverse.restore(owner, path, raw)
        witness = json.loads(inverse.MANIFEST.read_bytes())
        witness['files'][name]['current_sha256'] = hashlib.sha256(b'foreign').hexdigest()
        with tempfile.TemporaryDirectory(prefix='source-factor-') as directory:
            changed = Path(directory) / 'witness.json'
            changed.write_text(json.dumps(witness))
            with patch.object(inverse, 'MANIFEST', changed), self.assertRaises(ValueError):
                inverse.restore('aggregate', name, raw)
