"""Finite original helpers over the production carrier/capability encoder."""
import json
import os
from pathlib import Path
import socket
import sys

spec=json.loads(Path(sys.argv[1]).read_text())
operation,private_socket=sys.argv[2:]
os.environ['CF_WORKFLOWS_STATE']=spec['state']
sys.path.insert(0,str(Path(__file__).resolve().parent))
sys.path.insert(0,spec['helpers'])
sys.path.insert(0,spec['read_fixture'])
import action
from carrier import retained
if spec['profile']=='partial-split':
    closed=Path(__file__).resolve().parent.parent/'splitting_remote'
    assert spec['closed_split_fixture']==str(closed)
    sys.path.insert(0,str(closed))
from world import GitHub, LocalPublication
from prfix import publishing, runtime_controls


class FixtureSocket(socket.socket):
    def connect(self,address):
        if address=='/engine-task-state/rpc.sock':
            address=private_socket
        return super().connect(address)


runtime_controls.socket.socket=FixtureSocket
publishing.Publication=LocalPublication
request=json.load(sys.stdin)
record=retained(request,operation)
with Path(spec['log']).open('a') as stream:
    stream.write(json.dumps(record)+'\n')
print(json.dumps(action.handle(operation,request,spec['workspace'],GitHub(spec))))
