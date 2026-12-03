"""One real installed helper call with an exhaustive, read-only fake GitHub port."""
import json
import os
from pathlib import Path
import sys

spec = json.loads(Path(sys.argv[1]).read_text())
os.environ['CF_WORKFLOWS_STATE'] = spec['state']
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, spec['helpers'])
import action
from github import GitHub


request = json.load(sys.stdin)
operation = request.pop('fixture_operation')
with Path(spec['log']).open('a') as stream:
    stream.write(json.dumps({'operation': operation, **request}) + '\n')
print(json.dumps(action.handle(operation, request, spec['workspace'], GitHub(spec))))
