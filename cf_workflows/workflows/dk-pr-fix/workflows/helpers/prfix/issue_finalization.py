"""Fixed original assessment finalization; authored graph remains on component HOLD.

The engine alone selects and closes native handles. A fixed subsequent authored
step commits the ordinary receipt from its authenticated captured dataflow.
No operation in this module unlinks scratch or grants disposition authority.
"""
from . import persistence
from dataclasses import asdict

from . import issue_alternatives as issue, issue_native_handles as handles, runtime_controls as runtime
from .core import FORMAT, Ledger, artifact, digest, read_artifact

OPERATION = 'issue_alternatives_finalize'
KIND = 'issue_assessment_finalization'


def _envelope(envelope, inputs, *, commit=False):
    runtime._keys(envelope, ('protocol','phase','context','runtime_owner','input','task_state'),
                  ('checkpoint','caller_deadline'))
    runtime.caller_deadline(envelope)
    runtime._require(envelope['protocol']=='action-v1' and envelope['phase'] in
                     ('bindings','execute','reconcile','validate_checkpoint'))
    runtime._keys(envelope['input'], ('operation','payload'))
    runtime._require(envelope['input']['operation']==('issue_alternatives_commit_finalization' if commit else OPERATION) and
                     runtime.go_json(envelope['input']['payload'])==runtime.go_json(inputs))
    runtime._keys(inputs, ('plan','task','terminal','closure') if commit else ('plan','task','terminal'))
    for key in ('plan','task','terminal'):runtime._text(inputs[key])
    context=envelope['context']
    runtime._keys(context, ('run_id','job_id','step_id','iteration','attempt_id','attempt','generation',
                           'operation_key','execution_fingerprint'), ('credential_refs',))
    runtime._require(context['job_id']==handles.JOB and context['step_id']==(handles.COMMIT_STEP if commit else handles.STEP))
    for key in ('run_id','attempt_id'):handles._run(context[key])
    for key in ('iteration','attempt','generation'):runtime._integer(context[key],1)
    runtime._sha(context['execution_fingerprint']);runtime._text(context['operation_key'])
    if 'credential_refs' in context:runtime._text(context['credential_refs'])


def _terminal(root, ledger, plan, inputs, owner, owner_ref):
    """Only the exact committed status operation can establish this analysis."""
    terminal=issue._closure(root,plan,owner,owner_ref,inputs['terminal'])
    statuses=[]
    for row in ledger.db.execute("SELECT * FROM operations WHERE kind='alternatives_status' AND state='complete'"):
        result=issue._retained(root,row,row['id'],row['input'])
        if result['output'].get('terminal')==inputs['terminal']:
            runtime._require(issue._status(root,ledger,plan,owner,owner_ref,row['result'])==inputs['terminal'])
            statuses.append(row['result'])
    runtime._require(bool(statuses))
    agents=set()
    for reference in terminal['operations']:
        operation=read_artifact(root,reference)
        row=ledger.db.execute('SELECT * FROM operations WHERE id=?',(operation['operation'],)).fetchone()
        runtime._require(row is not None and row['state']=='complete' and row['result']==reference)
        result=issue._retained(root,row,row['id'],row['input'])
        request=read_artifact(root,operation['request'])
        if row['kind']=='alternatives_accept' and result['output'].get('accepted') is True:
            runtime._require(request['inputs']['status']=='succeeded')
            agent=request['inputs']['agent']
            runtime._require(type(agent) is str and handles._AGENT.fullmatch(agent))
            agents.add(agent)
    runtime._require(bool(agents))
    return sorted(agents)


def _scope(evidence):
    return {key:getattr(evidence,key) for key in
            ('root_run_id','native_plan_identity','scope_digest','capture_identity')}


def _snapshot(evidence):
    # Round-trip the same canonical JSON used by artifacts so immutable tuple
    # fields and retained JSON arrays compare without normalizing engine reads.
    import json
    return persistence.loads(runtime.go_json(persistence.loads(persistence.dumps(asdict(evidence)))))


def _join(root,ledger,plan,inputs,envelope):
    issue.validate_plan(root,plan,envelope['context']['execution_fingerprint'])
    owner,owner_ref=issue.retained_original_owner(root,ledger,plan)
    runtime._require(owner['package']['workflow']==handles.ROOT)
    evidence=handles.inspect(envelope,owner)
    agents=_terminal(root,ledger,plan,inputs,owner,owner_ref)
    return owner,owner_ref,evidence,agents


def _intent(root,ledger,owner,owner_ref,ident,fingerprint,inputs,evidence):
    row=issue.finalization(ledger,owner)
    if row is None:return None
    value=read_artifact(root,row['result'])
    runtime._keys(value, ('version','kind','owner','operation','input','inputs','scope'))
    runtime._require(row['kind']==KIND and row['input']==digest(owner) and
        row['state'] in ('uncertain','complete') and
        value.get('version')==1 and type(value['version']) is int and
        value.get('kind')=='issue-assessment-finalization-intent-v1' and value.get('owner')==owner_ref and
        value.get('operation')==ident and value.get('input')==fingerprint and
        value.get('inputs')==inputs and value.get('scope')==_scope(evidence))
    return row,value


def observation(evidence,agents,terminal,ident,fingerprint,intent):
    handles.require_finalized(evidence,agents)
    receipt={'operation':ident,'input':fingerprint,'intent':intent}
    return {'output':{'finalized':True,'terminal':terminal,'native_handles':_snapshot(evidence),
                      'disposal':'held','receipt':receipt},'evidence':receipt}


def require_disposition(root,ledger,plan,inputs,envelope):
    """Future disposition precondition, never an activation or unlink operation.

    Must be called inside the same canonical transaction as any future removal;
    its joined scope and durable writer fence cannot be inferred from a report.
    The public disposal entry remains unconditionally held elsewhere.
    """
    runtime._require(ledger.db.in_transaction)
    owner,owner_ref,evidence,agents=_join(root,ledger,plan,inputs,envelope)
    row=issue.finalization(ledger,owner)
    runtime._require(row is not None and row['state']=='complete')
    value=read_artifact(root,row['result'])
    saved=ledger.db.execute('SELECT * FROM operations WHERE id=?',(value['operation'],)).fetchone()
    runtime._require(saved is not None and saved['kind']==OPERATION and saved['state']=='complete')
    fingerprint=digest([plan['fingerprint'],owner_ref,inputs])
    runtime._require(saved['input']==fingerprint)
    _intent(root,ledger,owner,owner_ref,saved['id'],fingerprint,inputs,evidence)
    result=issue._retained(root,saved,saved['id'],fingerprint)
    handles.require_finalized(evidence,agents)
    runtime._require(result['output']==observation(evidence,agents,inputs['terminal'],saved['id'],fingerprint,row['result'])['output'])
    return result


def handle(root,plan,inputs,envelope):
    _envelope(envelope,inputs)
    issue.validate_plan(root,plan,envelope['context']['execution_fingerprint'])
    issue.verify_binding(root,plan,inputs['plan'])
    issue.alternatives._task(plan,inputs)
    phase=envelope['phase'];response={'protocol':'action-v1','phase':phase}
    with Ledger(root,plan['logical_run'],None,read_only=phase!='execute') as ledger:
        if phase=='bindings':
            # The engine calls bindings before AdmitAction creates a physical
            # journal row. Identity is available here; terminal authority is not.
            owner,_=issue.retained_original_owner(root,ledger,plan)
            handles.inspect_current(envelope,owner)
            return {**response,'capabilities':['bindings','execute','reconcile','validate_checkpoint'],
                'read_only_phases':['bindings','reconcile','validate_checkpoint'],
                'bindings':{'format':FORMAT,'plan':plan['fingerprint'],'logical_run':plan['logical_run'],
                    'execution_fingerprint':plan['execution_fingerprint'],'definitions':plan['definitions']}}
        owner,owner_ref,evidence,agents=_join(root,ledger,plan,inputs,envelope)
        ident=digest([plan['logical_run'],OPERATION,envelope['context']['operation_key'],owner_ref])
        fingerprint=digest([plan['fingerprint'],owner_ref,inputs])
        def retained():
            saved=ledger.db.execute('SELECT * FROM operations WHERE id=?',(ident,)).fetchone()
            if saved is not None:
                runtime._require(saved['kind']==OPERATION and saved['input']==fingerprint)
            intent=_intent(root,ledger,owner,owner_ref,ident,fingerprint,inputs,evidence)
            runtime._require((saved is None)==(intent is None))
            if saved is not None:
                runtime._require(saved['state'] in ('uncertain','complete') and saved['state']==intent[0]['state'])
                if saved['state']=='uncertain':
                    runtime._require(read_artifact(root,saved['result'])==
                        {'plan':plan['fingerprint'],'owner':owner_ref,'inputs':inputs})
            if saved is not None and evidence.finalized:
                result=observation(evidence,agents,inputs['terminal'],ident,fingerprint,intent[0]['result'])
                if saved['state']=='complete':
                    runtime._require(issue._retained(root,saved,ident,fingerprint)['output']==result['output'])
                return saved,result
            return saved,None
        saved,result=retained()
        if phase!='execute':
            if result is not None:
                if phase=='reconcile':return {**response,'outcome':'completed','result':result,
                    'proof':{'intent':result['output']['receipt']['intent'],'scope':_scope(evidence)}}
                return {**response,'valid':envelope.get('checkpoint',{}).get('result')==result}
            return {**response,**({'valid':False} if phase=='validate_checkpoint' else
                {'outcome':'no_effect' if saved is None else 'unknown','proof':{'operation':ident}})}
        with ledger.transaction():
            owner2,owner_ref2,evidence,agents=_join(root,ledger,plan,inputs,envelope)
            runtime._require((owner2,owner_ref2)==(owner,owner_ref))
            saved,result=retained()
            if result is not None:return {**response,'result':result}
            runtime._require(issue.disposition(ledger,owner) is None)
            unresolved=ledger.db.execute("SELECT id FROM operations WHERE state!='complete' AND id NOT IN (?,?)",
                (ident,digest([KIND,digest(owner)]))).fetchall()
            runtime._require(not unresolved)
            if saved is None:
                intent=artifact(root,{'version':1,'kind':'issue-assessment-finalization-intent-v1',
                    'owner':owner_ref,'operation':ident,'input':fingerprint,'inputs':inputs,'scope':_scope(evidence)})
                request=artifact(root,{'plan':plan['fingerprint'],'owner':owner_ref,'inputs':inputs})
                ledger.db.execute('INSERT INTO operations VALUES(?,?,?,?,?)',
                    (ident,OPERATION,fingerprint,'uncertain',request))
                ledger.db.execute('INSERT INTO operations VALUES(?,?,?,?,?)',
                    (digest([KIND,digest(owner)]),KIND,digest(owner),'uncertain',intent))
        # The durable intent excludes every new assessment writer. A response
        # lost here leaves both rows uncertain. Read-only reconciliation can
        # observe durable engine closure without fabricating an ordinary receipt.
        if not evidence.finalized:evidence=handles.finalize(envelope,owner)
        handles.require_finalized(evidence,agents)
        with ledger.transaction():
            owner2,owner_ref2,current,agents=_join(root,ledger,plan,inputs,envelope)
            runtime._require((owner2,owner_ref2)==(owner,owner_ref) and _snapshot(current)==_snapshot(evidence))
            saved,result=retained()
            if result is not None:return {**response,'result':result}
            runtime._require(saved is not None and issue.disposition(ledger,owner) is None)
            handles.require_finalized(current,agents)
            intent=_intent(root,ledger,owner,owner_ref,ident,fingerprint,inputs,current)
            return {**response,'result':observation(current,agents,inputs['terminal'],ident,fingerprint,intent[0]['result'])}
