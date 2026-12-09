"""Selected checklist output/proof in the ORIGINAL operations ledger.

The current capsule route requires the matching typed selected engine evidence. No reservation, worker claim or turn debit happens here.
"""
import copy
import sqlite3
from pathlib import Path

from . import (capture,checklist,core,selected_checklist_history as predecessor_source,
    selected_checklist_source as source,selected_continuation as continuation,runtime_controls as rc)

_KIND='selected-current-checklist-prepared-v1'
_RECORD='cf-selected-current-checklist-prepared-v1'
_FIELDS=('version','kind','execution_authority','operation','fingerprint','inputs','selected_inputs',
    'source','predecessor','native','output')


def _identity(port,ledger,plan):
    rc._require(type(port) is source.native.CheckPreparePort and type(ledger) is core.Ledger and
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
    evidence=value['result']['evidence'];rc._keys(evidence,('operation','input','selected_checklist'))
    result=copy.deepcopy(value['result']);result['evidence']['artifact']=reference
    return value,result


def _same_native(old,new):
    from . import ordinary_checklist_checkpoint
    ordinary_checklist_checkpoint._same_native(old['continuation'],new['continuation'])
    rc._require(all(old[k]==new[k]for k in ('version','kind','execution_authority','capture_identity','skill','children','native_policy','uncertainty')))
    prior,current=old['evidence'],new['evidence']
    rc._require(all(prior[k]==current[k]for k in ('basis','message_id','session_fingerprint','invocation_complete','complete')) and
        all(any(rc.go_json(row)==rc.go_json(other)for other in current['observations'])for row in prior['observations']))


def _capsule(capsule):
    return {'key':capsule['key'],'input_key':capsule['input_key'],
        'original_key':capsule['original']['key'],'prepared_digest':capsule['original']['prepared_digest']}


def _same_source(old,new):
    old=copy.deepcopy(old);new=copy.deepcopy(new)
    before,after=old['current_run'],new['current_run']
    predecessor_source._scope(before,after)
    before['runtime_owner']=after['runtime_owner'];before['phase']=after['phase']
    rc._require(old==new)


def _retained(root,ledger,plan,context,prior,current,ident,fingerprint,inner,outer,saved):
    rc._require(outer and saved and outer['state']=='complete' and saved['state']=='complete' and saved['kind']==_KIND)
    record=core.read_artifact(root,saved['result']);rc._keys(record,_FIELDS)
    inputs=rc.strict_json(context.port._inputs_json)
    rc._require(type(record['version']) is int and record['version']==1 and record['kind']==_RECORD and
        record['execution_authority']=='none' and record['operation']==ident and record['fingerprint']==fingerprint and
        record['inputs']==inputs and saved['input']==core.digest(record) and
        saved['result']=='artifacts/'+core.digest(record)+'.json' and
        record['predecessor']==rc.strict_json(prior.facts_json))
    _same_source(record['source'],rc.strict_json(context.association_json))
    capsule=rc.strict_json(context.capsule_json)
    rc._require(record['selected_inputs']==_capsule(capsule))
    _same_native(record['native'],rc.strict_json(current.evidence_json))
    wrapper,result=_result(root,outer['result'])
    rc._require(wrapper['operation']==ident and wrapper['input']==fingerprint and result['output']==record['output'] and
        result['evidence']['operation']==ident and result['evidence']['input']==fingerprint and
        result['evidence']['selected_checklist']=={'version':1,'kind':_RECORD,'reference':saved['result'],
        'capsule_key':capsule['key'],'wire_inputs_sha256':core.digest(inputs)})
    # The fixed formatter's exact original output is checked again. Its
    # governing-input validation is performed by the caller before this read.
    rc._keys(record['output'],('prompt','task_input'))
    return result


def _final(root,ledger,plan,context,prior,current,ident,fingerprint,inner,output):
    # Source/RPC calls can observe concurrent changes in autocommit readers.
    # The actual two checkpoint rows are read AFTER the final observation.
    current.recheck(plan)
    outer,saved=_rows(ledger,ident,inner,fingerprint)
    result=_retained(root,ledger,plan,context,prior,current,ident,fingerprint,inner,outer,saved)
    rc._require(result['output']==output)
    prior.recheck_local(plan)
    return result


def execute(port,root,provider,ledger,plan,*,_actions_root=Path('/actions')):
    """Original formatter and atomic selected checkpoint, rounds1..3."""
    try:
        rc._require(type(port) is source.native.CheckPreparePort and port._phase=='execute' and
            type(ledger) is core.Ledger and not ledger.read_only and not ledger.db.in_transaction and
            type(provider)is capture.GitHub)
        context=source.read(port,_actions_root=_actions_root)
        with capture._read_deadline(context.deadline),ledger._read_before_end():
            inputs,ident,fingerprint=_identity(port,ledger,plan)
            inner='selected_current_checklist_'+core.digest([inputs['claim'],inputs['round']])
            prior=predecessor_source.read(context,root,ledger,plan)
            current=continuation.observe(prior,plan)
            output=checklist.prepare(root,provider,ledger,plan,inputs)
            outer,saved=_rows(ledger,ident,inner,fingerprint)
            if outer and outer['state']=='complete':
                return {'result':_final(root,ledger,plan,context,prior,current,ident,fingerprint,inner,output)}
            rc._require(saved is None)
            # Preserve the original outer uncertain journal on interruption.
            # This does not claim an all-or-nothing helper execution or erase
            # historical artifacts. No prompt is returned before final commit.
            if outer is None:
                with ledger.transaction():
                    prior.recheck_local(plan)
                    ledger.db.execute('INSERT INTO operations(id,kind,input,state) VALUES(?,?,?,?)',
                        (ident,'check_prepare',fingerprint,'uncertain'))
            capsule=rc.strict_json(context.capsule_json)
            prior.recheck_local(plan)
            record={'version':1,'kind':_RECORD,'execution_authority':'none','operation':ident,
                'fingerprint':fingerprint,'inputs':inputs,'selected_inputs':_capsule(capsule),
                'source':rc.strict_json(context.association_json),'predecessor':rc.strict_json(prior.facts_json),
                'native':rc.strict_json(current.evidence_json),'output':output}
            reference=core.artifact(root,record)
            result={'output':output,'evidence':{'operation':ident,'input':fingerprint,'selected_checklist':{
                'version':1,'kind':_RECORD,'reference':reference,'capsule_key':capsule['key'],
                'wire_inputs_sha256':core.digest(inputs)}}}
            outer_reference=core.artifact(root,{'operation':ident,'input':fingerprint,'result':result})
            with ledger.transaction():
                outer,saved=_rows(ledger,ident,inner,fingerprint)
                rc._require(outer and tuple(outer)==('check_prepare',fingerprint,'uncertain','') and saved is None)
                current.recheck(plan)
                ledger.db.execute('INSERT INTO operations(id,kind,input,state,result) VALUES(?,?,?,?,?)',
                    (inner,_KIND,core.digest(record),'complete',reference))
                ledger.db.execute("UPDATE operations SET state='complete',result=? WHERE id=?",(outer_reference,ident))
                current.recheck(plan)
                outer,saved=_rows(ledger,ident,inner,fingerprint)
                rc._require(outer and tuple(outer)==('check_prepare',fingerprint,'complete',outer_reference) and
                    saved and tuple(saved)==(_KIND,core.digest(record),'complete',reference))
                prior.recheck_local(plan)
            return {'result':_final(root,ledger,plan,context,prior,current,ident,fingerprint,inner,output)}
    except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('original checklist checkpoint unavailable') from None


def recover(port,root,provider,ledger,plan,*,checkpoint=None,_actions_root=Path('/actions')):
    """Read-only rounds1..3 checkpoint; missing/partial evidence is UNKNOWN.

    Later progress invalidates this prepared prompt; the reader never repairs
    missing operations or grants a new continuation allowance.
    """
    rc._require(type(port) is source.native.CheckPreparePort and port._phase in ('reconcile','validate_checkpoint') and
        type(ledger) is core.Ledger and ledger.read_only)
    invalid={'outcome':'unknown','proof':{'selected_checklist':'unresolved'}} if port._phase=='reconcile' else {'valid':False}
    try:
        context=source.read_replay(port,_actions_root=_actions_root)
        with capture._read_deadline(context.deadline),ledger._read_before_end():
            inputs,ident,fingerprint=_identity(port,ledger,plan)
            inner='selected_current_checklist_'+core.digest([inputs['claim'],inputs['round']])
            prior=predecessor_source.read(context,root,ledger,plan)
            current=continuation.observe(prior,plan)
            output=checklist.prepare(root,provider,ledger,plan,inputs)
            result=_final(root,ledger,plan,context,prior,current,ident,fingerprint,inner,output)
            outer,_=_rows(ledger,ident,inner,fingerprint)
            if port._phase=='validate_checkpoint':return {'valid':result==checkpoint}
            return {'outcome':'completed','proof':{'artifact':outer['result'],'input':fingerprint},'result':result}
    except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,rc.http.client.HTTPException):
        return invalid
