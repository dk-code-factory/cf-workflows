"""Linked discussion schema, source bounds and reuse keys with literal values."""
import copy
import _strptime  # Load datetime parsing support before the no-I/O rule checks.
import unittest
from unittest.mock import Mock, patch

from tests import dk_pr_fix  # noqa: F401 (installed helper import path only)
from prfix import decisions
from prfix.core import identity

PR = identity('https://github.com/owner/repo/pull/17')
HEAD, NEXT_HEAD = 'a' * 40, 'b' * 40
AT = '2026-11-25T10:01:00Z'
REPO = {'id': 'R_1', 'nameWithOwner': 'owner/repo', 'url': 'https://github.com/owner/repo'}
ACTOR = {'__typename': 'User', 'id': 'U_1', 'databaseId': 1, 'login': 'owner', 'url': 'https://github.com/owner'}


def connection(nodes):
    return {'nodes': nodes, 'totalCount': len(nodes), 'pageInfo': {'hasNextPage': False, 'hasPreviousPage': False,
            'startCursor': 'first' if nodes else None, 'endCursor': 'last' if nodes else None}}


def issue(number=3):
    parent = {'id': f'I_{number}', 'fullDatabaseId': str(1000 + number), 'number': number,
              'url': f'https://github.com/owner/repo/issues/{number}', 'repository': copy.deepcopy(REPO)}
    comment = {'id': f'C_{number}', 'fullDatabaseId': str(2000 + number),
               'url': parent['url'] + f'#issuecomment-{2000 + number}',
               'body': 'Keep the linked cache bounded.', 'author': copy.deepcopy(ACTOR), 'authorAssociation': 'OWNER',
               'createdAt': AT, 'updatedAt': AT, 'repository': copy.deepcopy(REPO), 'issue': copy.deepcopy(parent)}
    return {**parent, 'body': 'Keep linked issue context.', 'author': copy.deepcopy(ACTOR), 'authorAssociation': 'OWNER',
            'createdAt': AT, 'updatedAt': AT, 'comments': connection([comment])}


def response(issues=None, head=HEAD):
    return {'data': {'repository': {**copy.deepcopy(REPO), 'pullRequest': {'id': 'PR_17', 'fullDatabaseId': '117',
        'number': 17, 'url': PR['url'], 'headRefOid': head, 'repository': copy.deepcopy(REPO),
        'closingIssuesReferences': connection([issue()] if issues is None else issues)}}}}


def plan():
    return {'pr': PR, 'instructions': 'Retain governing decisions.',
            'options': {'accounts': [{'host': 'github.com', 'id': 1}]}}


def snapshot():
    return {'pr': PR, 'author_id': 1, 'actor_id': 1, 'head_repository': 'github.com/owner/repo',
            'head_branch': 'feature', 'target_branch': 'main', 'discussion': 'discussion',
            'instructions': 'instructions', 'settings': 'settings', 'head': HEAD,
            'identities': {'metadata_head': HEAD}, 'decision_issues': decisions._issue_capture(PR, response(), HEAD)}


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('linked issue rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)


class CaptureRules(IsolatedRules):
    def test_complete_connections_accept_empty_one_and_eight_issues(self):
        for count in (0, 1, 8):
            with self.subTest(count=count):
                checked = decisions._issue_capture(PR, response([issue(n + 1) for n in range(count)]), HEAD)
                self.assertEqual([row['number'] for row in checked['issues']], list(range(1, count + 1)))
        self.assertEqual(decisions._issue_capture(PR, response(), HEAD)['issues'][0]['comments'][0]['id'], 2003)

    def test_incomplete_or_foreign_issue_capture_rejects_literal_observations(self):
        def injure(value, name):
            repo = value['data']['repository']; pull = repo['pullRequest']
            links = pull['closingIssuesReferences']; item = links['nodes'][0]
            comments = item['comments']; comment = comments['nodes'][0]
            if name == 'errors': value['errors'] = [{'message': 'partial'}]
            elif name == 'head': pull['headRefOid'] = '0' * 40
            elif name == 'repo': item['url'] = 'https://github.com/foreign/repo/issues/3'
            elif name == 'overflow': links['totalCount'] = 9
            elif name == 'parent': comment['issue']['fullDatabaseId'] = '9999'
            elif name == 'shape': item['fullDatabaseId'] = True
            elif name == 'url': comment['url'] = 'https://github.com/owner/repo/issues/4#issuecomment-2003'
            elif name == 'duplicate': comments.update(nodes=[comment, copy.deepcopy(comment)], totalCount=2)
            elif name == 'incomplete': comments['totalCount'] = 100
            elif name == 'body': item['body'] = 'x' * 65537
            elif name == 'aggregate': item['body'] = 'x' * 65536; comment['body'] = 'y' * 65536
            elif name == 'account': item['author']['databaseId'] = None
            elif name == 'time': item['createdAt'] = '2026-11-25T10:01:00.1Z'
        for name in ('errors', 'head', 'repo', 'overflow', 'parent', 'shape', 'url', 'duplicate',
                     'incomplete', 'body', 'aggregate', 'account', 'time'):
            with self.subTest(case=name), self.assertRaises(ValueError):
                value = response(); injure(value, name)
                decisions._issue_capture(PR, value, HEAD)

    def test_two_equal_observations_are_required_under_the_same_query(self):
        provider = Mock(spec=['request'])
        provider.request.side_effect = [response(), response()]
        checked = decisions.capture_issues(provider, PR, HEAD)
        self.assertEqual(checked['issues'][0]['number'], 3)
        expected = ('POST', 'graphql', {'query': decisions.ISSUE_QUERY,
                    'variables': {'owner': 'owner', 'name': 'repo', 'number': 17}})
        self.assertEqual([call.args for call in provider.request.call_args_list], [expected, expected])
        changed = response(); changed['data']['repository']['pullRequest']['closingIssuesReferences']['nodes'][0]['body'] = 'Edited'
        provider.request.side_effect = [response(), changed]
        with self.assertRaisesRegex(ValueError, 'changed during capture'):
            decisions.capture_issues(provider, PR, HEAD)

    def test_retained_capture_requires_its_schema_pr_and_complete_original_projection(self):
        value = snapshot()
        self.assertEqual(decisions.issue_evidence(value), value['decision_issues'])
        for mutation in ('missing', 'version', 'pr', 'projection'):
            bad = copy.deepcopy(value)
            if mutation == 'missing': del bad['decision_issues']
            elif mutation == 'version': bad['decision_issues']['schema_version'] = True
            elif mutation == 'pr': bad['decision_issues']['pr'] = identity(PR['url'].replace('/17', '/18'))
            else: bad['decision_issues']['issues'][0]['body'] = 'Invented retained text'
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                decisions.issue_evidence(bad)


class SourceRules(IsolatedRules):
    def test_linked_sources_keep_numeric_authority_and_chronology(self):
        value = response()
        node = value['data']['repository']['pullRequest']['closingIssuesReferences']['nodes'][0]
        node['author'] = None
        node['comments']['nodes'][0]['author'] = {**ACTOR, '__typename': 'Bot', 'id': 'B_2',
                                                 'databaseId': 2, 'login': 'lint[bot]'}
        checked = decisions._issue_capture(PR, value, HEAD)
        sources, _ = decisions.collect(plan(), {}, heading='Decisions', issues=checked['issues'])
        by_id = {source['id']: source for source in sources}
        self.assertEqual(by_id['issue:3']['authority'], 'participant')
        self.assertEqual(by_id['issue-comment:3:2003']['authority'], 'bot')
        self.assertEqual(by_id['issue:3']['url'], issue()['url'])
        self.assertEqual([source['id'] for source in sources],
                         ['issue-comment:3:2003', 'issue:3', 'instruction:request'])
        owned = decisions._issue_capture(PR, response(), HEAD)['issues']
        sources, _ = decisions.collect(plan(), {}, heading='Decisions', issues=owned)
        self.assertTrue(all(source['authority'] == 'user' for source in sources))

    def test_linked_allowance_cannot_expand_original_ordinary_source_cap(self):
        discussion = {'body': 'Original PR discussion.', 'metadata': {'user': {'id': 1, 'login': 'owner'}}}
        for key in ('comments', 'reviews', 'inline'):
            discussion[key] = [{'id': number, 'body': 'Ordinary source.', 'user': {'id': 1, 'login': 'owner'},
                                'author_association': 'OWNER', 'created_at': AT} for number in range(1, 10000)]
        answers = [{'answer_id': 'answer-' + str(number), 'value': 'Retained answer.'} for number in range(260)]
        linked = decisions._issue_capture(PR, response(), HEAD)['issues']
        original, _ = decisions.collect(plan(), discussion, heading='Decisions', answers=answers[:-1])
        self.assertEqual(len(original), decisions.MAX_SOURCES)
        with_issues, _ = decisions.collect(plan(), discussion, heading='Decisions', answers=answers[:-1], issues=linked)
        self.assertEqual(len(with_issues), decisions.MAX_SOURCES + 2)
        self.assertEqual([row['id'] for row in with_issues if row['kind'] in ('issue', 'issue_comment')],
                         ['issue-comment:3:2003', 'issue:3'])
        for issues in ((), linked):
            with self.subTest(linked=bool(issues)), self.assertRaisesRegex(ValueError, 'bounded source count'):
                decisions.collect(plan(), discussion, heading='Decisions', answers=answers, issues=issues)
        advisory = {'id': 'alternative:overflow', 'kind': 'issue', 'text': 'Advisory source.', 'public': False,
                    'url': None, 'author': None, 'authority': 'advisory', 'created_at': None}
        with self.assertRaisesRegex(ValueError, 'bounded source count'):
            decisions.collect(plan(), discussion, heading='Decisions', answers=answers[:-1], alternatives=[advisory])

    def test_binding_excludes_a_consistent_new_head_but_validates_it_before_reuse(self):
        value = snapshot(); task = {'id': 'decisions', 'kind': 'decisions', 'definition_digest': 'c' * 64}
        original = decisions.binding(value, task)
        changed = copy.deepcopy(value)
        changed['head'] = NEXT_HEAD; changed['identities']['metadata_head'] = NEXT_HEAD
        changed['decision_issues']['links']['pullRequest']['headRefOid'] = NEXT_HEAD
        self.assertEqual(decisions.binding(changed, task), original)
        changed['decision_issues']['links']['pullRequest']['headRefOid'] = HEAD
        with self.assertRaisesRegex(ValueError, 'metadata head differs'):
            decisions.binding(changed, task)
        changed = copy.deepcopy(value)
        node = changed['decision_issues']['links']['pullRequest']['closingIssuesReferences']['nodes'][0]
        node['comments']['nodes'][0]['body'] = 'Changed governing comment'
        changed['decision_issues'] = decisions._issue_capture(PR, {'data': {'repository': changed['decision_issues']['links']}}, HEAD)
        self.assertNotEqual(decisions.binding(changed, task), original)
