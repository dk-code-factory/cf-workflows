#!/usr/local/bin/python3
"""Fixture-only GitHub transport. No provider or network library is imported."""
import hashlib
import json
import os
from pathlib import Path
import sys

LIMIT = 65536
MANIFEST = Path('/fixture/service.json')
LOG = Path('/cf-workflows-state/fixture-observations/gh.jsonl')


class Refused(ValueError):
    pass


def unique(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise Refused('duplicate JSON key')
        value[key] = item
    return value


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def reply(argv, data, manifest):
    """Exact frozen routes only; no wildcard path, query or arbitrary POST."""
    if len(data) > LIMIT or not isinstance(argv, list) or len(argv) < 6:
        raise Refused('bounded exact API arguments required')
    if argv[:4] != ['api', '--hostname', 'github.com', '--method']:
        raise Refused('unexpected API arguments')
    method, route = argv[4:6]
    if method == 'GET':
        if len(argv) != 6 or data or route not in manifest['get']:
            raise Refused('unlisted GET')
        return canonical(manifest['get'][route]) + b'\n'
    if method != 'POST' or route != 'graphql' or argv[6:] != ['--include', '--input', '-']:
        raise Refused('unlisted method or route')
    try:
        value = json.loads(data, object_pairs_hook=unique,
                           parse_constant=lambda _: (_ for _ in ()).throw(Refused('nonfinite JSON')))
    except (ValueError, UnicodeError, RecursionError) as error:
        raise Refused('invalid bounded GraphQL JSON') from error
    if value != manifest['graphql']['input']:
        raise Refused('unlisted GraphQL query or variables')
    return (b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n' +
            canonical(manifest['graphql']['result']) + b'\n')


def observe(argv, accepted):
    # Fresh app resource only, separate from immutable application artifacts.
    LOG.parent.mkdir(mode=0o700, exist_ok=True)
    if LOG.parent.is_symlink():
        raise Refused('fixture observation directory is linked')
    descriptor = os.open(LOG, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'ab') as stream:
        stream.write(canonical({'accepted': accepted, 'argv_sha256': hashlib.sha256(canonical(argv)).hexdigest(),
                                'method': argv[4] if len(argv) > 4 else '',
                                'route': argv[5] if len(argv) > 5 else ''}) + b'\n')


def main():
    argv = sys.argv[1:]
    try:
        raw = MANIFEST.read_bytes()
        if len(raw) > LIMIT:
            raise Refused('manifest exceeds bound')
        manifest = json.loads(raw, object_pairs_hook=unique)
        output = reply(argv, sys.stdin.buffer.read(LIMIT + 1), manifest)
        observe(argv, True)
    except (OSError, ValueError, UnicodeError):
        # Never echo arguments, stdin or credentials into diagnostics.
        try:
            observe(argv, False)
        except (OSError, ValueError):
            pass
        sys.stderr.write('F03c fixture refused request\n')
        return 73
    sys.stdout.buffer.write(output)
    return 0


if __name__ == '__main__':
    sys.exit(main())
