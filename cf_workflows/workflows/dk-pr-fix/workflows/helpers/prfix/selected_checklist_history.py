"""Exact selected claim/report history before original checklist dispatch.

SQL and captured data only. A fresh typed selected worker observation remains
mandatory before this history can release an original correction prompt.
"""
import copy
from dataclasses import dataclass
from pathlib import Path

from . import (app,capture,core,runtime_controls as rc,selected_applied as applied,
    selected_claim,selected_checklist_source as source)

_SEAL=object()
_FIELDS=('version','kind','execution_authority','claim_record','claim_operation','original_claim',
    'claim_row','inputs','wire','report_sha256','source','native','result','report_reference')


def _saved(root,ledger,claim,round_number):
    operation='selected_current_applied_'+core.digest([claim,round_number])
    row=ledger.db.execute('SELECT id,kind,input,state,result FROM operations WHERE id=?',(operation,)).fetchone()
    rc._require(row is not None and row['kind']==applied._KIND and row['state']=='complete')
    row=dict(row);value=core.read_artifact(root,row['result']);rc._keys(value,_FIELDS)
    rc._require(type(value['version']) is int and value['version']==1 and value['kind']==applied._RECORD and
        value['execution_authority']=='none' and row['result']=='artifacts/'+core.digest(value)+'.json' and
        row['input']==core.digest({k:value[k] for k in ('claim_record','inputs','wire','report_sha256')}) and
        type(value['inputs']['round']) is int and value['inputs']['round']==round_number and
        value['inputs']['claim']==claim and value['claim_row']['id']==claim and
        value['report_reference']==value['claim_row']['report'])
    return row,value


def _scope(old,current):
    rc._require(all(old[k]==current[k]for k in ('root_run_id','native_plan_identity','package','provenance')))
    previous,owner=old['runtime_owner'],current['runtime_owner']
    rc._require(previous['run_id']==owner['run_id'] and type(previous['generation']) is int and
        1<=previous['generation']<=owner['generation'] and old['phase']=='execute')


def report_result(root,ledger,claim,assignment,inputs,retained):
    """Original report row semantics for the three fixed checklist rounds."""
    number=inputs['round'];rc._require(type(number) is int and 0<=number<=3)
    if number==0:
        return applied._report_result(root,ledger,claim,assignment,inputs,retained)
    report=core.read_artifact(root,claim['report'])
    rc._keys(report,('claim','agent','round','report'),('contract_error',))
    original=copy.deepcopy(inputs['report'])
    try:original=app.decode_native_report(original)
    except app.ReportContractError:pass
    rc._require(report['claim']==claim['id'] and report['agent']==inputs['agent'] and
        type(report['round']) is int and report['round']==number and
        rc.go_json(report['report'])==rc.go_json(original))
    rejected=ledger.db.execute('SELECT agent,report,reason FROM report_rejections WHERE claim_id=? AND round=?',
        (claim['id'],number)).fetchone()
    submitted=ledger.db.execute('SELECT agent,report FROM submissions WHERE claim_id=? AND round=?',
        (claim['id'],number)).fetchone()
    feedback={'checklist':assignment['task']['checklist'],'prior_report':claim['report'],
        'original_findings':assignment['findings']}
    settled_optional=(number==3 and assignment['task']['required']is False and claim['state']=='optional_failed')
    if 'contract_error' in report:
        rc._require(rejected and not submitted and tuple(rejected)==(inputs['agent'],
            core.canonical(original).decode(),report['contract_error']) and
            claim['state']=='incomplete' and claim['coverage']=='')
        feedback['contract_error']=report['contract_error'];complete=False
    else:
        rc._require(submitted and not rejected and tuple(submitted)==(inputs['agent'],
            core.canonical(original).decode()) and (claim['state']in ('complete','incomplete')or settled_optional))
        complete=claim['state']=='complete'
        if number==3 and assignment['task']['required']is False:
            rc._require(claim['state']==('complete'if app.verify_report(root,assignment['task'],original)else'optional_failed'))
    accepted=ledger.db.execute('SELECT task,kind,fingerprint,agent,report FROM accepted_reports WHERE reference=?',
        (claim['report'],)).fetchone()
    if complete:
        rc._require(accepted and tuple(accepted)==(claim['task'],assignment['task']['kind'],claim['coverage'],
            inputs['agent'],core.canonical(original).decode()))
    else:rc._require(accepted is None)
    rc._require(retained=={'claim':claim['id'],'complete':complete,'agent':inputs['agent'],
        'settled':complete or settled_optional,'feedback':feedback,'report':claim['report']})


def _facts(context,root,ledger,plan):
    rc._require(type(context) is source.CurrentSelectedCheckPrepareContext and type(ledger) is core.Ledger)
    return _history(context,root,ledger,plan,rc.strict_json(context.port._inputs_json),None)


def _facts_for_report(context,root,ledger,plan,prepared):
    from . import selected_native_accept_source
    rc._require(type(context)is selected_native_accept_source.CurrentSelectedNativeAcceptContext and
        type(ledger)is core.Ledger)
    return _history(context,root,ledger,plan,prepared['inputs'],prepared['predecessor']['claim'])


def _history(context,root,ledger,plan,inputs,prior_claim):
    # `prior_claim` is retained DATA from the original prepared checkpoint,
    # never an admitted claim or a substitute for the actual SQL target.
    connection=ledger.db;selected_claim._ledger_target(root,ledger,plan)
    number=inputs['round']
    rc._require(type(number) is int and 1<=number<=3 and inputs['publication']=='' and
        inputs['plan']=='artifacts/'+core.digest(plan)+'.json' and core.read_artifact(root,inputs['plan'])==plan)
    actual_claim=app._active(app._claim(ledger,inputs['claim']))
    claim=actual_claim if prior_claim is None else prior_claim
    rc._require(all(actual_claim[k]==claim[k]for k in ('id','task','fingerprint','assignment','agent')) and
        (actual_claim['state']in ('incomplete','complete')or
         prior_claim is not None and number==3 and actual_claim['state']=='optional_failed'))
    rc._require(claim['state']=='incomplete' and claim['agent']==inputs['agent'])
    initial_row,initial=_saved(root,ledger,claim['id'],0)
    wire=initial['wire'];normalized,job,raw=applied._wire(wire)
    basis=applied._claim_basis(context,root,ledger,plan,normalized,wire,job,
        _checklist_terminal=prior_claim is not None and number==3)
    task=basis['task'];assignment=basis['assignment']
    rc._require(task.get('supplied_skill') and task['kind']=='review' and task['writes']is False and
        all(basis['claim'][k]==claim[k]for k in ('id','task','fingerprint','assignment','agent')) and
        initial['claim_record']==basis['reference'] and
        initial['claim_operation']==basis['row'] and initial['inputs']==normalized|{
            'skill_binding':task['supplied_skill']['binding']} and initial['report_sha256']==
            applied.hashlib.sha256(raw).hexdigest())
    original_claim=initial['original_claim']
    rc._require(original_claim=={**claim,'state':'claimed','agent':'','report':'','coverage':''})
    current=rc.strict_json(context.before_json);association=rc.strict_json(context.association_json)
    history=[];last_claim=original_claim
    for index in range(number):
        row,value=_saved(root,ledger,claim['id'],index)
        rc._require(value['claim_record']==basis['reference'] and value['claim_operation']==basis['row'] and
            value['original_claim']==last_claim and value['inputs']['plan']==inputs['plan'] and
            value['inputs']['agent']==inputs['agent'] and
            value['inputs']['skill_binding']==task['supplied_skill']['binding'] and
            all(value['claim_row'][k]==claim[k]for k in ('id','task','fingerprint','assignment','agent')) and
            value['claim_row']['state']=='incomplete' and value['result']['complete']is False)
        _scope(value['source']['current_run'],current)
        rc._require(all(value['source'][k]==association[k]for k in
            ('kind','execution_authority','capture_identity','source_manifest_id','package_prefix','owner_mapping')))
        report_result(root,ledger,value['claim_row'],assignment,value['inputs'],value['result'])
        # Every old raw report remains in its original accepted/rejected row;
        # absence/conflict is uncertainty, never permission to rebuild it.
        history.append({'operation':row,'record':value});last_claim=value['claim_row']
    rc._require(last_claim==claim)
    rounds=ledger.db.execute('SELECT round FROM submissions WHERE claim_id=? UNION ALL '
        'SELECT round FROM report_rejections WHERE claim_id=? ORDER BY round',(claim['id'],claim['id'])).fetchall()
    count=number+(1 if prior_claim is not None and actual_claim['report']!=claim['report'] else 0)
    rc._require([tuple(row)for row in rounds]==[(i,)for i in range(count)])
    rc._require(ledger.db is connection and app._claim(ledger,claim['id'])==actual_claim)
    selected_claim._ledger_target(root,ledger,plan);source.mount._live(context.deadline)
    return {'kind':'cf-selected-current-checklist-history-v1','inputs':inputs,'claim':claim,
        'assignment_reference':claim['assignment'],'claim_record':basis['record'],
        'claim_operation':basis['row'],'task':task,'contract':basis['contract'],'history':history}


@dataclass(frozen=True,init=False)
class SelectedPredecessor:
    context: object
    root: Path
    ledger: object
    connection: object
    facts_json: bytes

    def __init__(self,context,root,ledger,facts,*,_seal=None):
        rc._require(_seal is _SEAL)
        for name,value in (('context',context),('root',Path(root)),('ledger',ledger),
            ('connection',ledger.db),('facts_json',rc.go_json(facts))):object.__setattr__(self,name,value)

    def recheck_local(self,plan):
        rc._require(self.ledger.db is self.connection)
        rc._require(rc.go_json(_facts(self.context,self.root,self.ledger,plan))==self.facts_json)

    def recheck(self,plan):
        self.recheck_local(plan);self.context.finish();self.recheck_local(plan)


def read(context,root,ledger,plan):
    rc._require(type(context) is source.CurrentSelectedCheckPrepareContext)
    with capture._read_deadline(context.deadline),ledger._read_before_end():
        facts=_facts(context,root,ledger,plan)
        context.finish()
        rc._require(_facts(context,root,ledger,plan)==facts)
        return SelectedPredecessor(context,root,ledger,facts,_seal=_SEAL)
