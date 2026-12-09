"""Whole-source DATA factoring, without engine or runtime authority."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import runtime_json_scalar_inverse as inverse

ROOT = Path(__file__).resolve().parents[2]


class RuntimeJSONScalarInverse(unittest.TestCase):
    def witness(self):
        body = inverse.MANIFEST.read_bytes()
        self.assertEqual(hashlib.sha256(body).hexdigest(), inverse.MANIFEST_SHA256)
        return json.loads(body)

    def test_whole_current_sources_restore_pinned_originals_and_are_idempotent(self):
        expected = {
            inverse.FILES[0]: '9fd1581cc2f910e46d335b2adc29a156ada9c8872038b846f797b62a5c866717',
            inverse.FILES[1]: '98b2f2a89fa0944697e497085e301b9ee3d3a48185728e95e748c7251944bdff'}
        current = {
            inverse.FILES[0]: '5b325445c547d94c12b8bcdb72e12c5f6c591d001282add91cdf8d8c3d1fe156',
            inverse.FILES[1]: 'ae542d4de672eb8a66cf5e43ac8e6d793a47e5b73b41f3abdb35c89921b077b8'}
        for name, row in self.witness()['files'].items():
            with self.subTest(path=name):
                raw = row['current']['text'].encode()
                checkout = (ROOT / name).read_bytes()
                if name == inverse.FILES[1]:
                    from development_plugin_closure_inverse import restore
                    checkout = restore(checkout)
                self.assertEqual(checkout, row['checkout']['text'].encode())
                self.assertEqual(hashlib.sha256(raw).hexdigest(), current[name])
                self.assertEqual(hashlib.sha256(raw).hexdigest(), row['current']['sha256'])
                restored = inverse.restore(name, raw)
                self.assertEqual(inverse.restore(name, checkout), restored)
                self.assertEqual(restored, row['original']['text'].encode())
                self.assertEqual(hashlib.sha256(restored).hexdigest(), expected[name])
                self.assertEqual(inverse.restore(name, restored), restored)
                if name == inverse.FILES[1]:
                    # The historical closure factor is fixed DATA, not a claim
                    # that a later combined checkout still has this closure.
                    newer, older = json.loads(raw), json.loads(restored)
                    self.assertEqual({k:v for k,v in newer.items() if k != 'files'},
                                     {k:v for k,v in older.items() if k != 'files'})
                    self.assertEqual(set(newer['files']), set(older['files']))
                    self.assertEqual([key for key in newer['files']
                        if newer['files'][key] != older['files'][key]],
                        ['workflows/helpers/prfix/runtime_controls.py'])

    def test_altered_seams_unrelated_statements_and_originals_refuse(self):
        from development_plugin_closure_inverse import restore, CURRENT_FRAGMENT
        current = (ROOT / inverse.FILES[1]).read_bytes()
        original = restore(current)
        self.assertEqual(restore(original), original)
        with self.assertRaises(ValueError):
            inverse.restore(inverse.FILES[1], current)
        for injury in (current + b'\n', current.replace(CURRENT_FRAGMENT, b'', 1),
                       current.replace(CURRENT_FRAGMENT, CURRENT_FRAGMENT * 2, 1),
                       current.replace(CURRENT_FRAGMENT, CURRENT_FRAGMENT.replace(b'f642', b'0000'), 1),
                       bytearray(current), current.decode()):
            with self.subTest(development_closure_injury=type(injury).__name__), self.assertRaises(ValueError):
                restore(injury)
        for name, row in self.witness()['files'].items():
            raw = row['current']['text'].encode()
            changed = [raw + b'\n', raw.replace(row['changes'][0]['new'].encode(), b'', 1),
                       row['original']['text'].encode() + b'\n',
                       row['checkout']['text'].encode() + b'\n',
                       row['checkout']['text'].encode()[:-1]]
            if name.endswith('.py'):
                changed.append(raw.replace(b'MAX_DEPTH = 64', b'MAX_DEPTH = 65', 1))
            else:
                changed.append(raw.replace(b'"schema_version": 1', b'"schema_version": 2', 1))
            for index, value in enumerate(changed):
                with self.subTest(path=name, injury=index), self.assertRaises(ValueError):
                    inverse.restore(name, value)

    def test_unknown_paths_cross_file_bytes_and_nonbytes_refuse(self):
        rows = self.witness()['files']; first, second = inverse.FILES
        raw = rows[first]['current']['text'].encode()
        for name in ('runtime_controls.py', 'workflows/helpers/prfix/runtime_controls.py',
                     '../' + first, './' + first, first + '/', first.upper(), '', Path(first)):
            with self.subTest(path=name), self.assertRaises(ValueError): inverse.restore(name, raw)
        for name, value in ((first, rows[second]['current']['text'].encode()),
                            (second, raw), (first, bytearray(raw)), (first, raw.decode())):
            with self.subTest(path=name, kind=type(value).__name__), self.assertRaises(ValueError):
                inverse.restore(name, value)

    def test_changed_or_stale_witness_refuses_even_original_idempotent_input(self):
        witness = self.witness(); first = inverse.FILES[0]
        values = [witness['files'][first]['original']['text'].encode()]
        values.append(witness['files'][first]['current']['text'].encode())
        stale = copy.deepcopy(witness); stale['current'] = witness['base']
        changed = copy.deepcopy(witness); changed['files'][first]['changes'][0]['old'] = 'foreign'
        wrong = copy.deepcopy(witness); wrong['files']['unknown.py'] = wrong['files'].pop(first)
        with tempfile.TemporaryDirectory(prefix='scalar-inverse-witness-') as directory:
            manifest = Path(directory) / 'witness.json'
            for index, body in enumerate((inverse.MANIFEST.read_bytes() + b'\n',
                    json.dumps(stale).encode(), json.dumps(changed).encode(), json.dumps(wrong).encode(),
                    b'x' * (256 * 1024 + 1))):
                manifest.write_bytes(body)
                with patch.object(inverse, 'MANIFEST', manifest):
                    for raw in values:
                        with self.subTest(injury=index), self.assertRaises(ValueError): inverse.restore(first, raw)

    def test_runtime_component_join_keeps_the_exact_original_reader(self):
        import subprocess
        path = inverse.FILES[0]
        expected = subprocess.check_output(
            ['git', 'show', self.witness()['component'] + ':' + path], cwd=ROOT)
        self.assertEqual(hashlib.sha256(expected).hexdigest(),
            '39d52faa0ac0a9b98396d9ad2f03eef6fd909b7bf7799b626f283884570aeb53')
        current = (ROOT / path).read_bytes()
        self.assertEqual(inverse.restore_component(path, current), expected)
        self.assertEqual(inverse.restore_component(path, expected), expected)
        for changed in (current + b'\n', current[:-1], current.replace(b'MAX_DEPTH = 64', b'MAX_DEPTH = 65', 1)):
            with self.subTest(injury=changed[-20:]), self.assertRaises(ValueError):
                inverse.restore_component(path, changed)
        with self.assertRaises(ValueError):
            inverse.restore_component(inverse.FILES[1], current)
