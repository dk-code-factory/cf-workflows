"""Captured current-CI fixture ingress; forward exact stdin to unchanged action.py."""
import hashlib
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import sys
import time

LIMIT = 262144
# Closed original fixtures: 24 CI action occurrences, two completed-prefix
# scan sites (bindings + checkpoint), four fresh phases and one cold final scan.
# Full Reply's 19 actions/two native turns/lost ACK fit inside this reservation.
MAX_REQUESTS = 4 * 24 + 4 * sum(range(24)) + 2 * 24
# Preserve the old 128-hook/two-file bounded-reader envelope, even though more
# small requests now fit. The component's independent 256 MiB capture cap stays.
MAX_BYTES = 128 * 2 * LIMIT
PAIR_NAME = re.compile(r'[0-9]+-[0-9]+\.(request|ingress)\.json')


def record(raw, before, wall, after):
    if len(raw) > LIMIT:
        raise ValueError('current CI ingress evidence bound exceeded')
    request = json.loads(raw)
    evidence = {'version': 1, 'raw_sha256': hashlib.sha256(raw).hexdigest(),
        'raw_bytes': len(raw), 'monotonic_before_ns': before, 'wall_ns': wall,
        'monotonic_after_ns': after, 'caller_deadline': request.get('caller_deadline'),
        'phase': request.get('phase'), 'context': request.get('context'),
        'runtime_owner': request.get('runtime_owner')}
    observed = (json.dumps(evidence, sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n').encode()
    if len(observed) > LIMIT:
        raise ValueError('current CI ingress observation bound exceeded')
    root = Path(os.environ['CF_WORKFLOWS_STATE']) / 'current-ci-deadline-ingress'
    try:
        root.mkdir(mode=0o700)
    except FileExistsError:
        pass
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        # Different physical validations can arrive together. Hold the same
        # directory lock through inventory, reservation and both complete files.
        fcntl.flock(directory, fcntl.LOCK_EX)
        info = os.fstat(directory)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise ValueError('private current CI ingress evidence required')
        names = os.listdir(directory)
        if len(names) > 2 * MAX_REQUESTS:
            raise ValueError('current CI ingress request count exceeded')
        pairs, total = {}, 0
        for name in names:
            match = PAIR_NAME.fullmatch(name)
            item = os.stat(name, dir_fd=directory, follow_symlinks=False)
            if (match is None or not stat.S_ISREG(item.st_mode) or item.st_uid != os.getuid()
                    or stat.S_IMODE(item.st_mode) != 0o600 or item.st_nlink != 1 or item.st_size > LIMIT):
                raise ValueError('private current CI ingress pair required')
            pairs.setdefault(name.rsplit('.', 2)[0], set()).add(match[1])
            total += item.st_size
        if any(parts != {'request', 'ingress'} for parts in pairs.values()):
            raise ValueError('incomplete current CI ingress pair retained')
        if len(pairs) >= MAX_REQUESTS:
            raise ValueError('current CI ingress request count exceeded')
        if total + len(raw) + len(observed) > MAX_BYTES:
            raise ValueError('current CI ingress retained byte bound exceeded')
        name = str(before) + '-' + str(os.getpid())
        descriptor = os.open(name + '.request.json', os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o600, dir_fd=directory)
        with os.fdopen(descriptor, 'w+b') as stream:
            stream.write(raw)
            stream.flush()
            descriptor = os.open(name + '.ingress.json', os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                 0o600, dir_fd=directory)
            with os.fdopen(descriptor, 'wb') as output:
                output.write(observed)
            stream.seek(0)
            os.dup2(stream.fileno(), 0)
    finally:
        os.close(directory)


def main():
    before = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
    wall = time.time_ns()
    after = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
    raw = sys.stdin.buffer.read(LIMIT + 1)
    # Decode only for evidence. The original entrypoint still receives the exact
    # original bytes and owns all protocol, permission and deadline validation.
    record(raw, before, wall, after)
    action = Path(__file__).with_name('action.py')
    os.execv(sys.executable, [sys.executable, '-B', str(action), *sys.argv[1:]])


if __name__ == '__main__':
    main()
