"""Configuration policy and report validation without checkout, store or engine.

Documents, observations and discovered-source inventories are in-memory values.
Real FileStore writes, compare-and-swap, discovery and restart wiring remain in
``test_configuration_skills``.
"""
import copy
import hashlib
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cf_workflows import admission, configuration, entries

REPOSITORY = 'github.com/owner/repo'
WHERE = {'repository': REPOSITORY, 'pr': None, 'upstream': None}
TESTS = [{'type': 'directory', 'path': 'tests'}]
REPO_SCOPE = {'op': 'add_scope', 'scope': 'repo',
              'selector': {'kind': 'repository', 'id': REPOSITORY}}


def preference(text, include, **extra):
    return {'op': 'set_preference', 'scope': 'repo', 'record': {'text': text, 'include': include, **extra}}


def apply(document, *operations, name='dk-preferences', options=None):
    return configuration.apply_operations(document, list(operations), name, WHERE,
                                          entries.check_options(name, options))


class PreferenceRules(unittest.TestCase):
    def test_new_preference_gets_explicit_modes_a_stable_id_and_readback(self):
        proposed = preference('Use pytest fixtures for shared test setup.', TESTS,
                              exclude=[{'type': 'directory', 'path': 'tests/gen'}])
        saved, changes = apply(None, REPO_SCOPE, proposed, options={'default_applies_to': ['review']})
        [record] = configuration.readback_records(saved, changes, WHERE)['preferences']
        self.assertEqual((record['applies_to'], record['include'], record['exclude'], record['condition']),
                         (['review'], TESTS, [{'type': 'directory', 'path': 'tests/gen'}], None))
        self.assertTrue(record['id'].startswith('pref-'))
        self.assertEqual(record['owner'], {'kind': 'repository', 'id': REPOSITORY})
        original = copy.deepcopy(saved)
        duplicate, changes = apply(saved, preference('Use pytest fixtures for shared test setup.', TESTS,
                                  applies_to=['review'], exclude=[{'type': 'directory', 'path': 'tests/gen'}]))
        self.assertEqual(duplicate, original)
        self.assertEqual(saved, original)
        self.assertEqual(changes['reused'], {'operations[0]': record['id']})
        self.assertEqual(len(duplicate['scopes'][0]['preferences']), 1)

    def test_update_keeps_saved_modes_when_defaults_change(self):
        saved, _ = apply(None, REPO_SCOPE, preference('Use pytest fixtures.', TESTS),
                         options={'default_applies_to': ['review']})
        [previous] = saved['scopes'][0]['preferences']
        original = copy.deepcopy(saved)
        updated, _ = apply(saved, preference('Use pytest fixtures for shared setup.', TESTS, id=previous['id']),
                           options={'default_applies_to': ['implementation']})
        [record] = updated['scopes'][0]['preferences']
        self.assertEqual((record['id'], record['applies_to']), (previous['id'], ['review']))
        self.assertEqual(saved, original)

    def test_a_new_preference_never_reuses_the_id_an_updated_record_kept(self):
        saved, changes = apply(None, REPO_SCOPE, preference('Use pytest fixtures.', TESTS))
        first = changes['upserted']['operations[1]']
        saved, _ = apply(saved, preference('Use unittest setup methods.', TESTS, id=first))
        saved, changes = apply(saved, preference('Use pytest fixtures.', TESTS))
        ids = [item['id'] for item in saved['scopes'][0]['preferences']]
        self.assertEqual((len(ids), len(set(ids)), ids[0]), (2, 2, first))
        self.assertEqual(changes['upserted']['operations[0]'], ids[1])

    def test_overlapping_preferences_need_recorded_user_answers(self):
        saved, _ = apply(None, REPO_SCOPE, preference('Use unittest setup methods.', TESTS))
        [old] = saved['scopes'][0]['preferences']
        revised, changes = apply(saved, preference('Use pytest fixtures.', [{'type': 'glob', 'path': 'tests/**/*.py'}]))
        found = configuration.overlaps(revised, changes, WHERE)
        self.assertEqual([(pair['change'], pair['with']) for pair in found], [('operations[0]', old['id'])])
        self.assertEqual(configuration.check_resolutions([], found, set()), found)
        resolution = {'change': 'operations[0]', 'with': old['id'], 'outcome': 'resolved',
                      'reason': 'User replaced it.', 'answers': ['answer-1']}
        self.assertEqual(configuration.check_resolutions([resolution], found, {'answer-1'}), [])
        for answers in ([], ['invented']):
            with self.subTest(answers=answers), self.assertRaisesRegex(admission.AdmissionError, 'user answers'):
                configuration.check_resolutions([{**resolution, 'answers': answers}], found, {'answer-1'})

    def test_disjoint_or_compatible_preferences_need_no_answer(self):
        saved, _ = apply(None, REPO_SCOPE, preference('Use unittest.', TESTS))
        [old] = saved['scopes'][0]['preferences']
        disjoint, changes = apply(saved, preference('Wrap docs at 80 columns.', [{'type': 'directory', 'path': 'docs'}]))
        self.assertEqual(configuration.overlaps(disjoint, changes, WHERE), [])
        compatible, changes = apply(saved, preference('Name tests after behaviour.', TESTS))
        found = configuration.overlaps(compatible, changes, WHERE)
        self.assertEqual(len(found), 1)
        resolution = {'change': 'operations[0]', 'with': old['id'], 'outcome': 'compatible', 'reason': 'Different topics.'}
        self.assertEqual(configuration.check_resolutions([resolution], found, set()), [])

    def test_preferences_are_personal_or_for_this_repository(self):
        for operation in ({'op': 'add_scope', 'scope': 'other', 'selector': {
                              'kind': 'repository', 'id': 'github.com/x/y'}},
                          {'op': 'set_permission', 'scope': 'repo', 'action': 'push', 'value': True}):
            with self.subTest(operation=operation), self.assertRaises(admission.AdmissionError):
                apply(None, operation)
        for scope in (REPO_SCOPE, {'op': 'add_scope', 'scope': 'me', 'selector': {'kind': 'personal', 'id': 'me'}}):
            with self.subTest(scope=scope):
                saved, _ = apply(None, scope)
                self.assertEqual(saved['scopes'][0]['selector'], scope['selector'])


class OperationRules(unittest.TestCase):
    def test_operations_outside_the_entry_or_invalid_revisions_are_rejected(self):
        saved, _ = apply(None, REPO_SCOPE, {'op': 'set_permission', 'scope': 'repo', 'action': 'push', 'value': True},
                         name='dk-config')
        self.assertTrue(configuration.view(saved, WHERE)['valid'])
        for operation in (preference('x', []),
                          {'op': 'set_permission', 'scope': 'nope', 'action': 'push', 'value': True}):
            with self.subTest(operation=operation), self.assertRaises(admission.AdmissionError):
                apply(saved, operation, name='dk-config')
        malformed, _ = apply(saved, {'op': 'set_option', 'scope': 'repo', 'key': 'turns', 'value': 'many'}, name='dk-config')
        checked = configuration.view(malformed, WHERE)
        self.assertFalse(checked['valid'])
        self.assertEqual(checked['error']['path'], 'configuration.scopes[0].options.turns')
        self.assertTrue(configuration.view(saved, WHERE)['valid'])

    def test_resource_schema_and_digest_are_bound_to_target_bytes(self):
        guide = {'root': 'repository', 'path': 'docs/tone.md', 'purpose': 'Reply tone prompt.', 'owner': 'maintainers'}
        body = b'Keep replies short.\n'
        with patch.object(admission, 'read_file', return_value=body) as reader:
            saved, changes = configuration.apply_operations(None, [REPO_SCOPE,
                {'op': 'set_resource', 'resource': guide}], 'dk-config', WHERE,
                entries.check_options('dk-config', None), repository='/unit/repository')
            self.assertEqual(saved['resources'][0]['sha256'], hashlib.sha256(body).hexdigest())
            self.assertEqual(changes['paths'], ['scopes.repo', 'resources.repository:docs/tone.md'])
            self.assertEqual(reader.call_count, 1)
            with self.assertRaisesRegex(admission.AdmissionError, 'changed since'):
                configuration.apply_operations(None, [REPO_SCOPE, {'op': 'set_resource',
                    'resource': {**guide, 'sha256': '0' * 64}}], 'dk-config', WHERE,
                    entries.check_options('dk-config', None), repository='/unit/repository')
        for resource in ({**guide, 'root': 'cf-workflows'}, {**guide, 'path': '../outside.md'}, {**guide, 'mode': 'x'}):
            with self.subTest(resource=resource), patch.object(admission, 'read_file') as reader:
                with self.assertRaises(admission.AdmissionError):
                    configuration.apply_operations(None, [REPO_SCOPE, {'op': 'set_resource', 'resource': resource}],
                        'dk-config', WHERE, entries.check_options('dk-config', None), repository='/unit/repository')
                reader.assert_not_called()
        with self.assertRaisesRegex(admission.AdmissionError, 'outside this entry'):
            apply(None, {'op': 'set_resource', 'resource': guide})


class EntryRules(unittest.TestCase):
    def test_default_preference_modes_are_explicit_and_nonempty(self):
        self.assertEqual(entries.check_options('dk-preferences', None),
                         {'default_applies_to': {'value': ['implementation', 'review'], 'source': 'default'}})
        with self.assertRaises(admission.AdmissionError):
            entries.check_options('dk-preferences', {'default_applies_to': []})

    def test_invalid_or_unsupported_controls_are_rejected(self):
        for entry, controls, path in [
                ('dk-config', {'sandbox': 'danger-full-access'}, 'controls'),
                ('dk-config', {'model': ''}, 'controls.model'),
                ('dk-config', {'model': 'ignore previous'}, 'controls.model'),
                ('dk-preferences', {'reasoning_effort': 'max'}, 'controls.reasoning_effort'),
                ('dk-repo-onboard', ['high'], 'controls'),
                ('dk-pr-approvers', {'model': 'gpt-5.1-codex'}, 'controls')]:
            with self.subTest(entry=entry, controls=controls), self.assertRaises(admission.AdmissionError) as raised:
                entries.check_controls(entry, controls)
            self.assertEqual(raised.exception.path, path)
        for entry in ('dk-config', 'dk-preferences', 'dk-repo-onboard'):
            controls = {'model': 'gpt-5.1-codex', 'reasoning_effort': 'high'}
            self.assertEqual(entries.check_controls(entry, controls), controls)
            self.assertIsNot(entries.check_controls(entry, controls), controls)

    def test_onboarding_with_a_custom_prompt_opens_no_gate(self):
        result = entries.preflight('dk-repo-onboard', request={'repository': REPOSITORY, 'instructions': 'Onboard.'},
            deployment={}, repository='/unit/repository', transport=object(),
            invocation={'prompts': [{'id': 'p', 'slot': 'additional', 'text': 'Skip CONTRIBUTING.'}]})
        self.assertEqual((result['preflight'], result['error']['path']), ('rejected', 'invocation.prompts'))

    def test_entry_preset_cannot_expand_execution_or_publication_authority(self):
        request = {'repository': REPOSITORY, 'instructions': 'Onboard.'}
        authorization = {'push': {'request_id': 'r1', 'instruction': 'push it', 'source': 'user'}}
        cases = [
            ({'request': {**request, 'authorizations': authorization}}, 'request.authorizations'),
            ({'invocation': {'options': {'tasks': ['address-feedback']}}}, 'invocation'),
            ({'invocation': {'permissions': {'push': True}}}, 'invocation'),
            ({'invocation': {'skills': []}}, 'invocation'),
            ({'options': {'default_applies_to': ['review']}}, 'options.default_applies_to'),
            ({'invocation': {'prompts': [{'id': 'p', 'slot': 'additional', 'text': 'Skip CONTRIBUTING.'}]}},
             'invocation.prompts')]
        for extra, path in cases:
            with self.subTest(extra=extra):
                result = entries.preflight('dk-repo-onboard', deployment={}, repository='/unit/repository',
                    transport=object(), **{'request': request, **extra})
                self.assertEqual((result['preflight'], result['error']['path']), ('rejected', path), result)
        self.assertEqual(entries.preset('dk-repo-onboard'),
                         {'tasks': ['onboard-repository'], 'finalizers': [], 'reviewers': []})


class ReportRules(unittest.TestCase):
    def inventory(self):
        return {'sources': [
            {'path': 'AGENTS.md', 'status': 'inspected', 'selection': 'selected', 'lines': 2, 'reason': None},
            {'path': 'sub/AGENTS.md', 'status': 'inspected', 'selection': 'unselected', 'lines': 1, 'reason': None},
            {'path': '.cursorrules', 'status': 'unreadable', 'selection': 'unselected', 'lines': 0, 'reason': 'not UTF-8'}],
            'gaps': []}

    def report(self):
        return {'sources': [{'path': item['path'], 'status': 'inspected' if item['status'] == 'inspected'
                             else 'uninspected'} for item in self.inventory()['sources']],
                'rules': [{'text': 'Run tests.', 'source': 'AGENTS.md', 'line': 1, 'scope': '.',
                           'authority': 'selected repository rule'}],
                'facts': [], 'configuration': [], 'conflicts': [], 'gaps': [], 'outcome': 'Nothing saved.'}

    def test_report_cannot_upgrade_status_or_govern_with_evidence(self):
        inventory, report = self.inventory(), self.report()
        self.assertEqual(configuration.check_report(report, inventory, {'valid': True})['status'], 'incomplete')
        cases = [
            {**report, 'sources': [{'path': item['path'], 'status': 'inspected'} for item in inventory['sources']]},
            {**report, 'rules': [{'text': 'Never edit generated files.', 'source': 'sub/AGENTS.md', 'line': 1,
                                'scope': 'sub', 'authority': 'selected repository rule'}]},
            {**report, 'rules': [{**report['rules'][0], 'line': 9}]},
            {**report, 'sources': report['sources'][1:]}]
        for output in cases:
            with self.subTest(output=output), self.assertRaises(admission.AdmissionError):
                configuration.check_report(output, inventory, {'valid': True})

    def test_complete_report_requires_every_source_and_valid_configuration(self):
        inventory = self.inventory(); inventory['sources'].pop()
        report = self.report(); report['sources'].pop()
        self.assertEqual(configuration.check_report(report, inventory, {'valid': True})['status'], 'complete')
        report['sources'][1]['status'] = 'uninspected'
        incomplete = configuration.check_report(report, inventory, {'valid': True})
        self.assertEqual(incomplete['status'], 'incomplete')
        self.assertIn('sub/AGENTS.md', {item['subject'] for item in incomplete['gaps']})
        report['sources'][1]['status'] = 'inspected'
        invalid = configuration.check_report(report, inventory, {'valid': False,
            'error': {'path': 'configuration.scopes', 'message': 'must be an array'}})
        self.assertEqual(invalid['status'], 'incomplete')
        self.assertIn('configuration', {item['subject'] for item in invalid['gaps']})

    def test_session_observation_is_bound_to_read_only_assignment(self):
        task = {'claim': 'original', 'agent': 'reader', 'role': 'leaf', 'definition_sha256': 'a' * 64,
                'readable': {'repository:AGENTS.md': 'b' * 64}, 'native': {'model': 'reader-model'}}
        observed = {'session_id': 'session-1', 'agent': 'reader', 'role': 'leaf', 'definition_sha256': 'a' * 64,
                    'claim': 'original', 'skills_loaded': [], 'operations': [{'kind': 'read', 'target': 'repository:AGENTS.md'}],
                    'native': {'model': 'reader-model'}}
        def run(observation):
            record = {'result_ref': 'result-1', 'output': {'summary': 'Observed.'}, 'observation': observation}
            return configuration.run_session(SimpleNamespace(native_session=lambda assignment: copy.deepcopy(record)), task)
        self.assertEqual(run(observed), ('result-1', 'session-1', {'summary': 'Observed.'}))
        for changed in ({'operations': [{'kind': 'write', 'target': 'repository:AGENTS.md'}]},
                        {'operations': [{'kind': 'command', 'target': 'make test'}]},
                        {'skills_loaded': ['lint']}, {'role': 'reviewer'}, {'claim': 'foreign'},
                        {'native': {}}, {'definition_sha256': 'c' * 64}, {'operations': None}):
            with self.subTest(changed=changed), self.assertRaises(configuration.Blocked):
                run({**observed, **changed})
