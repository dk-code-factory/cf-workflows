"""Read-only repository draft inputs; genuine Git/admission/artifacts, no engine runtime."""
import copy
from pathlib import Path
import unittest

from test_drafting import Fixture as DraftFixture, REPOSITORY, drafting, git
from cf_workflows import admission
from prfix.core import Ledger, artifact, read_artifact

NAME = 'dk-commit-message'


class InputFixture(unittest.TestCase):
    def setUp(self):
        DraftFixture.setUp(self)

    def write(self, rel, body):
        return DraftFixture.write(self, rel, body)

    def configuration(self, *permissions):
        return DraftFixture.configuration(self, *permissions)

    def transport(self, *sessions, **kw):
        return DraftFixture.transport(self, *sessions, **kw)

    def admitted(self, request=None, **kw):
        return drafting.preflight(NAME,
            request=request or {'repository': REPOSITORY, 'instructions': 'Describe only my local edits.',
                                'logical_run': 'repo-draft-inputs'},
            configuration=self.configuration(), deployment=self.deployment, repository=self.repo,
            transport=self.transport(), **kw)

    def changes(self):
        self.write('src/upload.py', 'staged upload change\n')
        git(self.repo, 'add', 'src/upload.py')
        self.write('src/upload.py', 'unstaged upload change\n')
        self.write('notes.txt', 'untracked original note\n')

    def status(self):
        return git(self.repo, 'status', '--porcelain=v1', '--untracked-files=all')


class RepositoryInputProjection(InputFixture):
    def test_genuine_preflight_projects_exact_local_inputs_without_dispatch_or_git_mutation(self):
        self.changes()
        request = {'repository': REPOSITORY, 'instructions': 'Describe only my local edits.',
                   'logical_run': 'repo-draft-inputs'}
        checked = drafting.repository_request(NAME, request)
        self.assertEqual((checked['pr'], checked['repository'], checked['original_instructions']),
                         (None, REPOSITORY, request['instructions']))
        admitted = self.admitted(request)
        self.assertEqual(admitted['preflight'], 'admitted', admitted.get('error'))
        status = self.status()
        result = drafting.repository_inputs(NAME, admitted, repository=self.repo)
        self.assertEqual(result['kind'], 'repository_drafting_inputs')
        self.assertEqual((result['repository'], result['logical_run']), (REPOSITORY, 'repo-draft-inputs'))
        self.assertEqual(result['admission_snapshot_digest'], admitted['snapshot_digest'])
        self.assertEqual(result['plan'], admitted['snapshot']['plan'])
        self.assertIsNone(result['request']['pr'])
        self.assertEqual(result['evidence']['changes']['paths'], ['notes.txt', 'src/upload.py'])
        sources = {s['id']: s for s in result['evidence']['sources']}
        self.assertIn('staged upload change', sources['diff:staged']['text'])
        self.assertIn('unstaged upload change', sources['diff:unstaged']['text'])
        self.assertIn('notes.txt', sources['untracked']['text'])
        self.assertIn('Retry uploads', sources['history']['text'])
        self.assertEqual(self.status(), status)
        self.assertEqual(self.fake.calls['native_session'], 0)
        self.assertEqual(self.github.calls, [])
        self.assertEqual((result['authority'], result['target_execution']), ('none', 'not_requested'))

    def test_retained_artifact_and_existing_nullable_ledger_do_not_create_accepted_claims(self):
        self.changes()
        admitted = self.admitted()
        result = drafting.repository_inputs(NAME, admitted, repository=self.repo)
        with Ledger(self.repo, 'repo-draft-inputs', None) as ledger:
            reference = artifact(self.repo, result)
            self.assertEqual(read_artifact(self.repo, reference), result)
            for table in ('claims', 'accepted_reports', 'publication_intents'):
                self.assertEqual(ledger.db.execute('SELECT count(*) FROM ' + table).fetchone()[0], 0)
        self.assertTrue(drafting.repository_inputs_current(NAME, read_artifact(self.repo, reference),
                                                           admitted, repository=self.repo))


class RepositoryInputFreshness(InputFixture):
    def test_local_content_untracked_bytes_and_template_guidance_changes_invalidate(self):
        self.changes()
        self.write('message-template.txt', 'Summary\n\nDetails\n')
        git(self.repo, 'config', 'commit.template', 'message-template.txt')
        admitted = self.admitted()
        result = drafting.repository_inputs(NAME, admitted, repository=self.repo)
        self.assertTrue(drafting.repository_inputs_current(NAME, result, admitted, repository=self.repo))
        for path, content in [('src/upload.py', 'different unstaged bytes\n'),
                              ('notes.txt', 'same path, different untracked bytes\n'),
                              ('message-template.txt', 'Different template\n'),
                              ('AGENTS.md', 'Different repository guidance\n')]:
            with self.subTest(path=path):
                original = (self.repo / path).read_bytes()
                (self.repo / path).write_text(content)
                self.assertFalse(drafting.repository_inputs_current(NAME, result, admitted, repository=self.repo))
                (self.repo / path).write_bytes(original)
        self.assertTrue(drafting.repository_inputs_current(NAME, result, admitted, repository=self.repo))

    def test_changed_request_or_admission_and_tampered_projection_never_stay_current(self):
        self.changes()
        admitted = self.admitted()
        result = drafting.repository_inputs(NAME, admitted, repository=self.repo)
        changed = self.admitted({'repository': REPOSITORY, 'instructions': 'A different original ask.',
                                 'logical_run': 'repo-draft-inputs'})
        self.assertFalse(drafting.repository_inputs_current(NAME, result, changed, repository=self.repo))
        for field, value in [('repository', 'github.com/foreign/repo'), ('logical_run', 'foreign-run'),
                             ('authority', 'write'), ('evidence', {})]:
            with self.subTest(field=field):
                changed_result = copy.deepcopy(result)
                changed_result[field] = value
                self.assertFalse(drafting.repository_inputs_current(NAME, changed_result, admitted,
                                                                    repository=self.repo))


class RepositoryInputRefusals(InputFixture):
    def test_request_is_readonly_repository_commit_message_only(self):
        request = {'repository': REPOSITORY, 'instructions': 'Describe edits.'}
        for changed in ({**request, 'pr': 'https://github.com/o/r/pull/7'},
                        {'pr': 'https://github.com/o/r/pull/7', 'instructions': 'No.'},
                        {**request, 'authorizations': {}}, {**request, 'repository': REPOSITORY + '/extra'}):
            with self.subTest(changed=changed):
                with self.assertRaises(admission.AdmissionError):
                    drafting.repository_request(NAME, changed)
        for name in ('dk-pr-description', 'dk-issue', 'unknown'):
            with self.subTest(name=name):
                with self.assertRaises(admission.AdmissionError):
                    drafting.repository_request(name, request)

    def test_no_changes_foreign_entry_pr_and_unadmitted_records_refuse(self):
        admitted = self.admitted()
        with self.assertRaises(admission.AdmissionError):
            drafting.repository_inputs(NAME, admitted, repository=self.repo)
        self.changes()
        admitted = self.admitted()
        for change in ({**admitted, 'preflight': 'blocked'},
                       {**admitted, 'snapshot_digest': 'a' * 64},
                       {**admitted, 'entry': {**admitted['entry'], 'name': 'dk-issue'}}):
            with self.subTest(change=change.get('preflight')):
                with self.assertRaises(admission.AdmissionError):
                    drafting.repository_inputs(NAME, change, repository=self.repo)
        pr = self.admitted({'pr': 'https://github.com/o/r/pull/7', 'instructions': 'PR remains separate.'})
        with self.assertRaises(admission.AdmissionError):
            drafting.repository_inputs(NAME, pr, repository=self.repo)
