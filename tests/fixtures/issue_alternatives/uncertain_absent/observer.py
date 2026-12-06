"""Fixed fixture scheduling only: real post-rmdir SQL rolls back before commit.

No operation, outcome, ownership or receipt is fabricated. Engine RPCs and
physical effects run unchanged. This module is never shipped in the package.
"""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import time

FAULT='fixed original post-rmdir transaction acknowledgement unavailable'


@contextmanager
def observe(runtime,disposal,core,capture,issue_deadline,control,envelope):
    if (envelope['phase'] not in ('bindings','execute','reconcile','validate_checkpoint') or
        envelope['input']['operation']!='issue_alternatives_dispose_finalized' or
        envelope['context']['job_id']!='finalize_assessments' or envelope['context']['step_id']!='dispose'):
        raise ValueError('fixed original disposal phase/coordinate required')
    # Closed carrier validation precedes even fixture marker I/O. It grants no
    # permission to remove anything: production disposal still does all checks.
    runtime._caller_deadline_end(envelope,required=True)
    control=Path(control)
    if not control.is_absolute():raise ValueError('private absolute control directory required')
    directory=os.open(control,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    info=os.fstat(directory)
    if info.st_uid!=os.getuid() or stat.S_IMODE(info.st_mode)!=0o700:
        os.close(directory);raise ValueError('private fixed injury directory differs')
    phase=envelope['phase'];context={k:envelope['context'][k] for k in
        ('run_id','job_id','step_id','iteration','attempt_id','attempt','generation','operation_key')}
    original_rpc=runtime._rpc;original_unlink=disposal.os.unlink
    original_rmdir=disposal.os.rmdir;original_wait=core._issue_wait
    last_audit=None;removed=None;sequence=0

    def stable():
        value=os.stat(control,follow_symlinks=False)
        if (value.st_dev,value.st_ino,value.st_uid,value.st_mode)!=(info.st_dev,info.st_ino,info.st_uid,info.st_mode):
            raise ValueError('private fixed injury directory changed')

    def save(event,*,exclusive=False):
        nonlocal sequence
        stable();sequence+=1
        event={'sequence':sequence,'time_ns':time.monotonic_ns(),'phase':phase,'context':context,
            'runtime_owner':envelope['runtime_owner'],'original_end_ns':envelope['caller_deadline']['end_ns'],**event}
        flags=os.O_WRONLY|os.O_CREAT|os.O_NOFOLLOW|(os.O_EXCL if exclusive else os.O_APPEND)
        fd=os.open('post-rmdir-fault.json' if exclusive else 'events.jsonl',flags,0o600,dir_fd=directory)
        try:
            value=os.fstat(fd)
            if not stat.S_ISREG(value.st_mode) or value.st_uid!=os.getuid() or value.st_nlink!=1 or stat.S_IMODE(value.st_mode)!=0o600 or value.st_size>1<<20:
                raise ValueError('private injury evidence file differs')
            raw=(json.dumps(event,sort_keys=True)+'\n').encode()
            if len(raw)>65536 or value.st_size+len(raw)>1<<20:raise ValueError('private injury event bound')
            with os.fdopen(os.dup(fd),'ab',closefd=True) as stream:stream.write(raw);stream.flush()
            os.fsync(fd)
        finally:os.close(fd)
        os.fsync(directory);stable();return event

    def rpc(descriptor,query,deadline):
        nonlocal last_audit
        start=time.monotonic_ns();value=original_rpc(descriptor,query,deadline)
        if query=={'operation':'get_current_prior_finalizer_v1'}:
            native=value['native_handles'];action=value['current_run']['original_action']
            if (any(action[k]!=context[k] for k in context if k!='operation_key') or
                not action['workflow'].endswith('workflows/issue-alternatives-repository.yml') or
                value['current_run']['runtime_owner']!=envelope['runtime_owner'] or native['finalized'] is not True):
                raise ValueError('actual original disposal audit differs')
            last_audit=save({'kind':'prior-audit','operation':query['operation'],'rpc_start_ns':start,
                'rpc_end_ns':time.monotonic_ns(),'rpc_end':deadline,'helper_scope_end':issue_deadline.end(),'current_action':action,
                'finalizer_action':value['finalizer_action'],'scope_digest':native['scope_digest'],
                'capture_identity':native['capture_identity'],'finalized':native['finalized'],
                'handles_sha256':hashlib.sha256(json.dumps(native['handles'],sort_keys=True,separators=(',',':')).encode()).hexdigest()})
        return value

    def scope():
        end=issue_deadline.end()
        if capture._READ_END.get() is not None or type(end) is not float or not time.monotonic()<end:
            raise ValueError('original issue helper scope is absent or expired')
        return end

    def unlink(name,**kwargs):
        if phase!='execute' or 'dir_fd' not in kwargs:return original_unlink(name,**kwargs)
        if last_audit is None:raise AssertionError('owned unlink has no actual prior audit')
        before=os.stat(name,dir_fd=kwargs['dir_fd'],follow_symlinks=False)
        save({'kind':'before-unlink','name':name,'prior_audit':last_audit,'entry':[before.st_dev,before.st_ino]})
        value=original_unlink(name,**kwargs)
        save({'kind':'after-unlink','name':name,'prior_audit':last_audit});return value

    def rmdir(name,**kwargs):
        nonlocal removed
        if phase!='execute' or 'dir_fd' not in kwargs:return original_rmdir(name,**kwargs)
        frame=sys._getframe(1)
        if frame.f_code is not disposal.dispose_finalized.__code__:raise ValueError('foreign rmdir frame')
        values=frame.f_locals;ledger=values['ledger'];owner=values['owner'];current=values['current']
        parent=os.fstat(kwargs['dir_fd']);entry=os.stat(name,dir_fd=kwargs['dir_fd'],follow_symlinks=False)
        if (removed is not None or type(ledger) is not core.Ledger or ledger.read_only or not ledger.db.in_transaction or
            ledger.root!=values['root'] or ledger.logical_run!=values['plan']['logical_run'] or
            name!=core.digest(owner) or kwargs['dir_fd']!=current[2] or
            not stat.S_ISDIR(parent.st_mode) or parent.st_uid!=os.getuid() or stat.S_IMODE(parent.st_mode)!=0o700 or
            not stat.S_ISDIR(entry.st_mode) or entry.st_uid!=os.getuid() or stat.S_IMODE(entry.st_mode)!=0o700 or last_audit is None):
            raise ValueError('actual original rmdir/ledger binding differs')
        end=scope();save({'kind':'before-rmdir','key':name,'scope_end':end,'prior_audit':last_audit,
            'parent':[parent.st_dev,parent.st_ino,parent.st_uid,stat.S_IMODE(parent.st_mode)],
            'entry':[entry.st_dev,entry.st_ino,entry.st_uid,stat.S_IMODE(entry.st_mode)]})
        value=original_rmdir(name,**kwargs)
        removed={'ledger':ledger,'ordinary':values['ident'],'canonical':values['bound'][0]['id'],
            'intent':values['intent_ref'],'key':name,'scope_end':end}
        save({'kind':'after-rmdir','key':name,'scope_end':end,'prior_audit':last_audit})
        return value

    def remaining(limit):
        # Preserve the real error before checking the fixture's fixed seam.
        value=original_wait(limit)
        frame=sys._getframe(1)
        if removed is None or frame.f_code is not core.Ledger.transaction.__wrapped__.__code__:return value
        ledger=removed['ledger']
        if frame.f_locals.get('self') is not ledger or limit!=15 or not ledger.db.in_transaction:
            raise ValueError('original post-body ledger boundary differs')
        end=scope()
        rows=[dict(r) for r in ledger.db.execute('SELECT * FROM operations WHERE id IN (?,?)',
            (removed['ordinary'],removed['canonical']))]
        if (len(rows)!=2 or {r['kind'] for r in rows}!={'issue_assessment_disposition','issue_alternatives_dispose_finalized'} or
            any(r['state']!='complete' or not r['result'] for r in rows)):
            raise AssertionError('real original provisional completion was not reached')
        save({'kind':'post-body-fault','key':removed['key'],'intent':removed['intent'],
            'scope_end':end,'prior_audit':last_audit,'provisional_rows':rows},exclusive=True)
        original_wait(limit)  # Writing the private evidence grants no time back.
        raise OSError(FAULT)

    try:
        stable()
        try:os.stat('post-rmdir-fault.json',dir_fd=directory,follow_symlinks=False)
        except FileNotFoundError:pass
        else:
            if phase=='execute':raise AssertionError('original uncertain disposal execute was resent')
        runtime._rpc=rpc;disposal.os.unlink=unlink;disposal.os.rmdir=rmdir;core._issue_wait=remaining
        yield lambda response:response
    finally:
        runtime._rpc=original_rpc;disposal.os.unlink=original_unlink
        disposal.os.rmdir=original_rmdir;core._issue_wait=original_wait;os.close(directory)
