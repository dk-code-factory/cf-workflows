"""Full staged source remains mandatory for read-only captured-layout checks."""
import hashlib
import json
from pathlib import Path
import shutil

import yaml

from test_native_control_contract import ContractFixture


class CapturedSource(ContractFixture):
    def captured(self):
        staged, app, controls, _, core, plan, result, ledger = self.compiled([
            {'model': 'requested', 'reasoning_effort': 'low'}])
        task = next(t for t in plan['tasks'] if t['kind'] == 'review')
        assignment, inputs, call = self.delivery(app, core, plan, result, ledger, task)
        projection = controls.project_call(plan, task, assignment, call, original_inputs=inputs)
        source = Path(staged['root'])
        actions = self.base / 'actions'; actions.mkdir()
        workflow = yaml.safe_load((source / 'workflows/helper.yml').read_bytes())
        for relative in workflow['jobs']['action']['container']['files']:
            path = source / 'workflows' / relative
            destination = actions / relative
            if path.is_dir(): shutil.copytree(path, destination)
            else: shutil.copyfile(path, destination)
        for path in actions.rglob('*'):
            if path.is_file(): path.chmod(0o555 if path.stat().st_mode & 0o111 else 0o444)
        return source, actions, controls, self.contract(controls), task, projection

    def test_exact_actual_capture_bytes_and_readonly_modes_match_full_source(self):
        source, actions, controls, module, task, projection = self.captured()
        checked = module.parse_capture(source, actions, task, projection)
        self.assertEqual(checked['execution_authority'], 'none')
        self.assertEqual(checked['kind'], 'cf-native-controlled-capture-source-v1')
        self.assertEqual(checked['manifest'], task['native_control']['manifest'])
        self.assertEqual(checked['component'], projection['prospective_component'])
        self.assertIn('native.yml', checked['capture_files'])
        self.assertIn('helpers/prfix/native_control_contract.json', checked['capture_files'])
        self.assertNotIn('native-controls.json', checked['capture_files'])
        self.assertTrue(all(row['mode'] in (0o444, 0o555) for row in checked['capture_files'].values()))
        self.assertEqual(checked['capture_files']['native.yml']['sha256'],
                         hashlib.sha256((source / 'workflows/native.yml').read_bytes()).hexdigest())
        with self.assertRaises(ValueError):
            controls.validate_package(actions)

    def test_source_capture_injuries_never_relax_original_or_mounted_checks(self):
        source, actions, controls, module, task, projection = self.captured()
        native = actions / 'native.yml'; raw = native.read_bytes()
        originals = source / '.native-control-originals/workflows/native.yml'
        original_raw, original_mode = originals.read_bytes(), originals.stat().st_mode & 0o777
        for injury in ('native', 'mode', 'missing', 'symlink', 'extra', 'original-mode', 'original-missing', 'manifest-missing'):
            path = source / 'native-controls.json'; manifest = path.read_bytes()
            if injury == 'native': native.chmod(0o644); native.write_bytes(raw + b'\n'); native.chmod(0o444)
            elif injury == 'mode': native.chmod(0o644)
            elif injury == 'missing': native.unlink()
            elif injury == 'symlink': native.unlink(); native.symlink_to(source / 'workflows/native.yml')
            elif injury == 'extra': (actions / 'foreign').write_bytes(b'foreign')
            elif injury == 'original-mode': originals.chmod(0o444)
            elif injury == 'original-missing': originals.unlink()
            else: path.unlink()
            try:
                with self.subTest(injury=injury), self.assertRaises(ValueError):
                    module.parse_capture(source, actions, task, projection)
            finally:
                if native.is_symlink(): native.unlink()
                if native.exists(): native.chmod(0o644)
                native.write_bytes(raw); native.chmod(0o444)
                (actions / 'foreign').unlink(missing_ok=True)
                if originals.exists(): originals.chmod(0o644)
                originals.write_bytes(original_raw); originals.chmod(original_mode)
                path.write_bytes(manifest)
