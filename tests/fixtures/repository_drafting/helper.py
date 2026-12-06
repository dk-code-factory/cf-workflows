"""Actual original helper, with every provider access forbidden."""
import json
import os
from pathlib import Path
import sys

spec = json.loads(Path(sys.argv[1]).read_text())
os.environ['CF_WORKFLOWS_STATE'] = spec['state']
sys.path.insert(0, spec['helpers'])
import action


def forbidden_provider(*args, **kwargs):
    raise AssertionError('repository drafting cannot construct a PR or publication provider')


request = json.load(sys.stdin)
operation = request.pop('fixture_operation')
with Path(spec['log']).open('a') as stream:
    stream.write(json.dumps({'operation': operation, **request}) + '\n')
print(json.dumps(action.handle(operation, request, spec['workspace'], forbidden_provider)))
