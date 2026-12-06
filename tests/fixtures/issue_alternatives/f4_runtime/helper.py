"""Original helper + genuine engine envelope; private socket mount substitution only."""
import copy
import json
import os
from pathlib import Path
import socket
import sys

spec = json.loads(Path(sys.argv[1]).read_text())
operation, private_socket = sys.argv[2:]
os.environ['CF_WORKFLOWS_STATE'] = spec['state']
sys.path.insert(0, spec['helpers'])
import action
from prfix import runtime_controls


class FixtureSocket(socket.socket):
    def connect(self, address):
        if address == '/engine-task-state/rpc.sock':
            address = private_socket
        return super().connect(address)


runtime_controls.socket.socket = FixtureSocket


def forbidden_provider(*args, **kwargs):
    raise AssertionError('issue-only analysis cannot construct a PR or publication provider')


request = json.load(sys.stdin)
assert request['caller_deadline']['scope']['phase'] == request['phase']
assert request['runtime_owner']['run_id']
# Capability credentials are never persisted in fixture evidence.
retained = copy.deepcopy(request)
retained['task_state'] = {'socket': request['task_state']['socket'], 'present': True}
with Path(spec['log']).open('a') as stream:
    stream.write(json.dumps({'operation': operation, **retained}) + '\n')
print(json.dumps(action.handle(operation, request, spec['workspace'], forbidden_provider)))
