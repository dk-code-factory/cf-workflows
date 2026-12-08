"""Reviewer and approver rules with in-memory inputs and explicit boundary ports."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from cf_workflows import admission, approvers, configuration, reviewers

# Import the shipped helper directly, without any workflow test harness.
HELPERS = Path(__file__).resolve().parents[1] / 'cf_workflows/workflows/dk-pr-fix/workflows/helpers'
sys.path.insert(0, str(HELPERS))

PR = 'https://github.com/owner/repo/pull/7'
HEAD = 'a' * 40
REQUEST = {'pr': PR, 'instructions': 'Review this PR.'}


def configuration_document():
    saved = configuration.empty_configuration()
    saved['scopes'].append({'id': 'repo', 'selector': {'kind': 'repository', 'id': 'github.com/owner/repo'},
        'options': {'limits': {'review_cycles': 3}, 'reviewers': ['review', 'review']},
        'permissions': {}, 'prompts': [], 'skills': [], 'preferences': []})
    return saved


class ReviewerOptions(unittest.TestCase):
    def test_ordered_groups_repeats_and_optional_reviewers_are_preserved(self):
        selection = ['review', ['review', {'task': 'simplify', 'required': False}], {'task': 'review'}]
        options = reviewers.check_options('dk-pr-reviewers-run', {'reviewers': selection})
        self.assertEqual(options['reviewers'], {'value': selection, 'source': 'invocation'})
        self.assertEqual(options['execution'], {'value': 'parallel', 'source': 'default'})
        options['reviewers']['value'][1][1]['required'] = True
        self.assertFalse(selection[1][1]['required'])
        self.assertEqual(reviewers.check_options('dk-pr-reviewers-run', None)['reviewers']['value'], [])

    def test_scheduling_options_only_override_concurrency_at_the_admission_port(self):
        for options, cap in (({'execution': 'sequential'}, 1), ({'max_parallel': 2}, 2), ({'execution': 'parallel'}, 0)):
            with self.subTest(options=options), patch.object(reviewers.dk_pr_fix, 'preflight',
                return_value={'preflight': 'rejected', 'error': {'path': 'port', 'message': 'boundary'}}) as port:
                reviewers.preflight('dk-pr-reviewers-run', request=REQUEST, configuration=configuration_document(),
                    deployment={}, repository='/unit/repository', transport=object(), options=options)
                args = port.call_args.kwargs
                self.assertEqual(args['invocation']['options']['limits'],
                                 {'review_cycles': 3, 'max_parallel_reviewers': cap})
                self.assertEqual(args['invocation']['options']['tasks'], [{'stage': 'reviews'}])
                self.assertEqual(args['invocation']['options']['finalizers'], [])
                self.assertEqual(args['mode'], 'review')
        for options, path in (({'execution': 'sequential', 'max_parallel': 2}, 'options.max_parallel'),
                              ({'max_parallel': 0}, 'options.max_parallel'),
                              ({'max_parallel': True}, 'options.max_parallel'),
                              ({'execution': 'eager'}, 'options.execution'),
                              ({'priority': 'code-first'}, 'options.priority')):
            with self.subTest(options=options), self.assertRaises(admission.AdmissionError) as raised:
                reviewers.check_options('dk-pr-reviewers-run', options)
            self.assertEqual(raised.exception.path, path)

    def test_malformed_invocation_limits_reject_before_admission(self):
        for limits in (5, ['max_parallel_reviewers'], 'none', None):
            with self.subTest(limits=limits), patch.object(reviewers.dk_pr_fix, 'preflight') as port:
                result = reviewers.preflight('dk-pr-reviewers-run', request=REQUEST, deployment={},
                    repository='/unit/repository', transport=object(), options={'max_parallel': 2},
                    invocation={'options': {'limits': limits}})
                self.assertEqual((result['preflight'], result['error']['path']), ('rejected', 'invocation.options.limits'))
                port.assert_not_called()

    def test_unsupported_controls_and_authority_reject_before_admission(self):
        cases = [
            ({'options': {'reviewers': [{'task': 'review', 'agent': {'provider': 'm'}}]}}, 'options.reviewers[0].agent'),
            ({'options': {'reviewers': [['review', {'task': 'review', 'options': {'detail': 'high'}}]]}},
             'options.reviewers[0][1].options'),
            ({'options': {'reviewers': [{'task': 'review', 'model': 'm'}]}}, 'options.reviewers[0].model'),
            ({'request': {**REQUEST, 'authorizations': {'request_review': {
                'request_id': 'r', 'instruction': 'Ask them.', 'source': 'chat:1'}}}}, 'request.authorizations'),
            ({'invocation': {'permissions': {'post_findings': True}}}, 'invocation.permissions'),
            ({'invocation': {'options': {'tasks': ['read-feedback', {'stage': 'reviews'}]}}}, 'invocation.options.tasks'),
            ({'invocation': {'options': {'reviewers': ['review']}}}, 'invocation.options.reviewers')]
        for changes, path in cases:
            for name in ('dk-pr-reviewers-run', 'dk-code-simplify'):
                if name == 'dk-code-simplify' and path.startswith('options.'):
                    continue
                with self.subTest(name=name, path=path), patch.object(reviewers.dk_pr_fix, 'preflight') as port:
                    result = reviewers.preflight(name, deployment={}, repository='/unit/repository', transport=object(),
                        **{'request': REQUEST, **changes})
                    self.assertEqual((result['preflight'], result['error']['path']), ('rejected', path))
                    port.assert_not_called()

    def test_simplifier_options_select_exactly_one_read_only_adapter(self):
        for priority in ('change-first', 'code-first'):
            for related in (False, True):
                with self.subTest(priority=priority, related=related), patch.object(reviewers.dk_pr_fix, 'preflight',
                    return_value={'preflight': 'rejected'}) as port:
                    reviewers.preflight('dk-code-simplify', request=REQUEST, deployment={},
                        repository='/unit/repository', transport=object(),
                        options={'priority': priority, 'allow_untouched_code': related},
                        configuration=configuration_document())
                    selected = reviewers.simplifier(priority, related)
                    self.assertEqual(port.call_args.kwargs['invocation']['options']['tasks'],
                                     [{'stage': 'reviews', 'reviewers': [selected]}])
                    self.assertIn(selected, admission.SIMPLIFIERS)
        for options in ({'priority': 'small'}, {'allow_untouched_code': 'yes'}, {'reviewers': ['review']}):
            with self.subTest(options=options), self.assertRaises(admission.AdmissionError):
                reviewers.check_options('dk-code-simplify', options)


class ReviewerResults(unittest.TestCase):
    def values(self):
        coverage = {'findings': {'confirmed': ['f1', 'ordinary'], 'rejected': ['f2'], 'unverified': ['f3']},
            'occurrences': [{'id': 'review', 'adapter': 'review', 'role': 'ordinary'},
                            {'id': 'simplify', 'adapter': 'simplify', 'role': 'simplification'},
                            {'id': 'verify', 'adapter': 'finding_verification', 'role': 'verification'}],
            'required_missing': [], 'optional_omitted': [{'id': 'optional', 'status': 'failed'}],
            'outcome': 'findings', 'complete': True, 'clean_review': False}
        candidates = [{'id': ident, 'original_id': ident, 'task': task, 'text': 'Finding ' + ident,
                       'location': {'path': 'a.py', 'line': 1}, 'private': 'not a result field'}
                      for ident, task in (('f1', 'simplify'), ('f2', 'simplify'), ('f3', 'simplify'), ('ordinary', 'review'))]
        reports = {'simplify': {'findings': ['f1'], 'deliverables': {
                    'deferred_observations': [{'text': 'Restructure parser.', 'scope': 'outside changed hunks'}]}},
                   'review': {'findings': ['ordinary']}}
        return coverage, candidates, reports

    def test_reviewer_results_preserve_coverage_and_project_only_known_findings(self):
        review, candidates, reports = self.values()
        output = reviewers.result('dk-pr-reviewers-run', review, candidates, reports)
        self.assertEqual([item['id'] for item in output['findings']['confirmed']], ['f1', 'ordinary'])
        self.assertEqual([item['id'] for item in output['findings']['rejected']], ['f2'])
        self.assertEqual([item['id'] for item in output['findings']['unverified']], ['f3'])
        self.assertNotIn('private', output['findings']['confirmed'][0])
        self.assertNotIn('location', output['findings']['confirmed'][0])
        self.assertEqual(output['outcome'], 'findings')
        self.assertEqual(output['required_missing'], [])
        self.assertEqual(output['optional_omitted'], [{'id': 'optional', 'status': 'failed'}])
        self.assertEqual((output['approve'], output['ready'], output['publication'], output['authority']),
                         (False, False, False, 'none'))
        output['occurrences'][1]['report']['findings'].append('changed')
        output['optional_omitted'][0]['status'] = 'changed'
        self.assertEqual(reports['simplify']['findings'], ['f1'])
        self.assertEqual(review['optional_omitted'][0]['status'], 'failed')

    def test_simplification_recommends_without_review_coverage_or_authority(self):
        review, candidates, reports = self.values()
        output = reviewers.result('dk-code-simplify', review, candidates, reports)
        self.assertEqual(output['status'], 'complete')
        self.assertEqual([item['original_id'] for item in output['recommendations']], ['f1'])
        self.assertEqual([item['original_id'] for item in output['rejected']], ['f2'])
        self.assertEqual([item['original_id'] for item in output['unverified']], ['f3'])
        self.assertEqual(output['deferred_observations'], reports['simplify']['deliverables']['deferred_observations'])
        self.assertEqual((output['clean_review'], output['replaces_review'], output['approve'], output['ready'],
                          output['publication'], output['authority']), (False, False, False, False, False, 'none'))
        output['deferred_observations'][0]['text'] = 'changed'
        self.assertEqual(reports['simplify']['deliverables']['deferred_observations'][0]['text'], 'Restructure parser.')
        review['complete'] = False; review['required_missing'] = ['verify']
        self.assertEqual(reviewers.result('dk-code-simplify', review, candidates, reports)['status'], 'incomplete')


class ApproverRules(unittest.TestCase):
    def candidates(self):
        return [{'kind': 'user', 'name': 'alice', 'sources': ['requested']},
                {'kind': 'user', 'name': 'bob', 'sources': ['review:0']},
                {'kind': 'team', 'name': 'core', 'sources': ['.github/CODEOWNERS:3']}]

    @staticmethod
    def output(**chosen):
        values = {'reviewers': [], 'team_reviewers': [], **chosen}
        return {'summary': 'Selected from evidence.', **{
            key: [{('login' if key == 'reviewers' else 'slug'): name, 'reason': 'Relevant evidence.', 'sources': sources}
                  for name, sources in value] for key, value in values.items()}}

    def test_choices_outside_the_evidence_block_the_selection(self):
        selected = approvers.check_selection(self.output(reviewers=[('Alice', ['requested'])],
                                                        team_reviewers=[('core', ['.github/CODEOWNERS:3'])]), self.candidates())
        self.assertEqual((selected['reviewers'], selected['team_reviewers']), (['alice'], ['core']))
        for chosen in ({'reviewers': [('mallory', ['requested'])]}, {'reviewers': [('carol', ['.github/CODEOWNERS:2'])]},
                       {'reviewers': [('author', ['review:3'])]}, {'reviewers': [('alice', ['review:0'])]},
                       {'reviewers': [('alice', ['requested']), ('Alice', ['requested'])]},
                       {'team_reviewers': [('writers', ['.github/CODEOWNERS:4'])]},
                       {'reviewers': [('alice', [{'source': 'requested'}])]}, {'reviewers': [('alice', [['requested']])]}):
            with self.subTest(chosen=chosen), self.assertRaises(admission.AdmissionError):
                approvers.check_selection(self.output(**chosen), self.candidates())

    def test_exact_override_is_preserved_and_invalid_names_are_rejected(self):
        for override in ({'reviewers': [], 'team_reviewers': []}, {'reviewers': ['author', 'Zed'], 'team_reviewers': ['core']}):
            self.assertEqual(approvers.check_override(override), override)
            detached = approvers.check_override(override); detached['reviewers'].append('new')
            self.assertNotIn('new', override['reviewers'])
        self.assertIsNone(approvers.check_override(None))
        for override in ({'reviewers': ['@alice'], 'team_reviewers': []}, {'reviewers': ['a', 'A'], 'team_reviewers': []},
                         {'reviewers': [], 'team_reviewers': ['owner/core']}, {'reviewers': []}):
            with self.subTest(override=override), self.assertRaises(admission.AdmissionError):
                approvers.check_override(override)

    def test_request_payload_requires_complete_selection_at_exact_pr_and_head(self):
        selection = {'complete': True, 'pr': PR, 'head': HEAD, 'reviewers': ['alice'], 'team_reviewers': ['core']}
        payload = approvers.request_payload(selection, pr=PR, head=HEAD)
        self.assertEqual(payload, {'reviewers': ['alice'], 'team_reviewers': ['core']})
        payload['reviewers'].append('new'); self.assertEqual(selection['reviewers'], ['alice'])
        self.assertIsNone(approvers.request_payload({**selection, 'reviewers': [], 'team_reviewers': []}, pr=PR, head=HEAD))
        for changes in ({'complete': False}, {'pr': 'https://github.com/other/repo/pull/7'}, {'head': 'b' * 40}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                approvers.request_payload({**selection, **changes}, pr=PR, head=HEAD)

    def test_codeowners_patterns_follow_github_matching(self):
        cases = [('*', 'a/b.py', True), ('*.py', 'src/x.py', True), ('/docs/', 'docs/a.md', True),
                 ('docs/', 'x/docs/a.md', True), ('/docs/', 'x/docs/a.md', False), ('apps/', 'apps/x/y', True),
                 ('docs/*', 'docs/getting-started.md', True), ('docs/*', 'docs/build-app/troubleshooting.md', False),
                 ('src/*.py', 'src/a.py', True), ('src/*.py', 'src/b/a.py', False),
                 ('src/**/a.py', 'src/b/c/a.py', True), ('/build/logs/', 'build/logs/x', True),
                 ('apps/github', 'apps/github/x.rb', True), ('**/logs', 'deep/logs/x', True)]
        for pattern, path, expected in cases:
            with self.subTest(pattern=pattern, path=path):
                self.assertEqual(approvers._pattern(pattern)(path), expected)
        for pattern in ('[Section]', '!negative', '\\escaped'):
            self.assertIsNone(approvers._pattern(pattern))

    def test_codeowners_last_matching_rule_wins_over_literal_git_read_port(self):
        with patch.object(approvers, '_git', side_effect=[b'.github/CODEOWNERS\nCODEOWNERS\n',
            b'docs/build-app/ @app-owner\ndocs/* @docs-owner\n']) as reader:
            owners = approvers.codeowners('/unit/repository', HEAD,
                ['docs/getting-started.md', 'docs/build-app/troubleshooting.md'], 'owner')['owners']
        self.assertEqual(owners['docs/getting-started.md'], [('user', 'docs-owner', '.github/CODEOWNERS:2')])
        self.assertEqual(owners['docs/build-app/troubleshooting.md'], [('user', 'app-owner', '.github/CODEOWNERS:1')])
        self.assertEqual(reader.call_args_list[1].args, ('/unit/repository', 'show', HEAD + ':.github/CODEOWNERS'))

    def test_preflight_rejects_authority_prompts_and_bad_inputs(self):
        grant = {'request_id': 'r', 'instruction': 'Request their reviews.', 'source': 'chat:1'}
        for changes, path in (({'head': 'main'}, 'head'),
                              ({'override': {'reviewers': ['@a'], 'team_reviewers': []}}, 'override.reviewers[0]'),
                              ({'invocation': {'prompts': [{'id': 'p'}]}}, 'invocation.prompts'),
                              ({'request': {**REQUEST, 'authorizations': {'request_review': grant}}}, 'request.authorizations')):
            with self.subTest(path=path):
                result = approvers.installed_preflight(deployment={}, repository='/unit/repository', transport=object(),
                    **{'request': REQUEST, 'head': HEAD, **changes})
                self.assertEqual((result['preflight'], result['error']['path']), ('rejected', path), result)


class GitHubReadRules(unittest.TestCase):
    def test_github_reads_use_bounded_read_only_routes(self):
        from prfix.approvers import GitHubEvidence, MAX_SEARCH_PATHS

        class Transport:
            host = 'github.com'

            def __init__(self):
                self.routes = []

            def request(self, method, path):
                self.routes.append((method, path))
                if path.endswith('/bob/permission'):
                    return {'permission': 'write', 'role_name': 'senior-dev'}  # A custom repository role.
                if path.endswith('/permission'):
                    return {'permission': 'write', 'role_name': 'maintain'}
                if '/reviews?' in path:
                    return [{'id': n} for n in range(100 if path.endswith('page=1') else 3)]
                if '/commits?' in path:
                    return [{'author': {'id': 5, 'login': 'frank', 'type': 'User'}}, {'author': None}]
                return {'html_url': PR}

            def pages(self, path):
                self.routes.append(('GET', path))
                return [{'slug': 'core', 'permission': 'push'}, {'slug': 'docs', 'permission': 'pull'}]

        transport = Transport()
        github = GitHubEvidence(transport)
        self.assertEqual(github.pull_request(PR), {'html_url': PR})
        self.assertEqual(github.reviews(PR, 1)['next'], 2)
        self.assertIsNone(github.reviews(PR, 2)['next'])
        self.assertEqual(github.permission('github.com/owner/repo', 'alice'), 'maintain')
        self.assertEqual(github.permission('github.com/owner/repo', 'bob'), 'write')
        self.assertEqual([github.team_permission('github.com/owner/repo', slug) for slug in ('Core', 'docs', 'x')],
                         ['write', 'read', 'none'])
        found = github.maintainers('github.com/owner/repo', ['src/app.py', 'docs/a.md'])
        self.assertEqual((found['complete'], [item['login'] for item in found['items']]), (True, ['frank']))
        self.assertFalse(github.maintainers('github.com/owner/repo', ['a b.py'])['complete'])
        reads = len(transport.routes)
        self.assertFalse(github.maintainers('github.com/owner/repo',
                                            [f'f{n}.py' for n in range(MAX_SEARCH_PATHS + 1)])['complete'])
        self.assertEqual(len(transport.routes), reads, 'an over-bound search reads no commit history')
        self.assertEqual({method for method, _ in transport.routes}, {'GET'})
        self.assertEqual(sum(1 for _, path in transport.routes if path.endswith('/teams')), 1, 'teams read once')


    def test_a_missing_codeowners_account_cannot_approve_but_other_failures_block(self):
        from prfix.approvers import GitHubEvidence
        from prfix.capture import CommandFailed

        def failure(status):
            return CommandFailed('gh', 1, json.dumps({'message': 'x', 'status': status}).encode())

        class Transport:
            host = 'github.com'

            def __init__(self, permission, account):
                self.failures, self.routes = {'permission': permission, 'users/': account}, []

            def request(self, method, path):
                self.routes.append(path)
                for key, status in self.failures.items():
                    if key in path and status is not None:
                        raise failure(status)
                return {'login': 'gone'}

        transport = Transport('404', '404')
        self.assertEqual(GitHubEvidence(transport).permission('github.com/owner/repo', 'gone'), 'no such account')
        self.assertEqual(transport.routes, ['repos/owner/repo/collaborators/gone/permission', 'users/gone'])
        # The account exists (the repository read failed) or the read failed otherwise: still a blocker.
        for permission, account in (('404', None), ('404', '500'), ('403', '404')):
            with self.subTest(permission=permission, account=account), self.assertRaises(CommandFailed):
                GitHubEvidence(Transport(permission, account)).permission('github.com/owner/repo', 'gone')
