"""Unwired fixed continuation of the original inline assessment finalizer.

No public helper operation, selector, path or flag enables this code. A future
qualified continuation must hold the same original finalizer capability; an
ordinary report or a closed-worker label cannot authorize removal.
"""
import os

from . import issue_alternatives as issue, issue_finalization as final, issue_restore as restore
from . import runtime_controls as runtime
from .core import Ledger, artifact, digest, read_artifact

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
        final._envelope(self.envelope,self.inputs)
        issue.validate_plan(self.root,self.plan,self.envelope['context']['execution_fingerprint'])
        issue.verify_binding(self.root,self.plan,self.inputs['plan'])
        receipt=final.require_disposition(self.root,ledger,self.plan,self.inputs,self.envelope)
        owner,owner_ref=issue.retained_original_owner(self.root,ledger,self.plan)
        runtime._require(receipt['output']['terminal']==self.inputs['terminal'])
        return owner,owner_ref,receipt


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
            runtime._require(identity==(tip[1]['parent'] if tip else marker['parent']))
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
    if physical!=expected_physical:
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
    """Future same-finalizer continuation only; never registered or called publicly."""
    final._envelope(envelope,inputs)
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
        # B: fresh authenticated terminal evidence under the canonical writer
        # lock on every retry; artifacts and worker labels alone never suffice.
        with ledger.transaction():
            runtime._require(authority.read(ledger)==(owner,owner_ref,receipt))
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
