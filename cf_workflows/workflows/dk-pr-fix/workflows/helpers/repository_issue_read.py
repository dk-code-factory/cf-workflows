"""Fixed read-only repository issue native/effect history; no provider or dispatcher."""
import hashlib
import os
import re
from pathlib import Path

from prfix import core, repository_issue as local
from repository_drafting_read import _OriginalFiles, _schema, _kernel_readonly


def _receipt(ledger, ident):
    row = ledger.db.execute('SELECT receipt FROM publication_intents WHERE id=?',(ident,)).fetchone()
    return core.bounded_json(row['receipt']) if row and row['receipt'] else None


def read(root, request_reference, proof):
    """Return a draft solely from the original current accepted native chain."""
    proof = local.public_proof(proof)
    if not isinstance(request_reference,str) or not re.fullmatch(r'requests/[0-9a-f]{64}\.json',request_reference):
        raise ValueError('original staged request reference differs')
    namespace = core.state_directory(root)
    held = _OriginalFiles(namespace)
    try:
        request_fd = held.pin(request_reference, core.MAX_JSON)
        data = os.pread(request_fd,core.MAX_JSON+1,0)
        request = core.bounded_json(data)
        local.request_projection(request)
        if (data != core.canonical(request) or request_reference != 'requests/'+hashlib.sha256(data).hexdigest()+'.json'):
            raise ValueError('original staged request bytes differ')
        held.pin(proof['plan'],16 << 20)
        plan = core.read_artifact(root,proof['plan'])
        local._validate_immutable(root,plan,plan.get('execution_fingerprint'))
        if (request != plan['target']['request'] or proof['logical_run'] != plan['logical_run']
                or proof['plan_fingerprint'] != plan['fingerprint'] or proof['target_digest'] != core.digest(plan['target'])):
            raise ValueError('original staged request, plan and proof association differs')
        database = core.ledger_path(namespace,plan['logical_run'])
        # Read the exact pinned canonical header before SQLite. WAL-format
        # files require their genuine pair. A clean rollback-format original
        # uses mode=ro without creating any journal; hot/mixed state refuses.
        database_fd = held.pin(database.relative_to(namespace).as_posix())
        header = os.pread(database_fd, 100, 0)
        auxiliaries = tuple(str(database)+suffix for suffix in ('-wal','-shm','-journal'))
        if len(header) != 100 or header[:16] != b'SQLite format 3\0':
            raise ValueError('original canonical database header differs')
        if header[18:20] == b'\x02\x02':
            if not all(os.path.lexists(path) for path in auxiliaries[:2]) or os.path.lexists(auxiliaries[2]):
                raise ValueError('original read-only ledger auxiliaries are unavailable')
            suffixes = ('-wal','-shm')
        elif header[18:20] == b'\x01\x01' and not any(os.path.lexists(path) for path in auxiliaries):
            suffixes = ()
        else:
            raise ValueError('original canonical database journal state differs')
        for suffix in suffixes:
            held.pin(database.relative_to(namespace).as_posix()+suffix)
        with core.Ledger(root,plan['logical_run'],None,read_only=True) as ledger:
            ledger.db.execute('BEGIN')
            try:
                _schema(ledger.db)
                if local.bound_plan(ledger) != plan or local._owner(ledger,plan,proof['plan'])[1] is None:
                    raise ValueError('original plan ownership differs')
                row = ledger.db.execute('SELECT * FROM operations WHERE id=?',(proof['completion_operation'],)).fetchone()
                fingerprint = core.digest([plan['fingerprint'],{'plan':proof['plan']}])
                if (row is None or row['kind'] != 'completion' or row['input'] != fingerprint or row['state'] != 'complete'):
                    raise ValueError('original completion operation differs')
                held.pin(row['result'],16 << 20)
                for claim in ledger.db.execute('SELECT assignment,report FROM claims'):
                    held.pin(claim['assignment'],16 << 20)
                    if claim['report']:
                        held.pin(claim['report'],16 << 20)
                for accepted in ledger.db.execute('SELECT reference FROM accepted_reports'):
                    held.pin(accepted['reference'],16 << 20)
                # Reconstruct the exact self-reference omitted from the original
                # result's content hash with the original action reader.
                from action import _retained_result
                retained = _retained_result(root,row['result'])
                output = local.retained_completion(root,ledger,plan,plan_reference=proof['plan'],operation=proof['completion_operation'])
                expected = {'operation':proof['completion_operation'],'input':fingerprint,
                    'result':{'output':output,'evidence':{'operation':proof['completion_operation'],
                        'input':fingerprint,'artifact':row['result']}}}
                if (core.canonical(retained) != core.canonical(expected) or not output['complete']
                        or core.canonical(output['repository_drafting']) != core.canonical(proof)):
                    raise ValueError('original current completion artifact or proof differs')
                wrapper = core.read_artifact(root,proof['reports'][0])
                result = {'complete':True,'ready':False,'clean_review':False,'provisional':False,
                    'local_draft':wrapper['report']['deliverables']['draft'], 'repository':plan['target']['repository'],
                    'logical_run':plan['logical_run'],'plan':proof['plan'],'reports':proof['reports'],'proof':proof,
                    'publications': [{'id': item['id'], 'state': item['state'],
                        'receipt': _receipt(ledger,item['id'])} for item in proof['publications']],
                    'remote_observation': 'retained-original-completion'}
                if len(core.canonical(result)) > core.MAX_JSON:
                    raise ValueError('original draft response exceeds byte bound')
                local.retained_snapshot(root,ledger,plan)
                held.check()
                if not suffixes and any(os.path.lexists(path) for path in auxiliaries):
                    raise ValueError('original canonical journal appeared during read')
                return result
            finally:
                ledger.db.rollback()
    finally:
        held.close()


def main():
    """Fixed stdin protocol only; no executable/module/operation/path selection."""
    import sys
    if len(sys.argv) != 1:
        raise ValueError('original reader takes no command selectors')
    value = core.bounded_json(sys.stdin.buffer.read(core.MAX_JSON + 1))
    if (not isinstance(value, dict) or set(value) != {'version','kind','request','proof'}
            or type(value['version']) is not int or value['version'] != 1
            or value['kind'] != 'repository-issue-reader-v1'):
        raise ValueError('closed original reader input differs')
    local.public_proof(value['proof'])
    abi = _kernel_readonly()
    result = read(Path.cwd(), value['request'], value['proof'])
    output = core.canonical({'version':1, 'kind':'repository-issue-reader-v1',
                             'result':result, 'landlock_abi':abi})
    if len(output) > core.MAX_JSON:
        raise ValueError('original reader response exceeds byte bound')
    sys.stdout.buffer.write(output + b'\n')


if __name__ == '__main__':
    import sys
    try:
        main()
    except Exception as error:
        sys.stderr.buffer.write(core.canonical({'type':type(error).__name__, 'error':str(error)[:1024]}) + b'\n')
        raise SystemExit(1)
