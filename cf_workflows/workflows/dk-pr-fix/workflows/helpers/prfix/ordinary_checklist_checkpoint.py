"""Original first-checklist output/proof in the existing operations ledger.

This finite producer is not activated by action.py yet. Capsule check_prepare
must remain held until checklist native acceptance and matching engine evidence
are qualified. No reservation, worker claim or turn debit happens here.
"""
import copy
import sqlite3
from pathlib import Path

from . import (capture,checklist,core,ordinary_checklist as predecessor_source,
    ordinary_checklist_source as source,ordinary_continuation as continuation,runtime_controls as rc)

_KIND='ordinary-checklist-prepared-v1'
_RECORD='cf-ordinary-checklist-prepared-v1'
_FIELDS=('version','kind','execution_authority','operation','fingerprint','inputs','ordinary_inputs',
    'source','predecessor','native','output')


def _identity(port,ledger,plan):
    rc._require(type(port) is source.CheckPreparePort and type(ledger) is core.Ledger and
        ledger.logical_run==plan['logical_run'])
    inputs=rc.strict_json(port._inputs_json)
    rc._require(inputs['plan']=='artifacts/'+core.digest(plan)+'.json')
    return inputs,core.digest([plan['logical_run'],'check_prepare',port._context['operation_key']]),core.digest([plan['fingerprint'],inputs])


def _rows(ledger,ident,inner,fingerprint):
    outer=ledger.db.execute('SELECT kind,input,state,result FROM operations WHERE id=?',(ident,)).fetchone()
    saved=ledger.db.execute('SELECT kind,input,state,result FROM operations WHERE id=?',(inner,)).fetchone()
    rc._require(not outer or outer['kind']=='check_prepare' and outer['input']==fingerprint and
        outer['state'] in ('uncertain','complete') and (outer['state']!='uncertain' or outer['result']==''))
    return outer,saved


def _result(root,reference):
    value=core.read_artifact(root,reference)
    rc._keys(value,('operation','input','result'));rc._keys(value['result'],('output','evidence'))
    evidence=value['result']['evidence'];rc._keys(evidence,('operation','input','ordinary_checklist'))
    result=copy.deepcopy(value['result']);result['evidence']['artifact']=reference
    return value,result


def _same_native(old,new):
    # A restored physical selected attempt may alias the SAME durable message.
    # The current engine read independently validates that association; message
    # owner, original invocation and all exact digests remain immutable.
    old=copy.deepcopy(old);new=copy.deepcopy(new)
    before=old.pop('current_run');after=new.pop('current_run')
    rc._require(before['phase']=='execute' and after['phase'] in ('execute','reconcile','validate_checkpoint'))
    rc._keys(before['runtime_owner'],('run_id','generation'))
    predecessor_source._scope(before,after)
    for current in (before,after):
        current.pop('phase');current.pop('runtime_owner')
    rc._require(rc.go_json(before)==rc.go_json(after))
    for value in (old,new):
        for row in [value['original'],value['latest'],*value['messages']]:row.pop('selected_attempt_id')
    rc._require(rc.go_json(old)==rc.go_json(new))


def _retained(root,ledger,plan,context,prior,current,ident,fingerprint,inner,outer,saved):
    rc._require(outer and saved and outer['state']=='complete' and saved['state']=='complete' and saved['kind']==_KIND)
    record=core.read_artifact(root,saved['result']);rc._keys(record,_FIELDS)
    inputs=rc.strict_json(context.port._inputs_json)
    rc._require(type(record['version']) is int and record['version']==1 and record['kind']==_RECORD and
        record['execution_authority']=='none' and record['operation']==ident and record['fingerprint']==fingerprint and
        record['inputs']==inputs and saved['input']==core.digest(record) and
        record['predecessor']==rc.strict_json(prior.facts_json) and
        record['source']==rc.strict_json(context.association_json))
    capsule=rc.strict_json(context.capsule_json)
    rc._require(record['ordinary_inputs']=={k:capsule[k] for k in
        ('key','input_identity','base_manifest','prepared_digest','request_reference','provenance')})
    _same_native(record['native'],rc.strict_json(current.evidence_json))
    wrapper,result=_result(root,outer['result'])
    rc._require(wrapper['operation']==ident and wrapper['input']==fingerprint and result['output']==record['output'] and
        result['evidence']['operation']==ident and result['evidence']['input']==fingerprint and
        result['evidence']['ordinary_checklist']=={'version':1,'kind':_RECORD,'reference':saved['result'],
        'capsule_key':capsule['key'],'wire_inputs_sha256':core.digest(inputs)})
    # The fixed formatter's exact original output is checked again. Its
    # governing-input validation is performed by the caller before this read.
    rc._keys(record['output'],('prompt','task_input'))
    return result


def execute(port,root,provider,ledger,plan,*,_actions_root=Path('/actions')):
    """Private pending route: initial round1 only, actual original formatter."""
    try:
        rc._require(type(port) is source.CheckPreparePort and port._phase=='execute' and
            type(ledger) is core.Ledger and not ledger.read_only and not ledger.db.in_transaction)
        context=source.read_for_checkpoint(port,_actions_root=_actions_root)
        with capture._read_deadline(context.deadline),ledger._read_before_end():
            inputs,ident,fingerprint=_identity(port,ledger,plan)
            inner='ordinary_checklist_'+core.digest([inputs['claim'],inputs['round']])
            prior=predecessor_source.local_predecessor(context,root,ledger,plan)
            current=continuation.observe_checkpoint(prior,plan)
            output=checklist.prepare(root,provider,ledger,plan,inputs)
            outer,saved=_rows(ledger,ident,inner,fingerprint)
            if outer and outer['state']=='complete':
                result=_retained(root,ledger,plan,context,prior,current,ident,fingerprint,inner,outer,saved)
                rc._require(result['output']==output);current.recheck_checkpoint(plan)
                return {'result':result}
            rc._require(saved is None)
            # Preserve the original outer uncertain journal on interruption.
            # This does not claim an all-or-nothing helper execution or erase
            # historical artifacts. No prompt is returned before final commit.
            if outer is None:
                with ledger.transaction():
                    prior.recheck_sql(plan)
                    ledger.db.execute('INSERT INTO operations(id,kind,input,state) VALUES(?,?,?,?)',
                        (ident,'check_prepare',fingerprint,'uncertain'))
            capsule=rc.strict_json(context.capsule_json)
            record={'version':1,'kind':_RECORD,'execution_authority':'none','operation':ident,
                'fingerprint':fingerprint,'inputs':inputs,'ordinary_inputs':{k:capsule[k] for k in
                ('key','input_identity','base_manifest','prepared_digest','request_reference','provenance')},
                'source':rc.strict_json(context.association_json),'predecessor':rc.strict_json(prior.facts_json),
                'native':rc.strict_json(current.evidence_json),'output':output}
            reference=core.artifact(root,record)
            result={'output':output,'evidence':{'operation':ident,'input':fingerprint,'ordinary_checklist':{
                'version':1,'kind':_RECORD,'reference':reference,'capsule_key':capsule['key'],
                'wire_inputs_sha256':core.digest(inputs)}}}
            outer_reference=core.artifact(root,{'operation':ident,'input':fingerprint,'result':result})
            with ledger.transaction():
                outer,saved=_rows(ledger,ident,inner,fingerprint)
                rc._require(outer and tuple(outer)==('check_prepare',fingerprint,'uncertain','') and saved is None)
                current.recheck_checkpoint(plan)
                ledger.db.execute('INSERT INTO operations(id,kind,input,state,result) VALUES(?,?,?,?,?)',
                    (inner,_KIND,core.digest(record),'complete',reference))
                ledger.db.execute("UPDATE operations SET state='complete',result=? WHERE id=?",(outer_reference,ident))
                current.recheck_checkpoint(plan)
            return {'result':_result(root,outer_reference)[1]}
    except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('original checklist checkpoint unavailable') from None


def recover(port,root,provider,ledger,plan,*,checkpoint=None,_actions_root=Path('/actions')):
    """Read-only initial checkpoint; missing/partial evidence is UNKNOWN.

    Later-progress historical replay is a D2 requirement, never synthesized
    from this initial-only reader or an absent operations row.
    """
    rc._require(type(port) is source.CheckPreparePort and port._phase in ('reconcile','validate_checkpoint') and
        type(ledger) is core.Ledger and ledger.read_only)
    invalid={'outcome':'unknown','proof':{'ordinary_checklist':'unresolved'}} if port._phase=='reconcile' else {'valid':False}
    try:
        context=source.read_for_checkpoint(port,_actions_root=_actions_root)
        with capture._read_deadline(context.deadline),ledger._read_before_end():
            inputs,ident,fingerprint=_identity(port,ledger,plan)
            inner='ordinary_checklist_'+core.digest([inputs['claim'],inputs['round']])
            prior=predecessor_source.local_predecessor(context,root,ledger,plan)
            current=continuation.observe_checkpoint(prior,plan)
            output=checklist.prepare(root,provider,ledger,plan,inputs)
            outer,saved=_rows(ledger,ident,inner,fingerprint)
            result=_retained(root,ledger,plan,context,prior,current,ident,fingerprint,inner,outer,saved)
            rc._require(result['output']==output);current.recheck_checkpoint(plan)
            if port._phase=='validate_checkpoint':return {'valid':result==checkpoint}
            return {'outcome':'completed','proof':{'artifact':outer['result'],'input':fingerprint},'result':result}
    except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,rc.http.client.HTTPException):
        return invalid
