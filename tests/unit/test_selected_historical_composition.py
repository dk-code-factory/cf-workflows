"""Actual issue admission guards survive historical inverse composition."""
import hashlib
import json
from pathlib import Path
import subprocess
import unittest

from repository_issue_original_inverse import BACKEND, MANIFEST, original, restore_backend
from tests import current_main_aggregate_inverse as inverse


ROOT=Path(__file__).resolve().parents[2]


class HistoricalComposition(unittest.TestCase):
    def test_backend_composition_preserves_main_guards_and_exact_older_targets(self):
        witness = json.loads(MANIFEST.read_bytes())
        for name in sorted(BACKEND):
            with self.subTest(source=name):
                raw = (ROOT / name).read_bytes()
                row = witness['files'][name]
                current = witness['current_backend'][name]
                baseline = subprocess.check_output(
                    ['git', 'show', current['base_commit'] + ':' + name], cwd=ROOT)
                self.assertEqual(restore_backend(name, raw), baseline)
                self.assertEqual(restore_backend(name, baseline), baseline)
                before = subprocess.check_output(
                    ['git', 'show', witness['base'] + ':' + name], cwd=ROOT)
                self.assertEqual(hashlib.sha256(before).hexdigest(), row['before_sha256'])
                after = before
                for change in reversed(row['changes']):
                    older, newer = change['old'].encode(), change['new'].encode()
                    # The issue reconciler follows the older reply reconciler.
                    # Both share this return; the fixed whole-source digest
                    # authenticates the later issue occurrence.
                    occurrences = 2 if name.endswith('/prfix/publication.py') else 1
                    self.assertEqual(after.count(older), occurrences)
                    prefix, _, suffix = after.rpartition(older)
                    after = prefix + newer + suffix
                self.assertEqual(hashlib.sha256(after).hexdigest(), row['after_sha256'])
                self.assertEqual(restore_backend(name, after), before)
                self.assertEqual(restore_backend(name, before), before)
                changed = raw.replace(b'repository_issue', b'repository_other', 1)
                self.assertNotEqual(changed, raw)
                for injury in (changed, raw + b'\npass\n'):
                    with self.assertRaises(ValueError):
                        restore_backend(name, injury)

    def test_admission_composition_refuses_changed_new_guard_and_unrelated_statement(self):
        name='cf_workflows/admission.py'
        raw=(ROOT/name).read_bytes()
        baseline=subprocess.check_output(['git','show','1bc4375eff4e6a95fbe16172f355589fc6a52f6d:'+name],cwd=ROOT)
        self.assertEqual(original(self,name,raw),baseline)
        target=subprocess.check_output(['git','show',
            'f327e8fdb6c91e37f00fa2c43703ab6665d0680a:'+name],cwd=ROOT)
        row=json.loads(MANIFEST.read_bytes())['files'][name]
        old=target
        for change in reversed(row['changes']):
            self.assertEqual(old.count(change['old'].encode()),1)
            old=old.replace(change['old'].encode(),change['new'].encode(),1)
        self.assertEqual(hashlib.sha256(old).hexdigest(),row['after_sha256'])
        restored=original(self,name,old)
        self.assertEqual(restored,target)
        self.assertEqual(hashlib.sha256(restored).hexdigest(),
                         '7f8f4745286dc04a9085106c5c44f5013aa0cb528e043459bb74d228d114d1be')
        changed=raw.replace(b"if key == 'drafting' and isinstance(item, dict):",
                            b"if key == 'drafting':",1)
        self.assertNotEqual(changed,raw)
        for injury in (changed,raw+b'\npass\n'):
            with self.assertRaises(AssertionError):original(self,name,injury)

    def test_retained_audit_composition_refuses_changed_guard_and_unrelated_statement(self):
        name = 'cf_workflows/installed_selected_state.py'
        raw = (ROOT / name).read_bytes()
        changed = raw.replace(b'archive=False', b'archive=True', 1)
        self.assertNotEqual(changed, raw)
        for injury in (changed, raw + b'\npass\n'):
            with self.assertRaises(ValueError):
                inverse.restore('component', name, injury)
