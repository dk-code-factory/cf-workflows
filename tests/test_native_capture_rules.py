"""Capture association rules on complete literal source and mounted byte maps.

Actual staged capture, symlink handling and missing retained files stay in the
integration suite. Both original v2 and source-contract validators run here.
"""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import call, patch

from tests.test_native_contract_rules import source_values, close_files
from prfix import native_controls as controls, native_control_contract as contract


def capture_values(helper_paths=None):
    files, task, projection = source_values()
    manifest = controls._json(files[controls.MANIFEST][1])
    source = {name: files[controls.ORIGINALS + name] if name in ('closure.json', 'workflows/native.yml')
              else files[name] for name in manifest['source_files']}
    helper = {'jobs': {'action': {'container': {'files': ['helpers/', 'agents/', 'native.yml']
        if helper_paths is None else helper_paths}}}}
    source['workflows/helper.yml'] = (0o644, contract.canonical(helper))
    source['workflows/helpers/unit.py'] = (0o755, b'#!/usr/bin/python3\n# Captured helper source.\n')
    graph = controls._json(source['skill-graph.json'][1])
    graph['workflows/helper.yml'] = {'sha256': hashlib.sha256(source['workflows/helper.yml'][1]).hexdigest(),
                                   'document': helper}
    source['skill-graph.json'] = (0o644, contract.canonical(graph))
    close_files(source)
    manifest['source_files'] = controls.records(source)
    manifest['source_closure_sha256'] = hashlib.sha256(source['closure.json'][1]).hexdigest()
    raw = contract.build(manifest, graph['workflows/native.yml']['document'], source['workflows/native.yml'][1])
    manifest['controlled_contract']['sha256'] = hashlib.sha256(raw).hexdigest()
    manifest['assets'][contract.PATH]['sha256'] = hashlib.sha256(raw).hexdigest()
    manifest['key'] = contract.digest({k: v for k, v in manifest.items() if k != 'key'})
    files = {**source, controls.ORIGINALS + 'closure.json': source['closure.json'],
        controls.ORIGINALS + 'workflows/native.yml': source['workflows/native.yml'],
        contract.PATH: (0o644, raw), controls.MANIFEST: (0o644, contract.canonical(manifest))}
    close_files(files)
    task['native_control'] = controls._project_task(task, task['agent'], manifest)
    projection['manifest'] = manifest['key']
    projection['original_call']['task_input']['task'] = copy.deepcopy(task)
    projection['original_assignment_sha256'] = contract.digest(projection['original_call']['task_input'])
    projection['delivery_call'] = copy.deepcopy(projection['original_call'])
    # These are explicit mounted observations, not a filesystem copy operation.
    mounted = {'native.yml': (0o444, source['workflows/native.yml'][1]),
               'helpers/unit.py': (0o555, source['workflows/helpers/unit.py'][1]),
               'helpers/prfix/native_control_contract.json': (0o444, raw)}
    mounted.update({'agents/' + role + '.yaml': (0o444, source['workflows/agents/' + role + '.yaml'][1])
                    for role in controls.ROLES})
    return files, mounted, task, projection


class NativeCaptureRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('native capture rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        self.files, self.mounted, self.task, self.projection = capture_values()

    def test_source_capture_injuries_never_relax_original_or_mounted_checks(self):
        checked = contract._parse_capture_files(self.files, self.mounted, self.task, self.projection)
        self.assertEqual(checked['execution_authority'], 'none')
        self.assertEqual(checked['kind'], 'cf-native-controlled-capture-source-v1')
        self.assertEqual(checked['manifest'], self.task['native_control']['manifest'])
        self.assertEqual(checked['capture_files'], controls.records(self.mounted))
        self.assertEqual(checked['capture_files']['helpers/unit.py']['mode'], 0o555)
        self.assertNotIn('native-controls.json', checked['capture_files'])
        for injury in ('native', 'mode', 'missing', 'extra', 'original-mode', 'original-missing', 'manifest-missing'):
            files, mounted = copy.deepcopy(self.files), copy.deepcopy(self.mounted)
            if injury == 'native': mounted['native.yml'] = (0o444, mounted['native.yml'][1] + b'\n')
            elif injury == 'mode': mounted['native.yml'] = (0o644, mounted['native.yml'][1])
            elif injury == 'missing': mounted.pop('native.yml')
            elif injury == 'extra': mounted['foreign'] = (0o444, b'foreign')
            elif injury == 'original-mode':
                name = controls.ORIGINALS + 'workflows/native.yml'; files[name] = (0o444, files[name][1])
            elif injury == 'original-missing': files.pop(controls.ORIGINALS + 'workflows/native.yml')
            else: files.pop(controls.MANIFEST)
            with self.subTest(injury=injury), self.assertRaises(ValueError):
                contract._parse_capture_files(files, mounted, self.task, self.projection)

    def test_capture_declaration_is_exact_and_cannot_omit_or_add_layout_paths(self):
        self.assertEqual(contract._parse_capture_files(self.files, self.mounted, self.task, self.projection)['component'],
                         self.projection['prospective_component'])
        for paths in ([], ['helpers/', 'agents/'], ['helpers/', 'agents/', 'native.yml', 'foreign/'],
                      ['agents/', 'helpers/', 'native.yml']):
            files, mounted, task, projection = capture_values(paths)
            # The full source is internally valid; only this consumer's mounted
            # capture declaration differs from the fixed read-only helper layout.
            self.assertEqual(controls._validate_v2(files)['key'], task['native_control']['manifest'])
            with self.subTest(paths=paths), self.assertRaisesRegex(ValueError, 'capture declaration'):
                contract._parse_capture_files(files, mounted, task, projection)

    def test_parse_capture_observes_source_twice_and_refuses_a_changed_final_read(self):
        source, actions = Path('/unit/full-source'), Path('/unit/actions')
        with patch.object(controls, '_files', side_effect=[self.files, self.mounted, copy.deepcopy(self.files)]) as reader:
            checked = contract.parse_capture(source, actions, self.task, self.projection)
        self.assertEqual(reader.call_args_list, [call(source), call(actions), call(source)])
        self.assertEqual(checked['capture_files'], controls.records(self.mounted))
        changed = copy.deepcopy(self.files); changed['workflows/native.yml'] = (0o644, b'changed after association')
        with patch.object(controls, '_files', side_effect=[self.files, self.mounted, changed]) as reader:
            with self.assertRaisesRegex(ValueError, 'source changed during capture association'):
                contract.parse_capture(source, actions, self.task, self.projection)
        self.assertEqual(reader.call_args_list, [call(source), call(actions), call(source)])
