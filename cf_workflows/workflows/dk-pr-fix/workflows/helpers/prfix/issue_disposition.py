"""Unwired fixed same-job continuation of the original assessment finalizer.

No public helper operation, selector, path or flag enables this code. A future
qualified continuation requires the dedicated read-only prior-finalizer scope;
an ordinary report or a closed-worker label cannot authorize removal.
"""
from contextlib import contextmanager
import os
from pathlib import Path
import stat

from . import issue_alternatives as issue, issue_prior_finalizer as prior, issue_restore as restore
from . import runtime_controls as runtime
from .core import FORMAT, Ledger, artifact, digest, read_artifact

_OPERATION='issue_alternatives_dispose_finalized'
_RESTORE='issue_assessment_disposition_restore'
_SEAL=object()


class _Authority:
    __slots__=('seal','root','plan','inputs','envelope')

    def __init__(self,seal,root,plan,inputs,envelope):
        runtime._require(seal is _SEAL)
        self.seal,self.root,self.plan,self.inputs,self.envelope=seal,root,plan,inputs,envelope

    def read(self,ledger):
        runtime._require(type(self) is _Authority and self.seal is _SEAL and ledger.db.in_transaction)
        owner,owner_ref,receipt=prior.receipt(self.root,ledger,self.plan,self.inputs,self.envelope)
        runtime._require(receipt['output']['terminal']==self.inputs['terminal'])
        return owner,owner_ref,receipt

    @contextmanager
    def observed(self,ledger,expected_owner,expected_reference):
        """B's opening observation precedes its write lock, never an effect.

        The same connection must see no intervening committed change. This is
        a local optimistic fence, not an engine lease or reusable observation.
        All original source/owner/receipt checks run again after canonical BEGIN.
        Later per-effect/final reads keep their original positions in B.
        """
        runtime._require(type(self) is _Authority and self.seal is _SEAL and
            not ledger.read_only and not ledger.db.in_transaction and
            ledger.root==self.root and ledger.logical_run==self.plan['logical_run'])
        connection=ledger.db
        rows=[row for row in connection.execute('PRAGMA database_list') if row[1]=='main']
        runtime._require(len(rows)==1 and type(rows[0][2]) is str and rows[0][2])
        path=Path(rows[0][2]);runtime._require(path.is_absolute())
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        try:
            held=os.fstat(fd)
            def identity(value):
                return (value.st_dev,value.st_ino,value.st_uid,value.st_gid,value.st_mode,value.st_nlink)
            runtime._require(stat.S_ISREG(held.st_mode) and held.st_uid==os.getuid() and
                stat.S_IMODE(held.st_mode)==0o600 and held.st_nlink==1)
            def stable():
                runtime._require(ledger.db is connection and
                    identity(os.fstat(fd))==identity(held) and identity(path.lstat())==identity(held))
            def revision():
                value=connection.execute('PRAGMA main.data_version').fetchone()
                runtime._require(value is not None and len(value)==1 and type(value[0]) is int and
                    type(connection.total_changes) is int)
                return value[0],connection.total_changes
            stable();before=revision()
            owner,reference=prior._binding(self.root,ledger,self.plan,self.inputs,self.envelope)
            runtime._require((owner,reference)==(expected_owner,expected_reference))
            observed=prior.inspect(self.envelope,owner)
            stable();runtime._require(revision()==before and not connection.in_transaction)
            with ledger.transaction():
                stable();runtime._require(revision()==before)
                owner,reference=prior._binding(self.root,ledger,self.plan,self.inputs,self.envelope)
                runtime._require((owner,reference)==(expected_owner,expected_reference))
                owner,reference,receipt=prior._checked_receipt(self.root,ledger,self.plan,self.inputs,owner,reference,observed)
                # This lexical value is consumed once; no caller can serialize
                # it or carry it to another action/transaction.
                observed=None
                yield owner,reference,receipt
                stable()  # A named DB replacement refuses BEFORE B commits.
        finally:os.close(fd)


def _restored(root,ledger,owner,marker_ref,marker,namespace):
    rows=[dict(row) for row in ledger.db.execute('SELECT * FROM operations WHERE kind=? ORDER BY rowid',(restore.KIND,))]
    return restore.chain(rows,owner=owner,marker=marker,marker_reference=marker_ref,namespace=namespace,
        read=lambda ref:read_artifact(root,ref))


def _absent(root,ledger,owner,owner_ref,marker_ref,marker):
    with issue._anchored(root) as (namespace,namespace_fd,stable):
        parent=os.open('issue-assessments',os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=namespace_fd)
        try:
            issue._private(os.fstat(parent));identity=list(issue._directory(os.fstat(parent)))
            tip=_restored(root,ledger,owner,marker_ref,marker,namespace)
            expected=tip[1]['parent'] if tip else marker['parent']
            absence_rows=[dict(row) for row in ledger.db.execute(
                'SELECT * FROM operations WHERE kind=? ORDER BY rowid',(restore.ABSENCE_KIND,))]
            if absence_rows or identity!=expected:
                rows=[dict(row) for row in ledger.db.execute('SELECT * FROM operations ORDER BY rowid')]
                prepared=ledger.db.execute("SELECT result FROM operations WHERE kind='issue_prepare_binding'").fetchall()
                runtime._require(len(prepared)==1);plan=read_artifact(root,prepared[0]['result'])
                runtime._require(plan['fingerprint']==owner['plan'])
                binding=restore.disposition(rows,owner=owner,marker=marker,marker_reference=marker_ref,plan=plan,
                    read=lambda ref:read_artifact(root,ref))
                runtime._require(binding['state']=='complete')
                absence=restore.absence_chain(absence_rows,
                    owner=owner,marker=marker,marker_reference=marker_ref,namespace=namespace,binding=binding,
                    read=lambda ref:read_artifact(root,ref))
                runtime._require(absence is not None and absence[1]['parent']==identity and absence[1]['directory'] is None)
            try:os.stat(digest(owner),dir_fd=parent,follow_symlinks=False)
            except FileNotFoundError:pass
            else:raise ValueError('issue assessment disposal absence is not proved')
            stable()
            runtime._require(list(issue._directory(os.stat('issue-assessments',dir_fd=namespace_fd,follow_symlinks=False)))==identity)
        finally:os.close(parent)


def _intent(root,ledger,owner,owner_ref,receipt,inputs,ident,fingerprint):
    row=issue.disposition(ledger,owner)
    if row is None:return None
    value=read_artifact(root,row['result'])
    if row['state']=='complete':
        runtime._keys(value,('version','kind','intent','owner','key','terminal','absent'))
        runtime._require(type(value['version']) is int and value['version']==1 and value['kind']=='issue-assessment-disposed-v1'
            and value['owner']==owner_ref and value['key']==digest(owner) and value['terminal']==inputs['terminal'] and value['absent'] is True)
        reference=value['intent'];intent=read_artifact(root,reference)
    else:reference=row['result'];intent=value
    runtime._keys(intent,('version','kind','owner','key','operation','input','inputs','receipt','status','terminal',
                         'marker_reference','marker','physical_marker','restore_tip','files'))
    runtime._require(row['kind']=='issue_assessment_disposition' and row['input']==digest(owner) and
        row['state'] in ('uncertain','complete') and type(intent['version']) is int and intent['version']==1 and
        intent['kind']=='issue-assessment-finalized-disposition-v1' and intent['owner']==owner_ref and intent['key']==digest(owner) and
        intent['operation']==ident and intent['input']==fingerprint and intent['inputs']==inputs and
        intent['receipt']==receipt['evidence']['artifact'] and intent['terminal']==inputs['terminal'])
    runtime._require(issue._status(root,ledger,read_artifact(root,inputs['plan']),owner,owner_ref,intent['status'])==inputs['terminal'])
    marker=ledger.db.execute('SELECT * FROM operations WHERE id=?',(issue._marker(ledger,owner),)).fetchone()
    runtime._require(marker is not None and marker['kind']=='issue_assessment_owner' and marker['state']=='complete' and
        marker['result']==intent['marker_reference'] and read_artifact(root,marker['result'])==intent['marker'])
    return row,reference,intent


def _files_for_current(root,ledger,owner,owner_ref,intent_ref,intent,scope):
    path,directory,_,stable,physical=scope
    stable();files=issue._files(directory);stable()
    tip=_restored(root,ledger,owner,intent['marker_reference'],intent['marker'],path.parent.parent)
    expected=intent['files'];expected_physical=intent['physical_marker'];expected_tip=intent['restore_tip']
    # Reentry retains each explicit restored physical binding; it never rewrites
    # the original marker or prepared disposition intent.
    for row in ledger.db.execute('SELECT * FROM operations WHERE kind=? ORDER BY rowid',(_RESTORE,)):
        value=read_artifact(root,row['result'])
        runtime._keys(value,('version','kind','intent','previous','restore_tip','physical_marker','files'))
        runtime._require(type(value['version']) is int and value['version']==1 and value['kind']==_RESTORE and
            row['state']=='complete' and row['input']==digest(value) and row['id']==digest([_RESTORE,digest(value)]))
        if value['intent']!=intent_ref:continue
        runtime._require(value['previous']==expected_tip)
        expected,expected_physical,expected_tip=value['files'],value['physical_marker'],value['restore_tip']
    actual_tip=tip[0] if tip else None
    # Restores can reuse the original directory identities. A newer tip still
    # needs the complete append-only authorization before adopting its files.
    if physical!=expected_physical or actual_tip!=expected_tip:
        runtime._require(tip is not None and actual_tip!=expected_tip and
            set(files)=={'issue.alignment.sqlite'} and files['issue.alignment.sqlite']['sha256']==tip[1]['assessment_sha256'])
        prefix='mounted/'+owner['provenance']['workspace_digest']+'/'
        backup=read_artifact(root,tip[1]['backup'])
        runtime._require(backup['files'].get(prefix+intent_ref)=={'file':'artifact','sha256':intent_ref[10:-5]})
        # The verified restore history must extend the originally prepared tip.
        current=actual_tip;seen=set()
        rows={row['result']:read_artifact(root,row['result']) for row in ledger.db.execute('SELECT * FROM operations WHERE kind=?',(restore.KIND,))}
        while current!=expected_tip:
            runtime._require(current is not None and current in rows and current not in seen)
            seen.add(current);current=rows[current]['previous']
        value={'version':1,'kind':_RESTORE,'intent':intent_ref,'previous':expected_tip,'restore_tip':actual_tip,
            'physical_marker':physical,'files':files}
        reference=artifact(root,value)
        ledger.db.execute('INSERT INTO operations VALUES(?,?,?,?,?)',
            (digest([_RESTORE,digest(value)]),_RESTORE,digest(value),'complete',reference))
        expected=files
    else:runtime._require(actual_tip==expected_tip)
    runtime._require(all(name in expected and value==expected[name] for name,value in files.items()))
    return files


def dispose_finalized(root,plan,inputs,envelope):
    """Future same-job continuation only; never registered or called publicly."""
    prior.envelope(envelope,inputs)
    runtime._require(envelope['phase']=='execute')
    authority=_Authority(_SEAL,root,plan,inputs,envelope)
    with Ledger(root,plan['logical_run'],None) as ledger:
        # A: a durable fixed intent, exact committed status and immutable marker
        # precede the first unlink; competing writers use this same DB gate.
        with ledger.transaction():
            owner,owner_ref,receipt=authority.read(ledger)
            ident=digest([_OPERATION,owner_ref,receipt['evidence']['artifact']])
            fingerprint=digest([plan['fingerprint'],owner_ref,inputs])
            bound=_intent(root,ledger,owner,owner_ref,receipt,inputs,ident,fingerprint)
            if bound is None:
                runtime._require(not ledger.db.execute("SELECT id FROM operations WHERE state!='complete'").fetchall())
                statuses=[row['result'] for row in ledger.db.execute("SELECT * FROM operations WHERE kind='alternatives_status' AND state='complete'")
                    if issue._retained(root,row,row['id'],row['input'])['output'].get('terminal')==inputs['terminal']]
                runtime._require(bool(statuses));status=sorted(statuses)[0]
                runtime._require(issue._status(root,ledger,plan,owner,owner_ref,status)==inputs['terminal'])
                marker=ledger.db.execute('SELECT * FROM operations WHERE id=?',(issue._marker(ledger,owner),)).fetchone()
                historical=read_artifact(root,marker['result'])
                with issue._scratch(root,ledger,owner,owner_ref) as scope:
                    files=issue._files(scope[1]);scope[3]()
                    runtime._require('issue.alignment.sqlite' in files)
                    tip=_restored(root,ledger,owner,marker['result'],historical,scope[0].parent.parent)
                    intent={'version':1,'kind':'issue-assessment-finalized-disposition-v1','owner':owner_ref,'key':digest(owner),
                        'operation':ident,'input':fingerprint,'inputs':inputs,'receipt':receipt['evidence']['artifact'],
                        'status':status,'terminal':inputs['terminal'],'marker_reference':marker['result'],'marker':historical,
                        'physical_marker':scope[4],'restore_tip':tip[0] if tip else None,'files':files}
                intent_ref=artifact(root,intent)
                ledger.db.execute('INSERT INTO operations VALUES(?,?,?,?,?)',(ident,_OPERATION,fingerprint,'uncertain',intent_ref))
                ledger.db.execute('INSERT INTO operations VALUES(?,?,?,?,?)',
                    (digest(['issue_assessment_disposition',digest(owner)]),'issue_assessment_disposition',digest(owner),'uncertain',intent_ref))
            else:_,intent_ref,intent=bound
        # B: observe once without the write lock, then recheck the same DB
        # revision and all local proof under BEGIN before any effect. Later
        # per-effect/final engine observations remain inside this single B.
        with authority.observed(ledger,owner,owner_ref) as opening:
            runtime._require(opening==(owner,owner_ref,receipt))
            bound=_intent(root,ledger,owner,owner_ref,receipt,inputs,ident,fingerprint)
            runtime._require(bound is not None and bound[1]==intent_ref)
            row=ledger.db.execute('SELECT * FROM operations WHERE id=?',(ident,)).fetchone()
            runtime._require(row is not None and row['kind']==_OPERATION and row['input']==fingerprint and row['state']==bound[0]['state'])
            if row['state']=='complete':
                _absent(root,ledger,owner,owner_ref,intent['marker_reference'],intent['marker'])
                return issue._retained(root,row,ident,fingerprint)
            try:
                scope=issue._scratch(root,ledger,owner,owner_ref)
                with scope as current:
                    files=_files_for_current(root,ledger,owner,owner_ref,intent_ref,intent,current)
                    directory,parent=current[1:3]
                    for name in sorted(files,key=lambda name:name=='issue.alignment.sqlite'):
                        runtime._require(authority.read(ledger)==(owner,owner_ref,receipt))
                        current[3]();runtime._require(issue._files(directory)==files)
                        os.unlink(name,dir_fd=directory);os.fsync(directory);del files[name]
                    runtime._require(authority.read(ledger)==(owner,owner_ref,receipt))
                    current[3]();runtime._require(not os.listdir(directory))
                    os.rmdir(digest(owner),dir_fd=parent);os.fsync(parent)
            except ValueError as error:
                if str(error)!='issue assessment directory missing':raise
                _absent(root,ledger,owner,owner_ref,intent['marker_reference'],intent['marker'])
            runtime._require(authority.read(ledger)==(owner,owner_ref,receipt))
            _absent(root,ledger,owner,owner_ref,intent['marker_reference'],intent['marker'])
            tombstone=artifact(root,{'version':1,'kind':'issue-assessment-disposed-v1','intent':intent_ref,
                'owner':owner_ref,'key':digest(owner),'terminal':inputs['terminal'],'absent':True})
            ledger.db.execute("UPDATE operations SET state='complete',result=? WHERE id=?",(tombstone,bound[0]['id']))
            request=artifact(root,{'plan':plan['fingerprint'],'owner':owner_ref,'inputs':inputs})
            return issue._save(root,ledger,ident,fingerprint,{'disposed':True,'tombstone':tombstone},request)


def handle(root,plan,inputs,envelope):
    """Private action-v1 continuation only; never registered in public dispatch."""
    from . import issue_deadline
    with issue_deadline.scope(envelope):
        return _handle(root,plan,inputs,envelope)


def _handle(root,plan,inputs,envelope):
    prior.envelope(envelope,inputs)
    issue.validate_plan(root,plan,envelope['context']['execution_fingerprint'])
    issue.verify_binding(root,plan,inputs['plan']);issue.alternatives._task(plan,inputs)
    phase=envelope['phase'];response={'protocol':'action-v1','phase':phase}
    if phase=='execute':return {**response,'result':dispose_finalized(root,plan,inputs,envelope)}
    with Ledger(root,plan['logical_run'],None,read_only=True) as ledger:
        if phase=='bindings':
            owner,_=issue.retained_original_owner(root,ledger,plan)
            # Bindings precedes physical action admission. Do not infer terminal
            # authority from a candidate coordinate or send a close request.
            prior.handles.inspect_current(envelope,owner,step=prior.handles.DISPOSE_STEP)
            return {**response,'capabilities':['bindings','execute','reconcile','validate_checkpoint'],
                'read_only_phases':['bindings','reconcile','validate_checkpoint'],
                'bindings':{'format':FORMAT,'plan':plan['fingerprint'],'logical_run':plan['logical_run'],
                    'execution_fingerprint':plan['execution_fingerprint'],'definitions':plan['definitions']}}
        # A read-only SQLite snapshot grants no writer/removal authority. Only a
        # committed tombstone and fresh authenticated prior audit can complete
        # this original attempt; pending intents remain unknown without resend.
        ledger.db.execute('BEGIN')
        try:
            authority=_Authority(_SEAL,root,plan,inputs,envelope)
            owner,owner_ref,receipt=authority.read(ledger)
            ident=digest([_OPERATION,owner_ref,receipt['evidence']['artifact']])
            fingerprint=digest([plan['fingerprint'],owner_ref,inputs])
            bound=_intent(root,ledger,owner,owner_ref,receipt,inputs,ident,fingerprint)
            result=None
            if bound is not None:
                row=ledger.db.execute('SELECT * FROM operations WHERE id=?',(ident,)).fetchone()
                runtime._require(row is not None and row['kind']==_OPERATION and
                    row['input']==fingerprint and row['state']==bound[0]['state'])
                if row['state']=='complete':
                    _absent(root,ledger,owner,owner_ref,bound[2]['marker_reference'],bound[2]['marker'])
                    result=issue._retained(root,row,ident,fingerprint)
                    runtime._require(result['output']=={'disposed':True,'tombstone':bound[0]['result']})
            if phase=='validate_checkpoint':return {**response,'valid':result is not None and
                envelope.get('checkpoint',{}).get('result')==result}
            return {**response,'outcome':'completed' if result else 'no_effect' if bound is None else 'unknown',
                **({'result':result} if result else {}),'proof':{'operation':ident,
                    **({'intent':bound[1]} if bound is not None else {})}}
        finally:ledger.db.rollback()
