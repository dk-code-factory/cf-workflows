"""Portable actual adapter controls. Process/version ports are SCRIPTED."""
import ast
from contextlib import contextmanager
import copy
import hashlib
import inspect
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
import textwrap
import unittest
from unittest.mock import patch

from scripts import run_test_pieces as runner
from tests import preferences_update_component as original
from tests import preferences_update_stock_component as component
from tests import test_installed_configuration_engine as changes
from tests import test_preferences_update_source as old_controls
from tests import test_preferences_update_stock_artifacts as artifact_controls
from tests import test_preferences_update_stock_engine as entry


@contextmanager
def scripted_current_source():
    """Owned copied SOURCE records only; the real source_contract is not stubbed."""
    source = json.loads(component.SOURCE.read_bytes())
    actual_root = Path(component.__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix='pu-') as directory:
        root = Path(directory).resolve()
        for name in source['files']:
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(actual_root / name, target)
            target.chmod(stat.S_IMODE((actual_root / name).lstat().st_mode))
            info = target.lstat()
            source['files'][name] = {'sha256': hashlib.sha256(target.read_bytes()).hexdigest(),
                'size': info.st_size, 'mode': stat.S_IMODE(info.st_mode),
                'uid': info.st_uid, 'gid': info.st_gid, 'nlink': info.st_nlink}
        # The existing runner-projection control reads this catalog as data.
        shutil.copyfile(actual_root / 'tests/pieces.json', root / 'tests/pieces.json')
        path = root / 'SCRIPTED-source.json'
        path.write_text(json.dumps(source, sort_keys=True) + '\n')
        path.chmod(0o600)
        info = path.lstat()
        record = {'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
            'size': info.st_size, 'mode': stat.S_IMODE(info.st_mode),
            'uid': info.st_uid, 'gid': info.st_gid, 'nlink': info.st_nlink}
        with patch.object(component, 'SOURCE', path), \
                patch.object(component, 'SOURCE_RECORD', record), \
                patch.object(component, '__file__', str(root / 'tests/preferences_update_stock_component.py')):
            yield root


class AdapterControls(unittest.TestCase):
    def setUp(self):
        self.source_root = self.enterContext(scripted_current_source())
        self.binding = artifact_controls.StockBinding('runTest')
        self.binding.setUp()
        self.addCleanup(self.binding.doCleanups)

    def test_actual_current_qualified_dictionary_is_not_substituted(self):
        real = component.stock.qualified_inputs
        seen = []
        def observe(environment):
            result = real(environment)
            seen.append(result)
            return result
        with patch.dict(os.environ, self.binding.environment, clear=True), \
                patch.object(component.stock, 'qualified_inputs', side_effect=observe), \
                patch('subprocess.Popen', side_effect=AssertionError('no process in admission')):
            result = component.qualified_inputs()
        self.assertIs(result, seen[0])
        self.assertEqual(result['engine'], self.binding.engine)
        self.assertIs(result['runtime_approved'], False)

    def test_missing_foreign_component_or_cli_refuses_before_setup_effects(self):
        for key in ('CF_PREFERENCES_UPDATE_STOCK_COMPONENT', 'CF_PLAN_ENGINE'):
            for replacement in (None, 'foreign'):
                environment = dict(self.binding.environment)
                if replacement is None:
                    environment.pop(key)
                else:
                    environment[key] = replacement
                with self.subTest(key=key, value=replacement), \
                        patch.dict(os.environ, environment, clear=True), \
                        patch.object(component, 'RetainedUpdateDirectory', side_effect=AssertionError('allocation forbidden')) as allocation:
                    fixture = component.StockPreferenceUpdateFixture('runTest')
                    with self.assertRaises(AssertionError):
                        fixture.setUp()
                    allocation.assert_not_called()
                    self.assertFalse(hasattr(fixture, 'base'))

    def test_real_setup_checks_actual_version_then_retains_and_restores_alarm(self):
        retained = self.binding.root / 'retained'
        retained.mkdir(mode=0o700)
        environment = {**self.binding.environment, 'CF_PREFERENCES_UPDATE_ARTIFACTS': str(retained)}
        calls = []
        def version(base, label, argv, **options):
            calls.append((label, argv, options))
            self.assertEqual(argv, [self.binding.inputs['cli']['path'], 'version'])
            self.assertEqual((label, options['timeout']), ('version', 30))
            from subprocess import CompletedProcess
            return CompletedProcess(argv, 0, json.dumps(self.binding.engine), '')
        case = component.StockPreferenceUpdateFixture('runTest')
        with patch.dict(os.environ, environment, clear=True), \
                patch.object(component, 'recorded_run', side_effect=version), \
                patch('subprocess.Popen', side_effect=AssertionError('no actual engine')):
            try:
                case.setUp()
                self.assertEqual(case.fixed_inputs['engine'], self.binding.engine)
                self.assertEqual(case.cli, self.binding.inputs['cli']['path'])
                (case.base / 'actual-retained-marker').write_text('SCRIPTED setup, no workflow')
            finally:
                case.doCleanups()
        self.assertEqual(len(calls), 1)
        self.assertTrue((case.base / 'actual-retained-marker').is_file())

    def test_setup_and_installation_inverse_and_original_exercise_identity(self):
        old = textwrap.dedent(inspect.getsource(original.PreferenceUpdateFixture.setUp))
        new = textwrap.dedent(inspect.getsource(component.StockPreferenceUpdateFixture.setUp))
        new = new.replace('self.fixed_inputs = qualified_inputs()  # Genuine current artifact admission before effects.',
            'require_runtime()  # Before temp/files, subprocess, controller or plugin build.\n    # SOURCE hold is removed only by a separately reviewed activation successor.')
        new = new.replace("fixed = qualified_inputs()\n    self.assertEqual(fixed, self.fixed_inputs)\n    artifacts = {'cli': Path(fixed['cli'])}\n    expected = fixed['engine']", "_, artifacts, expected = qualified_inputs()")
        self.assertEqual(ast.dump(ast.parse(old), include_attributes=False), ast.dump(ast.parse(new), include_attributes=False))
        old = textwrap.dedent(inspect.getsource(original.PreferenceUpdateFixture.installed))
        new = textwrap.dedent(inspect.getsource(component.StockPreferenceUpdateFixture.installed))
        new = new.replace("version = qualified_inputs()['engine']", '_, _, version = qualified_inputs()')
        self.assertEqual(ast.dump(ast.parse(old), include_attributes=False), ast.dump(ast.parse(new), include_attributes=False))
        for name in ('exercise_update', 'request', 'dispatch', 'settle', 'start_controller', 'stop_controller', 'finish'):
            self.assertIs(getattr(component.StockPreferenceUpdateFixture, name), getattr(original.PreferenceUpdateFixture, name))
        self.assertEqual(original.BOUNDS, {'catalog': 900, 'local_alarm': 300, 'initial_observation': 90,
            'settle': 120, 'readiness': 30, 'command': 30, 'dispatch': 60, 'plugin_build': 60, 'shutdown': 30})

    def test_real_workspace_changes_only_strict_sdk_pair_and_package(self):
        for injury in (False, True):
            root = self.binding.root / ('workspace-bad' if injury else 'workspace-good')
            root.mkdir()
            def old_workspace(_case, host):
                self.assertEqual(host, 'codex')
                bridge = root / 'bridge/bridge.mjs'
                bridge.parent.mkdir()
                bridge.write_text(original.UPDATE_BRIDGE.replace('0.3.332', 'foreign', 1) if injury else original.UPDATE_BRIDGE)
                package = bridge.parent / 'node_modules/@anthropic-ai/claude-agent-sdk/package.json'
                package.parent.mkdir(parents=True)
                package.write_text('{"version":"0.3.332"}\n')
                return root
            case = component.StockPreferenceUpdateFixture('runTest')
            with patch.object(original.PreferenceUpdateFixture, 'workspace', old_workspace):
                if injury:
                    with self.assertRaisesRegex(AssertionError, 'bridge pair'):
                        case.workspace('codex')
                    self.assertEqual((root / 'bridge/node_modules/@anthropic-ai/claude-agent-sdk/package.json').read_text(), '{"version":"0.3.332"}\n')
                else:
                    self.assertEqual(case.workspace('codex'), root)
                    self.assertEqual((root / 'bridge/bridge.mjs').read_text(), original.UPDATE_BRIDGE.replace('0.3.332', '0.3.334'))
                    self.assertEqual((root / 'bridge/node_modules/@anthropic-ai/claude-agent-sdk/package.json').read_text(), '{"version":"0.3.334"}\n')

    def test_actual_node_update_and_independent_review_require_current334(self):
        oracle = old_controls.PreferencesUpdateSource('runTest')
        oracle.bridge = original.UPDATE_BRIDGE.replace('0.3.332', '0.3.334')
        policy = {'mode': 'read-only', 'native_tools': [], 'profile': 'claude-sdk@0.3.334/native-task-read-only-v1'}
        process, frames, records = oracle.invoke(oracle.task(), policy=policy)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(frames[0]['provider_version'], 'claude-agent-sdk@0.3.334')
        operation = json.loads(frames[-1]['outputs']['structured']['operations'][0])
        self.assertEqual(operation['record']['id'], original.SAVED_ID)
        self.assertNotIn('applies_to', operation['record'])
        verdict = {'schema_version': 1, 'kind': 'configuration_assessment', 'evidence_id': 'cfg_' + 'a' * 64,
            'input': {'custom': {'prompts': [{'text': original.NEW_TEXT, 'scope': {'applies_to': ['review']}}]}}}
        process, frames, records = oracle.invoke(verdict, policy=policy,
            required=['verdict', 'summary', 'conflicts', 'uncertainties', 'resolved'])
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(records, [{'kind': 'validation', 'task': verdict}])
        process, frames, records = oracle.invoke(oracle.task())  # Original332 policy must refuse.
        self.assertEqual(process.returncode, 71)
        self.assertEqual(records, [])
        self.assertFalse(any(frame['type'] == 'result' for frame in frames))

    def test_source_byte_replacement_and_original_hold_remain_refusals(self):
        closed = component.source_contract()
        relative = next(iter(closed['files']))
        copied = self.source_root / relative
        before = copied.read_bytes()
        try:
            copied.write_bytes(before + b'\n# SCRIPTED copied-source injury\n')
            with self.assertRaisesRegex(AssertionError, 'artifact physical identity differs'):
                component.source_contract()
        finally:
            copied.write_bytes(before)
        self.assertEqual(component.source_contract(), closed)
        original_read = component.stock._read
        def wrong_owner(record):
            if record['path'] == str(copied):
                record = {**record, 'uid': record['uid'] + 1}
            return original_read(record)
        with patch.object(component.stock, '_read', side_effect=wrong_owner):
            with self.assertRaisesRegex(AssertionError, 'artifact physical identity differs'):
                component.source_contract()
        source = self.binding.root / 'source.json'
        target = self.binding.root / 'target.py'
        target.write_text('original')
        row = self.binding.inputs['cli'].copy()
        import hashlib
        row.update(path=str(target), sha256=hashlib.sha256(target.read_bytes()).hexdigest(), size=target.stat().st_size, mode=0o600)
        with patch.object(component.stock, '_read', wraps=component.stock._read) as reads:
            target.write_text('replaced')
            with self.assertRaises(AssertionError):
                component.stock._read(row)
            self.assertEqual(reads.call_count, 1)
        with old_controls.scripted_local_artifacts(), self.assertRaisesRegex(ValueError, 'runtime remains held'):
            original.require_runtime()

    def test_actual_runner_environment_and_catalog_component_agree(self):
        work = self.binding.root / 'runner-work'
        work.mkdir(mode=0o700)
        environment = {**self.binding.environment, 'CF_PREFERENCES_UPDATE_ARTIFACTS': str(self.binding.root),
            'CF_AGENT_WORKFLOW': 'original-explicit-but-filtered', 'CF_FOREIGN_ENGINE': 'foreign'}
        root = Path(component.__file__).resolve().parents[1]
        pieces = json.loads((root / 'tests/pieces.json').read_bytes())['pieces']
        [piece] = [p for p in pieces if p['id'] == 'preferences-exact-id-update-stock-647472']
        self.assertEqual(piece['tier'], 'component')
        self.assertEqual(piece['timeout_seconds'], original.BOUNDS['catalog'])
        self.assertEqual(piece['selectors'], ['test_preferences_update_stock_engine.StockPreferencesUpdateEngine.test_codex_exact_saved_id_update_readback_and_cold_suite_restore'])
        runner._validate([piece], 1, Path(self.binding.environment['CF_PLAN_ENGINE']))
        with patch.dict(os.environ, environment, clear=True):
            projected = runner._environment(root, work, piece, Path(self.binding.environment['CF_PLAN_ENGINE']), 'portable-update')
        for key in ('CF_PREFERENCES_UPDATE_STOCK_COMPONENT', 'CF_PREFERENCES_UPDATE_ARTIFACTS', 'CF_PLAN_ENGINE'):
            self.assertEqual(projected[key], environment[key])
        self.assertNotIn('CF_AGENT_WORKFLOW', projected)
        self.assertNotIn('CF_FOREIGN_ENGINE', projected)
        self.assertEqual(entry.StockPreferencesUpdateEngine.__bases__, (unittest.TestCase,))
