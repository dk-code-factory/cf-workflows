"""Portable source/protocol controls; no engine/native execution is claimed."""
import ast
import copy
from contextlib import contextmanager
import json
import os
from pathlib import Path
import stat
import shutil
import tempfile
import unittest
from unittest.mock import patch

from cf_workflows import configuration, writes
from tests import preferences_update_component as component
from tests import test_installed_configuration_engine_runtime as changes
from tests import test_installed_session_engine_runtime as session


@contextmanager
def scripted_current_contract():
    """UNIT-only current copies; retain the historical profile and real guard."""
    value = json.loads(component.PROFILE.read_bytes())
    actual_root = component.ROOT
    with tempfile.TemporaryDirectory(prefix='preference-source-') as directory:
        root = Path(directory).resolve()
        for name in component.SOURCES:
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(actual_root / name, target)
            target.chmod(stat.S_IMODE((actual_root / name).lstat().st_mode))
        value['source_files'] = {name: component.sha(root / name) for name in component.SOURCES}
        profile = root / 'SCRIPTED-profile.json'
        profile.write_text(json.dumps(value))
        with patch.object(component, 'ROOT', root), patch.object(component, 'PROFILE', profile):
            component.contract()
            yield root


@contextmanager
def scripted_local_artifacts():
    """SCRIPTED bytes exercise the actual verifier, never native/artifact credit."""
    with scripted_current_contract(), tempfile.TemporaryDirectory() as directory:
        original = component.contract()
        retained = {Path(row['path']) for row in original['artifacts'].values()}
        root = Path(directory).resolve()
        paths = {name: root / name for name in original['artifacts']}
        paths['cli'].write_bytes(b'SCRIPTED local CLI bytes; never executable\n')
        identity = {'commit': component.COMMIT, 'source_fingerprint': component.FINGERPRINT}
        paths['cli_receipt'].write_text(json.dumps({**identity,
            'binary_sha256': component.sha(paths['cli']), 'fixture': 'SCRIPTED'}))
        linked = {str(paths[name]): component.sha(paths[name]) for name in ('cli', 'cli_receipt')}
        tuple_ = {**identity, 'cli': str(paths['cli']), 'sha256': linked,
            'version_output': {**identity, 'dirty': 'false'}, 'fixture': 'SCRIPTED'}
        paths['tuple'].write_text(json.dumps(tuple_))
        paths['six_tuple'].write_text(json.dumps({**identity, 'cli': str(paths['cli']),
            'sha256': linked, 'fixture': 'SCRIPTED'}))
        paths['root_verification'].write_text(json.dumps({'fixture': 'SCRIPTED'}))
        value = copy.deepcopy(original)
        value['artifacts'] = {name: {'path': str(path), 'sha256': component.sha(path)}
                              for name, path in paths.items()}
        profile = root / 'profile.json'
        profile.write_text(json.dumps(value))
        read_bytes, lstat = Path.read_bytes, Path.lstat

        def local_read(path, *args, **kwargs):
            if path in retained:
                raise AssertionError('unit attempted retained artifact read')
            return read_bytes(path, *args, **kwargs)

        def local_lstat(path, *args, **kwargs):
            if path in retained:
                raise AssertionError('unit attempted retained artifact lstat')
            return lstat(path, *args, **kwargs)

        with patch.object(component, 'PROFILE', profile), \
             patch.object(Path, 'read_bytes', local_read), patch.object(Path, 'lstat', local_lstat):
            yield value, paths, profile


class PreferencesUpdateSource(unittest.TestCase):
    bridge = component.UPDATE_BRIDGE
    invoke = changes.ConfigurationBridgeOracle.invoke

    @staticmethod
    def task():
        return {**changes.ConfigurationBridgeOracle.task(),
            'skill': 'cf-workflows:dk-preferences', 'instructions': component.INSTRUCTION,
            'context': {'configuration': component.seed_document()}}

    def test_actor_exact_saved_id_update_and_validator_original_review_subject(self):
        task = self.task()
        process, frames, observed = self.invoke(task)
        self.assertEqual(process.returncode, 0, process.stderr)
        value = frames[-1]['outputs']['structured']
        self.assertEqual(value['outcome'], 'proposal')
        self.assertEqual([json.loads(raw) for raw in value['operations']], [{
            'op': 'set_preference', 'scope': 'repo', 'record': {
                'id': component.SAVED_ID, 'text': component.NEW_TEXT,
                'include': component.INCLUDE, 'exclude': component.EXCLUDE}}])
        self.assertEqual(observed, [{'kind': 'configuration', 'task': task}])
        verdict = {'schema_version': 1, 'kind': 'configuration_assessment',
            'evidence_id': 'cfg_' + 'a' * 64, 'input': {'custom': {'prompts': [{
                'text': component.NEW_TEXT, 'scope': {'applies_to': ['review']}}]}}}
        process, frames, observed = self.invoke(verdict,
            required=['verdict', 'summary', 'conflicts', 'uncertainties', 'resolved'])
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(frames[-1]['outputs']['structured']['verdict'], 'accepted')
        self.assertEqual(observed, [{'kind': 'validation', 'task': verdict}])

    def test_actor_refuses_foreign_record_scope_entry_and_validator_mode(self):
        for field, value in [('id', 'foreign-id'), ('text', 'foreign text'),
                             ('applies_to', ['implementation'])]:
            task = self.task()
            task['context']['configuration']['scopes'][1]['preferences'][0][field] = value
            process, frames, observed = self.invoke(task)
            self.assertEqual(process.returncode, 72, process.stderr)
            self.assertEqual(observed, [])
            self.assertFalse(any(frame['type'] == 'result' for frame in frames))
        for changed in ({'skill': 'cf-workflows:dk-config'}, {'instructions': 'SAVE_SETTINGS'}):
            process, frames, observed = self.invoke({**self.task(), **changed})
            self.assertEqual(process.returncode, 72, process.stderr)
            self.assertEqual(observed, [])
        verdict = {'schema_version': 1, 'kind': 'configuration_assessment',
            'evidence_id': 'cfg_' + 'a' * 64, 'input': {'custom': {'prompts': [{
                'text': component.NEW_TEXT, 'scope': {'applies_to': ['implementation']}}]}}}
        process, frames, observed = self.invoke(verdict,
            required=['verdict', 'summary', 'conflicts', 'uncertainties', 'resolved'])
        self.assertEqual(process.returncode, 72, process.stderr)
        self.assertEqual(observed, [])

    def test_actual_typed_update_and_CAS_keep_saved_modes_and_refuse_changed_revision(self):
        with tempfile.TemporaryDirectory() as directory:
            store = writes.FileStore(Path(directory) / 'configuration.json')
            store.write(None, component.seed_document())
            before = store.read()
            operation = {'op': 'set_preference', 'scope': 'repo', 'record': {
                'id': component.SAVED_ID, 'text': component.NEW_TEXT,
                'include': component.INCLUDE, 'exclude': component.EXCLUDE}}
            updated, changes_ = configuration.apply_operations(before, [operation], 'dk-preferences',
                {'repository': component.REPOSITORY},
                {'default_applies_to': {'value': ['implementation']}}, repository=component.REPOSITORY)
            self.assertEqual(updated['scopes'][1]['preferences'], [{
                **before['scopes'][1]['preferences'][0], 'text': component.NEW_TEXT}])
            self.assertEqual(updated['scopes'][0], before['scopes'][0])
            store.write(before['revision'], updated)
            after = store.path.read_bytes()
            with self.assertRaises(writes.RevisionConflict):
                store.write(before['revision'], before)
            self.assertEqual(store.path.read_bytes(), after)

    def test_actual_artifact_chain_and_foreign_cli_receipt_refusal(self):
        with scripted_local_artifacts() as (value, paths, profile):
            actual, checked, version = component.qualified_inputs()
            self.assertEqual(actual, value)
            self.assertEqual(checked, paths)
            self.assertEqual(version['commit'], component.COMMIT)
            self.assertEqual(value['artifacts']['cli']['sha256'], component.sha(paths['cli']))
            victim = component.ROOT / component.SOURCES[0]
            before = victim.read_bytes()
            victim.write_bytes(before + b'\n# changed after capture\n')
            with self.assertRaisesRegex(ValueError, 'source closure'):
                component.qualified_inputs()
            victim.write_bytes(before)
            changed = copy.deepcopy(value)
            changed['artifacts']['cli']['sha256'] = '0' * 64
            profile.write_text(json.dumps(changed))
            with self.assertRaisesRegex(ValueError, 'artifact bytes'):
                component.qualified_inputs()

    def test_owned_retention_namespace_is_private_and_never_discarded(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'artifacts'
            root.mkdir(mode=0o700)
            with patch.dict(os.environ, {'CF_PREFERENCES_UPDATE_ARTIFACTS': str(root)}):
                retained = component.RetainedUpdateDirectory()
                marker = Path(retained.name) / 'actual-result.json'
                marker.write_text('retained actual result\n')
                retained.cleanup()
                self.assertTrue(marker.is_file())
                self.assertEqual(stat.S_IMODE(Path(retained.name).stat().st_mode), 0o700)
                with self.assertRaisesRegex(ValueError, 'empty owned0700'):
                    component.RetainedUpdateDirectory()

    def test_retention_refuses_foreign_shape_and_nonprivate_parent(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            real = root / 'real'
            real.mkdir(mode=0o755)
            alias = root / 'alias'
            alias.symlink_to(real, target_is_directory=True)
            for path in (real, alias):
                with patch.dict(os.environ, {'CF_PREFERENCES_UPDATE_ARTIFACTS': str(path)}), self.assertRaises(ValueError):
                    component.RetainedUpdateDirectory()

    def test_original_lifecycle_bounds_and_current_product_sources_are_preserved(self):
        original = ast.parse(Path(session.__file__).read_text())
        revised = ast.parse(Path(component.__file__).read_text())
        old = next(n for c in original.body if isinstance(c, ast.ClassDef) and c.name == 'InstalledSessionEngine'
                   for n in c.body if isinstance(n, ast.FunctionDef) and n.name == 'setUp')
        new = next(n for c in revised.body if isinstance(c, ast.ClassDef) and c.name == 'PreferenceUpdateFixture'
                   for n in c.body if isinstance(n, ast.FunctionDef) and n.name == 'setUp')
        normalized = copy.deepcopy(new)
        normalized.body.pop(0)  # Explicit before-effects source hold.
        normalized.body.pop()  # Only private configured parent assembly added.
        normalized.body[0] = copy.deepcopy(old.body[0])  # Dedicated retained namespace.
        at = next(i for i, node in enumerate(normalized.body)
                  if isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) == 'identity_result')
        old_at = next(i for i, node in enumerate(old.body)
                      if isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) == 'identity')
        normalized.body[at:at + 6] = copy.deepcopy(old.body[old_at:old_at + 4])
        self.assertEqual(ast.dump(normalized, include_attributes=False),
                         ast.dump(old, include_attributes=False))
        old_dispatch = next(n for c in original.body if isinstance(c, ast.ClassDef)
            and c.name == 'InstalledSessionEngine' for n in c.body
            if isinstance(n, ast.FunctionDef) and n.name == 'dispatch')
        new_dispatch = next(n for c in revised.body if isinstance(c, ast.ClassDef)
            and c.name == 'PreferenceUpdateFixture' for n in c.body
            if isinstance(n, ast.FunctionDef) and n.name == 'dispatch')
        normalized_dispatch = copy.deepcopy(new_dispatch)
        for call in ast.walk(normalized_dispatch):
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == 'recorded_run':
                call.func = ast.Attribute(value=ast.Name(id='subprocess', ctx=ast.Load()), attr='run', ctx=ast.Load())
                call.args = call.args[2:]
        self.assertEqual(ast.dump(normalized_dispatch, include_attributes=False),
                         ast.dump(old_dispatch, include_attributes=False))
        source = Path(component.__file__).read_text()
        self.assertIn('signal.setitimer(signal.ITIMER_REAL, 300)', source)
        self.assertEqual(component.BOUNDS, {'catalog': 900, 'local_alarm': 300, 'initial_observation': 90,
            'settle': 120, 'readiness': 30, 'command': 30, 'dispatch': 60,
            'plugin_build': 60, 'shutdown': 30})
        with scripted_current_contract():
            self.assertFalse(component.contract()['runtime_approved'])


class RecordedCommandReceipt(unittest.TestCase):
    def test_real_nonzero_child_raw_return_is_retained_before_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            result = component.recorded_run(directory, 'original-command',
                ['/bin/sh', '-c', 'printf actual-stdout; printf actual-stderr >&2; exit 7'],
                capture_output=True, text=True, timeout=2)
            self.assertEqual(result.returncode, 7)
            root = Path(directory) / 'raw-commands'
            receipt = json.loads((root / '0000-original-command.json').read_bytes())
            self.assertEqual((receipt['returncode'], receipt['timed_out'], receipt['timeout']), (7, False, 2))
            self.assertEqual((root / '0000-original-command.stdout').read_bytes(), b'actual-stdout')
            self.assertEqual((root / '0000-original-command.stderr').read_bytes(), b'actual-stderr')
