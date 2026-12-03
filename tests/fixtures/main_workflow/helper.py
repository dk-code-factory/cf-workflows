"""One real installed helper call with an exhaustive, read-only fake GitHub port."""
import copy
import json
import os
from pathlib import Path
import sys

spec = json.loads(Path(sys.argv[1]).read_text())
os.environ['CF_WORKFLOWS_STATE'] = spec['state']
sys.path.insert(0, spec['helpers'])
import action


class GitHub:
    read_only = False
    last_capture = None

    def capture(self, pr):
        assert pr['url'] == spec['pr'], pr
        self.last_capture = copy.deepcopy(spec['evidence'])
        return self.last_capture

    def observe_ci(self, pr, head):
        assert pr['url'] == spec['pr'] and head == spec['head']
        return {'head': head, 'checks': [{'id': 'fixture-check', 'status': 'completed',
                'conclusion': 'success'}], 'evidence': 'deterministic-fixture-ci'}

    def __getattr__(self, name):
        raise AssertionError('unconfigured GitHub effect: ' + name)


request = json.load(sys.stdin)
operation = request.pop('fixture_operation')
with Path(spec['log']).open('a') as stream:
    stream.write(json.dumps({'operation': operation, **request}) + '\n')
print(json.dumps(action.handle(operation, request, spec['workspace'], GitHub())))
