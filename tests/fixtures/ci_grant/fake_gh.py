#!/usr/local/bin/python3
"""Finite fixture transport only. No network, credential or provider access.

Runtime observation capture/disposition and deletion guards are separate work.
The path parameters below are byte-reader seams for pure tests, never CLI flags.
"""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import time

DESCRIPTOR = Path('/workspace/.fixture-observations/scenario.json')
MANIFESTS = Path('/fixture/ci-grant')
LOG = Path('/cf-workflows-state/fixture-observations/gh.jsonl')
LIMIT = 65536
LOG_LIMIT = 131072
ALLOWED = {
    'ci-success-v1': ('806ab5d6181a744ab60b04a8b0ac849fc567160f19c94cf24d9eb57e6c1ae733',
                      'd81563db1980cb4f2ba43594ddac4891405201134e077c0c51ac1603a0d3b106'),
    'ci-failure-v1': ('fcf73546d7934dd186c2644dd368afd30f1d966c156ef8925eb429f5faf33b22',
                      '081d74ef00aae1993ffd2d3e8306da25ab089d7cae2f2ab1c18bd5e3fe81137d'),
    'reply-held-v1': ('75152ee4d608b1b94533bc2daed4e35814b4fa0f187f03aa042ed79e215bb51b',
                     '7c9ac1fb8b237a29c645c3d6f805a3cb910cc9391925562d8dd198a4b515de25'),
}


class Refused(ValueError):
    pass


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def unique(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise Refused('duplicate JSON key')
        value[key] = item
    return value


def decode(raw):
    try:
        return json.loads(raw.decode('utf-8', 'strict'), object_pairs_hook=unique,
                          parse_constant=lambda _: (_ for _ in ()).throw(Refused('nonfinite JSON')))
    except (ValueError, UnicodeError, RecursionError) as error:
        raise Refused('invalid bounded JSON') from error


def opened(path, *, write=False, owned=False, ancestry=None):
    """No linked ancestors, one regular inode; never create a caller path."""
    path = Path(path)
    if not path.is_absolute() or path != Path(os.path.abspath(path)):
        raise Refused('absolute canonical path required')
    directory = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    parents = []
    try:
        info = os.fstat(directory)
        parents.append((info.st_dev, info.st_ino))
        for part in path.parts[1:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
            info = os.fstat(directory)
            parents.append((info.st_dev, info.st_ino))
        parent = os.fstat(directory)
        if owned and (parent.st_uid != os.getuid() or stat.S_IMODE(parent.st_mode) != 0o700):
            raise Refused('private owned parent required')
        flags = (os.O_RDWR | os.O_APPEND) if write else os.O_RDONLY
        fd = os.open(path.name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        info = os.fstat(fd)
        expected = 0o600 if write else None
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
                (owned and info.st_uid != os.getuid()) or
                (expected is not None and stat.S_IMODE(info.st_mode) != expected)):
            os.close(fd)
            raise Refused('one owned regular file required')
        if ancestry is not None:
            ancestry.extend(parents)
        return fd
    finally:
        os.close(directory)


def read_file(path, limit, *, owned=False):
    fd = opened(path, owned=owned)
    with os.fdopen(fd, 'rb') as stream:
        before = os.fstat(stream.fileno())
        if owned and stat.S_IMODE(before.st_mode) not in (0o400, 0o444, 0o600):
            raise Refused('private or read-only mode required')
        raw = stream.read(limit + 1)
        after = os.fstat(stream.fileno())
        current = os.stat(path, follow_symlinks=False)
        if (len(raw) > limit or before.st_size != len(raw) or
                (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) !=
                (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns) or
                (after.st_dev, after.st_ino) != (current.st_dev, current.st_ino)):
            raise Refused('file changed or exceeds bound')
        return raw


def load(descriptor=DESCRIPTOR, manifests=MANIFESTS):
    raw = read_file(descriptor, 1024, owned=True)
    if stat.S_IMODE(os.stat(descriptor, follow_symlinks=False).st_mode) != 0o444:
        raise Refused('descriptor must be read-only')
    selected = decode(raw)
    if (not isinstance(selected, dict) or set(selected) != {'schema_version', 'case', 'manifest_sha256'} or
            type(selected['schema_version']) is not int or selected['schema_version'] != 1 or
            type(selected['case']) is not str or selected['case'] not in ALLOWED or
            raw != canonical(selected) + b'\n'):
        raise Refused('unknown descriptor')
    descriptor_sha, manifest_sha = ALLOWED[selected['case']]
    if sha(raw) != descriptor_sha or selected['manifest_sha256'] != manifest_sha:
        raise Refused('descriptor hash differs')
    body = read_file(Path(manifests) / (selected['case'] + '.json'), LIMIT)
    if sha(body) != manifest_sha:
        raise Refused('manifest hash differs')
    manifest = decode(body)
    if read_file(descriptor, 1024, owned=True) != raw:
        raise Refused('descriptor changed')
    return selected, manifest, descriptor_sha


def reply(argv, data, manifest):
    """Pure exact protocol; manifests are admitted separately by load()."""
    if not isinstance(argv, list) or len(data) > LIMIT or any(type(arg) is not str for arg in argv):
        raise Refused('bounded exact arguments required')
    if argv[:4] == ['api', '--hostname', 'github.com', '--method'] and len(argv) >= 6:
        method, route = argv[4:6]
        if method == 'GET' and len(argv) == 6 and not data and route in manifest['get']:
            return canonical(manifest['get'][route]) + b'\n'
        if (method == 'POST' and route == 'graphql' and argv[6:] == ['--include', '--input', '-'] and
                decode(data) == manifest['graphql']['input']):
            return b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n' + canonical(manifest['graphql']['result']) + b'\n'
    if ' '.join(argv) in manifest['logs'] and not data:
        # Joining is insufficient: prohibit arguments containing whitespace.
        if all(arg and not any(char.isspace() for char in arg) for arg in argv):
            return manifest['logs'][' '.join(argv)].encode()
    raise Refused('unlisted fixture request')


def journal_end(raw=None):
    if raw is None:
        raw = os.environ.get('CF_WORKFLOWS_COMMAND_DEADLINE_NS')
    if raw is None:
        return None
    if type(raw) is not str or not raw.isascii() or not raw.isdigit() or len(raw) > 20:
        raise Refused('invalid original command deadline')
    end = int(raw)
    now = time.monotonic_ns()
    if end <= now or end - now > 60000000000:
        raise Refused('expired or foreign command deadline')
    return end


def require_journal_time(end):
    if end is not None and time.monotonic_ns() >= end:
        raise Refused('original command deadline exhausted')


def journal_lock(fd, end):
    while True:
        require_journal_time(end)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            require_journal_time(end)
            return
        except BlockingIOError:
            if end is None:
                # Original standalone serial callers acquire once, never wait.
                raise Refused('contended journal requires original command deadline')
            remaining = end - time.monotonic_ns()
            if remaining <= 0:
                raise Refused('original command deadline exhausted')
            time.sleep(min(remaining / 1000000000, .005))


def observe(argv, accepted, selected, descriptor_sha, log=LOG, *, command_deadline_ns=None):
    row = {'accepted': accepted, 'case': selected['case'], 'descriptor_sha256': descriptor_sha,
           'argv_sha256': sha(canonical(argv)), 'category': 'api' if argv[:1] == ['api'] else 'command',
           'method': argv[4] if len(argv) > 4 and argv[:1] == ['api'] and
                     argv[4] in ('GET', 'POST', 'PUT', 'PATCH', 'DELETE') else '',
           'route_sha256': sha((argv[5] if len(argv) > 5 and argv[:1] == ['api'] else '').encode())}
    entry = canonical(row) + b'\n'
    if len(entry) > 1024:
        raise Refused('observation entry bound')
    end = journal_end(command_deadline_ns)
    require_journal_time(end)
    ancestry = []
    fd = opened(log, write=True, owned=True, ancestry=ancestry)
    with os.fdopen(fd, 'r+b') as stream:
        journal_lock(stream.fileno(), end)
        require_journal_time(end)
        stream.seek(0)
        raw = stream.read(LOG_LIMIT + 1)
        if (len(raw) + len(entry) > LOG_LIMIT or raw.count(b'\n') >= 256 or
                (raw and not raw.endswith(b'\n')) or any(len(line) > 1023 for line in raw.splitlines())):
            raise Refused('observation log bound or incomplete')
        for line in raw.splitlines():
            prior = decode(line)
            if (not isinstance(prior, dict) or set(prior) != set(row) or prior['case'] != selected['case'] or
                    prior['descriptor_sha256'] != descriptor_sha or type(prior['accepted']) is not bool):
                raise Refused('foreign observation')
        require_journal_time(end)
        stream.write(entry)
        stream.flush()
        os.fsync(stream.fileno())
        require_journal_time(end)
        # Reopen through every no-follow ancestor while retaining the locked fd.
        # The response requires the same private path and full file authority.
        current_ancestry = []
        verified = opened(log, write=True, owned=True, ancestry=current_ancestry)
        try:
            after = os.fstat(stream.fileno())
            current = os.fstat(verified)
            fields = ('st_dev', 'st_ino', 'st_mode', 'st_uid', 'st_nlink', 'st_size', 'st_mtime_ns')
            if (ancestry != current_ancestry or not stat.S_ISREG(after.st_mode) or
                    stat.S_IMODE(after.st_mode) != 0o600 or after.st_uid != os.getuid() or
                    after.st_nlink != 1 or tuple(getattr(after, key) for key in fields) !=
                    tuple(getattr(current, key) for key in fields)):
                raise Refused('observation path changed')
        finally:
            os.close(verified)
        require_journal_time(end)


def execute(argv, data, *, descriptor=DESCRIPTOR, manifests=MANIFESTS, log=LOG, command_deadline_ns=None):
    selected, manifest, descriptor_sha = load(descriptor, manifests)
    try:
        output = reply(argv, data, manifest)
        accepted = True
    except (ValueError, UnicodeError):
        output, accepted = b'', False
    # Never return success unless the exact descriptor and appended witness survive.
    if sha(read_file(descriptor, 1024, owned=True)) != descriptor_sha:
        raise Refused('descriptor changed')
    observe(argv, accepted, selected, descriptor_sha, log, command_deadline_ns=command_deadline_ns)
    if not accepted:
        raise Refused('unlisted fixture request')
    return output


def main():
    try:
        output = execute(sys.argv[1:], sys.stdin.buffer.read(LIMIT + 1))
    except (OSError, ValueError, UnicodeError):
        sys.stderr.write('CI/grant fixture refused request\n')
        return 73
    sys.stdout.buffer.write(output)
    return 0


if __name__ == '__main__':
    sys.exit(main())
