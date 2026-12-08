"""Routing and installed route checks over literal requests and explicit identity read ports."""
from collections import Counter
import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission, dk_pr_fix, dk_pr_review, routing

# Load the shipped production helper without importing a workflow test fixture.
HELPERS = dk_pr_fix.INSTALL / 'workflows/helpers'
sys.path.insert(0, str(HELPERS))
from prfix import iteration  # noqa: E402

PR = 'https://github.com/Owner/Repo/pull/7'
GHE = 'https://ghe.example.com/team/service/pull/3'
MERGE = {'request_id': 'merge-1', 'instruction': 'Check out this PR, iterate, then merge it.', 'source': 'chat:1'}
ME, THEM = {'id': 11, 'login': 'me'}, {'id': 12, 'login': 'them'}


class GitHub:
    """Answers pull_request and viewer from fixture identities; everything else fails closed."""

    def __init__(self, author, viewer, url=PR, number=7):
        self.pull = {'html_url': url, 'number': number, 'user': author}
        self.user = viewer
        self.calls = Counter()
        self.hosts = []

    def pull_request(self, pr):
        self.calls['pull_request'] += 1
        if isinstance(self.pull, Exception):
            raise self.pull
        return copy.deepcopy(self.pull)

    def viewer(self, host):
        self.calls['viewer'] += 1
        self.hosts.append(host)
        if isinstance(self.user, Exception):
            raise self.user
        return copy.deepcopy(self.user)

    def __getattr__(self, name):
        if name.startswith('__'):
            raise AttributeError(name)

        def unconfigured(*args, **kwargs):
            self.calls[name] += 1
            raise AssertionError('unconfigured fixture operation: ' + name)
        return unconfigured


def request(pr=PR, **extra):
    return {'pr': pr, 'instructions': '  Iterate on this PR exactly as discussed.\n', **extra}


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('routing rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)


class RouteRules(RuleCase):

    def route(self, github, **arguments):
        result = routing.route(transport=github, **{'request': request(), **arguments})
        self.assertLessEqual(set(github.calls), {'pull_request', 'viewer'})
        self.assertTrue(all((count <= 1 for count in github.calls.values())), github.calls)
        return result

    def test_own_pr_routes_to_fixing_and_another_authors_to_review(self):
        mine = self.route(GitHub({'id': 11, 'login': 'me'}, {'id': 11, 'login': 'me'}))
        self.assertEqual((mine['status'], mine['route'], mine['skill'], mine['ownership'], mine['basis']), ('routed', 'fix', 'cf-workflows:dk-pr-fix', 'mine', 'identity'))
        self.assertEqual(mine['identity'], {'matched': 'actor', 'compared': 'numeric_id'})
        others = self.route(GitHub({'id': 12, 'login': 'them'}, {'id': 11, 'login': 'me'}))
        self.assertEqual((others['route'], others['skill'], others['ownership']), ('review', 'cf-workflows:dk-pr-review', 'others'))
        self.assertIsNone(others['maintain_other'])
        self.assertIsNone(others['invocation'])

    def test_multi_account_hosts_match_by_host_and_numeric_id(self):
        accounts = [{'host': 'github.com', 'id': 42}, {'host': 'ghe.example.com', 'id': 7}]
        actor = {'id': 11, 'login': 'me-work'}
        cases = ((PR, 42, 'fix', 'account'), (PR, 7, 'review', None), (GHE, 7, 'fix', 'account'), (GHE, 42, 'review', None))
        for url, author, route, matched in cases:
            with self.subTest(url=url, author=author):
                number = int(url.rsplit('/', 1)[1])
                github = GitHub({'id': author, 'login': 'someone'}, actor, url=url, number=number)
                result = self.route(github, request=request(url), accounts=accounts)
                self.assertEqual((result['route'], result['identity']['matched']), (route, matched))
                self.assertEqual(github.hosts, [url.split('/')[2]])

    def test_renamed_and_reused_logins_never_decide_ownership(self):
        renamed = self.route(GitHub({'id': 11, 'login': 'new-name'}, {'id': 11, 'login': 'old-name'}))
        self.assertEqual(renamed['route'], 'fix')
        reused = self.route(GitHub({'id': 99, 'login': 'me'}, {'id': 11, 'login': 'me'}))
        self.assertEqual((reused['route'], reused['ownership']), ('review', 'others'))
        github = GitHub({'id': 42, 'login': 'me-bot'}, {'id': 11, 'login': 'me'})
        blocked = routing.route(request=request(), accounts=['me-bot'], transport=github)
        self.assertEqual((blocked['status'], blocked['route']), ('blocked', None))
        self.assertEqual(github.calls, Counter(), 'invalid configuration blocks before any read')

    def test_missing_or_inconsistent_identity_never_guesses_a_route(self):
        actor = {'id': 11, 'login': 'me'}
        cases = {'author without id': GitHub({'login': 'them'}, actor), 'author id as text': GitHub({'id': '12', 'login': 'them'}, actor), 'author id zero': GitHub({'id': 0, 'login': 'them'}, actor), 'ghost author': GitHub(None, actor), 'actor without id': GitHub({'id': 12, 'login': 'them'}, {'login': 'me'}), 'actor boolean id': GitHub({'id': 12, 'login': 'them'}, {'id': True, 'login': 'me'}), 'pull read fails': GitHub(None, actor), 'viewer read fails': GitHub({'id': 12, 'login': 'them'}, PermissionError('token lacks user scope')), 'another PR': GitHub({'id': 11, 'login': 'me'}, actor, url='https://github.com/owner/repo/pull/8', number=8), 'another repository': GitHub({'id': 11, 'login': 'me'}, actor, url='https://github.com/owner/fork/pull/7')}
        cases['pull read fails'].pull = TimeoutError('network')
        for name, github in cases.items():
            with self.subTest(name):
                result = self.route(github)
                self.assertEqual((result['status'], result['route'], result['skill']), ('blocked', None, None))
                self.assertTrue(result['reason'])
        github = GitHub({'id': 11, 'login': 'me'}, actor)
        result = routing.route(request=request('https://github.com/owner/repo/issues/7'), transport=github)
        self.assertEqual(result['status'], 'blocked')
        self.assertEqual(github.calls, Counter())

    def test_repository_targeted_request_is_blocked_without_reads(self):
        github = GitHub({'id': 11, 'login': 'me'}, {'id': 11, 'login': 'me'})
        result = routing.route(request={'repository': 'github.com/owner/repo', 'instructions': 'Iterate.'}, transport=github)
        self.assertEqual((result['status'], result['route'], result['skill']), ('blocked', None, None))
        self.assertEqual(github.calls, Counter())

    def test_routing_preserves_the_exact_request_and_grants_nothing(self):
        original = request(logical_run='iteration-7', authorizations={'merge': MERGE})
        result = self.route(GitHub({'id': 11, 'login': 'me'}, {'id': 11, 'login': 'me'}), request=original)
        self.assertEqual(result['request'], original)
        self.assertEqual(result['withheld'], [])
        self.assertIsNone(result['invocation'])
        review = self.route(GitHub({'id': 12, 'login': 'them'}, {'id': 11, 'login': 'me'}), request=original)
        self.assertEqual(review['request']['authorizations'], {'merge': MERGE})
        self.assertEqual(review['request']['instructions'], original['instructions'])

    def test_analysis_only_requests_stay_read_only_on_any_route(self):
        original = request(authorizations={'merge': MERGE})
        for author in (11, 12):
            with self.subTest(author=author):
                result = self.route(GitHub({'id': author, 'login': 'x'}, {'id': 11, 'login': 'me'}), request=original, analysis_only=True)
                self.assertEqual((result['route'], result['basis']), ('review', 'analysis_only'))
                self.assertNotIn('authorizations', result['request'])
                self.assertEqual(result['withheld'], ['merge'])
                self.assertEqual(result['invocation']['options']['prohibitions'], list(admission.ACTIONS))
                self.assertEqual(result['request']['instructions'], original['instructions'])
        explicit = {'route': 'fix', 'request_id': 'r2', 'instruction': 'Fix it.', 'source': 'chat:2'}
        blocked = self.route(GitHub({'id': 11, 'login': 'me'}, {'id': 11, 'login': 'me'}), explicit=explicit, analysis_only=True)
        self.assertEqual(blocked['status'], 'blocked')

    def test_explicit_requests_override_selection_without_new_authority(self):
        review = {'route': 'review', 'request_id': 'r1', 'instruction': 'Just review my PR.', 'source': 'chat:1'}
        own = self.route(GitHub({'id': 11, 'login': 'me'}, {'id': 11, 'login': 'me'}), explicit=review)
        self.assertEqual((own['route'], own['ownership'], own['basis']), ('review', 'mine', 'explicit'))
        self.assertEqual(own['invocation']['options']['prohibitions'], ['approve_pr'])
        approval = {'request_id': 'a1', 'instruction': 'Approve it.', 'source': 'chat:1'}
        refused = self.route(GitHub({'id': 11, 'login': 'me'}, {'id': 11, 'login': 'me'}), explicit=review, request=request(authorizations={'approve_pr': approval}))
        self.assertEqual(refused['status'], 'blocked')
        fix = {'route': 'fix', 'request_id': 'r3', 'instruction': 'Maintain their PR.', 'source': 'chat:3'}
        other = self.route(GitHub({'id': 12, 'login': 'them'}, {'id': 11, 'login': 'me'}), explicit=fix)
        self.assertEqual((other['route'], other['ownership']), ('fix', 'others'))
        self.assertEqual(other['maintain_other'], {'request_id': 'r3', 'instruction': 'Maintain their PR.', 'source': 'chat:3'})
        self.assertNotIn('authorizations', other['request'])
        for bad in ({**fix, 'route': 'merge'}, {'route': 'fix'}, {**fix, 'source': ' '}, {**fix, 'route': ['fix']}, {**fix, 'route': {'fix': 1}}):
            with self.subTest(bad=bad):
                self.assertEqual(self.route(GitHub({'id': 12, 'login': 'them'}, {'id': 11, 'login': 'me'}), explicit=bad)['status'], 'blocked')

    def test_invocation_scope_keeps_routed_prohibitions(self):
        routed = {'invocation': {'options': {'prohibitions': ['push', 'merge']}}}
        merged = routing.invocation(routed, {'options': {'prohibitions': ['push'], 'reviewers': ['review']}, 'permissions': {'merge': True}})
        self.assertEqual(merged['options']['prohibitions'], ['push', 'merge'])
        self.assertEqual(merged['options']['reviewers'], ['review'])
        self.assertEqual(merged['permissions'], {'merge': True})
        self.assertIsNone(routing.invocation({'invocation': None}))
        for malformed in (['options'], {'options': ['prohibitions']}, {'options': {'prohibitions': 'push'}}, {'options': {'prohibitions': {'push': True}}}):
            with self.subTest(malformed=malformed):
                self.assertEqual(routing.invocation(routed, malformed), malformed)


def installed_inputs(author=11, actor=11, route='fix', **extra):
    return {'route': route, 'identity': {'author': author, 'actor': actor}, 'accounts': [], 'permissions': {}, **extra}


class InstalledRouteRules(RuleCase):
    def test_installed_route_check_rejects_changed_identity_or_route(self):
        cases = {
            'another token': (GitHub(ME, {'id': 13, 'login': 'me'}), {}, 'differs from the identities'),
            'renamed login keeps the route': (GitHub({'id': 11, 'login': 'renamed'}, ME), {}, None),
            'viewer read fails': (GitHub(ME, PermissionError('scope')), {}, 'unavailable'),
            'another PR': (GitHub(ME, ME, url='https://github.com/owner/repo/pull/8', number=8), {}, 'another PR'),
            'author without ID': (GitHub({'login': 'me'}, ME), {}, 'no immutable numeric ID'),
            'review of own PR with approval': (GitHub(ME, ME), {'route': 'review',
                                                                'permissions': {'approve_pr': True}}, 'never approves'),
            'unknown route': (GitHub(ME, ME), {'route': 'merge'}, 'fix or review only'),
            'login as identity': (GitHub(ME, ME), {'identity': {'author': 'me', 'actor': 11}}, 'positive integer'),
            'other accounts': (GitHub(ME, ME), {'accounts': ['me']}, '{host, id}'),
        }
        for name, (github, changes, message) in cases.items():
            with self.subTest(name=name):
                if message is None:
                    self.assertEqual(iteration.route_operation(github, request(), installed_inputs(**changes))['route'], 'fix')
                    continue
                with self.assertRaisesRegex(ValueError, message.replace('{', '\\{').replace('}', '\\}')):
                    iteration.route_operation(github, request(), installed_inputs(**changes))
        with self.assertRaisesRegex(ValueError, 'maintain_other'):
            iteration.route_operation(GitHub(THEM, ME), request(), installed_inputs(author=12))
        explicit = {'request_id': 'r3', 'instruction': 'Maintain their PR.', 'source': 'chat:3'}
        self.assertEqual(iteration.route_operation(GitHub(THEM, ME), request(maintain_other=explicit),
                                                  installed_inputs(author=12))['route'], 'fix')
        with self.assertRaisesRegex(ValueError, 'never maintains'):
            iteration.route_operation(GitHub(THEM, ME), request(maintain_other=explicit),
                                      installed_inputs(author=12, route='review'))

    def test_installed_github_identity_issues_exactly_two_read_only_routes(self):
        class Transport:
            def __init__(self):
                self.host, self.routes = None, []

            def request(self, method, path, payload=None):
                self.routes.append((method, self.host, path, payload))
                return {'repos/owner/repo/pulls/7': {'html_url': PR, 'number': 7, 'user': THEM}, 'user': ME}[path]

        transport = Transport()
        result = iteration.route_operation(iteration.GitHubIdentity(transport), request(),
                                           installed_inputs(author=12, route='review'))
        self.assertEqual(result, {'route': 'review', 'ownership': 'others', 'identity': {'author': 12, 'actor': 11}})
        self.assertEqual(transport.routes, [('GET', 'github.com', 'repos/owner/repo/pulls/7', None),
                                            ('GET', 'github.com', 'user', None)])

    def test_recorded_ids_accounts_and_permissions_are_checked_before_identity_reads(self):
        for changes in ({'identity': {}}, {'identity': {'author': True, 'actor': 11}},
                         {'identity': {'author': -1, 'actor': 11}}, {'accounts': {}},
                         {'accounts': [{'host': 'github.com', 'id': True}]}, {'permissions': []}):
            github = GitHub(ME, ME)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                iteration.route_operation(github, request(), installed_inputs(**changes))
            self.assertEqual(github.calls, Counter())
        accounts = [{'host': 'GITHUB.COM', 'id': 12}]
        result = iteration.route_operation(GitHub(THEM, ME), request(), installed_inputs(author=12, accounts=accounts))
        self.assertEqual(result['ownership'], 'mine')


class PreflightRules(RuleCase):
    def test_maintain_other_needs_an_exact_request_on_the_fix_entry(self):
        boundary = Mock(side_effect=RuntimeError('reached-semantic-admission'))
        with patch.object(dk_pr_fix, 'verify_preflight_installation', return_value='a' * 64), \
                patch.object(Path, 'is_dir', return_value=True), \
                patch.object(dk_pr_fix, '_disjoint', return_value=True), \
                patch.object(dk_pr_fix, 'role_catalog', return_value={}), \
                patch.object(dk_pr_fix.semantic, 'admit', boundary):
            for mode, value in (('fix', {'request_id': 'r'}),
                                ('fix', {'request_id': 'r', 'instruction': ' ', 'source': 's'}),
                                ('review', {'request_id': 'r', 'instruction': 'Maintain.', 'source': 's'})):
                with self.subTest(mode=mode, value=value):
                    result = dk_pr_fix.preflight(request=request(), configuration=None, invocation=None,
                         deployment={}, repository=Path('/unit/repository'), transport=None, home=Path('/unit/state'),
                         maintain_other=value, mode=mode)
                    self.assertEqual((result['preflight'], result['error']['path']), ('rejected', 'maintain_other'))
            boundary.assert_not_called()
            with self.assertRaisesRegex(RuntimeError, '^reached-semantic-admission$'):
                dk_pr_fix.preflight(request=request(), configuration=None, invocation=None,
                         deployment={}, repository=Path('/unit/repository'), transport=None, home=Path('/unit/state'),
                         maintain_other={'request_id': 'r', 'instruction': 'Maintain.', 'source': 's'})
            boundary.assert_called_once()

    def test_a_malformed_invocation_is_rejected_not_coerced_by_routing(self):
        routed = routing.route(request=request(), analysis_only=True, transport=GitHub(ME, ME))
        malformed = routing.invocation(routed, {'options': {'prohibitions': 'push'}})
        with self.assertRaises(admission.AdmissionError) as caught:
            admission.check_option('prohibitions', malformed['options']['prohibitions'], 'invocation.options.prohibitions', {})
        self.assertEqual(caught.exception.path, 'invocation.options.prohibitions')
        valid = routing.invocation(routed, {'options': {'prohibitions': ['push']}})
        admission.check_option('prohibitions', valid['options']['prohibitions'], 'invocation.options.prohibitions', {})
        self.assertEqual(set(valid['options']['prohibitions']), set(admission.ACTIONS))


class EntryProjectionRules(RuleCase):
    def preflight(self, github, **extra):
        return routing.preflight(request=request(), github=github, transport=None, deployment={},
                                 repository=Path('/unit/repository'), **extra)

    def test_blocked_routing_or_other_accounts_admit_nothing(self):
        with patch.object(dk_pr_fix, 'preflight') as fix, patch.object(dk_pr_review, 'preflight') as review:
            result = self.preflight(GitHub({'login': 'them'}, ME))
            self.assertEqual((result['preflight'], result['error']['path']), ('blocked', 'routing'))
            fix.assert_not_called()
            review.assert_not_called()
        account = [{'host': 'github.com', 'id': 12}]
        for admitted_accounts, status in (([], 'rejected'), (account, 'admitted')):
            boundary = {'preflight': 'admitted', 'inputs': {'accounts': admitted_accounts},
                        'workflow': routing.ROUTES['fix'], 'installation': {'entry': dk_pr_fix.ENTRY},
                        'state': {'retained': True}, 'configuration_write': {'status': 'applied'}}
            with self.subTest(accounts=admitted_accounts), \
                    patch.object(dk_pr_fix, 'preflight', return_value=boundary) as fix:
                result = self.preflight(GitHub(THEM, ME), accounts=account)
            self.assertEqual(result['preflight'], status)
            self.assertEqual(result['configuration_write'], {'status': 'applied'})
            if status == 'rejected':
                self.assertEqual(result['error']['path'], 'accounts')
                self.assertNotIn('state', result)
            else:
                self.assertEqual(result['inputs'], {'accounts': account, 'route': 'fix', 'identity': {'author': 12, 'actor': 11}})
                self.assertEqual(result['installation']['entry'], routing.ENTRY)
                self.assertEqual(result['entry_workflow'], routing.ROUTES['fix'])
            self.assertIsNone(fix.call_args.kwargs['maintain_other'])

    def test_selected_admission_receives_the_exact_narrowed_request_and_rejections_are_preserved(self):
        original = request(authorizations={'merge': MERGE})
        for author, analysis_only, route in ((ME, False, 'fix'), (THEM, False, 'review'), (ME, True, 'review')):
            boundary = {'preflight': 'rejected', 'error': {'path': 'fixture-admission', 'message': 'Boundary response.'}}
            with self.subTest(author=author, analysis_only=analysis_only), \
                    patch.object(dk_pr_fix, 'preflight', return_value=boundary) as fix, \
                    patch.object(dk_pr_review, 'preflight', return_value=boundary) as review:
                result = routing.preflight(request=original, github=GitHub(author, ME), transport=None, deployment={},
                                           repository=Path('/unit/repository'), analysis_only=analysis_only,
                                           invocation={'permissions': {'merge': True}})
            chosen, other = (fix, review) if route == 'fix' else (review, fix)
            chosen.assert_called_once()
            other.assert_not_called()
            self.assertEqual(result['error'], boundary['error'])
            self.assertEqual(result['routing']['route'], route)
            forwarded = chosen.call_args.kwargs
            self.assertEqual(forwarded['request']['instructions'], original['instructions'])
            self.assertEqual(forwarded['invocation']['permissions'], {'merge': True})
            self.assertEqual(forwarded['request'].get('authorizations', {}), {} if analysis_only else {'merge': MERGE})
            if analysis_only:
                self.assertEqual(forwarded['invocation']['options']['prohibitions'], list(admission.ACTIONS))
