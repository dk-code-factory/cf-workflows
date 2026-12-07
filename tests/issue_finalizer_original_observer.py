"""Pre-recovery observer only: real private SQL cuts, never engine effects."""
from collections import Counter
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sqlite3
import time

from cf_workflows import admission,issue_assessment_recovery
from tests import issue_uncertain_absent_runtime as cuts


def require(value,message):
    if not value:raise AssertionError(message)

def decoded(row):return json.loads(row['record'])
def stamp(value):return datetime.fromisoformat(value.replace('Z','+00:00'))

def check(data,operations,root,plan_identity,attempted,namespace,caller_end_ns,calls):
    """Join actual engine records and retained application receipt; no SQL repair."""
    namespace=Path(namespace)
    selected=[r for r in data['runs']if r['id']==root];require(len(selected)==1,'original root absent')
    run=decoded(selected[0]);require(run['status']=='succeeded','original root not succeeded')
    persisted=json.loads(selected[0]['snapshot'])['caller_deadline']['end_ns']
    require(type(persisted)is int and 0<persisted<=caller_end_ns,'original root end differs')
    require(bool(calls) and all(type(v['caller_deadline']['end_ns'])is int and
        0<v['caller_deadline']['end_ns']<=persisted and v['runtime_owner']['run_id']==root
        for v in calls),'actual helper end/owner exceeds persisted original root bound')
    journal=json.loads(attempted)
    require(journal['attempted']is True and journal['workflow']['expected_identity']==plan_identity,
        'original attempted journal differs')
    actions=[decoded(r)for r in data['action_attempts']if decoded(r)['context']['run_id']==root and
        decoded(r)['context']['job_id']=='finalize_assessments']
    require(Counter(a['context']['step_id']for a in actions)==Counter(finalize=1,commit_finalization=1),
        'original two finalizer actions differ')
    close=next(a for a in actions if a['context']['step_id']=='finalize')
    commit=next(a for a in actions if a['context']['step_id']=='commit_finalization')
    for a in actions:
        require(a['state']=='completed' and a['attempt']['status']=='succeeded' and
            a['context']['run_id']==root and a['context']['attempt_id']==a['attempt']['id'] and
            a['context']['iteration']>=1,'original finalizer physical completion differs')
    require(close['context']['iteration']==commit['context']['iteration'] and
        stamp(close['attempt']['finished_at'])<=stamp(commit['attempt']['started_at']),
        'original finalizer source order differs')
    require(close['input']['operation']=='issue_alternatives_finalize' and
        commit['input']['operation']=='issue_alternatives_commit_finalization',
        'original finalizer operations differ')
    output=close['result']['output']
    require(commit['input']['payload']['closure']==output and commit['result']['output']==output,
        'captured finalizer output/commit differs')
    require(output['finalized']is True and output['disposal']=='held','finalizer closure differs')
    scope=output['native_handles'];require(scope['finalized']is True and scope['root_run_id']==root and
        scope['native_plan_identity']==plan_identity,'original finalizer scope differs')
    for key in ('scope_digest','capture_identity'):
        require(type(scope[key])is str and len(scope[key])==64,'original scope identity differs')
    terminal=json.loads((namespace/output['terminal']).read_bytes())
    require(len(terminal['attempts'])==5,'original five reports differ')
    owner=json.loads((namespace/terminal['owner']).read_bytes())
    require(owner['root_run_id']==root and owner['native_plan_identity']==plan_identity and
        owner['package']==journal['binding']['identity'],'original owner association differs')
    require(json.loads((namespace/terminal['source']).read_bytes())['plan']['pr']is None,'issue became PR')
    pair=[r for r in operations if r['kind']in ('issue_alternatives_finalize','issue_assessment_finalization')]
    require(Counter(r['kind']for r in pair)==Counter(issue_alternatives_finalize=1,issue_assessment_finalization=1) and
        all(r['state']=='complete'for r in pair),'ordinary finalization receipt/intent incomplete')
    ordinary=next(r for r in pair if r['kind']=='issue_alternatives_finalize')
    intent=next(r for r in pair if r['kind']=='issue_assessment_finalization')
    receipt=output['receipt']
    require(ordinary['id']==receipt['operation'] and ordinary['input']==receipt['input'] and
        intent['result']==receipt['intent'],'ordinary receipt/intent association differs')
    saved=json.loads((namespace/ordinary['result']).read_bytes())
    require(saved['operation']==ordinary['id'] and saved['result']['output']==output,
        'committed ordinary result differs')
    require(not any(r['kind']in ('issue_assessment_disposition','issue_alternatives_dispose_finalized')for r in operations),
        'disposition entered original finalizer component')
    require((namespace/'issue-assessments').is_dir() and
        bool(list((namespace/'issue-assessments').glob('*/issue.alignment.sqlite'))),
        'original assessment scratch absent')
    natives=[r for r in data['attempts']if decoded(r).get('agent_task')]
    require(len(natives)==5 and all(r['status']=='succeeded'for r in natives),'original native attempts differ')
    attempts={r['id']:r for r in natives}
    require({h['attempt_id']for h in scope['handles']}==set(attempts) and len(scope['handles'])==5,
        'closed handle/actual attempt association differs')
    require(len(data['workers'])==5 and all(r['status']=='closed'for r in data['workers']),
        'actual workers not closed; writer remains')
    require(len(data['messages'])==5,'actual five messages differ')
    messages={r['id']:decoded(r)for r in data['messages']};seen=set();sessions=[]
    for handle in scope['handles']:
        actual=attempts[handle['attempt_id']];record=decoded(actual)
        require(handle['closed']is True and handle['attempt_status']==actual['status'] and
            handle['agent']==record['agent_task']['agent'] and
            handle['message_owner_attempt_id']==(record.get('task_attempt_id')or actual['id']),
            'actual handle ownership/cleanup differs')
        if handle['message_owner_attempt_id']!=handle['attempt_id']:
            require(handle['messages']==[],'recovery alias claims other messages')
        for m in handle['messages']:
            require(m['message_id']not in seen and m['message_id']in messages,'message duplicate/foreign')
            seen.add(m['message_id']);a=messages[m['message_id']]
            require(a['status']=='succeeded' and m['generation']==a.get('execution_generation',0) and
                m['status']==a['status'] and m['terminal']is True and m['cleanup_confirmed']is True and
                m['session_fingerprint']==hashlib.sha256(a['result']['session_id'].encode()).hexdigest(),
                'actual historical message terminal/cleanup differs')
            sessions.append(a['result']['session_id'])
    require(seen==set(messages) and len(set(sessions))==5 and all(sessions),'five original sessions differ')
    require({r['worker_id']for r in data['native_handle_workers']if r['scope_id']==scope['scope_digest']}==
        {r['id']for r in data['workers']},'closed worker scope fence differs')
    scopes=[r for r in data['native_handle_scopes']if r['id']==scope['scope_digest']]
    require(len(scopes)==1,'original durable finalizer scope absent')
    durable=decoded(scopes[0]);require(durable['root_run_id']==root and
        durable['native_plan_identity']==plan_identity and durable['capture_identity']==scope['capture_identity'] and
        durable['job']=='finalize_assessments' and durable['step']=='finalize','durable scope source differs')
    return {'kind':'actual-original-finalizer-before-recovery','root':root,
        'finalize_action':close,'commit_action':commit,'native_handles':scope,'sessions':sessions,
        'ordinary_rows':pair,'persisted_original_end_ns':persisted,'caller_end_ns':caller_end_ns,
        'actual_helper_end_ns':[v['caller_deadline']['end_ns']for v in calls]}


def observe(case,workspace,namespace,root,plan_identity,attempted,end,calls):
    require(time.monotonic()<end,'same original finalizer observer end exhausted')
    data=cuts.engine(workspace,end)
    # Use the same version/byte-fenced private-copy reader for the application DB.
    import dk_pr_fix  # Original test helper path setup only.
    from prfix.core import ledger_path
    with issue_assessment_recovery._read_store(ledger_path(namespace,'original_issue'))as (db,cut):
        db.row_factory=sqlite3.Row
        operations=[dict(r)for r in db.execute('SELECT * FROM operations ORDER BY rowid')]
    require(time.monotonic()<end,'same original finalizer observer end exhausted')
    proof=check(data,operations,root,plan_identity,attempted,namespace,int(end*1e9),calls)
    require(time.monotonic()<end,'same original finalizer observer end exhausted')
    # Reuse the already qualified SQLite-BLOB inventory writer without mutation.
    cuts._write_original_injury_inventory(case.base/'actual original finalizer inventory.json',{
        'kind':'historical-observation-no-authority','proof':proof,
        'scope_fences':data['native_handle_scopes'],'worker_fences':data['native_handle_workers']})
    require(time.monotonic()<end,'same original finalizer observer end exhausted')
    return proof
