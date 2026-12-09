"""The JSON compatibility repair cannot weaken historical source witnesses."""
import hashlib
import json
from pathlib import Path
import unittest

from json_depth_inverse import CORE_FIXTURE, CORE_ORIGINAL_SHA256, FIXTURE, ORIGINAL_SHA256, restore, restore_core

ROOT = Path(__file__).resolve().parents[2]


class JSONDepthInverse(unittest.TestCase):
    def core_cases(self):
        raw = (ROOT / 'cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix/core.py').read_bytes()
        return raw, json.loads(CORE_FIXTURE.read_bytes())

    def test_reviewed_guard_restores_the_complete_original_source(self):
        original = restore((ROOT / 'cf_workflows/admission.py').read_bytes())
        self.assertEqual(hashlib.sha256(original).hexdigest(), ORIGINAL_SHA256)
        self.assertNotIn(b'def _json_depth(', original)
        self.assertIn(b'return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)', original)

    def test_modified_guard_and_unrelated_source_cannot_recover_history(self):
        raw = (ROOT / 'cf_workflows/admission.py').read_bytes()
        injuries = (
            (b"raw.count('[') + raw.count('{')", b"raw.count('[')"),
            (b'if len(pending) > limit:', b'if len(pending) > limit + 1:'),
            (b'MAX_TEXT = 64 << 10', b'MAX_TEXT = 128 << 10'),
        )
        for before, after in injuries:
            self.assertEqual(raw.count(before), 1)
            with self.subTest(before=before), self.assertRaises(AssertionError):
                restore(raw.replace(before, after))
        with self.assertRaises(AssertionError):
            restore(raw + b'\n# unrelated source change\n')

    def test_each_reviewed_fragment_must_appear_exactly_once(self):
        raw = (ROOT / 'cf_workflows/admission.py').read_bytes()
        witness = json.loads(FIXTURE.read_bytes())
        self.assertEqual(len(witness['changes']), 3)
        for change in witness['changes']:
            fragment = change['new'].encode()
            self.assertEqual(raw.count(fragment), 1)
            for injured in (raw.replace(fragment, b''), raw + fragment):
                with self.subTest(fragment=fragment[:40]), self.assertRaises(AssertionError):
                    restore(injured)

    def test_core_guard_restores_the_complete_frozen_source(self):
        raw, _ = self.core_cases()
        original = restore_core(raw)
        self.assertEqual(hashlib.sha256(original).hexdigest(), CORE_ORIGINAL_SHA256)
        self.assertNotIn(b'def _json_depth(', original)

    def test_core_modified_guard_and_unrelated_source_refuse(self):
        raw, _ = self.core_cases()
        for before, after in (
            (b'raw.count("[") + raw.count("{")', b'raw.count("[")'),
            (b'if len(pending) > limit:', b'if len(pending) > limit + 1:'),
            (b'MAX_JSON = 1 << 20', b'MAX_JSON = 2 << 20'),
        ):
            self.assertEqual(raw.count(before), 1)
            with self.subTest(before=before), self.assertRaises(AssertionError):
                restore_core(raw.replace(before, after))
        with self.assertRaises(AssertionError):
            restore_core(raw + b'\n# unrelated source change\n')

    def test_core_each_reviewed_fragment_must_appear_exactly_once(self):
        raw, witness = self.core_cases()
        self.assertEqual(len(witness['changes']), 3)
        for change in witness['changes']:
            fragment = change['new'].encode()
            self.assertEqual(raw.count(fragment), 1)
            for injured in (raw.replace(fragment, b''), raw + fragment):
                with self.subTest(fragment=fragment[:40]), self.assertRaises(AssertionError):
                    restore_core(injured)
