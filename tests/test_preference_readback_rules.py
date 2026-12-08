"""Preference update and public readback rules over literal configuration values."""
import copy
import unittest
from unittest.mock import patch

from cf_workflows import admission, configuration


REPOSITORY = 'github.com/fixture/repository'
OLD_TEXT = 'Use unittest setup methods.'
NEW_TEXT = 'Use unittest setup methods for shared test setup.'


def seed_document():
    return {'schema_version': 1, 'kind': 'configuration', 'suite': 'cf-workflows',
        'revision': 'rev_literal', 'resources': [],
        'admission': {'structural': 'pending', 'semantic': None, 'request_id': None,
            'context_digest': None, 'resource_digest': None, 'capability_digest': None, 'evidence_refs': []},
        'scopes': [
            {'id': 'personal', 'selector': {'kind': 'personal', 'id': 'me'}, 'options': {},
             'permissions': {}, 'skills': [], 'prompts': [], 'preferences': []},
            {'id': 'repo', 'selector': {'kind': 'repository', 'id': REPOSITORY}, 'options': {},
             'permissions': {}, 'skills': [], 'prompts': [], 'preferences': [{
                 'id': 'saved-review', 'text': OLD_TEXT, 'applies_to': ['review'],
                 'include': [{'type': 'directory', 'path': 'tests'}],
                 'exclude': [{'type': 'directory', 'path': 'tests/generated'}], 'condition': None}]}]}


def update(document=None, record=None, scope='repo'):
    if record is None:
        record = {'id': 'saved-review', 'text': NEW_TEXT,
                  'include': [{'type': 'directory', 'path': 'tests'}],
                  'exclude': [{'type': 'directory', 'path': 'tests/generated'}]}
    return configuration.apply_operations(seed_document() if document is None else document,
        [{'op': 'set_preference', 'scope': scope, 'record': record}], 'dk-preferences',
        {'repository': REPOSITORY}, {'default_applies_to': {'value': ['implementation']}},
        repository=REPOSITORY)


def readback(document, changes):
    return configuration.readback_records(document, changes,
        {'repository': REPOSITORY, 'pr': None, 'upstream': None})


def produced_values():
    """Actual producer values for the separate authored-source comparator contract."""
    before = seed_document()
    revised, changes = update(before)
    [saved] = readback(revised, changes)['preferences']
    expected = {**before['scopes'][1]['preferences'][0], 'text': NEW_TEXT}
    return before, revised, saved, expected


class PreferenceReadbackRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('preference readback rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

    def test_update_preserves_identity_review_mode_and_saved_shape(self):
        before = seed_document()
        original = copy.deepcopy(before)
        revised, changes = update(before)
        expected = {'id': 'saved-review', 'text': NEW_TEXT, 'applies_to': ['review'],
            'include': [{'type': 'directory', 'path': 'tests'}],
            'exclude': [{'type': 'directory', 'path': 'tests/generated'}], 'condition': None}
        self.assertEqual(before, original)
        self.assertEqual(revised['scopes'][0], original['scopes'][0])
        self.assertEqual(revised['scopes'][1], {**original['scopes'][1], 'preferences': [expected]})
        self.assertEqual(changes, {'upserted': {'operations[0]': 'saved-review'}, 'removed': [],
            'reused': {}, 'paths': ['scopes.repo.preferences.saved-review']})
        self.assertEqual(readback(revised, changes), {'revision': 'rev_literal',
            'paths': ['scopes.repo.preferences.saved-review'], 'removed': [], 'values': {},
            'preferences': [{'scope': 'repo', 'owner': {'kind': 'repository', 'id': REPOSITORY}, **expected}]})

    def test_defaults_apply_to_new_records_and_legacy_updates_keep_both_modes(self):
        for previous, modes in ((False, ['implementation']), (True, ['implementation', 'review'])):
            before = seed_document()
            record = {'text': 'A distinct preference.', 'include': [{'type': 'directory', 'path': 'src'}]}
            if previous:
                before['scopes'][1]['preferences'][0].pop('applies_to')
                record['id'] = 'saved-review'
            with self.subTest(previous=previous):
                revised, changes = update(before, record)
                [saved] = readback(revised, changes)['preferences']
                self.assertEqual(saved['applies_to'], modes)
                self.assertEqual(saved['scope'], 'repo')
                self.assertEqual(saved['owner'], {'kind': 'repository', 'id': REPOSITORY})
                self.assertEqual(saved['exclude'], [])
                self.assertIsNone(saved['condition'])

    def test_explicit_mode_wins_and_updates_require_the_saved_id_in_the_named_scope(self):
        record = {'id': 'saved-review', 'text': NEW_TEXT, 'applies_to': ['implementation'],
                  'include': [{'type': 'directory', 'path': 'tests'}]}
        revised, changes = update(record=record)
        self.assertEqual(readback(revised, changes)['preferences'][0]['applies_to'], ['implementation'])
        for scope, ident in (('personal', 'saved-review'), ('repo', 'foreign-id')):
            with self.subTest(scope=scope, ident=ident), self.assertRaisesRegex(
                    admission.AdmissionError, 'existing preference in this scope'):
                update(record={**record, 'id': ident}, scope=scope)

    def test_readback_uses_each_persisted_owner_and_only_changed_existing_records(self):
        document = seed_document()
        document['scopes'][0]['preferences'] = [{
            'id': 'personal-record', 'text': 'A personal preference.', 'applies_to': ['implementation'],
            'include': [{'type': 'directory', 'path': 'src'}], 'exclude': [], 'condition': None}]
        changes = {'upserted': {'operations[0]': 'saved-review', 'operations[1]': 'absent'},
            'reused': {'operations[2]': 'personal-record', 'operations[3]': 'saved-review'},
            'removed': ['saved-review', 'gone'], 'paths': ['a', 'b']}
        output = readback(document, changes)
        self.assertEqual(output['preferences'], [
            {'scope': 'personal', 'owner': {'kind': 'personal', 'id': 'me'},
             **document['scopes'][0]['preferences'][0]},
            {'scope': 'repo', 'owner': {'kind': 'repository', 'id': REPOSITORY},
             **document['scopes'][1]['preferences'][0]}])
        self.assertEqual(output['removed'], ['gone'])
        self.assertEqual(output['paths'], ['a', 'b'])
        self.assertEqual(readback(document, {'upserted': {}, 'reused': {}, 'removed': [], 'paths': []})[
            'preferences'], [])

    def test_duplicate_update_reuses_the_saved_record_and_reports_removed_identity(self):
        before = seed_document()
        duplicate = {**copy.deepcopy(before['scopes'][1]['preferences'][0]),
                     'id': 'already-saved', 'text': NEW_TEXT}
        before['scopes'][1]['preferences'].append(duplicate)
        revised, changes = update(before)
        self.assertEqual(changes, {'upserted': {}, 'removed': ['saved-review'],
                                  'reused': {'operations[0]': 'already-saved'}, 'paths': []})
        self.assertEqual(revised['scopes'][1]['preferences'], [duplicate])
        self.assertEqual(readback(revised, changes)['preferences'], [
            {'scope': 'repo', 'owner': {'kind': 'repository', 'id': REPOSITORY}, **duplicate}])
        self.assertEqual(readback(revised, changes)['removed'], ['saved-review'])
