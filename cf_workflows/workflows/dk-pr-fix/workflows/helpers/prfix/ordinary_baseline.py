"""Sealed source permit for original baseline claims and the empty fixer.

No task flag grants this permit. Its source, full original compiler result,
original call and configured controls must agree before the original SQL runs.
Applied acceptance remains a separate prerequisite; public activation stays HOLD.
"""
import sqlite3
import copy
from dataclasses import dataclass
import hashlib
from pathlib import Path

from . import (app, capture, core, initial_candidate, native_control_contract, native_controls,
               ordinary_inputs, ordinary_fixer as fixer, prepare, controlled_runtime as runtime, runtime_controls as rc)

_SEAL = object()
_KIND = 'ordinary-baseline-claim-v1'


def _task(task):
    rc._require(not any(k in task for k in ('agent','native_control','supplied_skill')) and
        ((task['writes'] is False and ((task['kind']=='review' and task['definition']=='reviewer') or
          (task['kind']=='verification' and task['id']=='finding_verification' and task['definition']=='verifier'))) or
         (task['writes'] is True and task['required'] is True and task['id']=='finding_fix' and
          task['kind']=='fix' and task['definition']=='fixer')))


def _keys(record,task):
    rc._keys(record,('version','kind','execution_authority','input_identity','ordinary_inputs','projection',
        'source','inspection','result','cached_claim','applied_evidence')+ (('writer_original',) if fixer.selected(task) else ()))


def project(plan, task, assignment, call, inputs, files):
    """Pure exact baseline association, without a controlled selector rewrite."""
    _task(task)
    rc._require(native_controls._associate_call(plan,task,assignment,call,inputs)=='legacy')
    path='workflows/agents/'+task['definition']+'.yaml'
    raw=files[path][1]
    return {'version':1,'kind':'cf-ordinary-baseline-call-v1','execution_authority':'none',
        'task':task['id'],'base_role':task['definition'],'definition_path':path,
        'definition_sha256':hashlib.sha256(raw).hexdigest(),'original_call':copy.deepcopy(call),
        'delivery_call':copy.deepcopy(call),'requested_model':None,'assignment_contract':'legacy',
        'original_assignment_sha256':core.digest(assignment),
        'prospective_component':{'workflow':'workflows/native.yml','job':'initial','step':1}}


@dataclass(frozen=True,init=False)
class BaselineClaim:
    record_json: bytes
    reentry: bool
    def __init__(self,record,reentry,*,_seal=None):
        rc._require(_seal is _SEAL)
        object.__setattr__(self,'record_json',rc.go_json(record));object.__setattr__(self,'reentry',reentry)


@dataclass(frozen=True,init=False)
class _Intent:
    context: ordinary_inputs.OrdinaryInputContext
    root: Path
    ledger: object
    binding_json: bytes
    snapshot_json: bytes
    assignment_json: bytes
    record_json: bytes
    operation: str
    reference: str
    action_binding: object
    def __init__(self,context,root,ledger,plan,task,inputs,snapshot,assignment,record,operation,reference,binding,*,_seal=None):
        rc._require(_seal is _SEAL)
        for key,value in (('context',context),('root',Path(root)),('ledger',ledger),('operation',operation),
                          ('reference',reference),('action_binding',binding)):
            object.__setattr__(self,key,value)
        for key,value in (('binding_json',[plan,task,inputs]),('snapshot_json',snapshot),
                          ('assignment_json',assignment),('record_json',record)):
            object.__setattr__(self,key,rc.go_json(value))

    def check_snapshot(self,snapshot):
        rc._require(rc.go_json(snapshot)==self.snapshot_json)
        self.context.finish()

    def before_reserve(self,assignment,key,invocation):
        rc._require(rc.go_json(assignment)==self.assignment_json and assignment['claim']==key and
            assignment['invocation']==invocation and self.ledger.db.execute(
            'SELECT count(*) FROM claims WHERE task=?',(assignment['task']['id'],)).fetchone()[0]==invocation)
        self.context.finish()

    def before_insert(self,assignment,key,invocation):
        self.before_reserve(assignment,key,invocation)
        if fixer.selected(assignment['task']):
            plan=rc.strict_json(self.binding_json)[0]
            core.verify_writer_lease(self.root,plan['logical_run'],key)
            rc._require(fixer.original_state(self.root,rc.strict_json(self.snapshot_json))==
                rc.strict_json(self.record_json)['writer_original']['original'])
            self.context.finish()

    def _save(self,result):
        rc._require(self.ledger.db.in_transaction)
        record=rc.strict_json(self.record_json)
        rc._require(result==record['result'] and not self.ledger.db.execute(
            'SELECT 1 FROM operations WHERE id=?',(self.operation,)).fetchone())
        self.ledger.db.execute('INSERT INTO operations(id,kind,input,state,result) VALUES(?,?,?,?,?)',
            (self.operation,_KIND,record['input_identity'],'complete',self.reference))
        if self.action_binding is not None:
            from . import ordinary_action
            ordinary_action.commit_baseline_claim(self.action_binding,self.context,self.reference,result)
        self.context.finish()

    def after_insert(self,assignment,key,invocation):
        rc._require(rc.go_json(assignment)==self.assignment_json and assignment['claim']==key and
            assignment['invocation']==invocation and self.ledger.db.execute(
            'SELECT count(*) FROM claims WHERE task=?',(assignment['task']['id'],)).fetchone()[0]==invocation+1)
        self.context.finish()
        row=app._claim(self.ledger,key)
        rc._require(row['state']=='claimed' and row['assignment']=='artifacts/'+core.digest(assignment)+'.json' and
            core.read_artifact(self.root,row['assignment'])==assignment)
        self._save(rc.strict_json(self.record_json)['result'])

    def cached(self,current,result):
        # Original lookup/delivery stays unchanged. Only the source association
        # and outer checkpoint are new; they commit together without reserve or
        # mutation of the original completed claim/report.
        record=rc.strict_json(self.record_json)
        rc._require(record['cached_claim']==current and result==record['result'])
        with self.ledger.transaction():
            rc._require(app._claim(self.ledger,current['id'])==current)
            self._save(result)


def _validate(intent,root,ledger,plan,task,inputs):
    rc._require(type(intent) is _Intent and intent.root==Path(root) and intent.ledger is ledger and
        not ledger.db.in_transaction and intent.binding_json==rc.go_json([plan,task,inputs]))
    _task(task)
    if fixer.selected(task):
        record=rc.strict_json(intent.record_json);value=rc.strict_json(intent.assignment_json)
        fixer.assignment(plan,value)
        rc._require(record['writer_original']==fixer.read(root,plan['logical_run'],value['claim']))
    intent.context.finish();return intent


def _source_fields(context,plan):
    files={p:(m,b) for p,m,b in context.source.files}
    mounted={p:(m,b) for p,m,b in context.mounted}
    rc._require(plan['helper_manifest']=={p.removeprefix('helpers/'):hashlib.sha256(b).hexdigest()
        for p,(_,b) in mounted.items() if p.startswith('helpers/')} and
        plan['definitions']=={r:hashlib.sha256(files['workflows/agents/'+r+'.yaml'][1]).hexdigest()
        for r in ('leaf','reviewer','verifier','fixer','audience')})
    return files


def _same_inspection(old,new):
    old=copy.deepcopy(old);new=copy.deepcopy(new)
    left=old['current_run'].pop('runtime_owner');right=new['current_run'].pop('runtime_owner')
    rc._require(left['run_id']==right['run_id'] and type(left['generation']) is int and
        1<=left['generation']<=right['generation'] and old==new)


def claim(port,root,request,controls,ledger,plan,inputs,*,provider,
          _actions_root=Path('/actions'),_timeout=2.0,_action_binding=None):
    """Retain the unchanged original None/default-control call and its source."""
    try:
        rc._require(type(provider) is capture.GitHub and type(ledger) is core.Ledger and
            not ledger.read_only and not ledger.db.in_transaction)
        owned=rc.strict_json(rc.go_json({'plan':plan,'inputs':inputs,'request':request,'controls':controls}))
        plan,inputs=owned['plan'],owned['inputs']
        rc._keys(inputs,('plan','task','turns','payload','_operation'))
        rc._require(inputs['payload']=={} and inputs['turns']==plan['turns'] and type(inputs['turns']) is int and
            inputs['_operation']==core.digest([plan['logical_run'],'claim',port._context['operation_key']]) and
            inputs['plan']=='artifacts/'+core.digest(plan)+'.json' and core.read_artifact(root,inputs['plan'])==plan and
            ledger.logical_run==plan['logical_run'] and plan['execution_fingerprint']==port._context['execution_fingerprint'])
        if _action_binding is not None:
            from . import ordinary_action
            ordinary_action._binding(_action_binding,root,ledger,'claim')
            rc._require(_action_binding.normalized_json==rc.go_json(inputs))
        context=ordinary_inputs.claim(port,owned['request'],owned['controls'],_actions_root=_actions_root,_timeout=_timeout)
        with capture._read_deadline(context.deadline), ledger._read_before_end():
            task=app._task(plan,inputs['task']);_task(task)
            request,controls=context.compiler_inputs();capsule=rc.strict_json(context.capsule_json)
            rc._require(not any(row['occurrence']==task['id'] for row in capsule['occurrences']) and
                initial_candidate.validate_plan(plan)=='legacy' and not request.get('continuations'))
            files=_source_fields(context,plan)
            compiled=prepare.prepare(root,request,controls,port._context['execution_fingerprint'],provider,controlled_source=context.source)
            rc._require(compiled['plan']==inputs['plan'])
            before=rc.strict_json(context.before_json);association=rc.strict_json(context.source.association_json)
            identity=core.digest({'inputs':inputs,'ordinary_inputs':context.receipt(),
                'original_action':before['original_action'],'root_run_id':before['root_run_id'],
                'native_plan_identity':before['native_plan_identity']})
            operation='ordinary_baseline_'+inputs['_operation']
            saved=ledger.db.execute('SELECT kind,input,state,result FROM operations WHERE id=?',(operation,)).fetchone()
            old=core.read_artifact(root,saved['result']) if saved else None
            if saved:rc._require(tuple(saved)[:3]==(_KIND,identity,'complete'))
            snapshot=app._snapshot(root,provider,plan)
            current=app._current(ledger,snapshot,task) if task.get('cacheable',True) else None
            origin=None
            if old:
                assignment=old['projection']['original_call']['task_input']
                row=app._active(app._claim(ledger,assignment['claim']))
                rc._require(row['assignment']=='artifacts/'+core.digest(assignment)+'.json' and
                    core.read_artifact(root,row['assignment'])==assignment)
            elif current:
                assignment=core.read_artifact(root,current['assignment'])
                # An existing completion must originate in this authenticated
                # baseline route. Legacy completed rows do not create a permit.
                rows=ledger.db.execute("SELECT result FROM operations WHERE kind=? AND state='complete' LIMIT 41",(_KIND,)).fetchall()
                records=[core.read_artifact(root,row['result']) for row in rows]
                matches=[r for r in records if r['result']['claim']==current['id'] and r['result']['invoke'] is True]
                rc._require(len(rows)<=40 and len(matches)==1 and matches[0]['projection']['original_call']['task_input']==assignment)
                origin=matches[0]
            else:
                rc._require(not ledger.db.execute("SELECT 1 FROM claims WHERE task=? AND state IN ('claimed','incomplete')",(task['id'],)).fetchone())
                invocation,_,key=app._claim_route(ledger,plan,task,app._fingerprint(snapshot,task,ledger))
                assignment=app._initial_assignment(root,provider,ledger,plan,task,snapshot,{},key,invocation)
            call={'plan':inputs['plan'],'claim':assignment['claim'],'mode':'initial','definition':task['definition'],'agent':'',
                'prompt':initial_candidate.original_prompt(task),'task_input':assignment,'round':0,'publication':'','turns':plan['turns']}
            projection=project(plan,task,assignment,call,inputs,files)
            contract=rc.strict_json(files[native_control_contract.PATH][1])
            evidence=runtime._component(port,projection,contract,files[projection['definition_path']][1],before,
                context.deadline,prefix=association['package_prefix'])
            context.finish()
            writer={}
            if fixer.selected(task):
                fixer.assignment(plan,assignment)
                if old is not None or origin is not None:
                    # A retained original claim cannot repair a lost witness,
                    # including after its terminal lease was released.
                    witness=fixer.read(root,plan['logical_run'],assignment['claim'])
                    retained=old if old is not None else origin
                    rc._require(witness is not None and retained.get('writer_original')==witness)
                else:witness=fixer.retain(root,plan,assignment,context)
                writer={'writer_original':witness}
            if origin is not None:
                _keys(origin,task)
                rc._require(type(origin['version']) is int and origin['version']==1 and
                    origin['kind']=='cf-ordinary-baseline-claimed-v1' and origin['execution_authority']=='none' and
                    origin['cached_claim'] is None and origin['ordinary_inputs']==context.receipt() and
                    origin['projection']==projection and origin['source']=={'authenticated_source':association} and
                    origin['result']=={'claim':assignment['claim'],'invoke':True,'complete':False,
                        'definition':task['definition'],'prompt':call['prompt'],'task_input':assignment,'report':''} and
                    origin['applied_evidence']=='required-before-acceptance')
                actual=copy.deepcopy(evidence);historical=copy.deepcopy(origin['inspection'])
                now=actual.pop('current_run');previous=historical.pop('current_run')
                rc._require(actual==historical and all(now[k]==previous[k] for k in
                    ('root_run_id','native_plan_identity','package','provenance')))
            if old:
                if old['cached_claim'] is not None:
                    rc._require(row==old['cached_claim'])
                    expected_result={'claim':row['id'],'invoke':False,'complete':True,'definition':task['definition'],
                        'prompt':'','task_input':{},'report':row['report']}
                else:
                    expected_result={'claim':assignment['claim'],'invoke':True,'complete':False,'definition':task['definition'],
                        'prompt':call['prompt'],'task_input':assignment,'report':''}
                expected={'version':1,'kind':'cf-ordinary-baseline-claimed-v1','execution_authority':'none',
                    'input_identity':identity,'ordinary_inputs':context.receipt(),'projection':projection,
                    'source':{'authenticated_source':association},'inspection':old['inspection'],'result':expected_result,
                    'cached_claim':old['cached_claim'],'applied_evidence':'required-before-acceptance',**writer}
                rc._require(old==expected)
                _same_inspection(old['inspection'],evidence)
                if fixer.selected(task):
                    fixer.check(context,root,ledger,plan,assignment,witness,claim=row,
                        terminal=row['state'] in ('complete','optional_failed'),provider=provider)
                return BaselineClaim(old,True,_seal=_SEAL)
            result=({'claim':current['id'],'invoke':False,'complete':True,'definition':task['definition'],
                     'prompt':'','task_input':{},'report':current['report']} if current else
                    {'claim':assignment['claim'],'invoke':True,'complete':False,'definition':task['definition'],
                     'prompt':call['prompt'],'task_input':assignment,'report':''})
            record={'version':1,'kind':'cf-ordinary-baseline-claimed-v1','execution_authority':'none',
                'input_identity':identity,'ordinary_inputs':context.receipt(),'projection':projection,
                'source':{'authenticated_source':association},'inspection':evidence,'result':result,'cached_claim':current,
                'applied_evidence':'required-before-acceptance',**writer}
            reference=core.artifact(root,record)
            intent=_Intent(context,root,ledger,plan,task,inputs,snapshot,assignment,record,operation,reference,_action_binding,_seal=_SEAL)
            if fixer.selected(task):fixer.check(context,root,ledger,plan,assignment,witness,claim=current,terminal=current is not None,provider=provider)
            actual=app.prepare_claim(root,provider,ledger,plan,inputs,_ordinary_source=intent)
            rc._require(actual==result);context.finish()
            return BaselineClaim(record,False,_seal=_SEAL)
    except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('ordinary baseline source permit unavailable') from None


def retained(record,context,root,ledger,plan,inputs,ident,reference,result):
    """Read-only original checkpoint association; no repair or mutable capture."""
    task=app._task(plan,inputs['task']);_keys(record,task)
    rc._require(type(record['version']) is int and record['version']==1 and
        record['kind']=='cf-ordinary-baseline-claimed-v1' and record['execution_authority']=='none' and
        record['applied_evidence']=='required-before-acceptance' and record['result']==result)
    task=app._task(plan,inputs['task']);_task(task)
    row=app._active(app._claim(ledger,result['claim']));assignment=core.read_artifact(root,row['assignment'])
    rc._require(assignment['claim']==row['id'] and assignment['task']==task and row['task']==task['id'])
    files={p:(m,b) for p,m,b in context.files}
    call={'plan':inputs['plan'],'claim':row['id'],'mode':'initial','definition':task['definition'],'agent':'',
        'prompt':initial_candidate.original_prompt(task),'task_input':assignment,'round':0,'publication':'','turns':plan['turns']}
    rc._require(record['projection']==project(plan,task,assignment,call,inputs,files))
    original=ledger.db.execute('SELECT kind,input,state,result FROM operations WHERE id=?',('ordinary_baseline_'+ident,)).fetchone()
    rc._require(original and tuple(original)==(_KIND,record['input_identity'],'complete',reference))
    expected=({'claim':row['id'],'invoke':False,'complete':True,'definition':task['definition'],
        'prompt':'','task_input':{},'report':row['report']} if record['cached_claim'] is not None else
        {'claim':row['id'],'invoke':True,'complete':False,'definition':task['definition'],
        'prompt':call['prompt'],'task_input':assignment,'report':''})
    rc._require(result==expected and (record['cached_claim'] is None or record['cached_claim']==row))
    from . import ordinary_action
    ordinary_action._old_source(record,context,True)
    rc._require(plan['helper_manifest']=={p.removeprefix('helpers/'):hashlib.sha256(b).hexdigest()
        for p,m,b in context.mounted if p.startswith('helpers/')})
    if fixer.selected(task):
        fixer.check(context,root,ledger,plan,assignment,record['writer_original'],claim=row,
            terminal=row['state'] in ('complete','optional_failed'))
        context.finish()
    return result
