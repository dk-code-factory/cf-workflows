"""Real helper execution with a closed disposable remote/GitHub boundary."""
import json
import os
from pathlib import Path
import sys

spec=json.loads(Path(sys.argv[1]).read_text())
os.environ['CF_WORKFLOWS_STATE']=spec['state']
sys.path.insert(0,str(Path(__file__).resolve().parent))
sys.path.insert(0,spec['helpers'])
sys.path.insert(0,spec['read_fixture'])
import action
from world import GitHub, LocalPublication
from prfix import publishing

publishing.Publication=LocalPublication
request=json.load(sys.stdin)
operation=request.pop('fixture_operation')
with Path(spec['log']).open('a') as stream:
    stream.write(json.dumps({'operation':operation,**request})+'\n')
print(json.dumps(action.handle(operation,request,spec['workspace'],GitHub(spec))))
