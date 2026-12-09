"""Fixed fresh selected-session evidence before original checklist dispatch.

The operation is owned by the engine. This read grants no new worker, skill,
child permit, retry or turn allowance; original checkpoint/acceptance still join.
"""
from dataclasses import dataclass

from . import (capture,core,ordinary_continuation as ordinary,runtime_controls as rc,
    selected_applied_data as data,selected_applied_evidence as initial,
    selected_checklist_history as history)

_SEAL=object()
_FIELDS=('version','kind','execution_authority','capture_identity','continuation',
    'skill','evidence','children','native_policy','uncertainty')


def _session_evidence(value,old,dependency,skill):
    rc._keys(value,('basis','message_id','session_fingerprint','ledger_sha256','observation_count',
        'observation_kind_counts','invocation_complete','complete','observations'))
    rc._require(value['basis']=='original-selected-session' and value['message_id']==dependency['invocation_id'] and
        value['session_fingerprint']==dependency['session_fingerprint'] and
        value['invocation_complete']is True and value['complete']is True)
    rc._sha(value['ledger_sha256']);rc._integer(value['observation_count'],1)
    rows=value['observations'];counts=value['observation_kind_counts']
    rc._require(type(rows)is list and len(rows)==value['observation_count']<=128 and type(counts)is dict)
    actual={};seen=set();calls=set();results=set();consumed=False
    for row in rows:
        rc._keys(row,('kind','key_sha256','session_fingerprint','raw_sha256'),
            ('turn_id_sha256','call_id_sha256','body_sha256'))
        kind=row['kind'];rc._require(type(kind)is str and (kind in ('consumption','invocation','result') or
            kind in tuple('child/'+k for k in data._CHILD_KINDS)))
        for key in row:
            if key.endswith('sha256')or key=='session_fingerprint':rc._sha(row[key])
        key=(kind.startswith('child/'),row['key_sha256'])
        rc._require(row['session_fingerprint']==dependency['session_fingerprint'] and key not in seen)
        seen.add(key);actual[kind]=actual.get(kind,0)+1
        if kind=='consumption':
            rc._require('turn_id_sha256'in row and row.get('body_sha256')==skill['entry_content_sha256']);consumed=True
        else:
            rc._require('call_id_sha256'in row)
            if kind=='invocation':calls.add(row['call_id_sha256'])
            if kind=='result':results.add(row['call_id_sha256'])
    for number in counts.values():rc._integer(number,1)
    rc._require(actual==counts and (consumed or bool(calls&results)))
    # The engine stores the cumulative session ledger. Original consumption
    # and required child records may not disappear when valid new rows appear.
    rc._require(all(any(rc.go_json(prior)==rc.go_json(row)for row in rows)for prior in old['observations']))
    return rows,counts


def _known_skill(context,facts,value):
    claim=facts['claim_record'];projection=claim['projection'];selection=projection['selection']
    source_digest,entry=initial._asset_basis(context,projection,facts['contract'])
    controls=claim['inspection']['controls'];expected=controls['selected_skill']
    skill=value['skill'];old=facts['history'][0]['record']['native']['skill']
    rc._keys(skill,(*data._SKILL,'identity','invocation_id'))
    rc._require(skill==old and skill['profile']==expected['profile'] and
        skill['source_digest']==source_digest and skill['entry_content_sha256']==entry and
        skill['arguments_sha256']==initial._digest('arguments',selection['arguments'].encode()) and
        skill['resources_sha256']==initial._digest('resources',rc.go_json(selection['resources'])) and
        skill['effective_tools_sha256']==initial._digest('effective-tools',rc.go_json(['Read']if selection['children']else None)) and
        skill['resolved_effort']==('high'if selection['children']else''))
    for key in skill:
        if key not in ('profile','resolved_effort'):rc._sha(skill[key])
    rc._require(skill['profile']in(data._CODEX,data._LOCAL,data._CHILD))


def _messages_same(left,right):
    import copy
    left=copy.deepcopy(left);right=copy.deepcopy(right)
    for row in [*left,*right]:row.pop('selected_attempt_id')
    return left==right


def _validate(value,predecessor):
    rc._require(type(predecessor)is history.SelectedPredecessor)
    return _validate_frame(value,predecessor.context,rc.strict_json(predecessor.facts_json),False)


def _validate_accepted(value,context,prepared,inputs):
    from . import selected_native_accept_source
    rc._require(type(context)is selected_native_accept_source.CurrentSelectedNativeAcceptContext)
    rc._require(inputs['round']==prepared['inputs']['round'] and inputs['claim']==prepared['inputs']['claim'] and
        inputs['agent']==prepared['inputs']['agent'])
    result=_validate_frame(value,context,prepared['predecessor'],True)
    old=prepared['native']['continuation'];base=result['continuation'];latest=base['latest']
    rc._require(_messages_same(base['messages'][:-1],old['messages']) and _messages_same([base['original']],[old['original']]) and
        base['continuation']==old['continuation'] and base['parent']==old['parent'] and
        base['current_run']['original_action']['run_id']==old['current_run']['original_action']['run_id'] and
        latest['invocation_id']not in {row['invocation_id']for row in old['messages']} and
        latest['message_owner_attempt_id']!=old['latest']['message_owner_attempt_id'])
    schema=initial.native_controls._json(dict((p,(m,b))for p,m,b in context.files)['workflows/native.yml'][1])['schemas']['task-report']
    call={'prompt':prepared['output']['prompt'],'task_input':prepared['output']['task_input']}
    for key,digest in __import__(__package__+'.ordinary_applied',fromlist=['delivery_digests']).delivery_digests(call,schema).items():rc._require(latest[key]==digest)
    rc._require(latest['structured_sha256']==initial.hashlib.sha256(rc.go_json(inputs['report'])).hexdigest())
    rc._require(base['worker']['remaining_turns']<=old['worker']['remaining_turns'])
    return result


def _validate_frame(value,context,facts,accepted):
    old=facts['history'][0]['record']['native'];dependency=old['dependency'];number=facts['inputs']['round']
    rc._keys(value,_FIELDS)
    rc._require(type(value['version'])is int and value['version']==1 and
        value['kind']=='helper-selected-native-continuation-v1' and value['execution_authority']=='none')
    base=value['continuation'];rc._keys(base,ordinary._FIELDS,('applied_effort','applied_policy'))
    rc._require(type(base['version'])is int and base['version']==1 and base['kind']=='helper-native-continuation-v1' and
        base['execution_authority']=='none' and rc.go_json(base['current_run'])==context.before_json and
        value['capture_identity']==base['capture_identity']==rc.strict_json(context.association_json)['capture_identity'])
    if accepted:
        from . import selected_native_accept_source
        prefix=selected_native_accept_source.native.current(base['current_run'],context.port)
    else:prefix=history.source.native.current(base['current_run'],context.port)
    for key in ('agent','session_fingerprint','definition_sha256','definition_identity','delivery'):
        rc._require(base[key]==dependency[key])
    rc._require(base['agent']==facts['inputs']['agent'] and base['role']==facts['claim_record']['inspection']['controls']['selected_role'] and
        base['output_contract_sha256']==dependency['output_sha256'])
    for key in ('session_fingerprint','definition_sha256','definition_identity','output_contract_sha256'):rc._sha(base[key])
    rc._keys(base['delivery'],('model','effort','turns'));rc._integer(base['delivery']['turns'],1)
    parent=base['parent'];rc._keys(parent,('workflow','run_id','job_id','iteration'));rc._text(parent['run_id'])
    rc._require(parent['workflow']==prefix+'workflows/task.yml' and parent['job_id']=='checklist' and
        type(parent['iteration'])is int and parent['iteration']==number)
    workflow,job=dependency['coordinate'].split('/jobs/',1);job,step=job.split('/steps/',1)
    for key in ('producer','continuation'):
        rc._keys(base[key],('workflow','run_id','job_id','step_id','iteration'));rc._text(base[key]['run_id']);rc._integer(base[key]['iteration'],1)
    current=base['current_run']['original_action']
    rc._require(base['producer']=={'workflow':workflow,'run_id':dependency['current_run']['original_action']['run_id'],
        'job_id':job,'step_id':step,'iteration':1} and
        base['continuation']=={'workflow':current['workflow'],'run_id':current['run_id'],
        'job_id':'checklist','step_id':'task','iteration':1})
    rows=base['messages'];rc._require(type(rows)is list and len(rows)==number+(1 if accepted else 0))
    for i,row in enumerate(rows):ordinary._message(row);rc._require(row['sequence']==i+1)
    ordinary._message(base['original']);ordinary._message(base['latest'])
    rc._require(base['original']==rows[0]and base['latest']==rows[-1])
    first=rows[0]
    rc._require(first['message_owner_attempt_id']==dependency['message_owner_attempt_id'] and
        first['invocation_id']==dependency['invocation_id'] and
        all(first[k]==dependency[k]for k in ordinary._MESSAGE[6:]) and
        first['generation']==dependency['message']['generation'])
    # Every consumed parent message must still be the result committed by the
    # original acceptance round. No latest/result self-comparison supplies it.
    for row,prior in zip(rows,facts['history']):
        native=prior['record']['native']
        actual=native['dependency'] if prior['record']['inputs']['round']==0 else native['continuation']['latest']
        rc._require(all(row[k]==actual[k]for k in ('message_owner_attempt_id','invocation_id')+ordinary._MESSAGE[6:]))
        message=actual['message'] if prior['record']['inputs']['round']==0 else actual
        rc._require(all(row[k]==message[k]for k in ('sequence','generation','status')))
    latest=facts['history'][-1]['record'];prior=latest['native']
    remaining=prior['dependency']['worker'] if latest['inputs']['round']==0 else prior['continuation']['worker']
    worker=base['worker'];rc._keys(worker,('task_turns','remaining_turns','status'))
    rc._integer(worker['task_turns'],1);rc._integer(worker['remaining_turns'],0 if accepted else 1)
    rc._require(worker['status']in (('idle','closed')if accepted else ('idle',)) and worker['task_turns']==dependency['delivery']['turns'] and
        worker['remaining_turns']<=worker['task_turns'] and
        worker['remaining_turns']<=dependency['worker']['remaining_turns'] and
        worker['remaining_turns']<=remaining['remaining_turns'])
    rc._keys(base['uncertainty'],('active','uncertain','failure_class'))
    rc._require(base['uncertainty']['active']is False and base['uncertainty']['uncertain']is False and
        base['uncertainty']['failure_class']=='')
    rc._require(value['uncertainty']=={'active':False,'selected_turn_uncertain':False,'uncertain_attempts':0,
        'unsafe_failure':False,'failure_class':''}and type(value['uncertainty']['uncertain_attempts'])is int and
        all(value['uncertainty'][key]is False for key in ('active','selected_turn_uncertain','unsafe_failure')))
    ordinary._usage(base['usage'],len(rows));_known_skill(context,facts,value)
    observed,counts=_session_evidence(value['evidence'],old['evidence'],dependency,value['skill'])
    data._children(value['children'],observed,counts,dependency,value['skill'])
    rc._require(value['children']==old['children'] and value['native_policy']==old['native_policy']=={
        'native_effort_profile':'','native_policy_identity':'','task_policy':None} and
        base['native_effort_profile']=='' and base['native_policy_identity']=='' and
        'applied_effort'not in base and 'applied_policy'not in base)
    return value


@dataclass(frozen=True,init=False)
class CurrentSelectedContinuation:
    predecessor: object
    evidence_json: bytes

    def __init__(self,predecessor,evidence,*,_seal=None):
        rc._require(_seal is _SEAL and type(predecessor)is history.SelectedPredecessor)
        object.__setattr__(self,'predecessor',predecessor);object.__setattr__(self,'evidence_json',rc.go_json(evidence))

    def recheck(self,plan):
        fresh=observe(self.predecessor,plan)
        rc._require(fresh.evidence_json==self.evidence_json)


def observe(predecessor,plan):
    rc._require(type(predecessor)is history.SelectedPredecessor)
    context=predecessor.context
    with capture._read_deadline(context.deadline),predecessor.ledger._read_before_end():
        predecessor.recheck_local(plan)
        value=rc._rpc(context.port._descriptor,{'operation':'get_current_selected_native_continuation_v1'},context.deadline)
        _validate(value,predecessor)
        context.recheck_local()
        predecessor.recheck(plan)
        return CurrentSelectedContinuation(predecessor,value,_seal=_SEAL)
