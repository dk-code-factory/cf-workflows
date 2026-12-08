"""Repository input projection rules over literal admission records and a collection port."""
import copy
from pathlib import Path
import unittest
from unittest.mock import patch

import dk_pr_fix  # noqa: F401 (exposes installed production helpers)
from cf_workflows import admission, drafting
from prfix.core import digest

NAME = 'dk-commit-message'
REPOSITORY = 'github.com/owner/repo'


def admitted_record():
    task = {'id': 'draft', 'adapter': 'draft-commit-message', 'kind': 'task', 'writes': False,
            'definition': 'leaf', 'resources': []}
    snapshot = {'request': {'pr': None, 'upstream': None, 'repository': REPOSITORY,
        'original_instructions': 'Describe only my local edits.', 'logical_run': 'repo-draft-inputs',
        'authorizations': {}}, 'permissions': {'push': {'effective': False}},
        'plan': {'tasks': [task], 'stages': [{'id': 'stage_1', 'kind': 'tasks',
                 'phase': 'tasks', 'groups': [['draft']]}]}}
    return {'preflight': 'admitted', 'entry': {'name': NAME}, 'snapshot': snapshot,
            'snapshot_digest': digest(snapshot)}


class RepositoryInputRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('input rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        self.root = Path('/unit/workspace')
        self.admitted = admitted_record()
        self.evidence = {'references': {9, 2}, 'linked': {7, 1},
            'urls': {'https://example.test/z', 'https://example.test/a'},
            'changes': {'paths': ['src/upload.py']},
            'sources': [{'id': 'diff:unstaged', 'text': 'literal local change'}]}
        guard = patch.object(drafting, 'collect', side_effect=lambda *args, **kw: copy.deepcopy(self.evidence))
        self.collect = guard.start()
        self.addCleanup(guard.stop)

    def project(self, admitted=None):
        return drafting.repository_inputs(NAME, self.admitted if admitted is None else admitted,
                                          repository=self.root)

    def current(self, result, admitted=None):
        return drafting.repository_inputs_current(NAME, result,
            self.admitted if admitted is None else admitted, repository=self.root)

    def test_request_is_readonly_repository_commit_message_only(self):
        request = {'repository': REPOSITORY, 'instructions': 'Describe edits.'}
        checked = drafting.repository_request(NAME, request)
        self.assertEqual(checked, {'pr': None, 'upstream': None, 'repository': REPOSITORY,
            'original_instructions': request['instructions'], 'authorizations': {},
            'logical_run': 'repo_' + digest(REPOSITORY)[:32]})
        self.assertEqual(request, {'repository': REPOSITORY, 'instructions': 'Describe edits.'})
        for changed in ({**request, 'pr': 'https://github.com/o/r/pull/7'},
                        {'pr': 'https://github.com/o/r/pull/7', 'instructions': 'No.'},
                        {**request, 'authorizations': {}}, {**request, 'repository': REPOSITORY + '/extra'}):
            with self.subTest(changed=changed), self.assertRaises(admission.AdmissionError):
                drafting.repository_request(NAME, changed)
        for name in ('dk-pr-description', 'dk-issue', 'unknown'):
            with self.subTest(name=name), self.assertRaises(admission.AdmissionError):
                drafting.repository_request(name, request)
        self.collect.assert_not_called()

    def test_projection_sorts_evidence_binds_digest_and_detaches_admission_values(self):
        original = copy.deepcopy(self.admitted)
        result = self.project()
        self.collect.assert_called_once_with(NAME, self.admitted, repository=self.root)
        projection = {'schema_version': 1, 'kind': 'repository_drafting_inputs', 'entry': NAME,
            'repository': REPOSITORY, 'logical_run': 'repo-draft-inputs',
            'request': original['snapshot']['request'], 'admission_snapshot_digest': original['snapshot_digest'],
            'plan': original['snapshot']['plan'], 'evidence': {**self.evidence,
                'references': [2, 9], 'linked': [1, 7],
                'urls': ['https://example.test/a', 'https://example.test/z']},
            'authority': 'none', 'target_execution': 'not_requested'}
        self.assertEqual(result, {**projection, 'input_digest': digest(projection)})
        self.assertEqual(self.admitted, original)
        result['request']['original_instructions'] = 'different'
        result['plan']['tasks'][0]['id'] = 'different'
        self.assertEqual(self.admitted, original)
        self.assertEqual(self.evidence['references'], {2, 9})

    def test_changed_request_or_admission_and_tampered_projection_never_stay_current(self):
        result = self.project()
        self.assertTrue(self.current(result))
        changed = copy.deepcopy(self.admitted)
        changed['snapshot']['request']['original_instructions'] = 'A different original ask.'
        changed['snapshot_digest'] = digest(changed['snapshot'])
        self.assertFalse(self.current(result, changed))
        for field, value in [('repository', 'github.com/foreign/repo'), ('logical_run', 'foreign-run'),
                             ('authority', 'write'), ('evidence', {})]:
            changed_result = copy.deepcopy(result)
            changed_result[field] = value
            with self.subTest(field=field):
                self.assertFalse(self.current(changed_result))
        self.assertEqual(self.collect.call_args.args, (NAME, self.admitted))
        self.assertEqual(self.collect.call_args.kwargs, {'repository': self.root})

    def test_unadmitted_foreign_entry_pr_and_remote_authority_refuse_before_collection(self):
        changes = [None, {**self.admitted, 'preflight': 'blocked'},
            {**self.admitted, 'snapshot': None}, {**self.admitted, 'snapshot_digest': 'a' * 64},
            {**self.admitted, 'entry': None}, {**self.admitted, 'entry': {'name': 'dk-issue'}}]
        for field, value in [('pr', {'repository': REPOSITORY, 'number': 7}),
                             ('authorizations', {'push': {'request_id': 'foreign'}})]:
            changed = copy.deepcopy(self.admitted)
            changed['snapshot']['request'][field] = value
            changed['snapshot_digest'] = digest(changed['snapshot'])
            changes.append(changed)
        for index, changed in enumerate(changes):
            with self.subTest(index=index), self.assertRaises(admission.AdmissionError):
                drafting.repository_inputs(NAME, changed, repository=self.root)
        self.collect.assert_not_called()
        self.project()
        self.collect.assert_called_once_with(NAME, self.admitted, repository=self.root)

    def test_complete_single_adapter_plan_and_no_effective_write_are_required(self):
        snapshots = []
        for tasks in ([], self.admitted['snapshot']['plan']['tasks'] * 2,
                      self.admitted['snapshot']['plan']['tasks'] + [{'id': 'other', 'adapter': 'draft-issue'}]):
            changed = copy.deepcopy(self.admitted['snapshot'])
            changed['plan']['tasks'] = tasks
            snapshots.append(changed)
        for stages in ([], [{'id': 'stage_1', 'kind': 'tasks', 'phase': 'tasks', 'groups': [['other']]}]):
            changed = copy.deepcopy(self.admitted['snapshot'])
            changed['plan']['stages'] = stages
            snapshots.append(changed)
        changed = copy.deepcopy(self.admitted['snapshot'])
        changed['permissions']['push']['effective'] = True
        snapshots.append(changed)
        for index, snapshot in enumerate(snapshots):
            changed = {**self.admitted, 'snapshot': snapshot, 'snapshot_digest': digest(snapshot)}
            with self.subTest(index=index), self.assertRaises(admission.AdmissionError):
                self.project(changed)
        self.collect.assert_not_called()
        self.project()
        self.collect.assert_called_once_with(NAME, self.admitted, repository=self.root)

    def test_current_holds_on_collection_errors_and_recovers_without_replacing_the_rule(self):
        result = self.project()
        self.assertTrue(self.current(result))
        for error in (admission.AdmissionError('sources', 'no local changes'),
                      drafting.configuration.Blocked('sources', 'not available'),
                      OSError('unavailable'), ValueError('invalid source')):
            self.collect.side_effect = error
            with self.subTest(error=type(error).__name__):
                self.assertFalse(self.current(result))
                self.collect.assert_called_with(NAME, self.admitted, repository=self.root)
        self.collect.side_effect = lambda *args, **kw: copy.deepcopy(self.evidence)
        self.assertTrue(self.current(result))
