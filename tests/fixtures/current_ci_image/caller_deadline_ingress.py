"""Captured current-CI fixture ingress; forward exact stdin to unchanged action.py."""
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import time

LIMIT = 262144


def main():
    before = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
    wall = time.time_ns()
    after = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
    raw = sys.stdin.buffer.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError('current CI ingress evidence bound exceeded')
    # Decode only for evidence. The original entrypoint still receives the exact
    # original bytes and owns all protocol, permission and deadline validation.
    request = json.loads(raw)
    root = Path(os.environ['CF_WORKFLOWS_STATE']) / 'current-ci-deadline-ingress'
    try:
        root.mkdir(mode=0o700)
    except FileExistsError:
        pass
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(directory)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise ValueError('private current CI ingress evidence required')
        if len(os.listdir(directory)) >= 256:
            raise ValueError('current CI ingress request count exceeded')
        name = str(before) + '-' + str(os.getpid())
        descriptor = os.open(name + '.request.json', os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o600, dir_fd=directory)
        with os.fdopen(descriptor, 'w+b') as stream:
            stream.write(raw)
            stream.flush()
            evidence = {'version': 1, 'raw_sha256': hashlib.sha256(raw).hexdigest(),
                'raw_bytes': len(raw), 'monotonic_before_ns': before, 'wall_ns': wall,
                'monotonic_after_ns': after, 'caller_deadline': request.get('caller_deadline'),
                'phase': request.get('phase'), 'context': request.get('context'),
                'runtime_owner': request.get('runtime_owner')}
            record = os.open(name + '.ingress.json', os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o600, dir_fd=directory)
            with os.fdopen(record, 'w') as output:
                json.dump(evidence, output, sort_keys=True, separators=(',', ':'), allow_nan=False)
                output.write('\n')
            stream.seek(0)
            os.dup2(stream.fileno(), 0)
    finally:
        os.close(directory)
    action = Path(__file__).with_name('action.py')
    os.execv(sys.executable, [sys.executable, '-B', str(action), *sys.argv[1:]])


if __name__ == '__main__':
    main()
