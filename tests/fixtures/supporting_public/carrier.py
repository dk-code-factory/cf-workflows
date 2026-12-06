"""Assert the production encoder's declared carrier, without exposing capabilities."""
import copy

CONTEXT = ('run_id','job_id','step_id','iteration','attempt_id','attempt','generation','operation_key')
OPERATIONS = ('invoke','native_accept','publication_execute','publication_record')


def retained(request, operation):
    assert operation in OPERATIONS
    deadline=request['caller_deadline']
    assert deadline['version']==1 and deadline['clock']=='linux-clock-monotonic-v1'
    assert type(deadline['end_ns']) is int and deadline['end_ns']>0
    assert deadline['scope']=={'phase':request['phase'],
        'context':{key:request['context'][key] for key in CONTEXT},'runtime_owner':request['runtime_owner']}
    assert request['task_state']['socket']=='/engine-task-state/rpc.sock'
    value=copy.deepcopy(request)
    if 'credential_refs' in value['context']:
        value['context']['credential_refs']={key:'present' for key in value['context']['credential_refs']}
    value['task_state']={'socket':request['task_state']['socket'],'present':True}
    return {'operation':operation,**value}
