#!/usr/local/bin/python3
"""One local comment:400 reply effect; no network, provider or general API."""
import copy
import fcntl
import json
import os
from pathlib import Path
import sys

# The image places the exact reviewed current read fixture beside this module.
sys.path.insert(0, '/fixture/reply-full')
import read_transport as original

BASE = Path('/fixture/reply-full')
CONTRACT = BASE / 'contract.json'
MODE = Path('/workspace/.fixture-observations/reply-publication.json')
STATE = Path('/cf-workflows-state/reply-publication/state.json')
POST = ['api', '--hostname', 'github.com', '--method', 'POST',
        'repos/fixture/one-leaf/issues/17/comments', '--include', '--input', '-']
COMMENTS = ['api', '--hostname', 'github.com', '--method', 'GET',
            'repos/fixture/one-leaf/issues/17/comments?per_page=100&page=1']


class LostAcknowledgement(TimeoutError):
    pass


def transition(argv, raw, manifest, state, mode, contract):
    """Pure exact service transition; its caller owns durable state and witness."""
    if mode not in ('success', 'lost-ack'):
        raise original.Refused('one closed original reply scenario required')
    if (type(state) is not dict or set(state) != {'version', 'posts', 'reply'}
            or type(state['version']) is not int or state['version'] != 1
            or type(state['posts']) is not int or state['posts'] not in (0, 1)
            or (state['reply'] is None) != (state['posts'] == 0)
            or state['reply'] is not None and state['reply'] != contract['reply']):
        raise original.Refused('original bounded reply state differs')
    after = copy.deepcopy(state)
    if argv == POST:
        if raw != original.canonical(contract['payload']) or state['posts'] != 0:
            raise original.Refused('exact original reply may dispatch only once')
        after = {'version': 1, 'posts': 1, 'reply': copy.deepcopy(contract['reply'])}
        return (b'HTTP/1.1 201 Created\r\nContent-Type: application/json\r\n\r\n' +
                original.canonical(contract['reply']) + b'\n'), after, mode == 'lost-ack'
    if argv == COMMENTS and not raw and state['reply'] is not None:
        before = manifest['get'][COMMENTS[5]]
        if len(before) != 1 or before[0]['id'] != 400:
            raise original.Refused('original comment:400 obligation differs')
        return original.canonical([*before, state['reply']]) + b'\n', after, False
    return original.reply(argv, raw, manifest), after, False


def execute(argv, raw, *, descriptor=original.DESCRIPTOR, manifests=original.MANIFESTS,
            log=original.LOG, state=STATE, mode='success', contract=None, command_deadline_ns=None):
    if contract is None:
        contract = original.decode(original.read_file(CONTRACT, 65536))
    selected, manifest, descriptor_sha = original.load(descriptor, manifests)
    if selected['case'] != 'reply-held-v1':
        raise original.Refused('original finite reply dataset required')
    end = original.journal_end(command_deadline_ns)
    ancestry = []
    fd = original.opened(state, write=True, owned=True, ancestry=ancestry)
    # The original journal opens append-only; this distinct locked state is one JSON record.
    fcntl.fcntl(fd, fcntl.F_SETFL, fcntl.fcntl(fd, fcntl.F_GETFL) & ~os.O_APPEND)
    with os.fdopen(fd, 'r+b') as stream:
        # Use the same original command end for both serialized state and journal.
        original.journal_lock(stream.fileno(), end)
        original.require_journal_time(end)
        info = os.fstat(stream.fileno())
        raw_state = stream.read(65537)
        after_read = os.fstat(stream.fileno())
        if (len(raw_state) > 65536 or info.st_size != len(raw_state)
                or (info.st_size,info.st_mtime_ns) != (after_read.st_size,after_read.st_mtime_ns)):
            raise original.Refused('bounded stable original reply state required')
        before = original.decode(raw_state)
        try:
            output, after, lost = transition(argv, raw, manifest, before, mode, contract)
        except (ValueError, UnicodeError):
            original.observe(argv, False, selected, descriptor_sha, log, command_deadline_ns=command_deadline_ns)
            raise
        if after != before:
            stream.seek(0)
            stream.write(original.canonical(after) + b'\n')
            stream.truncate()
            stream.flush()
            os.fsync(stream.fileno())
        if original.sha(original.read_file(descriptor, 1024, owned=True)) != descriptor_sha:
            raise original.Refused('original descriptor changed')
        original.observe(argv, True, selected, descriptor_sha, log, command_deadline_ns=command_deadline_ns)
        current_ancestry = []
        verified = original.opened(state, write=True, owned=True, ancestry=current_ancestry)
        try:
            fields = ('st_dev','st_ino','st_mode','st_uid','st_nlink','st_size','st_mtime_ns')
            after_info, current = os.fstat(stream.fileno()), os.fstat(verified)
            if ancestry != current_ancestry or any(getattr(after_info,k) != getattr(current,k) for k in fields):
                raise original.Refused('original reply state path changed')
        finally:
            os.close(verified)
        original.require_journal_time(end)
    if lost:
        raise LostAcknowledgement('local fixture retained effect; original acknowledgement lost')
    return output


def main():
    # No command-line mode, endpoint, identity, payload or permission overrides.
    mode = original.decode(original.read_file(MODE, 1024, owned=True))
    if (type(mode) is not dict or set(mode) != {'version','case'}
            or type(mode['version']) is not int or mode['version'] != 1
            or mode['case'] not in ('success','lost-ack')):
        raise original.Refused('closed owned reply scenario required')
    try:
        raw = sys.stdin.buffer.read(original.LIMIT + 1)
        if len(raw) > original.LIMIT:
            raise original.Refused('original command input bound exceeded')
        sys.stdout.buffer.write(execute(sys.argv[1:], raw, mode=mode['case']))
        return 0
    except (OSError, ValueError, TimeoutError):
        sys.stderr.write('fixed local reply fixture refused or retained a lost acknowledgement\n')
        return 71


if __name__ == '__main__':
    sys.exit(main())
