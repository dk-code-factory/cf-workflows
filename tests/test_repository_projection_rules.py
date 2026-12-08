"""Repository-only projection and authority rules over resolved literal values."""
import copy
import unittest
from unittest.mock import patch

from cf_workflows import admission, dk_pr_fix, drafting
from tests.test_fix_entry_rules import snapshot as local_values


def snapshot():
    value = local_values()
    value['request'] = {'pr': None, 'upstream': None, 'repository': 'github.com/owner/repo',
        'original_instructions': 'Write the local changes.', 'logical_run': 'unit-repo', 'authorizations': {}}
    task = {'id': 'draft', 'adapter': 'draft-commit-message', 'kind': 'task', 'writes': False,
            'definition': 'leaf', 'resources': []}
    value['plan'] = {'tasks': [task], 'stages': [{'id': 'stage_1', 'kind': 'tasks', 'phase': 'tasks', 'groups': [['draft']]}]}
    adapter = value['adapters'].pop('address-feedback')
    value['adapters'] = {'draft-commit-message': {**adapter, 'kind': 'inspection', 'writes': False}}
    value['options']['tasks']['value'] = ['draft-commit-message']
    return value


class RepositoryProjectionRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('repository projection attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

    def test_nonempty_authorization_and_effective_writes_refuse_before_projection(self):
        value = snapshot()
        drafting._repository_projection(value)
        changed = copy.deepcopy(value)
        changed['request']['authorizations'] = {'push': {'request_id': 'foreign', 'instruction': 'push', 'source': 'fixture'}}
        with self.assertRaises(admission.AdmissionError):
            drafting._repository_projection(changed)
        for action in admission.ACTIONS:
            changed = copy.deepcopy(value)
            changed['permissions'][action]['effective'] = True
            with self.subTest(action=action), self.assertRaises(admission.AdmissionError):
                drafting._repository_projection(changed)

    def test_original_repository_request_reference_and_options_are_detached(self):
        value = snapshot()
        before = copy.deepcopy(value)
        original = dk_pr_fix.workflow_projection(value, repository_only=True)
        self.assertEqual(original['request_document']['authorizations'], {})
        self.assertEqual(original['inputs']['request'], original['request_reference'])
        projected = drafting._repository_projection(value, {'subject_target_length': 64})
        expected = {'repository': 'github.com/owner/repo', 'instructions': 'Write the local changes.', 'logical_run': 'unit-repo'}
        self.assertEqual(projected['request_document'], expected)
        self.assertEqual(projected['request_reference'], 'requests/' + admission.digest(expected) + '.json')
        self.assertEqual(projected['inputs']['request'], projected['request_reference'])
        self.assertEqual(projected['inputs']['permissions'], {})
        self.assertEqual(projected['inputs']['settings'], {'drafting': {'dk-commit-message': {'subject_target_length': 64}}})
        self.assertEqual(value, before)
