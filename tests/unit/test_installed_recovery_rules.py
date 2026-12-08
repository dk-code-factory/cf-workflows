"""Installed recovery scope, session and index rules over literal read results."""
import copy
from pathlib import Path
import unittest
from unittest.mock import patch

from cf_workflows import admission, installed_recovery, recovery
from cf_workflows.validator_binding import BindingError


def scope():
    return {'version': 1, 'skill': 'dk-config', 'request_id': 'original-request',
            'workspace': '/original/workspace', 'original_root': '/original/install',
            'original_digest': '1' * 64, 'host_digest': '2' * 64, 'request_digest': '3' * 64}


def session():
    stored = scope()
    root = Path('/unit/installed-sessions') / installed_recovery.request_key(stored)
    key = admission.digest({'source': stored['original_digest'], 'host': stored['host_digest'],
                            'skill': stored['skill'], 'target': 'workflows/assess-validate.yml'})
    value = {'intent': {'scope': stored, 'derived_root': str(root / 'packages' / key),
                       'derived_digest': '4' * 64, 'inputs': {'assignment': {'original': True}}},
             'correlation_key': 'original-validation', 'purpose': 'validation',
             'result_workflow': 'workflows/assess-validate.yml', 'result_job': 'validate', 'result_step': 'validator',
             'expected_pure_identity': 'a' * 64, 'expected_identity': 'b' * 64}
    return value, root, key


def index_records():
    value, _, _ = session()
    slot = {'application_request': 'application-1', 'session': value, 'attempted': True, 'run_id': 'run-original'}
    return {'PRAGMA user_version': [(1,)],
        'SELECT type, name, sql FROM sqlite_master': [
            ('table', 'request_scope', 'CREATE TABLE request_scope (singleton INTEGER PRIMARY KEY CHECK(singleton=1), content TEXT NOT NULL)'),
            ('table', 'session_slots', 'CREATE TABLE session_slots (sequence INTEGER PRIMARY KEY, correlation TEXT UNIQUE NOT NULL, content TEXT NOT NULL)'),
            ('index', 'sqlite_autoindex_session_slots_1', None)],
        'PRAGMA table_info(request_scope)': [(0, 'singleton', 'INTEGER', 0, None, 1), (1, 'content', 'TEXT', 1, None, 0)],
        'PRAGMA table_info(session_slots)': [(0, 'sequence', 'INTEGER', 0, None, 1),
            (1, 'correlation', 'TEXT', 1, None, 0), (2, 'content', 'TEXT', 1, None, 0)],
        'PRAGMA index_list(request_scope)': [],
        'PRAGMA index_list(session_slots)': [(0, 'sqlite_autoindex_session_slots_1', 1, 'u', 0)],
        'PRAGMA index_info(sqlite_autoindex_session_slots_1)': [(0, 1, 'correlation')],
        'SELECT count(*) FROM request_scope': [(1,)],
        'SELECT content FROM request_scope WHERE singleton=1': [(admission.canonical(scope()).decode(),)],
        'SELECT sequence, correlation, content FROM session_slots ORDER BY sequence': [
            (0, value['correlation_key'], admission.canonical(slot).decode())]}


class Rows:
    def __init__(self, rows):
        self.rows = rows
    def fetchone(self):
        return self.rows[0] if self.rows else None
    def fetchall(self):
        return self.rows
    def __iter__(self):
        return iter(self.rows)


class ReadIndex:
    def __init__(self, records):
        self.records = records
    def execute(self, query):
        if query not in self.records:
            raise AssertionError('undeclared index read: ' + query)
        return Rows(self.records[query])


def check_index(records):
    _, root, _ = session()
    return installed_recovery.index(ReadIndex(records), root)


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('installed recovery rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)


class ScopeRules(IsolatedRules):
    def test_original_scope_requires_canonical_locations_and_typed_identity_without_resolving_paths(self):
        valid = scope()
        self.assertEqual(installed_recovery.scope(valid), valid)
        for changes in ({'version': True}, {'skill': 'foreign'}, {'request_digest': 'invalid'},
                        {'workspace': 'relative/path'}, {'workspace': '/path/../escape'},
                        {'workspace': '/path//nested'}, {'workspace': '/path\\nested'},
                        {'original_root': '/path/./install'}, {'original_root': '/path\0install'}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                installed_recovery.scope({**valid, **changes})
        changed = {**valid, 'request_digest': 'f' * 64, 'original_digest': 'e' * 64}
        self.assertEqual(installed_recovery.request_key(changed), installed_recovery.request_key(valid))
        self.assertNotEqual(installed_recovery.request_key({**valid, 'request_id': 'other'}),
                            installed_recovery.request_key(valid))


class SessionRules(IsolatedRules):
    def test_attempt_identity_coordinate_and_owned_package_suffix_match_original_scope(self):
        value, root, key = session()
        self.assertEqual(installed_recovery.session(value, True, root, scope()), (scope(), key, root))
        unattempted = copy.deepcopy(value)
        unattempted.pop('expected_identity')
        self.assertEqual(installed_recovery.session(unattempted, False, root)[1], key)
        mutations = [lambda v: v.update(expected_identity='invalid'),
            lambda v: v.update(result_step='foreign'), lambda v: v.update(purpose='foreign'),
            lambda v: v['intent'].update(inputs=[]),
            lambda v: v['intent'].update(derived_root='/foreign/package'),
            lambda v: v['intent'].update(derived_root=v['intent']['derived_root'].replace('installed-sessions', 'foreign')),
            lambda v: v['intent']['scope'].update(request_digest='e' * 64)]
        for mutate in mutations:
            changed = copy.deepcopy(value)
            mutate(changed)
            with self.subTest(session=changed), self.assertRaises(ValueError):
                installed_recovery.session(changed, True, root, scope())
        with self.assertRaisesRegex(ValueError, 'unattempted session'):
            installed_recovery.session(value, False, root)


class IndexRules(IsolatedRules):
    def test_schema_version_foreign_tables_triggers_and_weaker_constraints_refuse(self):
        self.assertEqual(check_index(index_records())[0], scope())
        objects = 'SELECT type, name, sql FROM sqlite_master'
        cases = [lambda r: r.update({'PRAGMA user_version': [(2,)]}),
            lambda r: r[objects].append(('table', 'foreign_state', 'CREATE TABLE foreign_state(value TEXT)')),
            lambda r: r[objects].append(('trigger', 'bad', 'CREATE TRIGGER bad AFTER INSERT ON session_slots BEGIN SELECT 1; END')),
            lambda r: r[objects].__setitem__(1, ('table', 'session_slots',
                'CREATE TABLE session_slots (sequence INTEGER PRIMARY KEY, correlation TEXT NOT NULL, content TEXT NOT NULL)')),
            lambda r: r.update({'PRAGMA index_list(session_slots)': []}),
            lambda r: r.update({'PRAGMA index_list(request_scope)': [(0, 'foreign', 0, 'c', 0)]})]
        for mutate in cases:
            records = index_records()
            mutate(records)
            with self.subTest(records=records), self.assertRaises(BindingError):
                check_index(records)

    def test_subordinate_slot_shape_sequence_correlation_and_ownership_are_checked_from_read_records(self):
        _, root, key = session()
        self.assertEqual(check_index(index_records()), (scope(), [(key, '4' * 64, root)]))
        query = 'SELECT sequence, correlation, content FROM session_slots ORDER BY sequence'
        valid_slot = admission.load_json(index_records()[query][0][2])
        cases = [(4, 'original-validation', valid_slot), (0, 'foreign-correlation', valid_slot), (0, 'original-validation', {})]
        for changes in ({'attempted': 1}, {'run_id': 1}, {'attempted': False}):
            cases.append((0, 'original-validation', {**valid_slot, **changes}))
        changed = copy.deepcopy(valid_slot)
        changed['session']['intent']['derived_root'] = '/foreign/package'
        cases.append((0, 'original-validation', changed))
        for sequence, correlation, slot in cases:
            records = index_records()
            records[query] = [(sequence, correlation, admission.canonical(slot).decode())]
            with self.subTest(slot=slot, sequence=sequence, correlation=correlation), self.assertRaises(ValueError):
                check_index(records)


class ManifestRules(IsolatedRules):
    def test_directory_inventory_and_modes_cannot_escape_the_original_archive_capture(self):
        directory = 'installed-sessions/' + 'a' * 64 + '/packages/' + 'b' * 64 + '/host'
        manifest = {'format': recovery.FORMAT, 'suite': admission.SUITE, 'installation': {},
            'engine': None, 'configuration': None, 'stores': {}, 'files': {}, 'directories': {directory: 0o750}}
        found = {'stores': {}, 'files': {}, 'directories': {directory: 0o750}, 'skipped': []}
        with patch.object(Path, 'is_file', return_value=True), \
                patch.object(recovery, 'audit', return_value=found):
            with patch.object(recovery, '_json', return_value=manifest):
                self.assertEqual(recovery.verify('/unit/backup'), manifest)
            for directories in ({'../../escape': 0o700}, {directory: 0o4700}, {directory: True}, {}):
                with self.subTest(directories=directories), \
                        patch.object(recovery, '_json', return_value={**manifest, 'directories': directories}), \
                        self.assertRaises(recovery.RecoveryError):
                    recovery.verify('/unit/backup')
