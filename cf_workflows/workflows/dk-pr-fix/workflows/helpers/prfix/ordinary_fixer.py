"""Original empty-finding fixer only; changed-file acceptance stays HOLD.

This witness records original local state, never engine/provider authority. The
sealed baseline route must authenticate and recompile the original task first.
"""
import hashlib
import os
from pathlib import Path
import stat
import tempfile

from . import app,capture,core,runtime_controls as rc

_FIELDS=('version','kind','logical_run','claim','task','plan','capsule_key','input_identity','assignment_sha256','original')


def selected(task):
    return task.get('id')=='finding_fix'


def task(plan,value):
    rc._require(plan.get('mode')=='fix' and value==app._task(plan,'finding_fix') and
        value['id']=='finding_fix' and value['kind']=='fix' and value['definition']=='fixer' and
        value['writes'] is True and value['required'] is True and
        not any(key in value for key in ('agent','native_control','supplied_skill')))


def assignment(plan,value):
    task(plan,value['task'])
    rc._require(value['findings']==[] and value['verified_existing_fixes']=={})


def _end():
    end=capture._READ_END.get();rc._require(end is not None)
    core._writer_time_left(end);return end


def lease(root):
    """Read the existing original writer table; never initialize or repair it."""
    end=_end();path=core.state_directory(root)/'workspace-writer.sqlite'
    rc._require(not path.is_symlink())
    if not path.exists():return None
    db=core._writer_connect(path,end,readonly=True)
    try:
        row=core._writer_execute(db,end,'SELECT logical_run,claim_id FROM writer WHERE singleton=1').fetchone()
        return tuple(row) if row else None
    finally:db.close()


def original_state(root,snapshot):
    """Nonmutating exact HEAD/tree/index plus the original snapshot identity."""
    _end();root=Path(root)
    head=app.git(root,'rev-parse','--verify','HEAD').decode().strip()
    tree=app.git(root,'rev-parse','--verify','HEAD^{tree}').decode().strip()
    gitdir=Path(app.git(root,'rev-parse','--absolute-git-dir').decode().strip())
    index=Path(app.git(root,'rev-parse','--git-path','index').decode().strip())
    if not index.is_absolute():index=root/index
    rc._require(gitdir.is_absolute() and not gitdir.is_symlink() and
        index==gitdir/'index' and not os.path.lexists(gitdir/'index.lock') and snapshot['local_head']==head)
    descriptor=os.open(index,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC)
    with os.fdopen(descriptor,'rb') as stream:
        info=os.fstat(stream.fileno());rc._require(stat.S_ISREG(info.st_mode) and info.st_size<=16<<20)
        raw=stream.read((16<<20)+1);rc._require(len(raw)==info.st_size)
    _end()
    # These fields come from the ORIGINAL capture implementation, including
    # untracked content. No new snapshot/validator implementation is invented.
    return {'head':head,'head_tree':tree,'index_sha256':hashlib.sha256(raw).hexdigest(),'index_size':len(raw),
        'local_tree':snapshot['local_tree'],'diff':snapshot['diff'],'status_fingerprint':snapshot['status_fingerprint']}


def _path(root,logical_run,claim):
    directory=core.state_directory(root)/'ordinary-empty-fix'
    rc._require(not directory.is_symlink())
    return directory/(core.digest([logical_run,claim])+'.json')


def read(root,logical_run,claim):
    _end();path=_path(root,logical_run,claim)
    rc._require(not path.is_symlink())
    if not path.exists():return None
    descriptor=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC)
    with os.fdopen(descriptor,'rb') as stream:
        info=os.fstat(stream.fileno());rc._require(stat.S_ISREG(info.st_mode) and info.st_size<=core.MAX_JSON)
        raw=stream.read(core.MAX_JSON+1)
    value=core.bounded_json(raw);rc._keys(value,_FIELDS)
    rc._require(type(value['version']) is int and value['version']==1 and value['kind']=='cf-ordinary-empty-fix-original-v1' and
        value['logical_run']==logical_run and value['claim']==claim and value['task']=='finding_fix' and core.canonical(value)==raw)
    _end();return value


def retain(root,plan,value,context):
    """Stable no-clobber first witness before the ORIGINAL lease acquisition."""
    assignment(plan,value);claim=value['claim'];path=_path(root,plan['logical_run'],claim)
    old=read(root,plan['logical_run'],claim)
    # Missing first evidence after our lease became durable cannot be repaired
    # from a mutable current index. Foreign/terminal leases retain old policy.
    if old is None:rc._require(lease(root)!=(plan['logical_run'],claim))
    receipt=context.receipt()
    record={'version':1,'kind':'cf-ordinary-empty-fix-original-v1','logical_run':plan['logical_run'],
        'claim':claim,'task':'finding_fix','plan':'artifacts/'+core.digest(plan)+'.json',
        'capsule_key':receipt['key'],'input_identity':receipt['input_identity'],'assignment_sha256':core.digest(value),
        'original':original_state(root,value['snapshot'])}
    if old is not None:rc._require(old==record);return old
    context.finish();_end();path.parent.mkdir(mode=0o700,exist_ok=True);rc._require(not path.parent.is_symlink())
    # Reuse the owned atomic_json convention for complete fsynced bytes, then
    # publish via a no-clobber hard link. A concurrent first writer never wins
    # by replacing a different original witness. Partial loss is refusal.
    with tempfile.TemporaryDirectory(prefix='.staged-',dir=path.parent) as temporary:
        staged=Path(temporary)/'original.json';core.atomic_json(staged,record);_end()
        try:os.link(staged,path,follow_symlinks=False)
        except FileExistsError:pass
        directory=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(directory)
        finally:os.close(directory)
    retained=read(root,plan['logical_run'],claim);rc._require(retained==record);context.finish();return retained


def check(context,root,ledger,plan,value,witness,*,claim=None,report=None,terminal=False,provider=None):
    with capture._read_deadline(context.deadline),ledger._read_before_end():
        assignment(plan,value);rc._keys(witness,_FIELDS)
        if provider is None:
            provider=capture.GitHub(root);provider.read_only=ledger.read_only
        rc._require(type(provider) is capture.GitHub)
        current=app._snapshot(root,provider,plan)
        capsule=rc.strict_json(context.capsule_json)
        rc._require(witness['capsule_key']==capsule['key'] and witness['input_identity']==capsule['input_identity'])
        rc._require(witness==read(root,plan['logical_run'],value['claim']) and
            witness['assignment_sha256']==core.digest(value) and witness['plan']=='artifacts/'+core.digest(plan)+'.json' and
            witness['original']==original_state(root,current) and
            not ledger.db.execute('SELECT 1 FROM local_commits WHERE id=?',(value['claim'],)).fetchone())
        if report is not None:
            rc._require(type(report) is dict and report.get('changes',[])==[] and report.get('dispositions',[])==[] and
                report.get('findings',[])==[] and app.verify_report(root,value['task'],report) is True)
        if claim is not None:
            rc._require(claim['id']==value['claim'] and claim['task']=='finding_fix')
            if terminal:
                rc._require(claim['state'] in ('complete','optional_failed') and
                    lease(root) in (None,(plan['logical_run'],claim['id'])))
            else:core.verify_writer_lease(root,plan['logical_run'],claim['id'])
        context.finish()


def recover_claim(context,root,ledger,plan,inputs):
    """Original absent claim only; preserve its lease/witness/reservations."""
    with capture._read_deadline(context.deadline),ledger._read_before_end():
        value=app._task(plan,inputs['task']);task(plan,value)
        provider=capture.GitHub(root);provider.read_only=True
        snapshot=app._snapshot(root,provider,plan)
        invocation,_,key=app._claim_route(ledger,plan,value,app._fingerprint(snapshot,value,ledger))
        original=read(root,plan['logical_run'],key);owner=lease(root)
        rc._require(owner in (None,(plan['logical_run'],key)))
        if owner is not None:rc._require(original is not None)
        if original is not None:
            # ORIGINAL app.prepare_claim publishes this immutable assignment
            # before acquiring its lease. Read that exact artifact, never
            # reconstruct missing evidence from a new readonly snapshot.
            retained=core.read_artifact(root,'artifacts/'+original['assignment_sha256']+'.json')
            rc._require(retained==app._initial_assignment(root,provider,ledger,plan,value,
                retained['snapshot'],{},key,invocation))
            check(context,root,ledger,plan,retained,original,provider=provider)
        context.finish()
        return {'historical_writer_lease':list(owner) if owner is not None else None,
            'original_index_witness':core.digest(original) if original is not None else None,
            'native_dispatch_absence':'not-inferred'}


def recover_accept(context,root,ledger,plan,inputs):
    """Prove this no-change ACCEPT helper did not publish acceptance/Git work.

    Direct native v2 consumption remains historical, never effect-free.
    """
    from . import ordinary_baseline_applied as baseline_applied,ordinary_applied as applied
    with capture._read_deadline(context.deadline),ledger._read_before_end():
        claim=app._active(app._claim(ledger,inputs['claim']))
        task(plan,app._task(plan,claim['task']))
        _,record,value,_,_=baseline_applied._claim_record(context,root,ledger,plan,claim,inputs)
        proof=rc._rpc(context.port._descriptor,{'operation':'get_current_native_dependency_v2'},context.deadline)
        applied._recovery_evidence(proof,context,record,inputs)
        check(context,root,ledger,plan,value,record['writer_original'],claim=claim,report=inputs['report'])
        context.finish()
        return {'historical_writer_lease':[plan['logical_run'],claim['id']],
            'original_index_witness':core.digest(record['writer_original']),
            'native_consumption':'historical-not-absent'}
