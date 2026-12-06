"""Fixed original action journal joins for ordinary initial claims/results."""
import copy
import sqlite3
from dataclasses import dataclass
from pathlib import Path
import re

from . import (app,core,native_accept_source,ordinary_applied,ordinary_claim,ordinary_inputs,
               retained_source,runtime_controls as rc,native_controls)

_SEAL=object()
_KIND='cf-ordinary-action-join-v1'


def _claim_inputs(inputs,ident):
    rc._keys(inputs,('plan','task','turns','cycle','publication'))
    rc._integer(inputs['cycle'],1);rc._integer(inputs['turns'],1)
    rc._require(inputs['publication']=='')
    return {k:inputs[k] for k in ('plan','task','turns')}|{'payload':{},'_operation':ident}


def _native_inputs(inputs):
    rc._keys(inputs,('plan','claim','mode','round','publication','results'))
    rc._require(inputs['mode']=='initial' and type(inputs['round']) is int and inputs['round']==0 and inputs['publication']=='')
    results=inputs['results'];rc._require(type(results) is dict and {'initial','retry','checklist'}<=set(results))
    rc._require(all(k in ('initial','retry','checklist') or re.fullmatch('initial_[0-9a-f]{20}',k) for k in results))
    active=[]
    for key,row in results.items():
        rc._keys(row,('status','output'));rc._require(row['status'] in ('succeeded','skipped'))
        if row['status']=='succeeded':active.append(key)
    rc._require(len(active)==1 and active[0] not in ('retry','checklist'))
    output=results[active[0]]['output'];rc._keys(output,('agent','report','status','error','failure_class','unsafe_failure_class'))
    rc._require(output['status']=='succeeded' and all(output[k]=='' for k in ('error','failure_class','unsafe_failure_class')))
    return {'plan':inputs['plan'],'claim':inputs['claim'],'agent':output['agent'],'report':output['report'],'round':0},active[0]


def _shape(inputs,result):
    value={**result,'checklist':not result['complete'],'retry':False,'prompt':'','task_input':{}}
    value.pop('feedback',None)
    return {**value,'agent':inputs['agent'],'native_report':inputs['report']}


@dataclass(frozen=True,init=False)
class ActionBinding:
    root: Path
    ledger: object
    port: object
    operation: str
    ident: str
    fingerprint: str
    wire_json: bytes
    normalized_json: bytes
    selected_job: str

    def __init__(self,root,ledger,port,operation,ident,fingerprint,wire,normalized,job,*,_seal=None):
        rc._require(_seal is _SEAL)
        for key,value in (('root',Path(root)),('ledger',ledger),('port',port),('operation',operation),
            ('ident',ident),('fingerprint',fingerprint),('selected_job',job)):
            object.__setattr__(self,key,value)
        object.__setattr__(self,'wire_json',rc.go_json(wire));object.__setattr__(self,'normalized_json',rc.go_json(normalized))


def _original_input(envelope,operation):
    # helper.yml invokes the fixed router; native.yml invokes native_accept
    # directly. Do not infer the argv operation from a mutable input field.
    rc._require(operation in ('claim','native_accept'))
    if operation=='claim':
        rc._keys(envelope['input'],('operation','payload'))
        rc._require(envelope['input']['operation']=='claim' and type(envelope['input']['payload']) is dict)
        return envelope['input']['payload']
    rc._keys(envelope['input'],('plan','claim','mode','round','publication','results'))
    return envelope['input']


def bind(envelope,root,ledger,plan,inputs,ident,fingerprint,*,operation):
    rc._require(rc.go_json(_original_input(envelope,operation))==rc.go_json(inputs) and
        type(ledger) is core.Ledger and not ledger.read_only and not ledger.db.in_transaction and
        ident==core.digest([plan['logical_run'],operation,envelope['context']['operation_key']]) and
        fingerprint==core.digest([plan['fingerprint'],inputs]))
    if operation=='claim':
        port=rc.RuntimeComponentPort.from_engine_envelope(envelope);normalized=_claim_inputs(inputs,ident);job=''
    else:
        port=native_accept_source.NativeAcceptPort.from_original_envelope(envelope);normalized,job=_native_inputs(inputs)
    rc._require(port._caller_end_ns is not None)
    saved=ledger.db.execute('SELECT kind,input,state,result FROM operations WHERE id=?',(ident,)).fetchone()
    rc._require(not saved or (tuple(saved)[:2]==(operation,fingerprint) and saved['state'] in ('uncertain','complete') and
        (saved['state']!='uncertain' or saved['result']=='')))
    return ActionBinding(root,ledger,port,operation,ident,fingerprint,inputs,normalized,job,_seal=_SEAL)


def _binding(binding,root,ledger,operation):
    rc._require(type(binding) is ActionBinding and binding.root==Path(root) and binding.ledger is ledger and
        binding.operation==operation and not ledger.read_only)
    return binding


def _same_context(binding,context):
    rc._require(context.port._context==binding.port._context and context.port._owner==binding.port._owner and
        context.port._descriptor==binding.port._descriptor and context.port._caller_end_ns==binding.port._caller_end_ns)


def _save(binding,context,output,kind,reference):
    _binding(binding,binding.root,binding.ledger,binding.operation);_same_context(binding,context)
    rc._require(binding.ledger.db.in_transaction)
    row=binding.ledger.db.execute('SELECT kind,input,state,result FROM operations WHERE id=?',(binding.ident,)).fetchone()
    rc._require(row and tuple(row)==(binding.operation,binding.fingerprint,'uncertain',''))
    capsule=rc.strict_json(context.capsule_json)
    proof={'version':1,'kind':_KIND,'inner_kind':kind,'inner_reference':reference,'capsule_key':capsule['key'],
        'wire_inputs_sha256':core.digest(rc.strict_json(binding.wire_json))}
    result={'output':output,'evidence':{'operation':binding.ident,'input':binding.fingerprint,'ordinary':proof}}
    artifact=core.artifact(binding.root,{'operation':binding.ident,'input':binding.fingerprint,'result':result})
    binding.ledger.db.execute("UPDATE operations SET state='complete',result=? WHERE id=?",(artifact,binding.ident))


def commit_claim(binding,context,reference,result):
    _binding(binding,binding.root,binding.ledger,'claim')
    record=core.read_artifact(binding.root,reference);normalized=rc.strict_json(binding.normalized_json)
    rc._require(record['projection']['original_call']['plan']==normalized['plan'] and
        record['projection']['task']==normalized['task'] and record['result']==result)
    _save(binding,context,result,'ordinary-claim-source-v1',reference)


def commit_baseline_claim(binding,context,reference,result):
    _binding(binding,binding.root,binding.ledger,'claim')
    record=core.read_artifact(binding.root,reference);normalized=rc.strict_json(binding.normalized_json)
    rc._require(record['projection']['original_call']['plan']==normalized['plan'] and
        record['projection']['task']==normalized['task'] and record['result']==result and
        record['kind']=='cf-ordinary-baseline-claimed-v1')
    _save(binding,context,result,'ordinary-baseline-claim-v1',reference)


def commit_accept(binding,context,reference,result):
    _binding(binding,binding.root,binding.ledger,'native_accept')
    record=core.read_artifact(binding.root,reference);normalized=rc.strict_json(binding.normalized_json)
    rc._require(record['inputs']==normalized and record['native']['coordinate'].split('/jobs/',1)[1].split('/steps/',1)[0]==binding.selected_job)
    _save(binding,context,_shape(normalized,result),'ordinary-applied-v1',reference)


def commit_baseline_accept(binding,context,reference,result):
    _binding(binding,binding.root,binding.ledger,'native_accept')
    record=core.read_artifact(binding.root,reference);normalized=rc.strict_json(binding.normalized_json)
    rc._require(record['kind']=='cf-ordinary-baseline-applied-native-v1' and record['inputs']==normalized and
        record['native']['coordinate'].split('/jobs/',1)[1].split('/steps/',1)[0]==binding.selected_job=='initial')
    _save(binding,context,_shape(normalized,result),'ordinary-baseline-applied-v1',reference)


def claim(binding,root,provider,ledger,plan,inputs,*,actions_root):
    _binding(binding,root,ledger,'claim')
    rc._require(rc.go_json(inputs)==binding.wire_json)
    capsule=rc.strict_json((Path(actions_root)/'helpers/prfix/ordinary_input_capsule.json').read_bytes())
    # These local values are only arguments to the authenticated source reader.
    # The capsule itself supplies no authority and is rechecked before reserve.
    task=app._task(plan,inputs['task'])
    if 'agent' in task or 'native_control' in task:
        producer=ordinary_claim.claim
    else:
        from . import ordinary_baseline
        producer=ordinary_baseline.claim
    result=producer(binding.port,root,capsule['request'],capsule['controls'],ledger,plan,
        rc.strict_json(binding.normalized_json),provider=provider,_actions_root=actions_root,_action_binding=binding)
    return rc.strict_json(result.record_json)['result']


def accept(binding,root,provider,ledger,plan,inputs,selected,turn_inputs,*,actions_root):
    _binding(binding,root,ledger,'native_accept')
    normalized=rc.strict_json(binding.normalized_json)
    rc._require(rc.go_json(inputs)==binding.wire_json and selected['accept_operation']=='turn_result' and
        turn_inputs=={**normalized,'publication':'','status':'succeeded','error':'','failure_class':'','unsafe_failure_class':'','retried':False})
    task=app._task(plan,app._claim(ledger,normalized['claim'])['task'])
    if 'native_control' in task or 'agent' in task:
        producer=ordinary_applied.accept
    else:
        from . import ordinary_baseline_applied
        producer=ordinary_baseline_applied.accept
    result=producer(binding.port,root,ledger,plan,normalized,provider=provider,
        _actions_root=actions_root,_action_binding=binding)
    return _shape(normalized,rc.strict_json(result.result_json))


def completed(binding,output):
    row=binding.ledger.db.execute('SELECT state,result FROM operations WHERE id=?',(binding.ident,)).fetchone()
    rc._require(row and row['state']=='complete')
    value=core.read_artifact(binding.root,row['result'])
    rc._require(value['operation']==binding.ident and value['input']==binding.fingerprint and value['result']['output']==output)
    result=value['result'];result['evidence']['artifact']=row['result']
    return {'result':result}


@dataclass(frozen=True,init=False)
class _ReadPort:
    _descriptor: dict
    _context: dict
    _owner: dict
    _phase: str
    _operation: str
    _caller_end_ns: int

    def __init__(self,envelope,operation,*,_seal=None):
        rc._require(_seal is _SEAL)
        for key,value in (('_descriptor',envelope['task_state']),('_context',envelope['context']),
            ('_owner',envelope['runtime_owner']),('_phase',envelope['phase']),
            ('_operation',operation),('_caller_end_ns',rc._caller_deadline_end(envelope,required=True))):
            object.__setattr__(self,key,copy.deepcopy(value))


def _read_port(envelope,operation):
    rc._keys(envelope,('protocol','phase','context','runtime_owner','input','task_state','caller_deadline'),('checkpoint',))
    rc._require(envelope['protocol']=='action-v1' and envelope['phase'] in ('reconcile','validate_checkpoint'))
    _original_input(envelope,operation)
    rc._caller_deadline_end(envelope,required=True)
    context=envelope['context'];expected=('action','action') if operation=='claim' else ('accept','accepted')
    rc._require((context['job_id'],context['step_id'])==expected);rc._sha(context.get('execution_fingerprint'))
    descriptor=envelope['task_state'];rc._keys(descriptor,('socket','token'),('group',))
    rc._require(descriptor['socket']=='/engine-task-state/rpc.sock' and type(descriptor['token']) is str and
        re.fullmatch('[0-9a-f]{64}',descriptor['token']))
    if 'group' in descriptor:rc._text(descriptor['group'])
    return _ReadPort(envelope,operation,_seal=_SEAL)


def _current(value,port):
    workflow=value.get('original_action',{}).get('workflow');retained_source._path(workflow)
    suffix='workflows/helper.yml' if port._operation=='claim' else 'workflows/native.yml'
    rc._require(workflow==suffix or workflow.endswith('/'+suffix))
    normalized=copy.deepcopy(value);normalized['original_action']['workflow']='workflows/helper.yml'
    rc._current(normalized,port._context,port._owner,port._phase)
    return workflow[:-len(suffix)]


@dataclass(frozen=True)
class _Source:
    before_json: bytes
    association_json: bytes
    capsule_json: bytes
    files: tuple
    mounted: tuple
    port: object
    actions_root: Path
    deadline: float

    def finish(self):
        rc._require(rc.time.monotonic()<self.deadline)
        value=rc._rpc(self.port._descriptor,{'operation':'get_current_run'},self.deadline)
        _current(value,self.port)
        rc._require(rc.go_json(value)==self.before_json and
            native_controls._files(self.actions_root)=={p:(m,b) for p,m,b in self.mounted} and rc.time.monotonic()<self.deadline)


def _source(port,plan,actions_root):
    end=rc._read_deadline(port._caller_end_ns,2.0,required=True)
    before=rc._rpc(port._descriptor,{'operation':'get_current_run'},end);prefix=_current(before,port)
    rc._require(plan['execution_fingerprint']==port._context['execution_fingerprint'])
    proof=rc._rpc(port._descriptor,{'operation':'get_current_source_closure_v1'},end)
    rc._keys(proof,('version','kind','execution_authority','current_run','capture_identity','source_manifest','helper_capture','sources'))
    rc._require(type(proof['version']) is int and proof['version']==1 and proof['kind']=='helper-source-closure-v1' and
        proof['execution_authority']=='none' and rc.go_json(proof['current_run'])==rc.go_json(before))
    rc._sha(proof['capture_identity']);mounted=native_controls._files(actions_root)
    files,association=retained_source._decode_inventory(proof,before,mounted,ordinary_inputs.PATH,prefix)
    base,capsule=ordinary_inputs.validate(files)
    rc._require(capsule['provenance']=={k:before['provenance'][k] for k in ordinary_inputs._PROVENANCE})
    if port._operation=='native_accept':
        native=native_controls._json(base['workflows/native.yml'][1]);job=native['jobs']['accept']
        rc._require(len(job['steps'])==1 and job['steps'][0]['id']=='accepted' and
            job['steps'][0]['use-definition']=='retained-helper' and job['steps'][0]['with']['operation']=='native_accept' and
            native['step-definitions']['retained-helper']['step']['protocol']=='action-v1' and
            native['step-definitions']['retained-helper']['step']['caller-deadline']=='original-context-v1' and
            native['step-definitions']['retained-helper']['step']['argv']==
                ['python3','-B','/actions/helpers/action.py','${{ parameters.operation }}'] and
            native['step-definitions']['retained-helper']['step']['input']=='${{ parameters.payload }}')
    context=_Source(rc.go_json(before),rc.go_json(association),rc.go_json(capsule),
        tuple((p,m,b) for p,(m,b) in sorted(base.items())),tuple((p,m,b) for p,(m,b) in sorted(mounted.items())),
        port,Path(actions_root),end)
    context.finish();return context


def _old_source(record,context,claim):
    capsule=rc.strict_json(context.capsule_json);association=rc.strict_json(context.association_json)
    receipt={k:capsule[k] for k in ('key','input_identity','base_manifest','prepared_digest','request_reference','provenance')}
    rc._require(record['ordinary_inputs']==receipt)
    source=record['source']['authenticated_source'] if claim else record['source']
    rc._require(source==association)
    old=copy.deepcopy(record['inspection']['current_run'] if claim else record['native']['current_run'])
    new=rc.strict_json(context.before_json)
    old_owner=old.pop('runtime_owner');new_owner=new.pop('runtime_owner')
    old.pop('phase');new.pop('phase')
    rc._require(old==new and old_owner['run_id']==new_owner['run_id'] and
        type(old_owner['generation']) is int and 1<=old_owner['generation']<=new_owner['generation'])
    return receipt


def replay(port,root,ledger,plan,inputs,ident,fingerprint,*,_actions_root=Path('/actions')):
    """Read an existing atomic original action/inner receipt; never repair it."""
    rc._require(not ledger.db.in_transaction and type(port) in (rc.RuntimeComponentPort,native_accept_source.NativeAcceptPort,_ReadPort))
    operation=port._operation
    rc._require(operation in ('claim','native_accept') and ident==core.digest([plan['logical_run'],operation,port._context['operation_key']]) and
        fingerprint==core.digest([plan['fingerprint'],inputs]))
    normalized=_claim_inputs(inputs,ident) if operation=='claim' else _native_inputs(inputs)[0]
    context=_source(port,plan,_actions_root)
    row=ledger.db.execute('SELECT kind,input,state,result FROM operations WHERE id=?',(ident,)).fetchone()
    rc._require(row and tuple(row)[:3]==(operation,fingerprint,'complete'))
    artifact=core.read_artifact(root,row['result']);rc._keys(artifact,('operation','input','result'))
    rc._require(artifact['operation']==ident and artifact['input']==fingerprint)
    result=artifact['result'];rc._keys(result,('output','evidence'))
    evidence=result['evidence'];rc._keys(evidence,('operation','input','ordinary'))
    proof=evidence['ordinary'];rc._keys(proof,('version','kind','inner_kind','inner_reference','capsule_key','wire_inputs_sha256'))
    rc._require(type(proof['version']) is int and proof['version']==1 and proof['kind']==_KIND and
        proof['capsule_key']==rc.strict_json(context.capsule_json)['key'] and proof['wire_inputs_sha256']==core.digest(inputs) and
        evidence['operation']==ident and evidence['input']==fingerprint)
    inner=core.read_artifact(root,proof['inner_reference'])
    if operation=='claim' and proof['inner_kind']=='ordinary-baseline-claim-v1':
        from . import ordinary_baseline
        ordinary_baseline.retained(inner,context,root,ledger,plan,normalized,ident,proof['inner_reference'],result['output'])
    elif operation=='claim':
        rc._require(proof['inner_kind']=='ordinary-claim-source-v1' and inner['kind']=='cf-ordinary-claimed-delivery-v1' and
            inner['execution_authority']=='none' and inner['result']==result['output'] and
            inner['projection']['original_call']['plan']==inputs['plan'] and inner['projection']['task']==inputs['task'])
        original=ledger.db.execute('SELECT kind,input,state,result FROM operations WHERE id=?',('ordinary_claim_'+ident,)).fetchone()
        rc._require(original and tuple(original)==('ordinary-claim-source-v1',inner['input_identity'],'complete',proof['inner_reference']))
        claim=app._active(app._claim(ledger,inner['result']['claim']));assignment=core.read_artifact(root,claim['assignment'])
        rc._require(assignment==inner['projection']['original_call']['task_input'] and assignment['task']==app._task(plan,inputs['task']) and
            claim['task']==inputs['task'] and inner['projection']['original_call']['turns']==inputs['turns'])
        _old_source(inner,context,True)
    elif proof['inner_kind']=='ordinary-baseline-applied-v1':
        from . import ordinary_baseline_applied
        ordinary_baseline_applied.replay(inner,context,root,ledger,plan,normalized,proof['inner_reference'],port,result['output'])
    else:
        rc._require(proof['inner_kind']=='ordinary-applied-v1' and inner['kind']=='cf-ordinary-applied-native-v1' and
            inner['execution_authority']=='none' and inner['inputs']==normalized and _shape(normalized,inner['result'])==result['output'] and
            inner['accept_operation_key']==port._context['operation_key'])
        original=ledger.db.execute('SELECT kind,state,result FROM operations WHERE id=?',('ordinary_applied_'+core.digest([inputs['claim'],0]),)).fetchone()
        rc._require(original and tuple(original)==('ordinary-applied-v1','complete',proof['inner_reference']))
        claim=app._active(app._claim(ledger,inputs['claim']));assignment=core.read_artifact(root,claim['assignment'])
        rc._require(inner['claim_row']==claim)
        ordinary_applied._retained_result(root,ledger,claim,assignment,normalized,inner['result'])
        _old_source(inner,context,False)
        actual=rc._rpc(port._descriptor,{'operation':'get_current_native_dependency_v2'},context.deadline)
        rc._require(rc.go_json(actual['current_run'])==context.before_json)
        actual=copy.deepcopy(actual);historical=copy.deepcopy(inner['native'])
        actual.pop('current_run');historical.pop('current_run');rc._require(actual==historical)
    context.finish();result['evidence']['artifact']=row['result']
    return result


def recover(envelope,root,ledger,plan,inputs,ident,fingerprint,*,operation,checkpoint=None,_actions_root=Path('/actions')):
    """Only fixed original read phases; no SQLite transaction or implicit repair."""
    phase=envelope.get('phase')
    try:
        rc._require(type(ledger) is core.Ledger and ledger.read_only and not ledger.db.in_transaction and
            rc.go_json(_original_input(envelope,operation))==rc.go_json(inputs))
        port=_read_port(envelope,operation)
        row=ledger.db.execute('SELECT kind,input,state,result FROM operations WHERE id=?',(ident,)).fetchone()
        if row and row['state']=='complete':
            result=replay(port,root,ledger,plan,inputs,ident,fingerprint,_actions_root=_actions_root)
            return {'valid':result==checkpoint} if phase=='validate_checkpoint' else {'outcome':'completed','proof':{'ordinary_action':ident},'result':result}
        context=_source(port,plan,_actions_root)
        rc._require(ident==core.digest([plan['logical_run'],operation,port._context['operation_key']]) and
            fingerprint==core.digest([plan['fingerprint'],inputs]) and
            (not row or tuple(row)==(operation,fingerprint,'uncertain','')))
        writer_proof={}
        if operation=='claim':
            normalized=_claim_inputs(inputs,ident)
            rc._require(not ledger.db.execute('SELECT 1 FROM claims WHERE task=?',(normalized['task'],)).fetchone() and
                not ledger.db.execute('SELECT 1 FROM operations WHERE id IN (?,?)',('ordinary_claim_'+ident,'ordinary_baseline_'+ident)).fetchone())
            from . import ordinary_fixer
            if ordinary_fixer.selected(app._task(plan,normalized['task'])):
                writer_proof=ordinary_fixer.recover_claim(context,root,ledger,plan,normalized)
        else:
            normalized,_=_native_inputs(inputs);claim=app._active(app._claim(ledger,inputs['claim']))
            rc._require(claim['state']=='claimed' and not claim['agent'] and not claim['report'] and
                not ledger.db.execute('SELECT 1 FROM submissions WHERE claim_id=?',(claim['id'],)).fetchone() and
                not ledger.db.execute('SELECT 1 FROM report_rejections WHERE claim_id=?',(claim['id'],)).fetchone() and
                not ledger.db.execute('SELECT 1 FROM operations WHERE id IN (?,?)',
                    ('ordinary_applied_'+core.digest([claim['id'],0]),'ordinary_baseline_applied_'+core.digest([claim['id'],0]))).fetchone())
            from . import ordinary_fixer
            if ordinary_fixer.selected(app._task(plan,claim['task'])):
                writer_proof=ordinary_fixer.recover_accept(context,root,ledger,plan,normalized)
        context.finish()
        if phase=='validate_checkpoint':return {'valid':False}
        return {'outcome':'no_effect','proof':{'original_claim_or_acceptance_absent':ident,
            'historical_reservations':ledger.db.execute('SELECT count(*) FROM reservations').fetchone()[0],**writer_proof}}
    except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,rc.http.client.HTTPException):
        return {'valid':False} if phase=='validate_checkpoint' else {'outcome':'unknown','proof':{'ordinary_action_unresolved':ident}}
