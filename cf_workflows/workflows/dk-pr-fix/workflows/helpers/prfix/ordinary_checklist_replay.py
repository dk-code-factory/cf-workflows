"""Readonly completed round-one checklist acceptance; never repair or dispatch.

Later completed rounds, later preparation and original action routing remain
separate components. Missing evidence is uncertainty, never no-effect proof.
"""
import copy
from pathlib import Path
import sqlite3

from . import (app,capture,core,native_accept_source as source,
    ordinary_checklist as predecessor,ordinary_checklist_applied as applied,
    runtime_controls as rc)


def _identity(port,plan,wire,inputs):
    rc._require(type(port) is source.NativeAcceptPort and port._phase in ('reconcile','validate_checkpoint'))
    return (core.digest([plan['logical_run'],'native_accept',port._context['operation_key']]),
            core.digest([plan['fingerprint'],wire]),'ordinary_checklist_applied_'+core.digest([inputs['claim'],1]))


def _stored(context,root,ledger,plan,wire,inputs,ident,fingerprint,inner):
    rc._require(type(context) is source.NativeAcceptContext and type(ledger) is core.Ledger and
        ledger.read_only and not ledger.db.in_transaction)
    result=_historical_stored(context,root,ledger,plan,wire,inputs,ident,fingerprint,inner)
    before=rc.strict_json(context.before_json);prepared=result[1]
    rc._require(result[0]['source']==rc.strict_json(context.association_json) and
        prepared['native']['current_run']['original_action']['run_id']==before['original_action']['run_id'] and
        prepared['native']['continuation']=={'workflow':before['original_action']['workflow'],
        'run_id':before['original_action']['run_id'],'job_id':'checklist','step_id':'task','iteration':1})
    return result


def _historical_stored(context,root,ledger,plan,wire,inputs,ident,fingerprint,inner):
    # Pure owned SQL/artifact history. No current-worker or helper lease, no
    # transaction, no repair and no fake historical Ledger/physical context.
    rc._require(type(context) in (source.NativeAcceptContext,predecessor.source.CheckPrepareContext) and
        type(ledger) is core.Ledger)
    outer=ledger.db.execute('SELECT id,kind,input,state,result FROM operations WHERE id=?',(ident,)).fetchone()
    saved=ledger.db.execute('SELECT id,kind,input,state,result FROM operations WHERE id=?',(inner,)).fetchone()
    rc._require(outer and saved and tuple(outer)[:4]==(ident,'native_accept',fingerprint,'complete') and
        tuple(saved)[:2]==(inner,applied._KIND) and saved['state']=='complete')
    outer,saved=dict(outer),dict(saved)
    record=core.read_artifact(root,saved['result'])
    rc._keys(record,applied._FIELDS+('result','report_reference','claim_row'))
    base={k:v for k,v in record.items() if k not in ('result','report_reference','claim_row')}
    rc._require(type(record['version']) is int and record['version']==1 and record['kind']=='cf-ordinary-checklist-applied-v1' and
        record['execution_authority']=='none' and record['operation']==ident and record['fingerprint']==fingerprint and
        rc.go_json(record['wire'])==rc.go_json(wire) and rc.go_json(record['inputs'])==rc.go_json(inputs) and
        saved['input']==core.digest(base) and record['ordinary_inputs']==applied._receipt(context))
    association=rc.strict_json(context.association_json);old=record['source']
    rc._keys(old,tuple(association))
    rc._require(old['kind']==association['kind'] and old['execution_authority']=='none' and
        all(old[k]==association[k] for k in ('capture_identity','source_manifest_id','native_plan_identity','package_prefix')))
    rc._sha(old['helper_bundle_id'])
    claim=app._claim(ledger,inputs['claim'])
    rc._require(record['claim_row']==claim and claim['state'] in ('complete','incomplete') and claim['agent']==inputs['agent'] and
        claim['report']==record['report_reference'])
    assignment=core.read_artifact(root,claim['assignment'])
    prior=record['prior_claim']
    rc._require(type(prior) is dict and set(prior)==set(claim) and
        all(prior[k]==claim[k] for k in claim if k not in ('state','coverage','report')))
    # Original immutable D1 and round-zero proof validation, using its retained
    # prior claim. It reads actual existing SQL/artifacts, never a fake Ledger.
    _,_,claim_record,prepared_row,prepared=applied._historical_prepared(context,root,ledger,plan,inputs,prior,assignment)
    rc._require(record['prepared_reference']==prepared_row['result'] and record['prepared_operation']==prepared_row and
        record['claim_record']==prepared['predecessor']['claim_operation']['result'])
    native=record['native']
    rc._keys(native,applied.initial._FIELDS,('provider_model_observation','effort'))
    rc._require(type(native['version']) is int and native['version']==2 and native['kind']=='helper-native-dependency-v2' and
        native['execution_authority']=='none')
    before=native['current_run']
    rc._keys(before,('version','phase','original_action','runtime_owner','root_run_id','native_plan_identity','package','provenance'))
    rc._require(type(before['version']) is int and before['version']==1 and before['phase']=='execute')
    rc._keys(before['original_action'],('workflow','run_id','job_id','step_id','iteration','attempt_id','attempt','generation'))
    rc._keys(before['runtime_owner'],('run_id','generation'))
    predecessor._scope(before,rc.strict_json(context.before_json))
    rc._require(before['original_action']['workflow']==prepared['native']['continuation']['workflow'] and
        before['original_action']['job_id']=='accept' and before['original_action']['step_id']=='accepted')
    rc._integer(before['original_action']['iteration'])
    for key in ('attempt','generation'):rc._integer(before['original_action'][key],1)
    for key in ('run_id','attempt_id'):rc._text(before['original_action'][key],256)
    applied._native_delivery(native,context,prepared,inputs)
    history=ledger.db.execute('SELECT round FROM submissions WHERE claim_id=? UNION ALL SELECT round FROM report_rejections WHERE claim_id=?',
        (claim['id'],claim['id'])).fetchall()
    rc._require(sorted(tuple(row) for row in history)==[(0,),(1,)])
    applied._result_rows(root,ledger,claim,assignment,inputs,record['result'])
    wrapper=core.read_artifact(root,outer['result']);rc._keys(wrapper,('operation','input','result'))
    result=wrapper['result'];rc._keys(result,('output','evidence'))
    rc._keys(result['evidence'],('operation','input','ordinary_checklist_applied'))
    output=copy.deepcopy(record['result']);output.pop('feedback');output['native_report']=inputs['report']
    rc._require(wrapper['operation']==ident and wrapper['input']==fingerprint and result['output']==output and
        result['evidence']=={'operation':ident,'input':fingerprint,'ordinary_checklist_applied':{
            'version':1,'kind':applied._KIND,'reference':saved['result']}})
    retained=copy.deepcopy(result);retained['evidence']['artifact']=outer['result']
    context.recheck_local()
    return record,prepared,retained,outer['result']


def _native(actual,record,context,prepared,inputs):
    applied._native(actual,context,prepared,inputs)
    old,new=copy.deepcopy(record['native']),copy.deepcopy(actual)
    before,after=old.pop('current_run'),new.pop('current_run')
    rc._require(before['phase']=='execute' and after['phase'] in ('reconcile','validate_checkpoint'))
    predecessor._scope(before,after)
    for frame in (before,after):frame.pop('phase');frame.pop('runtime_owner')
    rc._require(rc.go_json(before)==rc.go_json(after))
    for value in (old,new):
        # Only the actual engine may associate a new physical selected alias.
        # Durable message owner/ID/seq/gen/digests remain exact and immutable.
        value.pop('attempt_id');value.pop('selected_attempt_id')
        # Current remaining is independently observed, never reconstructed from
        # message sequence or inferred to equal its historical saved value.
        value['worker'].pop('remaining_turns')
    rc._require(rc.go_json(old)==rc.go_json(new))


def recover(envelope,root,ledger,plan,*,checkpoint=None,_actions_root=Path('/actions')):
    """Original readonly phases only; no acceptance retry or missing-row repair."""
    phase=envelope.get('phase') if type(envelope) is dict else None
    invalid={'valid':False} if phase=='validate_checkpoint' else {'outcome':'unknown','proof':{'ordinary_checklist_applied':'unresolved'}}
    try:
        port=source.NativeAcceptPort.from_original_replay_envelope(envelope)
        wire,inputs=applied._wire(envelope)
        rc._require(type(ledger) is core.Ledger and ledger.read_only and not ledger.db.in_transaction)
        context=source.read_for_checklist_replay(port,_actions_root=_actions_root)
        with capture._read_deadline(context.deadline),ledger._read_before_end():
            ident,fingerprint,inner=_identity(port,plan,wire,inputs)
            record,prepared,result,reference=_stored(context,root,ledger,plan,wire,inputs,ident,fingerprint,inner)
            first=rc._rpc(port._descriptor,{'operation':'get_current_native_dependency_v2'},context.deadline)
            _native(first,record,context,prepared,inputs)
            current=_stored(context,root,ledger,plan,wire,inputs,ident,fingerprint,inner)
            rc._require(rc.go_json(list(current))==rc.go_json([record,prepared,result,reference]))
            final=rc._rpc(port._descriptor,{'operation':'get_current_native_dependency_v2'},context.deadline)
            rc._require(rc.go_json(final)==rc.go_json(first))
            _native(final,record,context,prepared,inputs)
            again=_stored(context,root,ledger,plan,wire,inputs,ident,fingerprint,inner)
            rc._require(rc.go_json(list(again))==rc.go_json(list(current)))
            context.recheck_local()
            if port._phase=='validate_checkpoint':return {'valid':result==checkpoint}
            return {'outcome':'completed','proof':{'artifact':reference,'input':fingerprint},'result':result}
    except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,rc.http.client.HTTPException):
        return invalid
