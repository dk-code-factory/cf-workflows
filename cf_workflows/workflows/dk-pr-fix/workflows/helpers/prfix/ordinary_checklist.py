"""Original checklist predecessor joins, without a worker/dispatch grant.

The current-worker engine projection and D1/D2 checkpoint wiring are separate
mandatory joins. Never release a correction prompt from this structural read.
"""
import sqlite3
import hashlib
from dataclasses import dataclass
from pathlib import Path

from . import (app,capture,core,initial_candidate,native_controls,ordinary_applied as applied,
    ordinary_baseline as baseline,ordinary_baseline_applied as baseline_applied,
    ordinary_checklist_source as source,runtime_controls as rc)

_VALIDATED=object()
_APPLIED_FIELDS=('version','kind','execution_authority','claim_record','claim','round','inputs','native',
    'accept_operation_key','ordinary_inputs','source','result','report_reference','claim_row')


def _scope(value,before):
    rc._require(all(value[k]==before[k] for k in ('root_run_id','native_plan_identity','package','provenance')))
    old,new=value['runtime_owner'],before['runtime_owner']
    rc._require(old['run_id']==new['run_id'] and type(old['generation']) is int and 1<=old['generation']<=new['generation'])


def _source_binding(record,context):
    capsule=rc.strict_json(context.capsule_json)
    receipt={k:capsule[k] for k in ('key','input_identity','base_manifest','prepared_digest','request_reference','provenance')}
    rc._require(record['ordinary_inputs']==receipt)
    association=rc.strict_json(context.association_json)
    old=record['source']['authenticated_source'] if 'inspection' in record else record['source']
    rc._require(all(old[k]==association[k] for k in
        ('capture_identity','source_manifest_id','native_plan_identity','package_prefix')))
    before=rc.strict_json(context.before_json)
    _scope(record['inspection']['current_run'] if 'inspection' in record else record['native']['current_run'],before)


def _claim_record(context,root,ledger,plan,claim,assignment,inputs):
    task=assignment['task'];controlled='native_control' in task or 'agent' in task
    kind='ordinary-claim-source-v1' if controlled else baseline._KIND
    rows=ledger.db.execute("SELECT id,kind,input,state,result FROM operations WHERE kind=? AND state='complete' LIMIT 41",(kind,)).fetchall()
    rc._require(len(rows)<=40)
    records=[(dict(row),core.read_artifact(root,row['result'])) for row in rows]
    matches=[(row,record) for row,record in records if record['result']['claim']==claim['id'] and record['result']['invoke'] is True]
    rc._require(len(matches)==1);row,record=matches[0]
    fields=('version','kind','execution_authority','input_identity','ordinary_inputs','projection','source','inspection','result','applied_evidence')
    rc._keys(record,fields if controlled else fields+('cached_claim',))
    rc._sha(record['input_identity'])
    rc._require(type(record['version']) is int and record['version']==1 and record['execution_authority']=='none' and
        record['kind']==('cf-ordinary-claimed-delivery-v1' if controlled else 'cf-ordinary-baseline-claimed-v1') and
        record['applied_evidence']=='required-before-acceptance' and row['input']==record['input_identity'] and
        (controlled or record['cached_claim'] is None))
    call={'plan':inputs['plan'],'claim':claim['id'],'mode':'initial','definition':task['definition'],'agent':'',
        'prompt':initial_candidate.original_prompt(task),'task_input':assignment,'round':0,'publication':'','turns':plan['turns']}
    original_inputs={'plan':inputs['plan'],'task':task['id'],'turns':plan['turns'],'payload':{}}
    files={p:(m,b) for p,m,b in context.files}
    projection=(native_controls._project_call_manifest(plan,task,assignment,call,original_inputs,native_controls._validate_v2(files))
        if controlled else baseline.project(plan,task,assignment,call,original_inputs,files))
    rc._require(record['projection']==projection and record['result']=={'claim':claim['id'],'invoke':True,'complete':False,
        'definition':projection['delivery_call']['definition'],'prompt':call['prompt'],'task_input':assignment,'report':''})
    _source_binding(record,context)
    return row,record,controlled


@dataclass(frozen=True,init=False)
class InitialPredecessor:
    """Immutable original SQL history only; no current-worker authority."""
    context: source.CheckPrepareContext
    root: Path
    ledger: object
    facts_json: bytes

    def __init__(self,context,root,ledger,facts,*,_seal=None):
        rc._require(_seal is _VALIDATED)
        for key,value in (('context',context),('root',Path(root)),('ledger',ledger),('facts_json',rc.go_json(facts))):
            object.__setattr__(self,key,value)

    def recheck(self,plan):
        # Called again INSIDE the existing D1 checkpoint transaction later;
        # this read itself never creates a transaction, artifact or receipt.
        actual=initial_predecessor(self.context,self.root,self.ledger,plan)
        rc._require(actual.facts_json==self.facts_json)

    def recheck_sql(self,plan):
        """SQL/local source guard only; never a remote owner observation."""
        actual=local_predecessor(self.context,self.root,self.ledger,plan)
        rc._require(actual.facts_json==self.facts_json)


def initial_predecessor(context,root,ledger,plan):
    """Round1's original report/initial applied join; later rounds need D2."""
    try:
        value=_initial_predecessor(context,root,ledger,plan)
        context.finish();return value
    except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('original checklist predecessor unavailable') from None


def local_predecessor(context,root,ledger,plan):
    """Fixed checkpoint SQL/local prerequisite; no owner or prompt grant."""
    try:return _initial_predecessor(context,root,ledger,plan)
    except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('original checklist SQL predecessor unavailable') from None


def _initial_predecessor(context,root,ledger,plan):
    rc._require(type(context) is source.CheckPrepareContext and type(ledger) is core.Ledger)
    with capture._read_deadline(context.deadline),ledger._read_before_end():
        inputs=rc.strict_json(context.port._inputs_json)
        rc._require(inputs['round']==1 and type(inputs['round']) is int and inputs['publication']=='' and
            inputs['plan']=='artifacts/'+core.digest(plan)+'.json' and core.read_artifact(root,inputs['plan'])==plan and
            ledger.logical_run==plan['logical_run'] and plan['execution_fingerprint']==context.port._context['execution_fingerprint'])
        claim=app._active(app._claim(ledger,inputs['claim']));task=app._task(plan,claim['task'])
        rc._require(claim['state']=='incomplete' and claim['agent']==inputs['agent'] and task['writes'] is False and
            task['kind'] in ('review','verification') and 'supplied_skill' not in task)
        baseline_applied._independent(ledger,claim,inputs)
        assignment=core.read_artifact(root,claim['assignment'])
        rc._require(assignment['task']==task and assignment['claim']==claim['id'])
        row,record,controlled=_claim_record(context,root,ledger,plan,claim,assignment,inputs)
        mounted={p.removeprefix('helpers/'):hashlib.sha256(b).hexdigest() for p,m,b in context.mounted if p.startswith('helpers/')}
        files={p:(m,b) for p,m,b in context.files}
        rc._require(plan['helper_manifest']==mounted and plan['definitions']=={role:hashlib.sha256(files['workflows/agents/'+role+'.yaml'][1]).hexdigest()
            for role in ('leaf','reviewer','verifier','fixer','audience')})
        op=('ordinary_applied_' if controlled else 'ordinary_baseline_applied_')+core.digest([claim['id'],0])
        saved=ledger.db.execute('SELECT id,kind,input,state,result FROM operations WHERE id=?',(op,)).fetchone()
        rc._require(saved is not None);saved=dict(saved)
        prior=core.read_artifact(root,saved['result']);rc._keys(prior,_APPLIED_FIELDS)
        expected_kind='ordinary-applied-v1' if controlled else 'ordinary-baseline-applied-v1'
        base={k:v for k,v in prior.items() if k not in ('result','report_reference','claim_row')}
        rc._require(saved['kind']==expected_kind and saved['state']=='complete' and saved['input']==core.digest(base) and
            type(prior['version']) is int and prior['version']==1 and prior['execution_authority']=='none' and
            prior['kind']==('cf-ordinary-applied-native-v1' if controlled else 'cf-ordinary-baseline-applied-native-v1') and
            prior['claim_record']==row['result'] and prior['claim']==claim['id'] and prior['round']==0 and type(prior['round']) is int and
            prior['inputs']['plan']==inputs['plan'] and prior['inputs']['claim']==claim['id'] and prior['inputs']['agent']==inputs['agent'] and
            type(prior['inputs']['round']) is int and prior['inputs']['round']==0 and prior['claim_row']==claim and
            prior['report_reference']==claim['report'])
        rc._keys(prior['inputs'],('plan','claim','agent','round','report'));rc._text(prior['accept_operation_key'])
        _source_binding(prior,context)
        # Historical v2 data is checked structurally against original delivery.
        # It is NOT authenticated current worker evidence: D1 must subsequently
        # compare these exact hashes/identities to the engine's closed read.
        rc._keys(prior['native'],applied._FIELDS,('provider_model_observation','effort'))
        rc._require(type(prior['native']['version']) is int and prior['native']['version']==2 and
            prior['native']['kind']=='helper-native-dependency-v2' and prior['native']['execution_authority']=='none')
        applied._delivery_evidence(prior['native'],context,record,prior['inputs'])
        applied._retained_result(root,ledger,claim,assignment,prior['inputs'],prior['result'])
        history=ledger.db.execute('SELECT round FROM submissions WHERE claim_id=? UNION ALL SELECT round FROM report_rejections WHERE claim_id=? LIMIT 5',
            (claim['id'],claim['id'])).fetchall()
        rc._require([tuple(r) for r in history]==[(0,)])
        context.recheck_local()
        # Keep only immutable references and the existing compact native facts.
        # Full assignment/report documents remain in their original artifacts;
        # combining valid large bodies must not inflate a helper envelope.
        facts={'kind':'cf-ordinary-initial-checklist-predecessor-v1','execution_authority':'none','inputs':inputs,
            'claim':claim,'assignment_reference':claim['assignment'],'claim_operation':row,
            'applied_operation':saved,'initial_native':prior['native'],'prior_report_reference':claim['report'],
            'delivery_call_sha256':core.digest(record['projection']['delivery_call'])}
        return InitialPredecessor(context,root,ledger,facts,_seal=_VALIDATED)
