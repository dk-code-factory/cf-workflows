"""Drafting policy against in-memory evidence, without repositories or sessions.

Collection, persistence and publication wiring remain in test_drafting. These
cases invoke the same production validators directly and forbid I/O while they
run, so a field permutation cannot silently grow a workflow fixture again.
"""
from pathlib import Path
import time
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission, decisions, drafting
from tests import dk_pr_fix as _helpers  # noqa: F401 (installed production helper import path)
from prfix.publication import Publication, PublicationError


PR = 'https://github.com/o/r/pull/7'
REPOSITORY = 'github.com/o/r'
HEAD = 'a' * 40
DESCRIPTION_BODY = ('## Issue\n\nUploads fail on transient network errors.\n\n'
                    '## Fix\n\nRetry each upload up to three times.\n')
ISSUE_BODY = ('## Problem\n\nUploads fail when the network drops briefly.\n\n'
              '## Expected behavior\n\nUploads retry transient failures.\n')


def output(title='Retry flaky uploads', body=DESCRIPTION_BODY, *, template=None, omitted=(), claims=None):
    return {'title': title, 'body': body, 'template': template, 'omitted': list(omitted),
            'claims': claims if claims is not None else [{'text': 'Uploads are retried.', 'sources': ['diff']}],
            'questions': [], 'summary': 'Drafted from the evidence.'}


def message(text='Retry transient upload failures\n\nUploads retry up to three times before failing.\n',
            included=('src/upload.py', 'tests/test_upload.py'), excluded=(('notes.txt', 'Unrelated notes.'),),
            claims=None):
    return {'message': text, 'scope': {'included': list(included),
                                       'excluded': [{'path': path, 'reason': reason} for path, reason in excluded]},
            'claims': claims if claims is not None else [{'text': 'Uploads are retried.', 'sources': ['diff:staged']}],
            'questions': [], 'summary': 'Drafted from the local changes.'}


def governing(name, **options):
    return {'options': {key: value['value'] for key, value in drafting.check_options(name, options).items()}}


def evidence(name='dk-pr-description', **changes):
    """Values a collector supplies; no accepted workflow is needed to make them."""
    result = {'entry': name, 'current': {'title': 'WIP', 'body': 'Old description'},
              'sources': [{'id': 'diff', 'kind': 'diff', 'text': 'Uploads retry transient failures.'}],
              'templates': [], 'references': {7}, 'linked': set(), 'urls': set(),
              'decisions': None, 'identity': None, 'changes': None, 'metadata': None,
              'number': None, 'policy': False, 'notes': [], 'constraints': []}
    if name == 'dk-commit-message':
        result.update(current=None, sources=[{'id': 'diff:staged', 'kind': 'diff', 'text': 'Retry uploads.'}],
                      identity='Ada Lovelace <ada@example.invalid>',
                      changes={'paths': ['notes.txt', 'src/upload.py', 'tests/test_upload.py']})
    elif name == 'dk-issue':
        result.update(current=None, sources=[{'id': 'fact:outage', 'kind': 'fact', 'text': 'Uploads fail.'}],
                      metadata={key: {'value': [], 'source': 'configuration'} for key in ('labels', 'assignees')})
    return {**result, **changes}


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            boundary = patch(target, side_effect=AssertionError('drafting rule attempted I/O: ' + target))
            boundary.start()
            self.addCleanup(boundary.stop)


class EntryRules(RuleCase):
    def test_presets_options_and_authority_cannot_expand(self):
        grant = {'request_id': 'user-1', 'instruction': 'Allow it.', 'source': 'chat:1'}
        cases = [
            ('dk-commit-message', {'authorizations': {'push': grant}}, None, None, 'request.authorizations'),
            ('dk-pr-description', {'authorizations': {'create_issue': grant}}, None, None, 'request.authorizations'),
            ('dk-issue', {'authorizations': {'edit_pr': grant}}, None, None, 'request.authorizations'),
            ('dk-pr-description', {'repository': REPOSITORY, 'pr': None}, None, None, 'request.pr'),
            ('dk-issue', {}, {'options': {'tasks': ['describe-pr']}}, None, 'invocation'),
            ('dk-issue', {}, {'permissions': {'create_issue': True}}, None, 'invocation'),
            ('dk-issue', {}, None, {'labels': 'bug'}, 'options.labels'),
            ('dk-issue', {}, None, {'template': '../outside.md'}, 'options.template'),
            ('dk-pr-description', {}, None, {'update_title': 'no'}, 'options.update_title'),
            ('dk-commit-message', {}, None, {'subject_target_length': 0}, 'options.subject_target_length'),
            ('dk-commit-message', {}, None, {'commit': True}, 'options.commit'),
        ]
        port = Mock(side_effect=AssertionError('invalid entry must not reach installation or engine'))
        with patch.object(drafting.dk_pr_fix, 'verify_preflight_installation', port):
            for name, request, invocation, options, path in cases:
                with self.subTest(name=name, path=path):
                    body = {'pr': PR, 'instructions': 'x', **request}
                    if body.get('pr') is None:
                        body.pop('pr')
                    rejected = drafting.preflight(name, request=body, configuration=None, deployment={},
                                                  repository=Path('/unit/repository'), transport=port,
                                                  invocation=invocation, options=options)
                    self.assertEqual((rejected['preflight'], rejected['error']['path']), ('rejected', path))
        port.assert_not_called()

    def test_valid_options_and_presets_are_detached(self):
        supplied = {'labels': ['bug'], 'assignees': ['alice']}
        checked = drafting.check_options('dk-issue', supplied)
        self.assertEqual(checked['labels'], {'value': ['bug'], 'source': 'invocation'})
        supplied['labels'].append('changed')
        self.assertEqual(checked['labels']['value'], ['bug'])
        self.assertEqual(drafting.preset('dk-issue'),
                         {'tasks': ['draft-issue', {'stage': 'publication'}], 'finalizers': [], 'reviewers': []})
        self.assertEqual(drafting.preset('dk-commit-message'),
                         {'tasks': ['draft-commit-message'], 'finalizers': [], 'reviewers': []})


class DescriptionRules(RuleCase):
    def check(self, result, supplied=None, **options):
        return drafting.check_result('dk-pr-description', result, evidence() if supplied is None else supplied,
                                     governing('dk-pr-description', **options))

    def test_fabricated_references_links_and_attribution_reject(self):
        supplied = evidence(references={3, 7, 12}, linked={3}, urls={'https://github.com/o/r/issues/3'})
        supplied['sources'].append({'id': 'issue:3', 'kind': 'issue', 'text': 'Uploads fail. Flaky, see o/r#12.'})
        cases = {
            'unknown issue': 'See #99 for context.',
            'closing an unlinked issue': 'Fixes #7.',
            'unknown issue URL': 'See https://github.com/o/r/issues/42.',
            'branch code link': 'See https://github.com/o/r/blob/main/src/upload.py#L2.',
            'path and line': 'See src/upload.py:2.',
            'tool banner': 'Generated with an assistant.',
            'template comment': '<!-- How was this tested? -->',
            'closing between stray backticks': 'Use ` here.\n\nFixes #7.\n\nAnd ` there.',
            'closing an unlinked GH- issue': 'Closes GH-7.',
            'unknown qualified issue': 'Fixes o/r#8.',
            'prefix of a named qualified issue': 'See o/r#1.',
            'closing a qualified linked issue': 'Fixes o/r#3.',
            'closing an issue URL': 'Fixes https://github.com/o/r/issues/3.',
        }
        for name, sentence in cases.items():
            with self.subTest(name), self.assertRaises(drafting.Blocked) as caught:
                self.check(output(body=DESCRIPTION_BODY + '\n' + sentence + '\n'), supplied)
            self.assertEqual(caught.exception.path, 'body')
        pinned = DESCRIPTION_BODY + ('\nFixes #3 and GH-3. See o/r#12, https://github.com/o/r/issues/3 and '
                                     f'https://github.com/o/r/blob/{HEAD}/src/upload.py#L2.\n')
        self.assertEqual(self.check(output(body=pinned), supplied)['draft']['body'], pinned)
        with self.assertRaises(admission.AdmissionError):
            self.check(output(claims=[{'text': 'Benchmarks improved.', 'sources': ['benchmark']}]), supplied)

    def test_long_padded_heading_lines_parse_in_linear_time(self):
        started = time.monotonic()
        self.assertEqual(drafting.headings('## Summary ##\n# a' + ' \t' * 5000 + 'x\n### C# ###  '),
                         ['Summary', 'a' + ' \t' * 5000 + 'x', 'C#'])
        self.assertLess(time.monotonic() - started, 1)

    def test_huge_digit_runs_in_evidence_are_not_references(self):
        # collect and check_result use this same bounded parser. No checkout or
        # Git history is involved in checking a numeric-reference permutation.
        self.assertEqual(drafting._REF.findall('See #' + '1' * 5000), [])
        self.assertEqual(drafting._REF.findall('See #3, GH-12 and #' + '1' * 16), ['3', '12', '1' * 16])

    def test_the_author_s_existing_sections_are_not_fabrication(self):
        supplied = evidence(current={'title': 'WIP', 'body': 'Context.\n\n## Testing\n\nRan the uploader by hand.\n'})
        body = DESCRIPTION_BODY + '\n## Testing\n\nRan the uploader by hand.\n'
        self.assertEqual(self.check(output(body=body), supplied)['draft']['body'], body)

    def test_disabled_fields_quoted_wording_and_decisions_are_preserved(self):
        decided = 'Context.\n\n## Decisions\n\n- Keep three attempts. <!-- cf-workflows:decision attempts -->\n'
        _, section, _ = decisions.split_section(decided, 'Decisions')
        supplied = evidence(current={'title': 'WIP', 'body': decided},
                            decisions={'heading': 'Decisions', 'section': section},
                            constraints=['three attempts at most'])
        body = DESCRIPTION_BODY.replace('up to three times', 'three attempts at most')
        with self.assertRaisesRegex(admission.AdmissionError, 'current title'):
            self.check(output(body=body), supplied, update_title=False)
        with self.assertRaisesRegex(admission.AdmissionError, 'Decisions'):
            self.check(output(None, body), supplied, update_title=False)
        kept = body + '\n## Decisions\n\n- Keep three attempts. <!-- cf-workflows:decision attempts -->\n'
        with self.assertRaisesRegex(admission.AdmissionError, 'exact requested wording'):
            self.check(output(None, kept.replace('three attempts at most', 'at most three attempts')),
                       supplied, update_title=False)
        accepted = self.check(output(None, kept), supplied, update_title=False)
        self.assertEqual(accepted['draft'], {'title': 'WIP', 'body': kept})
        self.assertEqual(accepted['fields'], ['body'])
        self.assertEqual(accepted['seen'], supplied['current'])
        self.assertIsNot(accepted['seen'], supplied['current'])

    def test_template_sections_omissions_and_validation_require_evidence(self):
        template = '.github/pull_request_template.md'
        supplied = evidence(templates=[{'path': template, 'headings': ['Summary', 'Testing']}])
        body = '## Summary\n\nRetry uploads.\n\n## Testing\n\nAll tests pass.\n'
        with self.assertRaisesRegex(drafting.Blocked, 'validation'):
            self.check(output(body=body, template=template), supplied)
        omitted = output(body='## Summary\n\nRetry uploads.\n', template=template,
                         omitted=[{'section': 'Testing', 'reason': 'No validation evidence was supplied.'}])
        self.assertEqual(self.check(omitted, supplied)['omitted'], omitted['omitted'])
        supplied['sources'].append({'id': 'validation:unit', 'kind': 'validation', 'text': 'Unit tests passed.'})
        cited = output(body=body, template=template,
                       claims=[{'text': 'Unit tests pass.', 'sources': ['validation:unit']}])
        self.assertEqual(self.check(cited, supplied)['draft']['body'], body)
        with self.assertRaisesRegex(admission.AdmissionError, 'missing'):
            self.check(output(body='Retry uploads.\n', template=template), supplied)
        with self.assertRaisesRegex(admission.AdmissionError, 'governing order'):
            self.check(output(body='## Testing\n\n## Summary\n', template=template, claims=cited['claims']), supplied)


class CommitMessageRules(RuleCase):
    def check(self, result, supplied=None):
        return drafting.check_result('dk-commit-message', result,
                                     evidence('dk-commit-message') if supplied is None else supplied,
                                     governing('dk-commit-message'))

    def test_unsupported_messages_reject(self):
        long = 'Retry transient upload failures in the uploader so flaky networks stop failing every release'
        cases = {
            'unaccounted path': message(excluded=()),
            'invented path': message(included=('src/upload.py', 'tests/test_upload.py', 'docs/x.md')),
            'long subject': message(long + '\n'),
            'tool co-author': message('Retry uploads\n\nCo-authored-by: Claude <noreply@anthropic.com>\n'),
            'other signer': message('Retry uploads\n\nSigned-off-by: Eve <eve@example.invalid>\n'),
            'unsupported testing': message('Retry uploads\n\nTested: make test passes.\n'),
            'unknown issue': message('Retry uploads\n\nRefs #12.\n'),
        }
        for name, result in cases.items():
            with self.subTest(name), self.assertRaises((admission.AdmissionError, drafting.Blocked)):
                self.check(result)
        signed = message('Retry uploads\n\nSigned-off-by: Ada Lovelace <ada@example.invalid>\n')
        self.assertEqual(self.check(signed)['draft']['message'], signed['message'].strip('\n'))

    def test_policy_replaces_fallbacks_and_validation_needs_evidence(self):
        long = 'Retry transient upload failures in the uploader so flaky networks stop failing every release'
        supplied = evidence('dk-commit-message', policy=True)
        self.assertEqual(self.check(message(long + '\n'), supplied)['draft']['message'], long)
        supplied['sources'].append({'id': 'validation:make', 'kind': 'validation', 'text': 'make test passed.'})
        tested = message('Retry uploads\n\nTested: make test passes.\n',
                         claims=[{'text': 'make test passes.', 'sources': ['validation:make']}])
        self.assertEqual(self.check(tested, supplied)['draft']['message'], tested['message'].strip('\n'))
        # Merely supplying the fact without citing it grants no validation claim.
        tested['claims'][0]['sources'] = ['diff:staged']
        with self.assertRaisesRegex(drafting.Blocked, 'validation'):
            self.check(tested, supplied)

    def test_a_conventional_test_subject_is_not_a_validation_section(self):
        conventional = message('test: cover upload retries\n\nUploads retry up to three times before failing.\n')
        self.assertEqual(self.check(conventional)['draft']['message'], conventional['message'].strip('\n'))
        with self.assertRaisesRegex(drafting.Blocked, 'validation'):
            self.check(message('test: cover upload retries\n\nTested: make test passes.\n'))


class IssueRules(RuleCase):
    def test_issue_form_template_and_reproduction_need_evidence(self):
        template = '.github/ISSUE_TEMPLATE/bug.yml'
        supplied = evidence('dk-issue', templates=[{'path': template,
                                                   'headings': ['What happened?', 'Steps to reproduce']}])
        steps = '### What happened?\n\nUploads failed.\n\n### Steps to reproduce\n\n1. Drop the network.\n'
        result = output(body=steps, template=template,
                        claims=[{'text': 'Uploads fail.', 'sources': ['fact:outage']}])
        checked = governing('dk-issue')
        with self.assertRaisesRegex(drafting.Blocked, 'reproduction'):
            drafting.check_result('dk-issue', result, supplied, checked)
        with self.assertRaisesRegex(admission.AdmissionError, 'repository templates'):
            drafting.check_result('dk-issue', output(body=ISSUE_BODY, claims=result['claims']), supplied, checked)
        supplied['sources'].append({'id': 'reproduction:steps', 'kind': 'reproduction', 'text': 'Drop the network.'})
        result['claims'] = [{'text': 'Disabling the network reproduces it.', 'sources': ['reproduction:steps']}]
        self.assertEqual(drafting.check_result('dk-issue', result, supplied, checked)['draft']['body'], steps)


class IssuePublicationRules(RuleCase):
    def publisher(self, *, permissions=('create_issue', 'edit_issue'), provider=None):
        grant = {'request_id': 'user-1', 'instruction': 'Publish it.', 'source': 'chat:1'}
        plan = {'logical_run': 'issues', 'pr': None,
                'repository': {'host': 'github.com', 'owner': 'o', 'name': 'r'},
                'authorizations': {action: grant for action in ('create_issue', 'edit_issue')},
                'options': {'permissions': {action: True for action in permissions}}}
        closed = Mock(side_effect=AssertionError('field rules must not read a ledger or write remotely'))
        return Publication(closed, closed if provider is None else provider, Path('/unit/repository'), plan,
                           source_validator=lambda source: source == 'accepted:x')

    def test_payloads_permissions_and_repository_plans_are_bounded(self):
        publisher = self.publisher()
        payload = {'title': 'Uploads fail', 'body': 'Text.', 'labels': [], 'assignees': []}
        for kind, bad, reason in (
                ('create_issue', {**payload, 'extra': 1}, 'exactly'),
                ('create_issue', {**payload, 'title': 'Two\nlines'}, 'one bounded line'),
                ('create_issue', {**payload, 'assignees': ['not a login']}, 'assignee'),
                ('create_issue', {**payload, 'labels': ['bug', 'bug']}, 'distinct'),
                ('edit_issue', payload, 'number')):
            with self.subTest(reason=reason), self.assertRaisesRegex(PublicationError, reason):
                publisher._payload(kind, bad)
        accepted = publisher._payload('create_issue', payload)
        self.assertEqual(accepted, payload)
        self.assertIsNot(accepted, payload)
        self.assertIsNot(accepted['labels'], payload['labels'])
        proposal = {'kind': 'create_issue', 'payload': payload, 'sources': ['accepted:x'], 'head': 'a' * 40}
        with self.assertRaisesRegex(PublicationError, 'not a PR head'):
            publisher.prepare(proposal)
        with self.assertRaisesRegex(PublicationError, 'authorization required'):
            publisher._authorization('edit_pr')
        with self.assertRaisesRegex(PublicationError, 'permission forbids'):
            self.publisher(permissions=())._permission('create_issue')
        self.assertEqual(publisher._authorization('create_issue')['source'], 'chat:1')
        self.assertIsNone(publisher._permission('create_issue'))

    def test_requested_metadata_is_checked_at_the_provider_read_port(self):
        provider = Mock(spec=['pages'])
        provider.pages.return_value = [{'name': 'bug'}]
        publisher = self.publisher(provider=provider)
        with self.assertRaisesRegex(PublicationError, 'labels unavailable'):
            publisher._issue_metadata({'labels': ['missing']}, PublicationError)
        self.assertIsNone(publisher._issue_metadata({'labels': ['bug']}, PublicationError))
        self.assertEqual(provider.pages.call_count, 2)
        provider.pages.assert_called_with('repos/o/r/labels?per_page=100')
