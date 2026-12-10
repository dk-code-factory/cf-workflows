"""Read-only association with one earlier original assessment finalizer.

The engine authenticates captured source order and the completed earlier action;
this decoder never presents its historical coordinate as a live capability.
The fixed authored disposal node consumes this proof through its typed operation.
"""
from dataclasses import dataclass

from . import issue_native_handles as handles, runtime_controls as runtime
from . import issue_alternatives as issue, issue_finalization as final
from .core import digest, read_artifact

OPERATION='issue_alternatives_dispose_finalized'


def envelope(envelope,inputs):
    runtime._keys(envelope,('protocol','phase','context','runtime_owner','input','task_state'),
                  ('checkpoint','caller_deadline'))
    runtime.caller_deadline(envelope)
    runtime._require(envelope['protocol']=='action-v1' and envelope['phase'] in
        ('bindings','execute','reconcile','validate_checkpoint'))
    runtime._keys(envelope['input'],('operation','payload'))
    runtime._require(envelope['input']['operation']==OPERATION and
        runtime.go_json(envelope['input']['payload'])==runtime.go_json(inputs))
    runtime._keys(inputs,('plan','task','terminal'))
    for key in inputs:runtime._text(inputs[key])
    context=envelope['context']
    runtime._keys(context,('run_id','job_id','step_id','iteration','attempt_id','attempt','generation',
                          'operation_key','execution_fingerprint'),('credential_refs',))
    runtime._require(context['job_id']==handles.JOB and context['step_id']==handles.DISPOSE_STEP)
    for key in ('run_id','attempt_id'):handles._run(context[key])
    for key in ('iteration','attempt','generation'):runtime._integer(context[key],1)
    runtime._sha(context['execution_fingerprint']);runtime._text(context['operation_key'])
    if 'credential_refs' in context:runtime._text(context['credential_refs'])


@dataclass(frozen=True)
class PriorFinalizer:
    finalizer_action: tuple
    native_handles: handles.Evidence


def decode(value,envelope,owner):
    try:
        runtime.go_json(value)
        runtime._keys(value,('version','kind','execution_authority','current_run','finalizer_action','native_handles'))
        runtime._require(type(value['version']) is int and value['version']==1 and
            value['kind']=='helper-prior-finalizer-v1' and value['execution_authority']=='none')
        current=handles._current(value['current_run'],envelope,owner,step=handles.DISPOSE_STEP)
        action=value['finalizer_action'];fields=('workflow','run_id','job_id','step_id','iteration','attempt_id','attempt','generation')
        runtime._keys(action,fields)
        handles._run(action['run_id']);handles._run(action['attempt_id'])
        for key in ('iteration','attempt','generation'):runtime._integer(action[key],1)
        runtime._require(action['workflow']==handles.ROOT and action['run_id']==current['root_run_id'] and
            action['job_id']==handles.JOB and action['step_id']==handles.STEP and
            action['iteration']==current['original_action']['iteration'] and
            action['attempt_id']!=current['original_action']['attempt_id'] and
            action['generation']<=current['runtime_owner']['generation'])
        native=value['native_handles']
        runtime._keys(native,('version','kind','execution_authority','current_run','scope_digest',
                            'capture_identity','finalized','handles'))
        runtime._require(type(native['version']) is int and native['version']==1 and
            native['kind']=='helper-native-handles-v1' and native['execution_authority']=='none' and native['finalized'] is True)
        historical=native['current_run']
        runtime._keys(historical,('version','phase','original_action','runtime_owner','root_run_id',
                                 'native_plan_identity','package','provenance'))
        runtime._require(runtime.go_json(historical)==runtime.go_json({**current,'original_action':action}))
        for key in ('scope_digest','capture_identity'):runtime._sha(native[key])
        evidence=handles.Evidence(current['root_run_id'],current['native_plan_identity'],native['scope_digest'],
            native['capture_identity'],True,handles._handles(native,current['runtime_owner']['generation']))
        handles.require_finalized(evidence,[])
        return PriorFinalizer(tuple((key,action[key]) for key in fields),evidence)
    except (KeyError,TypeError,UnicodeError):
        raise runtime.RuntimeUnavailable('invalid original prior-finalizer evidence') from None


def inspect(envelope,owner):
    descriptor,deadline=handles._descriptor(envelope)
    return decode(runtime._rpc(descriptor,{'operation':'get_current_prior_finalizer_v1'},deadline),envelope,owner)


def _binding(root,ledger,plan,inputs,action_envelope):
    """Local source and ordinary owner checks, repeated at the writer gate."""
    envelope(action_envelope,inputs)
    issue.validate_plan(root,plan,action_envelope['context']['execution_fingerprint'])
    issue.verify_binding(root,plan,inputs['plan'])
    issue.alternatives._task(plan,inputs)
    return issue.retained_original_owner(root,ledger,plan)


def _checked_receipt(root,ledger,plan,inputs,owner,owner_ref,observed):
    """Consume one freshly decoded observation only under the canonical gate."""
    runtime._require(ledger.db.in_transaction and type(observed) is PriorFinalizer)
    evidence=observed.native_handles
    agents=final._terminal(root,ledger,plan,inputs,owner,owner_ref)
    handles.require_finalized(evidence,agents)
    row=issue.finalization(ledger,owner)
    runtime._require(row is not None and row['state']=='complete')
    value=read_artifact(root,row['result'])
    runtime._require(type(value) is dict and type(value.get('operation')) is str)
    saved=ledger.db.execute('SELECT * FROM operations WHERE id=?',(value['operation'],)).fetchone()
    runtime._require(saved is not None and saved['kind']==final.OPERATION and saved['state']=='complete')
    fingerprint=digest([plan['fingerprint'],owner_ref,inputs])
    runtime._require(saved['input']==fingerprint)
    final._intent(root,ledger,owner,owner_ref,saved['id'],fingerprint,inputs,evidence)
    result=issue._retained(root,saved,saved['id'],fingerprint)
    runtime._require(result['output']==final.observation(evidence,agents,inputs['terminal'],
        saved['id'],fingerprint,row['result'])['output'])
    return owner,owner_ref,result


def receipt(root,ledger,plan,inputs,action_envelope):
    """Fresh prior scope plus the committed ordinary receipt under writer lock."""
    runtime._require(ledger.db.in_transaction)
    owner,owner_ref=_binding(root,ledger,plan,inputs,action_envelope)
    return _checked_receipt(root,ledger,plan,inputs,owner,owner_ref,inspect(action_envelope,owner))
