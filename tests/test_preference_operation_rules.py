"""Preference inspection and resolution policies over literal scoped records."""
import copy
import unittest
from unittest.mock import patch

from cf_workflows import admission, configuration, entries

REPOSITORY = 'github.com/owner/repo'
WHERE = {'repository': REPOSITORY, 'pr': None, 'upstream': None}
INCLUDE = [{'type': 'directory', 'path': 'tests'}]
EXCLUDE = [{'type': 'directory', 'path': 'tests/generated'}]


def preference(ident, text, *, path='tests'):
    return {'id': ident, 'text': text, 'applies_to': ['review'],
            'include': [{'type': 'directory', 'path': path}],
            'exclude': copy.deepcopy(EXCLUDE) if path == 'tests' else [], 'condition': None}


def document():
    value = configuration.empty_configuration()
    value['scopes'] = [{'id': ident, 'selector': selector, 'options': {}, 'permissions': {},
                       'skills': [], 'prompts': [], 'preferences': [record]}
        for ident, selector, record in (
            ('personal', {'kind': 'personal', 'id': 'me'},
             preference('personal-docs', 'Use short sentences.', path='docs')),
            ('repo', {'kind': 'repository', 'id': REPOSITORY},
             preference('saved-review', 'Use unittest setup methods.')),
            ('other', {'kind': 'repository', 'id': 'github.com/owner/other'},
             preference('foreign-tests', 'Foreign repository rule.')))]
    return value


class PreferenceOperationRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            boundary = patch(target, side_effect=AssertionError('preference operation rule attempted I/O: ' + target))
            boundary.start()
            self.addCleanup(boundary.stop)

    def test_inspection_preserves_exact_scope_provenance_and_filters_foreign_repository(self):
        saved = document()
        original = copy.deepcopy(saved)
        checked = configuration.view(saved, WHERE)
        self.assertTrue(checked['valid'])
        self.assertEqual(checked['revision'], saved['revision'])
        self.assertEqual([(item['path'], item['source'], item['record']) for item in checked['preferences']], [
            ('configuration.scopes[0].preferences[0]', 'personal:personal', saved['scopes'][0]['preferences'][0]),
            ('configuration.scopes[1].preferences[0]', 'repository:repo', saved['scopes'][1]['preferences'][0])])
        self.assertEqual(checked['inactive'], ['repository:other'])
        self.assertFalse(any(item['value'] for name, item in checked['values'].items()
                             if name.startswith('permissions.')))
        checked['preferences'][0]['record']['text'] = 'Changed returned view.'
        checked['preferences'][1]['record']['include'].append({'type': 'directory', 'path': 'src'})
        self.assertEqual(saved, original)

    def test_invented_answer_cannot_resolve_the_exact_saved_review_preference(self):
        saved = document()
        original = copy.deepcopy(saved)
        operation = {'op': 'set_preference', 'scope': 'repo', 'record': {
            'text': 'Use pytest fixtures.', 'include': INCLUDE, 'exclude': EXCLUDE, 'applies_to': ['review']}}
        revised, changes = configuration.apply_operations(saved, [operation], 'dk-preferences', WHERE,
            entries.check_options('dk-preferences', None))
        found = configuration.overlaps(revised, changes, WHERE)
        self.assertEqual([(pair['change'], pair['with']) for pair in found], [('operations[0]', 'saved-review')])
        self.assertEqual([item['scope'] for item in found[0]['records']], ['repo', 'repo'])
        self.assertEqual(configuration.check_resolutions([], found, set()), found)
        resolution = {'change': 'operations[0]', 'with': 'saved-review', 'outcome': 'resolved',
                      'reason': 'Use the recorded answer.', 'answers': ['invented']}
        for known in (set(), {'original-replace-answer'}):
            with self.subTest(known=known), self.assertRaises(admission.AdmissionError) as raised:
                configuration.check_resolutions([resolution], found, known)
            self.assertEqual(raised.exception.path, 'proposal.resolutions[0].answers')
        settled = {**resolution, 'answers': ['original-replace-answer']}
        self.assertEqual(configuration.check_resolutions([settled], found, {'original-replace-answer'}), [])
        self.assertEqual(saved, original)
