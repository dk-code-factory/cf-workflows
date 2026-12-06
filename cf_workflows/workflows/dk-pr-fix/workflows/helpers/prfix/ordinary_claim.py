"""Private original ordinary claim/delivery join; public activation stays HOLD.

Only this module can seal the finite app hook. It creates no engine capability,
accepts no caller call/assignment, and supplies no applied-result authority.
"""
import sqlite3
import copy
from dataclasses import dataclass
import hashlib
from pathlib import Path

from . import (app, capture, core, initial_candidate, native_control_contract, native_controls,
               ordinary_inputs, prepare, controlled_runtime as runtime, runtime_controls as rc)

_VALIDATED = object()


@dataclass(frozen=True, init=False)
class OrdinaryClaim:
    record_json: bytes
    reentry: bool

    def __init__(self, record, reentry, *, _seal=None):
        rc._require(_seal is _VALIDATED)
        object.__setattr__(self, 'record_json', rc.go_json(record))
        object.__setattr__(self, 'reentry', reentry)


@dataclass(frozen=True, init=False)
class _Intent:
    context: ordinary_inputs.OrdinaryInputContext
    ledger: object
    root: Path
    binding_json: bytes
    assignment_json: bytes
    snapshot_json: bytes
    selector: str
    invocation: int
    key: str
    operation: str
    input_identity: str
    record_reference: str
    action_binding: object

    def __init__(self, context, root, ledger, plan, task, inputs, assignment, snapshot,
                 projection, operation, input_identity, record_reference, action_binding=None, *, _seal=None):
        rc._require(_seal is _VALIDATED)
        object.__setattr__(self, 'context', context);object.__setattr__(self, 'ledger', ledger)
        object.__setattr__(self, 'root', Path(root))
        object.__setattr__(self, 'binding_json', rc.go_json([plan, task, inputs]))
        object.__setattr__(self, 'assignment_json', rc.go_json(assignment))
        object.__setattr__(self, 'snapshot_json', rc.go_json(snapshot))
        object.__setattr__(self, 'selector', projection['delivery_call']['definition'])
        object.__setattr__(self, 'invocation', assignment['invocation'])
        object.__setattr__(self, 'key', assignment['claim'])
        object.__setattr__(self, 'operation', operation)
        object.__setattr__(self, 'input_identity', input_identity)
        object.__setattr__(self, 'record_reference', record_reference)
        object.__setattr__(self, 'action_binding', action_binding)

    def snapshot(self):
        return rc.strict_json(self.snapshot_json)

    def before_reserve(self, assignment, key, invocation):
        rc._require(rc.go_json(assignment)==self.assignment_json and key==self.key and invocation==self.invocation)
        task=rc.strict_json(self.binding_json)[1]
        rc._require(self.ledger.db.execute('SELECT count(*) FROM claims WHERE task=?',
                    (task['id'],)).fetchone()[0]==self.invocation)
        self.context.finish()

    def before_insert(self, assignment, key, invocation):
        # The original reservation remains historical if this fresh fence fails.
        # No new allowance, SAVEPOINT or replacement claim is introduced.
        self.before_reserve(assignment, key, invocation)

    def after_insert(self, assignment, key, invocation):
        # Called only inside the original claim INSERT transaction. The claim
        # and its exact immutable source/delivery association commit together.
        rc._require(self.ledger.db.in_transaction and key==self.key and invocation==self.invocation and
                    rc.go_json(assignment)==self.assignment_json)
        row=app._claim(self.ledger,key)
        rc._require(row['assignment']=='artifacts/'+core.digest(assignment)+'.json' and
            core.read_artifact(self.root,row['assignment'])==assignment and row['state']=='claimed' and
            not self.ledger.db.execute('SELECT 1 FROM operations WHERE id=?',(self.operation,)).fetchone())
        self.ledger.db.execute('INSERT INTO operations(id,kind,input,state,result) VALUES(?,?,?,?,?)',
            (self.operation,'ordinary-claim-source-v1',self.input_identity,'complete',self.record_reference))
        if self.action_binding is not None:
            from . import ordinary_action
            record=core.read_artifact(self.root,self.record_reference)
            ordinary_action.commit_claim(self.action_binding,self.context,self.record_reference,record['result'])
        # An owner/source change here rolls back both the original claim and
        # receipt. Its earlier original reservation remains historical.
        self.context.finish()


def _validate(intent, root, ledger, plan, task, inputs):
    rc._require(type(intent) is _Intent and intent.ledger is ledger and Path(root)==intent.root and
        intent.binding_json==rc.go_json([plan,task,inputs]) and ledger.db.in_transaction is False)
    rc._require(ledger.db.execute('SELECT count(*) FROM claims WHERE task=?',
                (task['id'],)).fetchone()[0]==intent.invocation)
    intent.context.finish()
    return intent


def claim(port, root, request, controls, ledger, plan, inputs, *, provider,
          _actions_root=Path('/actions'), _timeout=2.0, _action_binding=None):
    """Join one original controlled reviewer to the original application claim.

    This private source component is not called by action.dispatch. Existing
    public callers cannot construct the sealed hook; applied acceptance and
    original reachable graph qualification are still required separately.
    """
    try:
        rc._require(type(provider) is capture.GitHub and type(ledger) is core.Ledger and not ledger.read_only and
                    not ledger.db.in_transaction)
        owned=rc.strict_json(rc.go_json({'request':request,'controls':controls,'plan':plan,'inputs':inputs}))
        inputs,plan=owned['inputs'],owned['plan']
        rc._keys(inputs, ('plan','task','turns','payload','_operation'))
        rc._require(inputs['payload']=={} and inputs['_operation']==core.digest([plan['logical_run'],'claim',port._context['operation_key']]) and
                    inputs['plan']=='artifacts/'+core.digest(plan)+'.json' and
                    core.read_artifact(root,inputs['plan'])==plan and ledger.logical_run==plan['logical_run'])
        if _action_binding is not None:
            from . import ordinary_action
            ordinary_action._binding(_action_binding,root,ledger,'claim')
            rc._require(_action_binding.normalized_json==rc.go_json(inputs))
        context=ordinary_inputs.claim(port,owned['request'],owned['controls'],_actions_root=_actions_root,_timeout=_timeout)
        with capture._read_deadline(context.deadline), ledger._read_before_end():
            occurrence=context.occurrence(inputs['task']);task=app._task(plan,inputs['task'])
            bound_request,bound_controls=context.compiler_inputs()
            rc._require(task['kind']=='review' and task['writes'] is False and 'supplied_skill' not in task and
                initial_candidate.validate_plan(plan)=='legacy' and
                task['agent']==occurrence['native_control']['requested'] and inputs['turns']==plan['turns'] and
                plan['instructions']==bound_request['instructions'] and plan['logical_run']==bound_request['logical_run'] and
                plan['execution_fingerprint']==port._context['execution_fingerprint'])
            files={p:(m,b) for p,m,b in context.source.files}
            manifest=native_controls._validate_v2(files)
            rc._require(task['native_control']==context.source.project(task,task['agent'],
                base_assignment=bound_controls['adapters'][occurrence['adapter']]['assignment']))
            # Prepare's exact mounted helper/definition bytes must survive into
            # the original claim; a valid self-rehashed plan is insufficient.
            mounted={p:(m,b) for p,m,b in context.mounted}
            rc._require(plan['helper_manifest']=={p.removeprefix('helpers/'):hashlib.sha256(b).hexdigest()
                for p,(_,b) in mounted.items() if p.startswith('helpers/')} and
                plan['definitions']=={r:hashlib.sha256(files['workflows/agents/'+r+'.yaml'][1]).hexdigest()
                for r in ('leaf','reviewer','verifier','fixer','audience')})
            before=rc.strict_json(context.before_json);association=rc.strict_json(context.source.association_json)
            operation='ordinary_claim_'+inputs['_operation']
            saved=ledger.db.execute('SELECT kind,input,state,result FROM operations WHERE id=?',(operation,)).fetchone()
            identity=core.digest({'inputs':inputs,'ordinary_inputs':context.receipt(),
                'original_action':before['original_action'],'root_run_id':before['root_run_id'],
                'native_plan_identity':before['native_plan_identity']})
            original_record=None
            if saved:
                rc._require(tuple(saved)[:3]==('ordinary-claim-source-v1',identity,'complete'))
                original_record=core.read_artifact(root,saved['result'])
                original_assignment=original_record['projection']['original_call']['task_input']
                key=original_assignment['claim'];invocation=original_assignment['invocation']
                row=app._claim(ledger,key)
                rc._require(row['task']==task['id'] and row['assignment']=='artifacts/'+core.digest(original_assignment)+'.json' and
                            core.read_artifact(root,row['assignment'])==original_assignment and
                            row['state'] in ('claimed','incomplete','complete'))
            else:
                # A claim without its original proof cannot authorize new work.
                rc._require(ledger.db.execute('SELECT count(*) FROM claims WHERE task=?',(task['id'],)).fetchone()[0]==0)
                invocation=key=None
            # Bind every original plan value to the actual compiler consuming
            # captured request/controls. A newly self-hashed mutable plan is not
            # preparation authority. This first finite slice has no grants to
            # apply while recompiling; snapshot drift requires fresh preparation.
            rc._require(not bound_request.get('continuations'))
            compiled=prepare.prepare(root,bound_request,bound_controls,port._context['execution_fingerprint'],
                                     provider,controlled_source=context.source)
            rc._require(compiled['plan']==inputs['plan'])
            snapshot=copy.deepcopy(plan['snapshot'])
            fingerprint=app._fingerprint(snapshot,task,ledger)
            if key is None:
                invocation,_,key=app._claim_route(ledger,plan,task,fingerprint)
            assignment=app._initial_assignment(root,provider,ledger,plan,task,snapshot,{},key,invocation)
            call={'plan':inputs['plan'],'claim':key,'mode':'initial','definition':task['definition'],'agent':'',
                  'prompt':initial_candidate.original_prompt(task),'task_input':copy.deepcopy(assignment),
                  'round':0,'publication':'','turns':plan['turns']}
            projection=native_controls._project_call_manifest(plan,task,assignment,call,inputs,manifest)
            base_mounted={p:row for p,row in mounted.items() if p!=ordinary_inputs.PATH.removeprefix('workflows/')}
            source=native_control_contract._parse_capture_files(files,base_mounted,task,projection)
            source['authenticated_source']=association;source['ordinary_inputs']=context.receipt()
            contract=rc.strict_json(files[native_control_contract.PATH][1])
            evidence=runtime._component(port,projection,contract,files[projection['definition_path']][1],before,
                                        context.deadline,prefix=association['package_prefix'])
            context.finish()
            if original_record is not None:
                rc._keys(original_record, ('version','kind','execution_authority','input_identity',
                    'ordinary_inputs','projection','source','inspection','result','applied_evidence'))
                expected_result={'claim':key,'invoke':True,'complete':False,
                    'definition':projection['delivery_call']['definition'],'prompt':call['prompt'],
                    'task_input':assignment,'report':''}
                rc._require(type(original_record['version']) is int and original_record['version']==1 and
                    original_record['kind']=='cf-ordinary-claimed-delivery-v1' and original_record['execution_authority']=='none' and
                    original_record['input_identity']==identity and original_record['projection']==projection and
                    original_record['ordinary_inputs']==context.receipt() and original_record['source']==source and
                    original_record['result']==expected_result and original_record['applied_evidence']=='required-before-acceptance')
                old_evidence=copy.deepcopy(original_record['inspection']);new_evidence=copy.deepcopy(evidence)
                old_current=old_evidence.pop('current_run');new_current=new_evidence.pop('current_run')
                rc._keys(old_current['runtime_owner'], ('run_id','generation'))
                rc._require(type(old_current['runtime_owner']['generation']) is int and
                    1<=old_current['runtime_owner']['generation']<=new_current['runtime_owner']['generation'] and
                    old_current['runtime_owner']['run_id']==new_current['runtime_owner']['run_id'])
                old_current.pop('runtime_owner');new_current.pop('runtime_owner')
                rc._require(old_evidence==new_evidence and old_current==new_current)
                # Reentry retains the original delivery/proof, not a fresh owner
                # substituted into historical evidence; no app reserve/claim runs.
                return OrdinaryClaim(original_record,True,_seal=_VALIDATED)
            expected_result={'claim':key,'invoke':True,'complete':False,
                'definition':projection['delivery_call']['definition'],'prompt':call['prompt'],
                'task_input':assignment,'report':''}
            record={'version':1,'kind':'cf-ordinary-claimed-delivery-v1','execution_authority':'none',
                'input_identity':identity,'ordinary_inputs':context.receipt(),'projection':projection,
                'source':source,'inspection':evidence,'result':expected_result,'applied_evidence':'required-before-acceptance'}
            # An immutable artifact may remain historical after interruption.
            # Its operations association is written in the original claim tx.
            reference=core.artifact(root,record)
            intent=_Intent(context,root,ledger,plan,task,inputs,assignment,snapshot,projection,
                           operation,identity,reference,_action_binding,_seal=_VALIDATED)
            result=app.prepare_claim(root,provider,ledger,plan,inputs,_ordinary_claim=intent)
            rc._require(result==expected_result)
            context.finish()
            return OrdinaryClaim(record,False,_seal=_VALIDATED)
    except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('ordinary original claim delivery unavailable') from None
