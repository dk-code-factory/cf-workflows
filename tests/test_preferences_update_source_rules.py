"""Preference source guards on literal profiles, receipt bytes and saved records."""
import copy
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cf_workflows import configuration
from tests import preferences_update_component as component

PROFILE = Path('/unit/preferences/profile.json')


def encoded(value):
    return json.dumps(value, sort_keys=True).encode()


def literal_inputs():
    paths = {key: Path('/unit/preferences/artifacts') / key
             for key in ('six_tuple', 'tuple', 'cli', 'cli_receipt', 'root_verification')}
    identity = {'commit': component.COMMIT, 'source_fingerprint': component.FINGERPRINT}
    records = {'cli': b'literal CLI bytes; never executed', 'root_verification': encoded({'fixture': 'literal'})}
    records['cli_receipt'] = encoded({**identity, 'binary_sha256': hashlib.sha256(records['cli']).hexdigest()})
    linked = {str(paths[key]): hashlib.sha256(records[key]).hexdigest() for key in ('cli', 'cli_receipt')}
    records['six_tuple'] = encoded({**identity, 'cli': str(paths['cli']), 'sha256': linked})
    records['tuple'] = encoded({**identity, 'cli': str(paths['cli']), 'sha256': linked,
                                'version_output': {**identity, 'dirty': 'false'}})
    sources = {name: ('literal captured source: ' + name).encode() for name in component.SOURCES}
    profile = {'version': 1, 'kind': 'preferences-exact-id-update-e613-v1',
               'engine_commit': component.COMMIT, 'engine_source_fingerprint': component.FINGERPRINT,
               'source_files': {name: hashlib.sha256(raw).hexdigest() for name, raw in sources.items()},
               'artifacts': {key: {'path': str(paths[key]), 'sha256': hashlib.sha256(raw).hexdigest()}
                             for key, raw in records.items()}, 'bounds': dict(component.BOUNDS),
               'runtime_approved': False, 'release_qualified': False}
    files = {**{paths[key]: raw for key, raw in records.items()},
             **{component.ROOT / name: raw for name, raw in sources.items()}}
    return profile, files, paths


@contextmanager
def captured(profile, files):
    values = {**files, PROFILE: encoded(profile)}
    def read(path):
        if path not in values:
            raise AssertionError('undeclared captured source: ' + str(path))
        return values[path]
    def metadata(path):
        if path not in values:
            raise AssertionError('undeclared captured metadata: ' + str(path))
        return SimpleNamespace(st_mode=stat.S_IFREG | 0o600)
    def resolve(path, *args, **kwargs):
        if path not in values:
            raise AssertionError('undeclared captured resolution: ' + str(path))
        return path
    with patch.object(component, 'PROFILE', PROFILE), patch.object(Path, 'read_bytes', read), \
            patch.object(Path, 'lstat', metadata), patch.object(Path, 'resolve', resolve):
        yield


class PreferenceSourceRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen',
                       'subprocess.run', 'sqlite3.connect', 'socket.socket', 'tempfile.mkdtemp'):
            guard = patch(target, side_effect=AssertionError('preference source rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

    def test_constructor_source_hold_precedes_all_effects(self):
        profile, files, paths = literal_inputs()
        case = object.__new__(component.PreferenceUpdateFixture)
        with captured(profile, files):
            self.assertEqual(component.qualified_inputs()[1], paths)
            with self.assertRaisesRegex(ValueError, 'runtime remains held'):
                case.setUp()
        self.assertFalse(hasattr(case, 'temp'))

    def test_profile_schema_identity_bounds_authority_and_source_hashes_are_closed(self):
        profile, files, paths = literal_inputs()
        with captured(profile, files):
            self.assertEqual(component.contract(), profile)
        injuries = [lambda v: v.update(version=True), lambda v: v.update(kind='foreign'),
            lambda v: v.update(engine_commit='0' * 40), lambda v: v.update(engine_source_fingerprint='0' * 64),
            lambda v: v.update(extra=True), lambda v: v['bounds'].update(command=True),
            lambda v: v['bounds'].update(command=31), lambda v: v.update(runtime_approved=True),
            lambda v: v.update(release_qualified=True), lambda v: v['source_files'].pop(component.SOURCES[0]),
            lambda v: v['source_files'].update({component.SOURCES[0]: '0' * 64})]
        for index, injure in enumerate(injuries):
            changed = copy.deepcopy(profile)
            injure(changed)
            with self.subTest(injury=index), captured(changed, files), self.assertRaises(ValueError):
                component.contract()

    def test_artifact_descriptors_source_and_receipt_links_require_exact_original_bytes(self):
        profile, files, paths = literal_inputs()
        with captured(profile, files):
            value, checked, version = component.qualified_inputs()
            self.assertEqual((value, checked), (profile, paths))
            self.assertEqual(version, {'commit': component.COMMIT, 'source_fingerprint': component.FINGERPRINT, 'dirty': 'false'})
        for injury in ('descriptor-shape', 'relative-path', 'short-digest', 'artifact-hash', 'source',
                       'dirty', 'cli-path', 'receipt', 'tuple-link', 'six-link'):
            changed, raw = copy.deepcopy(profile), copy.deepcopy(files)
            if injury == 'descriptor-shape': changed['artifacts']['cli']['extra'] = True
            elif injury == 'relative-path': changed['artifacts']['cli']['path'] = 'relative/cli'
            elif injury == 'short-digest': changed['artifacts']['cli']['sha256'] = 'short'
            elif injury == 'artifact-hash': changed['artifacts']['cli']['sha256'] = '0' * 64
            else:
                key = 'cli_receipt' if injury == 'receipt' else 'six_tuple' if injury == 'six-link' else 'tuple'
                record = json.loads(raw[paths[key]])
                if injury == 'source': record['commit'] = '0' * 40
                elif injury == 'dirty': record['version_output']['dirty'] = 'true'
                elif injury == 'cli-path': record['cli'] = '/foreign/cli'
                elif injury == 'receipt': record['binary_sha256'] = '0' * 64
                else: record['sha256'][str(paths['cli'])] = '0' * 64
                raw[paths[key]] = encoded(record)
                changed['artifacts'][key]['sha256'] = hashlib.sha256(raw[paths[key]]).hexdigest()
                if injury == 'receipt':
                    for linked_key in ('tuple', 'six_tuple'):
                        linked = json.loads(raw[paths[linked_key]])
                        linked['sha256'][str(paths[key])] = changed['artifacts'][key]['sha256']
                        raw[paths[linked_key]] = encoded(linked)
                        changed['artifacts'][linked_key]['sha256'] = hashlib.sha256(raw[paths[linked_key]]).hexdigest()
            with self.subTest(injury=injury), captured(changed, raw), self.assertRaises(ValueError):
                component.qualified_inputs()

    def test_exact_id_update_preserves_saved_review_modes_instead_of_new_record_defaults(self):
        original = component.seed_document()
        before = copy.deepcopy(original)
        operation = {'op': 'set_preference', 'scope': 'repo', 'record': {
            'id': component.SAVED_ID, 'text': component.NEW_TEXT,
            'include': component.INCLUDE, 'exclude': component.EXCLUDE}}
        updated, changes = configuration.apply_operations(original, [operation], 'dk-preferences',
            {'repository': component.REPOSITORY}, {'default_applies_to': {'value': ['implementation']}},
            repository=component.REPOSITORY)
        self.assertEqual(updated['scopes'][1]['preferences'], [{**before['scopes'][1]['preferences'][0], 'text': component.NEW_TEXT}])
        self.assertEqual(updated['scopes'][0], before['scopes'][0])
        self.assertEqual(original, before)
        self.assertEqual(changes['upserted'], {'operations[0]': component.SAVED_ID})
        self.assertEqual(changes['paths'], ['scopes.repo.preferences.' + component.SAVED_ID])
