"""Exact source composition retains the independently reviewed guard bytes."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests import current_main_aggregate_inverse as inverse


ROOT = Path(__file__).resolve().parents[2]

# Digests authenticated against the named original Git documents; ordinary
# checkouts need not retain obsolete PR objects to validate those exact bytes.
PINNED_DOCUMENTS = {
    ('aggregate', 'cf_workflows/installed_selected_state.py'):
        '5b3a1fb825998f86e98267fd8da3852ec21d1ff60d2ac04effa25ca410890911',
    ('component', 'cf_workflows/installed_selected_state.py'):
        '2d2dd0958488be08698172000d5829602d7cdec3d9373d3c673af57f64e8507e',
    ('aggregate', 'cf_workflows/workflows/dk-pr-fix/workflows/helpers/action.py'):
        '2652fcaafbc32d0f171736a0567c0235f6f6e46656a9de036af60e5f03bae43f',
    ('aggregate', 'cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix/runtime_controls.py'):
        '5b325445c547d94c12b8bcdb72e12c5f6c591d001282add91cdf8d8c3d1fe156',
    ('component', 'cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix/runtime_controls.py'):
        '39d52faa0ac0a9b98396d9ad2f03eef6fd909b7bf7799b626f283884570aeb53',
    ('aggregate', 'cf_workflows/workflows/dk-pr-fix/closure.json'):
        'ae542d4de672eb8a66cf5e43ac8e6d793a47e5b73b41f3abdb35c89921b077b8',
    ('component', 'cf_workflows/installed_workflows.py'):
        '45772e5d7a9c60e4ebe6357f4c38c4afdffedd880365d99de4026ff613729641',
}


class SourceComposition(unittest.TestCase):
    def test_each_target_is_the_exact_original_commit_document(self):
        witness = inverse._witness()
        for name, row in witness['files'].items():
            raw = (ROOT / name).read_bytes()
            if name.endswith('/closure.json'):
                self.assertFalse(inverse.is_current(name, raw))
                with self.assertRaises(ValueError):
                    inverse.restore('aggregate', name, raw)
                from development_plugin_closure_inverse import restore
                raw = restore(raw)
            self.assertTrue(inverse.is_current(name, raw))
            for owner, target in row['targets'].items():
                with self.subTest(name=name, owner=owner):
                    original = target['text'].encode()
                    self.assertEqual(hashlib.sha256(original).hexdigest(), PINNED_DOCUMENTS[owner, name])
                    self.assertEqual(target['sha256'], PINNED_DOCUMENTS[owner, name])
                    self.assertEqual(inverse.restore(owner, name, raw), original)
                    self.assertEqual(inverse.restore(owner, name, original), original)

    def test_unknown_guard_mutations_or_unrelated_bytes_never_compose(self):
        guards = {
            'cf_workflows/installed_workflows.py':
                (b'from . import installed_current_selected_workflow', b'pass'),
            'cf_workflows/installed_selected_state.py':
                (b'dk_pr_fix.verify_installation(package_root)', b'pass'),
            'cf_workflows/workflows/dk-pr-fix/workflows/helpers/action.py':
                (b'operation,saved=saved)', b'operation,saved=None)'),
            'cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix/runtime_controls.py':
                (b'len(escaped_strings) < 1024', b'len(escaped_strings) < 2048'),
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
