"""Original preferences procedures through the public installed change route.

Engine captures, native outputs and gates are SCRIPTED fail-closed ports. The
public dispatch, typed operations, store/CAS, ledger and suite recovery are real.
No engine/provider/runtime or current released-host qualification is claimed.
"""
from contextlib import closing
import copy
import unittest
from unittest.mock import patch

from cf_workflows import acceptance, admission, configuration, installed_configuration, recovery
from tests import test_installed_configuration as original


REPOSITORY = 'github.com/owner/repo'
INCLUDE = [{'type': 'directory', 'path': 'tests'}]
EXCLUDE = [{'type': 'directory', 'path': 'tests/generated'}]
ORIGINAL_ID = 'saved-review'


def scope(ident, selector, records):
    return {'id': ident, 'selector': selector, 'options': {}, 'permissions': {},
            'skills': [], 'prompts': [], 'preferences': records}


def preference(ident=ORIGINAL_ID, text='Use unittest setup methods.'):
    return {'id': ident, 'text': text, 'applies_to': ['review'],
            'include': copy.deepcopy(INCLUDE), 'exclude': copy.deepcopy(EXCLUDE), 'condition': None}


class InstalledPreferencesOperations(unittest.TestCase):
    def setUp(self):
        # Reuse only the existing fixture lifecycle, never inherit sibling tests.
        original.InstalledConfiguration.setUp(self)

    def context(self, instruction, ident, *, options=None):
        request = {'repository': REPOSITORY, 'logical_run': ident, 'instructions': instruction}
        value = original.InstalledConfiguration.context(self, request_id=ident,
            skill='dk-preferences', request=request)
        if options is not None:
            value['request']['inputs']['input']['options'] = options
            value['scope']['request_digest'] = admission.digest(value['request']['inputs'])
        return value

    def dispatch(self, context):
        return original.InstalledConfiguration.dispatch(self, context)

    def store(self):
        return original.InstalledConfiguration.store(self)

    def ledger(self):
        return original.InstalledConfiguration.ledger(self)

    def seed(self):
        document = configuration.empty_configuration()
        document['scopes'] = [
            scope('personal', {'kind': 'personal', 'id': 'me'}, [preference('personal-docs', 'Use short sentences.') | {
                'include': [{'type': 'directory', 'path': 'docs'}], 'exclude': []}]),
            scope('repo', {'kind': 'repository', 'id': REPOSITORY}, [preference()]),
            scope('other', {'kind': 'repository', 'id': 'github.com/owner/other'},
                  [preference('foreign-tests', 'Foreign repository rule.')])]
        admission.check_configuration(document)
        self.store().write(None, document)
        return self.store().read()

    def saved_bytes(self):
        return acceptance.locations()['configuration'].read_bytes()

    def writes(self):
        with closing(self.ledger()) as ledger:
            return copy.deepcopy(ledger.writes())

    def write_count(self):
        return len(self.writes())

    def backup_restore(self, destination):
        state = self.base / 'state'
        saved = acceptance.locations()['configuration']
        manifest = recovery.backup(state, destination, configuration=saved)
        recovery._discard_tree(state)
        recovery._discard_tree(self.base / 'config')
        recovery.restore(destination, state, configuration=saved)
        return manifest

    def test_list_and_inspect_preserve_scoped_provenance_without_saving(self):
        document = self.seed()
        before = self.saved_bytes()
        expected = [
            ('configuration.scopes[0].preferences[0]', 'personal:personal', document['scopes'][0]['preferences'][0]),
            ('configuration.scopes[1].preferences[0]', 'repository:repo', document['scopes'][1]['preferences'][0])]
        summaries, assignments = [], []
        def inspect(task):
            assignments.append(copy.deepcopy(task))
            view = task['context']['view']
            summaries.append('\n'.join(v['path'] + ': ' + v['record']['text'] for v in view['preferences']))
            return {'outcome': 'cancelled', 'summary': summaries[-1], 'operations': [],
                    'questions': [], 'resolutions': []}
        self.engine.outputs = [inspect]
        context = self.context('List my applicable preferences and inspect their exact scopes.', 'inspect-original')
        with patch.object(installed_configuration.ConfigurationStore, 'write',
                side_effect=AssertionError('inspection must not write')):
            result = self.dispatch(context)
        self.assertEqual(result['status'], 'cancelled', result)
        self.assertEqual(result['summary'], summaries[0])
        [task] = assignments
        self.assertEqual((task['skill'], task['mode'], task['writes'], task['publication']),
            ('cf-workflows:dk-preferences', 'change', False, False))
        self.assertEqual(task['context']['configuration'], document)
        view = task['context']['view']
        self.assertTrue(view['valid'])
        self.assertEqual(view['revision'], document['revision'])
        self.assertEqual([(v['path'], v['source'], v['record']) for v in view['preferences']], expected)
        self.assertEqual(view['inactive'], ['repository:other'])
        self.assertEqual(self.saved_bytes(), before)
        self.assertEqual(self.writes(), [])
        self.assertEqual((self.engine.calls['start_configuration'], self.engine.calls['start_validation'],
                          self.engine.calls['start_clarification'], self.engine.calls['pure_workflow']), (1, 0, 0, 0))
        self.assertEqual(self.engine.questions, {})
        self.assertNotIn('readback', result)
        self.assertNotIn('write', result)
        self.assertFalse(any(self.store().read()['scopes'][1]['permissions'].values()))

    def test_update_keeps_original_modes_and_remove_reentry_restores_exact_write(self):
        document = self.seed()
        updated_text = 'Use unittest setup methods for shared test setup.'
        operation = {'op': 'set_preference', 'scope': 'repo', 'record': {
            'id': ORIGINAL_ID, 'text': updated_text, 'include': INCLUDE, 'exclude': EXCLUDE}}
        self.engine.outputs = [original.proposal(operation)]
        self.engine.verdicts = [original.accepted]
        context = self.context('Update this exact saved review preference.', 'update-original',
                               options={'default_applies_to': ['implementation']})
        self.engine.lose.add('configuration')
        first = self.dispatch(context)
        self.assertEqual(first['status'], 'waiting', first)
        self.assertEqual(self.store().read(), document)
        self.assertEqual(self.write_count(), 0)
        original_runs = copy.deepcopy(self.engine.runs)
        self.backup_restore(self.base / 'update-backup')
        self.engine.lose.clear()
        updated = self.dispatch(context)
        self.assertEqual(updated['status'], 'applied', updated)
        [record] = updated['readback']['preferences']
        self.assertEqual((record['id'], record['text'], record['applies_to'], record['include'],
                          record['exclude'], record['condition']),
                         (ORIGINAL_ID, updated_text, ['review'], INCLUDE, EXCLUDE, None))
        self.assertEqual(self.engine.calls['start_configuration'], 1)
        self.assertTrue(all(self.engine.runs[k] == v for k, v in original_runs.items()))
        self.assertEqual(self.write_count(), 1)
        saved = self.saved_bytes()
        reopened = self.dispatch(context)
        self.assertEqual(reopened['write']['intent_id'], updated['write']['intent_id'])
        self.assertEqual(self.saved_bytes(), saved)
        self.assertEqual(self.engine.calls['start_configuration'], 1)
        self.engine.outputs = [original.proposal({'op': 'remove_preference', 'scope': 'repo', 'id': ORIGINAL_ID})]
        self.engine.verdicts = [original.accepted]
        remove = self.context('Remove only this exact saved review preference.', 'remove-original')
        removed = self.dispatch(remove)
        self.assertEqual(removed['status'], 'applied', removed)
        self.assertEqual(removed['readback']['removed'], [ORIGINAL_ID])
        self.assertEqual(removed['readback']['preferences'], [])
        after = self.store().read()
        self.assertEqual(after['scopes'][1]['preferences'], [])
        self.assertEqual((after['scopes'][0], after['scopes'][2]),
                         (document['scopes'][0], document['scopes'][2]))
        self.assertEqual(self.write_count(), 2)
        engine_before = copy.deepcopy(self.engine.runs)
        intents = self.writes()
        self.backup_restore(self.base / 'remove-backup')
        restored = self.dispatch(remove)
        self.assertEqual(restored['write']['intent_id'], removed['write']['intent_id'])
        self.assertEqual(self.store().read(), after)
        self.assertEqual(self.engine.runs, engine_before)
        self.assertEqual(self.writes(), intents)
        self.assertEqual([i['dispatches'] for i in intents], [1, 1])
        self.assertEqual((self.engine.calls['start_configuration'], self.engine.calls['start_validation'],
                          self.engine.calls['start_clarification']), (2, 2, 0))

    def test_contradiction_wait_and_recorded_answer_survive_suite_restore(self):
        document = self.seed()
        before = self.saved_bytes()
        new = {'op': 'set_preference', 'scope': 'repo', 'record': {
            'text': 'Use pytest fixtures for shared test setup.', 'include': INCLUDE,
            'exclude': EXCLUDE, 'applies_to': ['review']}}
        self.engine.outputs = [original.proposal(new)]
        context = self.context('Prefer pytest fixtures in tests instead.', 'overlap-original')
        waiting = self.dispatch(context)
        self.assertEqual(waiting['status'], 'waiting', waiting)
        self.assertEqual(self.saved_bytes(), before)
        self.assertEqual(self.writes(), [])
        self.assertEqual((self.engine.calls['start_configuration'], self.engine.calls['start_clarification'],
                          self.engine.calls['start_validation']), (1, 1, 0))
        original_question = copy.deepcopy(next(iter(self.engine.questions.values())))
        original_runs = copy.deepcopy(self.engine.runs)
        self.backup_restore(self.base / 'waiting-backup')
        repeated = self.dispatch(context)
        self.assertEqual(repeated['status'], 'waiting', repeated)
        self.assertEqual(repeated['gate']['gate_id'], original_question['gate_id'])
        self.assertEqual(self.engine.runs, original_runs)
        self.assertEqual(self.saved_bytes(), before)
        question = next(iter(self.engine.questions.values()))
        question.update(state='accepted', answer={'evidence_id': question['evidence_id'],
            'answer_id': 'original-replace-answer', 'value': 'Replace only the saved unittest preference.'})
        resolved = original.proposal({'op': 'remove_preference', 'scope': 'repo', 'id': ORIGINAL_ID}, new)
        resolved['resolutions'] = [{'change': 'operations[1]', 'with': ORIGINAL_ID, 'outcome': 'resolved',
            'reason': 'Original recorded answer replaces the old preference.', 'answers': ['original-replace-answer']}]
        self.engine.outputs = [resolved]
        self.engine.verdicts = [original.accepted]
        result = self.dispatch(context)
        self.assertEqual(result['status'], 'applied', result)
        self.assertEqual(result['readback']['removed'], [ORIGINAL_ID])
        [replacement] = self.store().read()['scopes'][1]['preferences']
        self.assertEqual(replacement['text'], new['record']['text'])
        self.assertNotEqual(replacement['id'], ORIGINAL_ID)
        self.assertEqual(self.engine.calls['start_clarification'], 1)
        answered = [task for task in self.engine.tasks
                    if task.get('skill') == 'cf-workflows:dk-preferences' and task['clarifications']]
        self.assertEqual(len(answered), 1)
        self.assertEqual(answered[0]['clarifications'][0]['answer_id'], 'original-replace-answer')
        self.assertEqual(self.write_count(), 1)
        self.assertEqual(self.store().read()['scopes'][0], document['scopes'][0])
        self.assertEqual(self.store().read()['scopes'][2], document['scopes'][2])

    def test_invented_answer_never_resolves_contradiction_or_saves(self):
        self.seed()
        before = self.saved_bytes()
        output = original.proposal({'op': 'set_preference', 'scope': 'repo', 'record': {
            'text': 'Use pytest fixtures.', 'include': INCLUDE, 'exclude': EXCLUDE, 'applies_to': ['review']}})
        output['resolutions'] = [{'change': 'operations[0]', 'with': ORIGINAL_ID, 'outcome': 'resolved',
            'reason': 'Assumed answer.', 'answers': ['invented']}]
        self.engine.outputs = [output]
        result = self.dispatch(self.context('Replace the test preference.', 'invented-answer'))
        self.assertEqual(result['status'], 'rejected', result)
        self.assertEqual(result['error']['path'], 'proposal.resolutions[0].answers')
        self.assertEqual(self.saved_bytes(), before)
        self.assertEqual(self.writes(), [])
        self.assertEqual((self.engine.calls['start_configuration'], self.engine.calls['start_validation'],
                          self.engine.calls['start_clarification'], self.engine.calls['pure_workflow']), (1, 0, 0, 0))
        self.assertEqual(self.engine.questions, {})


if __name__ == '__main__':
    unittest.main()
