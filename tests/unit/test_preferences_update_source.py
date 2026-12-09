"""Portable source/protocol controls; no engine/native execution is claimed."""
import ast
import base64
import copy
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import stat
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from cf_workflows import configuration, writes
from tests import preferences_update_component as component
from tests import test_installed_configuration_engine_runtime as changes
from tests import test_installed_session_engine_runtime as session


def _oracle_timeout_note(error, argv, options):
    """Finite synthetic oracle evidence only; never a timeout recovery path."""
    def preview(raw):
        if raw is None:
            return {'size': None, 'base64': None, 'truncated': False}
        raw = raw if isinstance(raw, bytes) else raw.encode('utf-8', errors='backslashreplace')
        return {'size': len(raw), 'base64': base64.b64encode(raw[:4096]).decode('ascii'),
                'truncated': len(raw) > 4096}

    def captured(path, maximum):
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return {'state': 'missing'}, b''
        except OSError as refused:
            return {'state': 'refused', 'errno': refused.errno}, b''
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid():
                return {'state': 'refused'}, b''
            raw = stream.read(maximum + 1)
        return {'state': 'regular', 'size': info.st_size,
                'truncated': len(raw) > maximum or info.st_size > maximum}, raw[:maximum]

    root = Path(options['cwd'])
    try:
        marker = root.joinpath('release-configuration').lstat()
        marker_state = 'regular' if stat.S_ISREG(marker.st_mode) else 'other'
    except FileNotFoundError:
        marker_state = 'missing'
    provider, raw = captured(root / 'configuration-provider.jsonl', 4096)
    provider['base64'] = base64.b64encode(raw).decode('ascii')
    bridge, raw = captured(Path(argv[1]), 65536)
    bridge['sha256'] = hashlib.sha256(raw).hexdigest() if (
        bridge['state'] == 'regular' and not bridge['truncated'] and len(raw) == bridge['size']) else None
    request = options['input'].encode('utf-8')
    note = json.dumps({'kind': 'node-oracle-timeout-v1', 'timeout': error.timeout,
        'stdout': preview(error.stdout), 'stderr': preview(error.stderr),
        'release_marker': marker_state, 'provider_record': provider, 'bridge': bridge,
        'request_sha256': hashlib.sha256(request).hexdigest()}, sort_keys=True)
    if len(note) > 24 * 1024:
        raise ValueError('oracle diagnostic note bound exceeded')
    return note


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

    def invoke(self, *args, **kwargs):
        original_run = subprocess.run
        def observed(*arguments, **options):
            try:
                return original_run(*arguments, **options)
            except subprocess.TimeoutExpired as error:
                try:
                    note = _oracle_timeout_note(error, arguments[0], options)
                except Exception as unavailable:
                    note = 'node-oracle-timeout diagnostic unavailable: ' + type(unavailable).__name__[:80]
                try:
                    error.add_note(note)
                except Exception:
                    pass  # Diagnostic collection must never replace the original timeout.
                raise
        with patch.object(subprocess, 'run', new=observed):
            return changes.ConfigurationBridgeOracle.invoke(self, *args, **kwargs)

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


class OracleTimeoutDiagnostics(unittest.TestCase):
    def test_success_returns_original_process_without_diagnostic_reads(self):
        oracle = PreferencesUpdateSource('runTest')
        process = subprocess.CompletedProcess(['synthetic'], 0, '{"type":"hello"}\n', '')
        calls = []
        def original(argv, **options):
            calls.append((argv, options))
            self.assertEqual(argv[0], changes.shutil.which('node'))
            self.assertEqual(Path(argv[1]).read_text(), component.UPDATE_BRIDGE)
            return process
        with patch.object(subprocess, 'run', new=original), \
                patch(__name__ + '._oracle_timeout_note', side_effect=AssertionError('no success diagnostics')):
            returned, frames, records = oracle.invoke(oracle.task())
        self.assertIs(returned, process)
        self.assertEqual((frames, records), ([{'type': 'hello'}], []))
        self.assertEqual(len(calls), 1)
        self.assertEqual(set(calls[0][1]), {'input', 'cwd', 'capture_output', 'text', 'timeout'})
        self.assertEqual((calls[0][1]['capture_output'], calls[0][1]['text'], calls[0][1]['timeout']), (True, True, 5))

    def test_timeout_preserves_error_arguments_and_evidence_before_cleanup(self):
        oracle = PreferencesUpdateSource('runTest')
        calls = []
        error = subprocess.TimeoutExpired(['original'], 5, output=b'raw stdout\x00', stderr=b'raw stderr\xff')
        def original(argv, **options):
            calls.append((argv, options, Path(argv[1]).read_bytes()))
            Path(options['cwd'], 'configuration-provider.jsonl').write_bytes(b'raw provider\x00')
            raise error
        with patch.object(subprocess, 'run', new=original), self.assertRaises(subprocess.TimeoutExpired) as raised:
            oracle.invoke(oracle.task())
        self.assertIs(raised.exception, error)
        self.assertEqual(len(calls), 1)
        argv, options, bridge = calls[0]
        self.assertEqual(argv[0], changes.shutil.which('node'))
        self.assertEqual(Path(options['cwd']), Path(argv[1]).parent)
        self.assertEqual(set(options), {'input', 'cwd', 'capture_output', 'text', 'timeout'})
        self.assertEqual((options['capture_output'], options['text'], options['timeout']), (True, True, 5))
        request = json.loads(options['input'])
        self.assertEqual(request['prompt'], 'Exact fixture\n\nTask input (JSON):\n' +
                         json.dumps({'assignment': oracle.task(), 'files': {}}))
        self.assertEqual(Path(argv[1]).name, 'bridge.mjs')
        self.assertFalse(Path(options['cwd']).exists())
        note = json.loads(error.__notes__[-1])
        self.assertEqual(note['release_marker'], 'regular')
        for key, raw in (('stdout', error.stdout), ('stderr', error.stderr), ('provider_record', b'raw provider\x00')):
            self.assertEqual(base64.b64decode(note[key]['base64']), raw)
        self.assertEqual(note['bridge']['sha256'], hashlib.sha256(bridge).hexdigest())
        self.assertEqual(note['request_sha256'], hashlib.sha256(options['input'].encode()).hexdigest())

    def test_note_bounds_missing_or_foreign_record_and_collection_failure_preserve_timeout(self):
        for mode in ('large', 'missing', 'empty', 'symlink', 'hardlink', 'collection-error'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as outside:
                secret = Path(outside) / 'private'; secret.write_bytes(b'foreign-private-control')
                error = subprocess.TimeoutExpired(['original'], 5, output=b'o' * 9000, stderr=b'e' * 10000)
                if mode == 'empty':
                    error = subprocess.TimeoutExpired(['original'], 5)
                calls = []
                def original(argv, **options):
                    calls.append((argv, options))
                    path = Path(options['cwd'], 'configuration-provider.jsonl')
                    if mode == 'large':
                        path.write_bytes(b'p' * 11000)
                    elif mode == 'symlink':
                        path.symlink_to(secret)
                    elif mode == 'hardlink':
                        path.hardlink_to(secret)
                    raise error
                collector = _oracle_timeout_note
                def collect(*args):
                    if mode == 'collection-error':
                        raise OSError('controlled collection refusal')
                    return collector(*args)
                oracle = PreferencesUpdateSource('runTest')
                with patch.object(subprocess, 'run', new=original), \
                        patch(__name__ + '._oracle_timeout_note', new=collect), \
                        self.assertRaises(subprocess.TimeoutExpired) as raised:
                    oracle.invoke(oracle.task())
                self.assertIs(raised.exception, error)
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0][1]['timeout'], 5)
                text = error.__notes__[-1]
                self.assertLessEqual(len(text), 24 * 1024)
                self.assertNotIn('foreign-private-control', text)
                if mode == 'collection-error':
                    self.assertEqual(text, 'node-oracle-timeout diagnostic unavailable: OSError')
                    continue
                note = json.loads(text)
                if mode == 'empty':
                    for key in ('stdout', 'stderr'):
                        self.assertEqual(note[key], {'size': None, 'base64': None, 'truncated': False})
                    self.assertEqual(note['provider_record']['state'], 'missing')
                    continue
                for key, size in (('stdout', 9000), ('stderr', 10000)):
                    self.assertEqual(note[key]['size'], size)
                    self.assertTrue(note[key]['truncated'])
                    self.assertEqual(len(base64.b64decode(note[key]['base64'])), 4096)
                provider = note['provider_record']
                if mode == 'large':
                    self.assertEqual(provider['size'], 11000)
                    self.assertTrue(provider['truncated'])
                    self.assertEqual(len(base64.b64decode(provider['base64'])), 4096)
                else:
                    self.assertEqual(provider['state'], 'missing' if mode == 'missing' else 'refused')
                    self.assertEqual(provider['base64'], '')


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
