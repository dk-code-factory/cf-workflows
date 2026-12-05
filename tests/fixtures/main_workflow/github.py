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
        assert (method, path) == ('POST', 'graphql'), (method, path)
        assert body == {'query': MERGE_REQUIREMENTS_QUERY, 'variables': {'owner': owner,
            'name': name, 'number': metadata['number'], 'cursor': None}}, body
        return {'data': {'repository': {'pullRequest': {'headRefOid': self.spec['head'],
            'isDraft': False, 'mergeable': 'MERGEABLE', 'mergeStateStatus': 'CLEAN',
            'reviewDecision': 'APPROVED', 'reviewRequests': {'totalCount': 0, 'nodes': [],
                'pageInfo': {'hasNextPage': False, 'endCursor': None}}}}}}

    def __getattr__(self, name):
        raise AssertionError('unconfigured GitHub effect: ' + name)
