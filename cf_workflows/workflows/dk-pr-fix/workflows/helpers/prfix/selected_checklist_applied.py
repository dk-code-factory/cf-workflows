"""Fixed current selected checklist acceptance through ORIGINAL app.accept SQL.

Only an exact selected _Intent can enter the existing transaction. The prepared
checkpoint and cumulative selected-session evidence remain observations; neither
is a new allowance, child permit, selection or independent-verification grant.
"""
import copy
import hashlib
from pathlib import Path
import re
import sqlite3

from . import (app,capture,checklist,core,native_accept_source,ordinary_action,
    ordinary_applied,ordinary_checklist_applied,prepare,runtime_controls as rc,
    selected_applied as initial,selected_checklist_checkpoint as checkpoint,
    selected_checklist_history as history,selected_continuation as continuation,
    selected_native_accept_source as source)


def _wire(wire):
    rc._keys(wire,('plan','claim','mode','round','publication','results'))
    rc._require(wire['mode']=='checklist' and type(wire['round'])is int and 1<=wire['round']<=3 and wire['publication']=='')
    rows=wire['results'];rc._require(type(rows)is dict and {'initial','retry','checklist'}<=set(rows) and
        all(k in ('initial','retry','checklist')or re.fullmatch('initial_[0-9a-f]{20}',k)for k in rows))
    for name,row in rows.items():
        rc._keys(row,('status','output'));rc._require(row['status']==('succeeded'if name=='checklist'else'skipped'))
        if name!='checklist':rc._require(row['output']=={})
    output=rows['checklist']['output'];rc._keys(output,('agent','report','status','error','failure_class','unsafe_failure_class'))
    rc._require(output['status']=='succeeded' and all(output[k]==''for k in ('error','failure_class','unsafe_failure_class')))
    raw=rc.go_json(output['report']);report=ordinary_checklist_applied._application_json(raw)
    return {'plan':wire['plan'],'claim':wire['claim'],'agent':output['agent'],'report':report,'round':wire['round']},raw


def _basis(context,root,ledger,plan,inputs):
    connection=ledger.db;initial._target(root,ledger,plan,connection)
    operation='selected_current_checklist_'+core.digest([inputs['claim'],inputs['round']])
    row=ledger.db.execute('SELECT id,kind,input,state,result FROM operations WHERE id=?',(operation,)).fetchone()
    rc._require(row and row['kind']==checkpoint._KIND and row['state']=='complete')
    row=dict(row);prepared=core.read_artifact(root,row['result']);rc._keys(prepared,checkpoint._FIELDS)
    rc._require(type(prepared['version'])is int and prepared['version']==1 and prepared['kind']==checkpoint._RECORD and
        prepared['execution_authority']=='none' and row['input']==core.digest(prepared) and
        row['result']=='artifacts/'+core.digest(prepared)+'.json' and prepared['inputs']=={
        k:inputs[k]for k in ('plan','claim','agent','round')}|{'publication':''})
    capsule=rc.strict_json(context.capsule_json);association=rc.strict_json(context.association_json)
    rc._require(prepared['selected_inputs']==checkpoint._capsule(capsule))
    facts=history._facts_for_report(context,root,ledger,plan,prepared)
    rc._require(facts==prepared['predecessor'])
    old=prepared['source'];history._scope(old['current_run'],association['current_run'])
    rc._require(all(old[k]==association[k]for k in ('kind','execution_authority','capture_identity',
        'source_manifest_id','package_prefix','owner_mapping')))
    before=rc.strict_json(context.before_json);coordinate=old['current_run']['original_action']
    rc._require(coordinate['workflow']==before['original_action']['workflow'] and
        coordinate['run_id']==before['original_action']['run_id'] and
        coordinate['job_id']=='prepare' and coordinate['step_id']=='check')
    prior=prepared['predecessor']['claim'];assignment=core.read_artifact(root,prior['assignment'])
    report=core.read_artifact(root,prior['report'])
    rc._require(prepared['output']==checklist._format(prior,report,inputs['round']))
    outer=ledger.db.execute('SELECT kind,input,state,result FROM operations WHERE id=?',(prepared['operation'],)).fetchone()
    rc._require(outer and tuple(outer)[:3]==('check_prepare',prepared['fingerprint'],'complete') and
        prepared['fingerprint']==core.digest([plan['fingerprint'],prepared['inputs']]))
    wrapper,result=checkpoint._result(root,outer['result'])
    rc._require(wrapper['operation']==prepared['operation'] and wrapper['input']==prepared['fingerprint'] and
        result['output']==prepared['output'] and result['evidence']['operation']==prepared['operation'] and
        result['evidence']['input']==prepared['fingerprint'] and result['evidence']['selected_checklist']=={
        'version':1,'kind':checkpoint._RECORD,'reference':row['result'],'capsule_key':capsule['key'],
        'wire_inputs_sha256':core.digest(prepared['inputs'])})
    rc._require(ledger.db is connection);initial._target(root,ledger,plan,connection)
    return {'prepared_row':row,'prepared':prepared,'facts':facts,'claim':app._claim(ledger,inputs['claim']),
        'assignment':assignment}


def _observe(context,root,ledger,plan,inputs,basis):
    initial._target(root,ledger,plan,ledger.db)
    value=rc._rpc(context.port._descriptor,{'operation':'get_current_selected_native_continuation_v1'},context.deadline)
    continuation._validate_accepted(value,context,basis['prepared'],inputs)
    context.finish()
    rc._require(_basis(context,root,ledger,plan,inputs)==basis)
    return value


def initialize(intent,context,root,ledger,plan,inputs,wire,job,basis,observed,raw,*,seal,action_binding):
    rc._require(seal is initial._SEAL and job=='checklist' and
        type(context)is source.CurrentSelectedNativeAcceptContext and type(observed)is _Observed and
        observed.context is context and observed.basis_json==rc.go_json(basis))
    if action_binding is not None:
        from . import selected_current_action
        selected_current_action.attach(action_binding,context)
    for name,value in (('context',context),('root',Path(root)),('ledger',ledger),('connection',ledger.db),
        ('binding_json',rc.go_json([plan,inputs,wire,job])),('claim_json',rc.go_json(basis['claim'])),
        ('basis_json',rc.go_json(basis)),('native_json',observed.evidence_json),('raw_report',raw),
        ('operation','selected_current_applied_'+core.digest([inputs['claim'],inputs['round']])),
        ('action_binding',action_binding)):
        object.__setattr__(intent,name,value)


class _Observed:
    def __init__(self,context,basis,value,*,_seal=None):
        rc._require(_seal is initial._SEAL)
        self.context=context;self.basis_json=rc.go_json(basis);self.evidence_json=rc.go_json(value)


def observe_intent(intent):
    intent._target();plan,inputs,wire,job=rc.strict_json(intent.binding_json)
    saved=rc.strict_json(intent.basis_json);basis=_basis(intent.context,intent.root,intent.ledger,plan,inputs)
    rc._require(all(basis[k]==saved[k]for k in saved if k!='claim'))
    value=_observe(intent.context,intent.root,intent.ledger,plan,inputs,basis)
    rc._require(rc.go_json(value)==intent.native_json)
    intent._target()


def validate(intent,root,ledger,plan,inputs,claim):
    rc._require(type(intent)is initial._Intent and intent.root==Path(root) and intent.ledger is ledger and
        type(intent.context)is source.CurrentSelectedNativeAcceptContext and
        rc.strict_json(intent.binding_json)[:2]==[plan,inputs] and intent.claim_json==rc.go_json(claim))
    basis=rc.strict_json(intent.basis_json)
    rc._require(basis['facts']['claim']==claim and claim['state']=='incomplete' and claim['agent']==inputs['agent'] and
        inputs['skill_binding']==basis['facts']['task']['supplied_skill']['binding'])
    observe_intent(intent)
    return intent


def before_update(intent):
    rc._require(intent.ledger.db.in_transaction);intent._target()
    rc._require(rc.go_json(app._claim(intent.ledger,rc.strict_json(intent.claim_json)['id']))==intent.claim_json and
        not intent.ledger.db.execute('SELECT 1 FROM operations WHERE id=?',(intent.operation,)).fetchone())
    observe_intent(intent)
    rc._require(rc.go_json(app._claim(intent.ledger,rc.strict_json(intent.claim_json)['id']))==intent.claim_json)


def commit(intent,result,reference):
    rc._require(intent.ledger.db.in_transaction);intent._target()
    plan,inputs,wire,job=rc.strict_json(intent.binding_json);basis=rc.strict_json(intent.basis_json)
    old=rc.strict_json(intent.claim_json);claim=app._claim(intent.ledger,old['id'])
    rc._require(all(claim[k]==old[k]for k in ('id','task','fingerprint','assignment','agent')) and claim['report']==reference)
    history.report_result(intent.root,intent.ledger,claim,basis['assignment'],inputs,result)
    facts=basis['facts']
    record={'version':1,'kind':initial._RECORD,'execution_authority':'none',
        'claim_record':facts['claim_operation']['result'],'claim_operation':facts['claim_operation'],
        'original_claim':old,'claim_row':claim,'inputs':inputs,'wire':wire,
        'report_sha256':hashlib.sha256(intent.raw_report).hexdigest(),
        'source':rc.strict_json(intent.context.association_json),'native':rc.strict_json(intent.native_json),
        'result':result,'report_reference':reference}
    artifact=core.artifact(intent.root,record)
    identity=core.digest({k:record[k]for k in ('claim_record','inputs','wire','report_sha256')})
    rc._require(not intent.ledger.db.execute('SELECT 1 FROM operations WHERE id=?',(intent.operation,)).fetchone())
    intent.ledger.db.execute('INSERT INTO operations(id,kind,input,state,result) VALUES(?,?,?,?,?)',
        (intent.operation,initial._KIND,identity,'complete',artifact))
    if intent.action_binding is not None:
        from . import selected_current_action
        selected_current_action.commit_accept(intent.action_binding,intent.context,artifact,result)
    observe_intent(intent);intent._target()
    rc._require(app._claim(intent.ledger,old['id'])==claim)
    history.report_result(intent.root,intent.ledger,claim,basis['assignment'],inputs,result)
    row=intent.ledger.db.execute('SELECT kind,input,state,result FROM operations WHERE id=?',(intent.operation,)).fetchone()
    rc._require(row and tuple(row)==(initial._KIND,identity,'complete',artifact))
    if intent.action_binding is not None:selected_current_action.final(intent.action_binding)
    intent._target()


def _normalize(context,root,ledger,plan,wire):
    inputs,raw=_wire(wire);basis=_basis(context,root,ledger,plan,inputs)
    task=app._task(plan,basis['claim']['task']);rc._require(task['kind']=='review' and task['writes']is False and
        set(wire['results'])==set(basis['facts']['history'][0]['record']['wire']['results']))
    inputs['skill_binding']=task['supplied_skill']['binding']
    return inputs,raw,basis


def _historical(context,root,ledger,plan,wire):
    inputs,raw,basis=_normalize(context,root,ledger,plan,wire);connection=ledger.db
    operation='selected_current_applied_'+core.digest([inputs['claim'],inputs['round']])
    row,record=history._saved(root,ledger,inputs['claim'],inputs['round'])
    facts=basis['facts']
    rc._require(record['claim_record']==facts['claim_operation']['result'] and record['claim_operation']==facts['claim_operation'] and
        record['original_claim']==facts['claim'] and record['claim_row']==basis['claim'] and
        record['wire']==wire and record['inputs']==inputs and record['report_sha256']==hashlib.sha256(raw).hexdigest())
    old=copy.deepcopy(record['source']);new=rc.strict_json(context.association_json)
    history._scope(old['current_run'],new['current_run'])
    old['current_run']['runtime_owner']=new['current_run']['runtime_owner'];old['current_run']['phase']=new['current_run']['phase']
    rc._require(old==new)
    history.report_result(root,ledger,basis['claim'],basis['assignment'],inputs,record['result'])
    value=_observe(context,root,ledger,plan,inputs,basis)
    old_native=copy.deepcopy(record['native']);fresh=copy.deepcopy(value)
    checkpoint._same_native(old_native,fresh)
    actual=ledger.db.execute('SELECT id,kind,input,state,result FROM operations WHERE id=?',(operation,)).fetchone()
    rc._require(actual and dict(actual)==row and core.read_artifact(root,actual['result'])==record)
    rc._require(_basis(context,root,ledger,plan,inputs)==basis)
    history.report_result(root,ledger,basis['claim'],basis['assignment'],inputs,record['result'])
    initial._target(root,ledger,plan,connection)
    return initial.SelectedAppliedResult(record,True,_seal=initial._SEAL)


def accept(envelope,root,ledger,plan,*,provider,_actions_root=Path('/actions'),_action_binding=None):
    try:
        rc._require(type(ledger)is core.Ledger and not ledger.read_only and not ledger.db.in_transaction and
            type(provider)is capture.GitHub)
        connection=ledger.db;initial._target(root,ledger,plan,connection)
        port=native_accept_source.NativeAcceptPort.from_original_envelope(envelope)
        wire=ordinary_checklist_applied._application_json(rc.go_json(envelope['input']))
        context=source.read(port,_actions_root=_actions_root)
        with capture._read_deadline(context.deadline),ledger._read_before_end():
            inputs,raw,basis=_normalize(context,root,ledger,plan,wire)
            operation='selected_current_applied_'+core.digest([inputs['claim'],inputs['round']])
            if ledger.db.execute('SELECT 1 FROM operations WHERE id=?',(operation,)).fetchone():
                return _historical(context,root,ledger,plan,wire)
            rc._require(basis['claim']==basis['facts']['claim'])
            facts=basis['facts'];initial_record=facts['claim_record']
            original,files,contract,selected,task,request,controls,definitions=initial._selection(
                context,root,ledger,plan,inputs,facts['history'][0]['record']['wire'],
                initial_record['projection']['component']['job'])
            compiled=prepare.prepare(root,request,controls,port._context['execution_fingerprint'],provider,definitions=definitions)
            rc._require(compiled['plan']==wire['plan'])
            rc._require(checklist.prepare(root,provider,ledger,plan,basis['prepared']['inputs'])==basis['prepared']['output'])
            value=_observe(context,root,ledger,plan,inputs,basis)
            observed=_Observed(context,basis,value,_seal=initial._SEAL)
            intent=initial._Intent(context,root,ledger,plan,inputs,wire,'checklist',basis,observed,raw,
                _seal=initial._SEAL,_action_binding=_action_binding)
            result=app.accept(root,provider,ledger,plan,inputs,_ordinary_applied=intent)
            observe_intent(intent)
            actual=_historical(context,root,ledger,plan,wire)
            rc._require(rc.strict_json(actual.result_json)==result)
            return initial.SelectedAppliedResult(rc.strict_json(actual.record_json),False,_seal=initial._SEAL)
    except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('current selected checklist acceptance unavailable')from None


def historical(context,root,ledger,plan,wire):
    return _historical(context,root,ledger,plan,wire)


def action_bind(envelope,root,ledger,plan,inputs,ident,fingerprint):
    rc._require(rc.go_json(envelope['input'])==rc.go_json(inputs) and type(ledger)is core.Ledger and
        not ledger.read_only and not ledger.db.in_transaction and
        ident==core.digest([plan['logical_run'],'native_accept',envelope['context']['operation_key']]) and
        fingerprint==core.digest([plan['fingerprint'],inputs]))
    port=native_accept_source.NativeAcceptPort.from_original_envelope(envelope)
    normalized,_=_wire(inputs)
    row=ledger.db.execute('SELECT kind,input,state,result FROM operations WHERE id=?',(ident,)).fetchone()
    rc._require(not row or tuple(row)[:2]==('native_accept',fingerprint) and row['state']in ('uncertain','complete') and
        (row['state']!='uncertain'or row['result']==''))
    return ordinary_action.ActionBinding(root,ledger,port,'native_accept',ident,fingerprint,inputs,normalized,'checklist',
        _seal=ordinary_action._SEAL)


def action_commit(binding,context,reference,result):
    from . import selected_current_action as action
    b=action._target(binding);inputs=rc.strict_json(b.normalized_json)
    record=core.read_artifact(b.root,reference);claim=app._claim(b.ledger,inputs['claim'])
    task=app._task(core.read_artifact(b.root,inputs['plan']),claim['task'])
    rc._require(b.operation=='native_accept' and b.selected_job=='checklist' and
        record['kind']==initial._RECORD and record['inputs']==inputs|{'skill_binding':task['supplied_skill']['binding']} and
        record['result']==result and record['native']['continuation']['latest']['structured_sha256']==
        hashlib.sha256(rc.go_json(inputs['report'])).hexdigest())
    action._save(binding,context,ordinary_action._shape(inputs,result),initial._KIND,reference)


def action_final(binding):
    from . import selected_current_action as action
    b=action._target(binding);inputs=rc.strict_json(b.normalized_json)
    row=b.ledger.db.execute('SELECT kind,input,state,result FROM operations WHERE id=?',(b.ident,)).fetchone()
    rc._require(row and tuple(row)[:3]==('native_accept',b.fingerprint,'complete'))
    wrapper=core.read_artifact(b.root,row['result']);rc._keys(wrapper,('operation','input','result'))
    result=wrapper['result'];rc._keys(result,('output','evidence'));e=result['evidence'];rc._keys(e,('operation','input','selected'))
    proof=e['selected'];rc._keys(proof,('version','kind','inner_kind','inner_reference','capsule_key','wire_inputs_sha256'))
    rc._require(wrapper['operation']==e['operation']==b.ident and wrapper['input']==e['input']==b.fingerprint and
        type(proof['version'])is int and proof['version']==1 and proof['kind']==action._KIND and
        proof['inner_kind']==initial._KIND and proof['capsule_key']==rc.strict_json(binding.context.capsule_json)['key'] and
        proof['wire_inputs_sha256']==core.digest(rc.strict_json(b.wire_json)))
    inner,record=history._saved(b.root,b.ledger,inputs['claim'],inputs['round'])
    rc._require(proof['inner_reference']==inner['result'] and result['output']==ordinary_action._shape(inputs,record['result']) and
        binding.sql_json is not None and binding.sql_json==rc.go_json(action._sql_rows(binding)))
    action._target(binding)
    return row,wrapper


def action_replay(envelope,root,ledger,plan,inputs,ident,fingerprint,*,actions_root):
    from . import selected_current_action as action
    rc._require(type(ledger)is core.Ledger and not ledger.db.in_transaction and
        inputs==envelope['input'] and ident==core.digest([plan['logical_run'],'native_accept',envelope['context']['operation_key']]) and
        fingerprint==core.digest([plan['fingerprint'],inputs]))
    connection=ledger.db;initial._target(root,ledger,plan,connection)
    normalized,_=_wire(inputs)
    port=native_accept_source.NativeAcceptPort.from_original_envelope(envelope)if envelope['phase']=='execute'else native_accept_source.NativeAcceptPort.from_original_replay_envelope(envelope)
    context=source.read(port,_actions_root=actions_root)if envelope['phase']=='execute'else source.read_replay(port,_actions_root=actions_root)
    with capture._read_deadline(context.deadline),ledger._read_before_end():
        outer=ledger.db.execute('SELECT kind,input,state,result FROM operations WHERE id=?',(ident,)).fetchone()
        rc._require(outer and tuple(outer)[:3]==('native_accept',fingerprint,'complete'))
        wrapper=core.read_artifact(root,outer['result']);result=wrapper['result'];proof=result['evidence']['selected']
        snapshot={'claim':app._claim(ledger,inputs['claim']),
            'claims':[dict(row)for row in ledger.db.execute('SELECT * FROM claims WHERE task=? ORDER BY id',
            (app._claim(ledger,inputs['claim'])['task'],))]}
        actual=_historical(context,root,ledger,plan,inputs);record=rc.strict_json(actual.record_json)
        rc._keys(wrapper,('operation','input','result'));rc._keys(result,('output','evidence'))
        rc._keys(result['evidence'],('operation','input','selected'))
        rc._keys(proof,('version','kind','inner_kind','inner_reference','capsule_key','wire_inputs_sha256'))
        rc._require(wrapper['operation']==result['evidence']['operation']==ident and
            wrapper['input']==result['evidence']['input']==fingerprint and type(proof['version'])is int and proof['version']==1 and
            proof['kind']==action._KIND and proof['inner_kind']==initial._KIND and
            proof['inner_reference']=='artifacts/'+core.digest(record)+'.json' and
            proof['capsule_key']==rc.strict_json(context.capsule_json)['key'] and proof['wire_inputs_sha256']==core.digest(inputs) and
            result['output']==ordinary_action._shape(normalized,record['result']))
        final=ledger.db.execute('SELECT kind,input,state,result FROM operations WHERE id=?',(ident,)).fetchone()
        rc._require(final and tuple(final)==tuple(outer) and core.read_artifact(root,final['result'])==wrapper and
            app._claim(ledger,inputs['claim'])==snapshot['claim'] and snapshot['claims']==[snapshot['claim']])
        initial._target(root,ledger,plan,connection)
        result['evidence']['artifact']=outer['result'];return result


def action_accept(binding,root,provider,ledger,plan,inputs,selected,turn_inputs,*,actions_root):
    from . import selected_current_action as action
    b=action._target(binding);normalized=rc.strict_json(b.normalized_json)
    rc._require(b.selected_job=='checklist' and b.root==Path(root) and b.ledger is ledger and
        b.operation=='native_accept' and rc.go_json(inputs)==b.wire_json and selected['accept_operation']=='accept' and
        turn_inputs==normalized|{'publication':'','status':'succeeded','error':'','failure_class':'',
            'unsafe_failure_class':'','retried':False})
    actual=accept(rc.strict_json(binding.envelope_json),root,ledger,plan,provider=provider,
        _actions_root=actions_root,_action_binding=binding)
    return ordinary_action._shape(normalized,rc.strict_json(actual.result_json))
