"""Exhaustive read-only GitHub responses for the deterministic main scenario."""
import copy


MERGE_REQUIREMENTS_QUERY = """query($owner:String!,$name:String!,$number:Int!,$cursor:String){
      repository(owner:$owner,name:$name){pullRequest(number:$number){
        headRefOid isDraft mergeable mergeStateStatus reviewDecision
        reviewRequests(first:100,after:$cursor){totalCount pageInfo{hasNextPage endCursor}
          nodes{id requestedReviewer{__typename ... on User{id login}
            ... on Team{id slug organization{login}}}}}}}}"""


class GitHub:
    read_only = False
    last_capture = None

    def __init__(self, spec):
        self.spec = spec

    def capture(self, pr):
        assert pr['url'] == self.spec['pr'], pr
        self.last_capture = copy.deepcopy(self.spec['evidence'])
        return self.last_capture

    def observe_ci(self, pr, head):
        assert pr['url'] == self.spec['pr'] and head == self.spec['head']
        return {'head': head, 'checks': [{'id': 'fixture-check', 'status': 'completed',
                'conclusion': 'success'}], 'evidence': 'deterministic-fixture-ci'}

    def request(self, method, path, body):
        metadata = self.spec['evidence']['metadata']
        owner, name = metadata['base']['repo']['full_name'].split('/')
        number = metadata['number']
        url = self.spec['pr']
        from prfix.decisions import ISSUE_QUERY
        if (method, path, body) == ('POST', 'graphql', {'query': ISSUE_QUERY,
                'variables': {'owner': owner, 'name': name, 'number': number}}):
            repo = {'id': 'R_fixture', 'nameWithOwner': owner + '/' + name,
                    'url': url.rsplit('/pull/', 1)[0]}
            return {'data': {'repository': {**repo, 'pullRequest': {
                'id': 'PR_fixture', 'fullDatabaseId': '117', 'number': number, 'url': url,
                'headRefOid': self.spec['evidence']['metadata']['head']['sha'], 'repository': repo,
                'closingIssuesReferences': {'totalCount': 0, 'nodes': [], 'pageInfo': {
                    'hasNextPage': False, 'hasPreviousPage': False, 'startCursor': None, 'endCursor': None}}}}}}
        assert (method, path) == ('POST', 'graphql'), (method, path)
        assert body == {'query': MERGE_REQUIREMENTS_QUERY, 'variables': {'owner': owner,
            'name': name, 'number': metadata['number'], 'cursor': None}}, body
        return {'data': {'repository': {'pullRequest': {'headRefOid': self.spec['head'],
            'isDraft': False, 'mergeable': 'MERGEABLE', 'mergeStateStatus': 'CLEAN',
            'reviewDecision': 'APPROVED', 'reviewRequests': {'totalCount': 0, 'nodes': [],
                'pageInfo': {'hasNextPage': False, 'endCursor': None}}}}}}

    def __getattr__(self, name):
        raise AssertionError('unconfigured GitHub effect: ' + name)
