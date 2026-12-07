"""Original repository helper only; actual encoder/owner/deadline/RPC carrier."""
import copy
import json
import os
from pathlib import Path
import socket
import sys


def forbidden_provider(*args, **kwargs):
    raise AssertionError('repository commit cannot construct a PR or publication provider')


def validate(request, operation):
    if operation not in ('invoke', 'native_accept'):
        raise ValueError('unconfigured repository commit primitive')
    scope = request['caller_deadline']['scope']
    assert scope['phase'] == request['phase']
    assert scope['context'] == {key: value for key, value in request['context'].items()
                                if key not in ('execution_fingerprint', 'credential_refs')}
    assert scope['runtime_owner'] == request['runtime_owner']
    assert request['runtime_owner']['run_id']
    assert type(request['runtime_owner']['generation']) is int and request['runtime_owner']['generation'] > 0
    assert request['caller_deadline']['version'] == 1
    assert request['caller_deadline']['clock'] == 'linux-clock-monotonic-v1'
    assert type(request['caller_deadline']['end_ns']) is int and request['caller_deadline']['end_ns'] > 0
    assert request['task_state']['socket'] == '/engine-task-state/rpc.sock'


def main():
    spec = json.loads(Path(sys.argv[1]).read_text()); operation, private_socket = sys.argv[2:]
    os.environ['CF_WORKFLOWS_STATE'] = spec['state']; sys.path.insert(0, spec['helpers'])
    import action
    from prfix import runtime_controls

    class FixtureSocket(socket.socket):
        def connect(self, address):
            return super().connect(private_socket if address == '/engine-task-state/rpc.sock' else address)

    runtime_controls.socket.socket = FixtureSocket
    request = json.load(sys.stdin); validate(request, operation)
    retained = copy.deepcopy(request)
    retained['task_state'] = {'socket': request['task_state']['socket'], 'present': True}
    retained['context'].pop('credential_refs', None)
    with Path(spec['log']).open('a') as stream:
        stream.write(json.dumps({'operation': operation, **retained}) + '\n')
    print(json.dumps(action.handle(operation, request, spec['workspace'], forbidden_provider)))


if __name__ == '__main__':
    main()
