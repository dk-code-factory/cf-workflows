"""Fixed local receipt commit from original finalized-action captured outputs.

This helper has no native-handles declaration and never sends a close request.
The authenticated captured original root proves the only accepted projection.
"""
import base64
import hashlib

from . import issue_alternatives as issue, issue_finalization as final, issue_native_handles as handles
from . import runtime_controls as runtime
from .core import FORMAT, Ledger, digest, read_artifact

OPERATION='issue_alternatives_commit_finalization'
# Generated from exactly the authored held root and the finite component recipe.
ROOT_SOURCE_HASHES=('a149223f9a8a4cb2d04d30cfe89c81e9bda1e737148bf66eb743d91ba4114456', 'f84074c7860c5c66d92a8d8f790e6b17da3241bb70eee4bd135693c19e7d6876', 'ecaa12f01ef89006e824ad9b4ad3a56c45a2f229d740797fd7b00412ed761d86')


def _source(envelope,owner,evidence):
    descriptor,deadline=handles._descriptor(envelope)
    value=runtime._rpc(descriptor,{'operation':'get_current_original_root_source_v1'},deadline)
    runtime.go_json(value)
    runtime._keys(value,('version','kind','execution_authority','current_run','capture_identity','root'))
    runtime._require(type(value['version']) is int and value['version']==1 and
        value['kind']=='helper-original-root-source-v1' and value['execution_authority']=='none' and
        value['capture_identity']==evidence.capture_identity)
    current=handles._current(value['current_run'],envelope,owner,step=handles.COMMIT_STEP)
    source=value['root'];runtime._keys(source,('workflow','mode','size','sha256','data'))
    runtime._require(source['workflow']==handles.ROOT and type(source['mode']) is int and
        source['mode'] in (0o444,0o644) and type(source['size']) is int and 0<source['size']<=256<<10 and
        type(source['data']) is str)
    runtime._sha(source['sha256'])
    try:raw=base64.b64decode(source['data'],validate=True)
    except (ValueError,TypeError):raise runtime.RuntimeUnavailable('invalid original root projection source') from None
    sha=hashlib.sha256(raw).hexdigest()
    runtime._require(source['size']==len(raw) and source['sha256']==sha and sha in ROOT_SOURCE_HASHES)
    return current


def _join(root,ledger,plan,inputs,envelope):
    owner,owner_ref=issue.retained_original_owner(root,ledger,plan)
    closure=inputs['closure']
    runtime._keys(closure,('finalized','terminal','native_handles','disposal','receipt'))
    runtime._require(closure['finalized'] is True and closure['terminal']==inputs['terminal'] and closure['disposal']=='held')
    receipt=closure['receipt'];runtime._keys(receipt,('operation','input','intent'))
    for key in ('operation','input'):runtime._sha(receipt[key])
    runtime._text(receipt['intent'])
    evidence=handles.decode_observation(closure['native_handles'],owner,envelope['runtime_owner']['generation'])
    _source(envelope,owner,evidence)
    original={key:inputs[key] for key in ('plan','task','terminal')}
    agents=final._terminal(root,ledger,plan,original,owner,owner_ref)
    handles.require_finalized(evidence,agents)
    fingerprint=digest([plan['fingerprint'],owner_ref,original])
    runtime._require(receipt['input']==fingerprint)
    intent=final._intent(root,ledger,owner,owner_ref,receipt['operation'],fingerprint,original,evidence)
    runtime._require(intent is not None and intent[0]['result']==receipt['intent'] and
        closure==final.observation(evidence,agents,inputs['terminal'],receipt['operation'],fingerprint,receipt['intent'])['output'])
    saved=ledger.db.execute('SELECT * FROM operations WHERE id=?',(receipt['operation'],)).fetchone()
    runtime._require(saved is not None and saved['kind']==final.OPERATION and saved['input']==fingerprint and
        saved['state']==intent[0]['state'] and saved['state'] in ('uncertain','complete'))
    if saved['state']=='uncertain':runtime._require(read_artifact(root,saved['result'])==
        {'plan':plan['fingerprint'],'owner':owner_ref,'inputs':original})
    return owner,owner_ref,saved,closure


def handle(root,plan,inputs,envelope):
    final._envelope(envelope,inputs,commit=True)
    issue.validate_plan(root,plan,envelope['context']['execution_fingerprint'])
    issue.verify_binding(root,plan,inputs['plan']);issue.alternatives._task(plan,inputs)
    phase=envelope['phase'];response={'protocol':'action-v1','phase':phase}
    with Ledger(root,plan['logical_run'],None,read_only=phase!='execute') as ledger:
        owner,owner_ref,saved,closure=_join(root,ledger,plan,inputs,envelope)
        def retained():
            result=issue._retained(root,saved,saved['id'],saved['input']) if saved['state']=='complete' else None
            if result is not None:runtime._require(result['output']==closure)
            return result
        result=retained()
        if phase=='bindings':
            return {**response,'capabilities':['bindings','execute','reconcile','validate_checkpoint'],
                'read_only_phases':['bindings','reconcile','validate_checkpoint'],
                'bindings':{'format':FORMAT,'plan':plan['fingerprint'],'logical_run':plan['logical_run'],
                    'execution_fingerprint':plan['execution_fingerprint'],'definitions':plan['definitions']}}
        if phase!='execute':
            if phase=='validate_checkpoint':return {**response,'valid':result is not None and envelope.get('checkpoint',{}).get('result')==result}
            return {**response,'outcome':'completed' if result else 'no_effect',
                **({'result':result} if result else {}),'proof':{'operation':saved['id'],'intent':closure['receipt']['intent']}}
        with ledger.transaction():
            owner2,owner_ref2,saved,closure2=_join(root,ledger,plan,inputs,envelope)
            runtime._require((owner2,owner_ref2,closure2)==(owner,owner_ref,closure) and issue.disposition(ledger,owner) is None)
            result=retained()
            if result is None:
                runtime.caller_deadline(envelope)
                result=issue._save(root,ledger,saved['id'],saved['input'],closure,saved['result'])
                ledger.db.execute("UPDATE operations SET state='complete' WHERE id=?",(digest([final.KIND,digest(owner)]),))
            return {**response,'result':result}
