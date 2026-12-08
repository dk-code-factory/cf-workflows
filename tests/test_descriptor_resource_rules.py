"""Descriptor wrapper grammar and value checks on already acquired bytes.

Actual staging, publication races and authenticated retained-source joins stay
in test_ordinary_descriptor_resources. These codec tests claim no source trust.
"""
import copy
import hashlib
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from cf_workflows import admission, package

sys.path.insert(0, str(Path(__file__).resolve().parents[1] /
                       'cf_workflows/workflows/dk-pr-fix/workflows/helpers'))
from prfix import ordinary_resources as codec


DESCRIPTOR = b'''schema-version: 1
name: unit-plugin
version: 1.0.0
engine-version: 1.0.0
hosts: [codex, claude]
skills:
  - name: unit-skill
    path: skills/unit/SKILL.md
    workflow: workflows/main.yml
    host-dispatcher:
      protocol-version: 1
      entrypoint: workflows/dispatcher.py
      dependencies: [workflows/dependency.py]
resources:
  - workflows/main.yml
'''


def wrapper_values():
    """Supply one complete literal inner inventory without compiling/staging it."""
    capsule = {'base_manifest': 'a' * 64, 'input_identity': {'request': 'already-acquired'},
               'provenance': {'source': 'already-validated'}, 'key': 'b' * 64}
    base = {'plugin.yaml': (0o644, DESCRIPTOR),
            'workflows/main.yml': (0o644, b'name: unit-workflow\n'),
            codec.CAPSULE: (0o644, admission.canonical(capsule))}
    hashes = {name: hashlib.sha256(raw).hexdigest() for name, (_, raw) in base.items()}
    base['closure.json'] = (0o644, admission.canonical({'version': 1, 'files': hashes}))
    records = {name: {'mode': mode, 'sha256': hashlib.sha256(raw).hexdigest()}
               for name, (mode, raw) in base.items()}
    value = {'version': 1, 'kind': codec.KIND, 'execution_authority': 'none',
             'capsule_key': capsule['key'], **{key: capsule[key] for key in
                 ('base_manifest', 'input_identity', 'provenance')}, 'files': records}
    value['key'] = admission.digest(value)
    files = {**base, codec.PATH: (0o644, admission.canonical(value)),
             **{archived: base[name] for name, archived in codec.ORIGINALS.items()}}
    resources = sorted(set(files) - {'plugin.yaml'})
    files['plugin.yaml'] = (0o644, codec.descriptor(DESCRIPTOR, resources))
    closure = {'version': 1, 'files': {name: hashlib.sha256(raw).hexdigest()
                                    for name, (_, raw) in files.items() if name != 'closure.json'}}
    files['closure.json'] = (0o644, admission.canonical(closure))
    return base, files


class DescriptorResourceRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('descriptor rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)

    def test_absent_wrapper_returns_the_identical_inventory(self):
        base, _ = wrapper_values()
        self.assertIs(codec.unwrap(base), base)
        empty = {}; self.assertIs(codec.unwrap(empty), empty)

    def test_authored_and_generated_indentation_preserve_every_original_binding(self):
        paths = ['.ordinary-input-originals/closure.json', 'native-controls.json']
        for indent in (b'  ', b'    '):
            prefix, resources = DESCRIPTOR.split(b'resources:\n')
            raw = prefix + b'resources:\n' + resources.replace(b'  - ', indent + b'- ')
            result = codec.descriptor(raw, paths)
            before = package.parse_descriptor(raw); after = package.parse_descriptor(result)
            self.assertEqual(after['skills'], before['skills'])
            self.assertIn('host-dispatcher', after['skills'][0])
            self.assertEqual({k: v for k, v in before.items() if k != 'resources'},
                             {k: v for k, v in after.items() if k != 'resources'})
            self.assertEqual(after['resources'], before['resources'] + paths)
            self.assertEqual(result[:len(raw)], raw)
        # A later top-level block must stay after the inserted resources.
        raw = DESCRIPTOR + b'# original comment\nextra: literal\n'
        self.assertTrue(codec.descriptor(raw, ['native-controls.json']).endswith(b'extra: literal\n'))

    def test_descriptor_grammar_refuses_unsupported_or_escaping_inputs(self):
        raw = DESCRIPTOR
        self.assertEqual(codec.descriptor(raw, []), raw)
        self.assertIn(('a' * 4096).encode(), codec.descriptor(raw, ['a' * 4096]))
        # Exact input/output bound accepts unchanged bytes, then refuses growth.
        bounded = b'#' + b'x' * ((1 << 20) - len(raw) - 2) + b'\n' + raw
        self.assertEqual(len(bounded), 1 << 20)
        self.assertEqual(codec.descriptor(bounded, []), bounded)
        for oversized, paths in ((bounded + b'\n', []), (bounded, ['native-controls.json'])):
            with self.assertRaises(ValueError): codec.descriptor(oversized, paths)
        for original in (raw.rstrip(b'\n'), raw.replace(b'resources:\n', b'resources: []\n'),
                         raw + b'resources:\n  - other\n', raw.replace(b'  - workflows/main.yml', b'   - other'),
                         raw + b'    - mixed-indent\n', raw.replace(b'  - workflows/main.yml\n', b'')):
            with self.subTest(original=original), self.assertRaises(ValueError):
                codec.descriptor(original, ['native-controls.json'])
        for paths in (['../outside'], ['/outside'], ['${{ unsafe }}'], ['a\\b'],
                      ['a', 'a'], ['z', 'a'], ('a',), ['a' * 4097]):
            with self.subTest(paths=paths), self.assertRaises(ValueError): codec.descriptor(raw, paths)

    def test_missing_extra_foreign_mutated_or_rehashed_wrapper_refuses(self):
        base, files = wrapper_values()
        self.assertEqual(codec.unwrap(files), base)
        for injury in ('manifest-missing', 'original-plugin-missing', 'original-closure-missing', 'extra-original',
                       'foreign-file', 'mutated-source', 'mode', 'descriptor', 'closure', 'foreign-key', 'authority',
                       'capsule-key', 'self-rehashed-foreign-files', 'nested-wrapper'):
            changed = copy.deepcopy(files)
            if injury == 'manifest-missing': changed.pop(codec.PATH)
            elif injury == 'original-plugin-missing': changed.pop(codec.ORIGINALS['plugin.yaml'])
            elif injury == 'original-closure-missing': changed.pop(codec.ORIGINALS['closure.json'])
            elif injury == 'extra-original': changed[codec.PREFIX + 'foreign'] = (0o644, b'foreign')
            elif injury == 'foreign-file': changed['foreign'] = (0o644, b'foreign')
            elif injury == 'mutated-source': changed['workflows/main.yml'] = (0o644, b'foreign')
            elif injury == 'mode': changed[codec.PATH] = (0o600, changed[codec.PATH][1])
            elif injury == 'descriptor': changed['plugin.yaml'] = (0o644, changed['plugin.yaml'][1] + b'  - foreign\n')
            elif injury == 'closure': changed['closure.json'] = (0o644, b'{}')
            else:
                value = json.loads(changed[codec.PATH][1])
                if injury == 'foreign-key': value['extra'] = True
                elif injury == 'authority': value['execution_authority'] = 'execute'
                elif injury == 'capsule-key': value['capsule_key'] = '0' * 64
                elif injury == 'nested-wrapper': value['files'][codec.PATH] = {'mode': 0o644, 'sha256': '0' * 64}
                else: value['files']['foreign'] = {'mode': 0o644, 'sha256': '0' * 64}
                value['key'] = admission.digest({k: v for k, v in value.items() if k != 'key'})
                changed[codec.PATH] = (0o644, admission.canonical(value))
            with self.subTest(injury=injury), self.assertRaises((ValueError, KeyError)):
                codec.unwrap(changed)

    def test_wrapper_schema_digest_and_original_capsule_binding_are_closed(self):
        base, files = wrapper_values()
        self.assertEqual(codec.unwrap(files), base)
        for field, value in (('version', True), ('version', 2), ('kind', 'foreign'),
                             ('base_manifest', '0' * 64), ('input_identity', {}),
                             ('provenance', {}), ('key', '0' * 64)):
            changed = copy.deepcopy(files); manifest = json.loads(changed[codec.PATH][1])
            manifest[field] = value
            if field != 'key':
                manifest['key'] = admission.digest({k: v for k, v in manifest.items() if k != 'key'})
            changed[codec.PATH] = (0o644, admission.canonical(manifest))
            with self.subTest(field=field, value=value), self.assertRaises(ValueError): codec.unwrap(changed)
