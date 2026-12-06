"""Original description helpers with authenticated engine envelope; offline GitHub."""
import copy
import json
import os
from pathlib import Path
import socket
import sys


def check_scope(request):
    scope = request['caller_deadline']['scope']
    assert scope['phase'] == request['phase']
    # The engine deliberately excludes credentials and execution fingerprints
    # from this carrier's closed original action identity.
    assert scope['context'] == {key: value for key, value in request['context'].items()
                                if key not in ('execution_fingerprint', 'credential_refs')}
    assert scope['runtime_owner'] == request['runtime_owner']


def main():
    spec = json.loads(Path(sys.argv[1]).read_text())
    operation, private_socket = sys.argv[2:]
    assert operation in ('invoke', 'native_accept')
    os.environ['CF_WORKFLOWS_STATE'] = spec['state']
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'main_workflow'))
    sys.path.insert(0, spec['helpers'])
    import action
    from github import GitHub
    from prfix import runtime_controls

    class FixtureSocket(socket.socket):
        def connect(self, address):
            if address == '/engine-task-state/rpc.sock':
                address = private_socket
            return super().connect(address)

    runtime_controls.socket.socket = FixtureSocket
    request = json.load(sys.stdin)
    check_scope(request)
    retained = copy.deepcopy(request)
    retained['task_state'] = {'socket': request['task_state']['socket'], 'present': True}
    with Path(spec['log']).open('a') as stream:
        stream.write(json.dumps({'operation': operation, **retained}) + '\n')
    print(json.dumps(action.handle(operation, request, spec['workspace'], GitHub(spec))))


if __name__ == '__main__':
    main()
