"""Finite unchanged baseline initial result join; no selected skill authority."""
import sqlite3
import copy
from dataclasses import dataclass
from pathlib import Path

from . import (app,capture,core,native_accept_source as source,ordinary_applied as applied,
               ordinary_baseline as baseline,ordinary_fixer as fixer,runtime_controls as rc)

_SEAL=object()
_KIND='ordinary-baseline-applied-v1'


@dataclass(frozen=True,init=False)
class _Intent:
    context: source.NativeAcceptContext
    root: Path
    ledger: object
    binding_json: bytes
    original_claim_json: bytes
    base_json: bytes
    operation: str
    action_binding: object
    provider: object
    def __init__(self,context,root,ledger,plan,inputs,claim,base,operation,binding,provider,*,_seal=None):
        rc._require(_seal is _SEAL)
        for key,value in (('context',context),('root',Path(root)),('ledger',ledger),('operation',operation),('action_binding',binding),('provider',provider)):
            object.__setattr__(self,key,value)
        for key,value in (('binding_json',[plan,inputs]),('original_claim_json',claim),('base_json',base)):
            object.__setattr__(self,key,rc.go_json(value))

    def before_update(self):
        rc._require(self.ledger.db.in_transaction and
            rc.go_json(app._claim(self.ledger,rc.strict_json(self.original_claim_json)['id']))==self.original_claim_json)
        _independent(self.ledger,rc.strict_json(self.original_claim_json),rc.strict_json(self.binding_json)[1])
        plan,inputs=rc.strict_json(self.binding_json);claim=rc.strict_json(self.original_claim_json)
        if fixer.selected(app._task(plan,claim['task'])):
            assignment=core.read_artifact(self.root,claim['assignment'])
            claim_record=core.read_artifact(self.root,rc.strict_json(self.base_json)['claim_record'])
            fixer.check(self.context,self.root,self.ledger,plan,assignment,claim_record['writer_original'],
                claim=claim,report=inputs['report'],provider=self.provider)
        self.context.finish()

    def commit(self,result,reference):
        rc._require(self.ledger.db.in_transaction)
        old=rc.strict_json(self.original_claim_json);row=app._claim(self.ledger,old['id'])
        rc._require(row['assignment']==old['assignment'] and row['task']==old['task'] and row['fingerprint']==old['fingerprint'] and
            row['agent']==rc.strict_json(self.binding_json)[1]['agent'] and row['report']==reference and
            row['state'] in ('complete','incomplete','optional_failed'))
        base=rc.strict_json(self.base_json);record={**base,'result':result,'report_reference':reference,'claim_row':row}
        plan,inputs=rc.strict_json(self.binding_json)
        if fixer.selected(app._task(plan,old['task'])):
            assignment=core.read_artifact(self.root,old['assignment'])
            claim_record=core.read_artifact(self.root,base['claim_record'])
            # Recheck at the ORIGINAL commit boundary too: a lease/index loss
            # after report SQL must roll back that SQL and both receipts.
            fixer.check(self.context,self.root,self.ledger,plan,assignment,claim_record['writer_original'],
                claim=old,report=inputs['report'],provider=self.provider)
        artifact=core.artifact(self.root,record)
        rc._require(not self.ledger.db.execute('SELECT 1 FROM operations WHERE id=?',(self.operation,)).fetchone())
        self.ledger.db.execute('INSERT INTO operations(id,kind,input,state,result) VALUES(?,?,?,?,?)',
            (self.operation,_KIND,core.digest(base),'complete',artifact))
        if self.action_binding is not None:
            from . import ordinary_action
            ordinary_action.commit_baseline_accept(self.action_binding,self.context,artifact,result)
        self.context.finish()


def _validate(intent,root,ledger,plan,inputs,claim):
    rc._require(type(intent) is _Intent and intent.root==Path(root) and intent.ledger is ledger and
        intent.binding_json==rc.go_json([plan,inputs]) and intent.original_claim_json==rc.go_json(claim))
    baseline._task(app._task(plan,claim['task']))
    if fixer.selected(app._task(plan,claim['task'])):
        assignment=core.read_artifact(root,claim['assignment'])
        record=core.read_artifact(root,rc.strict_json(intent.base_json)['claim_record'])
        fixer.check(intent.context,root,ledger,plan,assignment,record['writer_original'],claim=claim,
            report=inputs['report'],provider=intent.provider)
    intent.context.finish();return intent


def _independent(ledger,claim,inputs):
    # A baseline reviewer/verifier cannot share the selected or another
    # baseline occurrence's session. Check again in the acceptance transaction.
    rc._require(not ledger.db.execute('SELECT 1 FROM claims WHERE agent=? AND task!=? LIMIT 1',
        (inputs['agent'],claim['task'])).fetchone())


def _claim_record(context,root,ledger,plan,claim,inputs):
    rows=ledger.db.execute("SELECT input,result FROM operations WHERE kind=? AND state='complete' LIMIT 41",(baseline._KIND,)).fetchall()
    rc._require(len(rows)<=40)
    matches=[(r,core.read_artifact(root,r['result'])) for r in rows]
    matches=[(r,v) for r,v in matches if v['result']['claim']==claim['id'] and v['result']['invoke'] is True]
    rc._require(len(matches)==1);row,record=matches[0]
    task=app._task(plan,claim['task']);baseline._task(task)
    assignment=core.read_artifact(root,claim['assignment'])
    baseline._keys(record,task)
    rc._require(type(record['version']) is int and record['version']==1 and record['kind']=='cf-ordinary-baseline-claimed-v1' and
        record['execution_authority']=='none' and record['cached_claim'] is None and
        record['applied_evidence']=='required-before-acceptance' and row['input']==record['input_identity'] and
        assignment['task']==task and assignment['claim']==claim['id'])
    call=record['projection']['original_call'];files={p:(m,b) for p,m,b in context.files}
    original_inputs={'plan':inputs['plan'],'task':task['id'],'turns':plan['turns'],'payload':{}}
    rc._require(record['projection']==baseline.project(plan,task,assignment,call,original_inputs,files) and
        record['result']=={'claim':claim['id'],'invoke':True,'complete':False,'definition':task['definition'],
            'prompt':call['prompt'],'task_input':assignment,'report':''})
    capsule=rc.strict_json(context.capsule_json)
    receipt={k:capsule[k] for k in ('key','input_identity','base_manifest','prepared_digest','request_reference','provenance')}
    rc._require(record['ordinary_inputs']==receipt)
    association=rc.strict_json(context.association_json);old_source=record['source']['authenticated_source']
    rc._require(all(old_source[k]==association[k] for k in
        ('capture_identity','source_manifest_id','native_plan_identity','package_prefix')))
    before=rc.strict_json(context.before_json);old_current=record['inspection']['current_run']
    rc._require(all(old_current[k]==before[k] for k in ('root_run_id','native_plan_identity','package','provenance')))
    import hashlib
    rc._require(plan['helper_manifest']=={p.removeprefix('helpers/'):hashlib.sha256(b).hexdigest()
        for p,m,b in context.mounted if p.startswith('helpers/')})
    return row,record,assignment,receipt,association


def accept(port,root,ledger,plan,inputs,*,provider,_actions_root=Path('/actions'),_timeout=2.0,_action_binding=None):
    """Exact original baseline initial call, report and direct-needs v2 proof."""
    try:
        rc._require(type(port) is source.NativeAcceptPort and type(provider) is capture.GitHub and
            type(ledger) is core.Ledger and not ledger.read_only and not ledger.db.in_transaction)
        owned=rc.strict_json(rc.go_json({'plan':plan,'inputs':inputs}));plan,inputs=owned['plan'],owned['inputs']
        rc._keys(inputs,('plan','claim','agent','report','round'))
        rc._require(type(inputs['round']) is int and inputs['round']==0 and inputs['plan']=='artifacts/'+core.digest(plan)+'.json' and
            core.read_artifact(root,inputs['plan'])==plan and ledger.logical_run==plan['logical_run'] and
            plan['execution_fingerprint']==port._context['execution_fingerprint'])
        if _action_binding is not None:
            from . import ordinary_action
            ordinary_action._binding(_action_binding,root,ledger,'native_accept')
            rc._require(_action_binding.normalized_json==rc.go_json(inputs))
        context=source.read(port,_actions_root=_actions_root,_timeout=_timeout)
        with capture._read_deadline(context.deadline), ledger._read_before_end():
            claim=app._active(app._claim(ledger,inputs['claim']))
            _independent(ledger,claim,inputs)
            row,record,assignment,receipt,association=_claim_record(context,root,ledger,plan,claim,inputs)
            evidence=applied._evidence(rc._rpc(port._descriptor,{'operation':'get_current_native_dependency_v2'},context.deadline),context,record,inputs)
            context.finish()
            operation='ordinary_baseline_applied_'+core.digest([claim['id'],0])
            base={'version':1,'kind':'cf-ordinary-baseline-applied-native-v1','execution_authority':'none',
                'claim_record':row['result'],'claim':claim['id'],'round':0,'inputs':inputs,'native':evidence,
                'accept_operation_key':port._context['operation_key'],'ordinary_inputs':receipt,'source':association}
            saved=ledger.db.execute('SELECT kind,state,result,input FROM operations WHERE id=?',(operation,)).fetchone()
            if saved:
                rc._require(tuple(saved)[:2]==(_KIND,'complete'))
                old=core.read_artifact(root,saved['result']);historical=copy.deepcopy(old['native']);actual=copy.deepcopy(evidence)
                old_owner=historical['current_run'].pop('runtime_owner');new_owner=actual['current_run'].pop('runtime_owner')
                rc._require(old_owner['run_id']==new_owner['run_id'] and old_owner['generation']<=new_owner['generation'] and historical==actual and
                    all(old[k]==base[k] for k in base if k!='native') and old['report_reference']==claim['report'] and
                    claim['agent']==inputs['agent'] and old['claim_row']==claim and saved['input']==core.digest({k:old[k] for k in base}))
                applied._retained_result(root,ledger,claim,assignment,inputs,old['result'])
                if fixer.selected(assignment['task']):
                    fixer.check(context,root,ledger,plan,assignment,record['writer_original'],claim=claim,
                        report=inputs['report'],terminal=True,provider=provider)
                context.finish()
                return applied.AppliedResult(old['result'],old,True,_seal=applied._VALIDATED)
            rc._require(claim['state']=='claimed' and not claim['agent'] and
                not ledger.db.execute('SELECT 1 FROM submissions WHERE claim_id=?',(claim['id'],)).fetchone() and
                not ledger.db.execute('SELECT 1 FROM report_rejections WHERE claim_id=?',(claim['id'],)).fetchone())
            intent=_Intent(context,root,ledger,plan,inputs,claim,base,operation,_action_binding,provider,_seal=_SEAL)
            result=app.accept(root,provider,ledger,plan,inputs,_ordinary_source=intent)
            context.finish();saved=ledger.db.execute('SELECT result FROM operations WHERE id=?',(operation,)).fetchone()
            retained=core.read_artifact(root,saved['result']);rc._require(retained['result']==result)
            return applied.AppliedResult(result,retained,False,_seal=applied._VALIDATED)
    except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('ordinary baseline applied evidence unavailable') from None


def replay(record,context,root,ledger,plan,inputs,reference,port,output):
    from . import ordinary_action
    rc._keys(record,('version','kind','execution_authority','claim_record','claim','round','inputs','native',
        'accept_operation_key','ordinary_inputs','source','result','report_reference','claim_row'))
    rc._require(type(record['version']) is int and record['version']==1 and
        record['kind']=='cf-ordinary-baseline-applied-native-v1' and record['execution_authority']=='none' and
        record['inputs']==inputs and record['round']==0 and type(record['round']) is int and
        record['claim']==inputs['claim'] and record['accept_operation_key']==port._context['operation_key'] and
        ordinary_action._shape(inputs,record['result'])==output)
    claim=app._active(app._claim(ledger,inputs['claim']));baseline._task(app._task(plan,claim['task']))
    assignment=core.read_artifact(root,claim['assignment']);rc._require(record['claim_row']==claim)
    claim_row,claim_record,_,_,_=_claim_record(context,root,ledger,plan,claim,inputs)
    rc._require(record['claim_record']==claim_row['result'])
    operation='ordinary_baseline_applied_'+core.digest([claim['id'],0])
    original=ledger.db.execute('SELECT kind,state,result,input FROM operations WHERE id=?',(operation,)).fetchone()
    base={k:v for k,v in record.items() if k not in ('result','report_reference','claim_row')}
    rc._require(original and tuple(original)==(_KIND,'complete',reference,core.digest(base)))
    applied._retained_result(root,ledger,claim,assignment,inputs,record['result'])
    ordinary_action._old_source(record,context,False)
    actual=rc._rpc(port._descriptor,{'operation':'get_current_native_dependency_v2'},context.deadline)
    rc._require(rc.go_json(actual['current_run'])==context.before_json)
    actual=copy.deepcopy(actual);historical=copy.deepcopy(record['native'])
    actual.pop('current_run');historical.pop('current_run');rc._require(actual==historical)

    if fixer.selected(assignment['task']):
        fixer.check(context,root,ledger,plan,assignment,claim_record['writer_original'],claim=claim,
            report=inputs['report'],terminal=True)
