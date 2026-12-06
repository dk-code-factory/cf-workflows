#!/usr/bin/env python3
"""Genuine task-state socket/owned mount, actual original preparation helper.

Only remote PR observations are deterministic fixture data. No provider, native,
container, semantic acceptance or application claim runs through this wrapper.
"""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import sys

sys.dont_write_bytecode=True
MODES=('prepare','reentry','checkpoint','changed-checkpoint','changed-input','foreign-request',
       'stale-owner','expired','changed-mount','final-revoked')


def execute(envelope,*,actions,socket,state,workspace,mode):
    sys.path.insert(0,str(actions/'helpers'))
    from prfix import core,preparation,ordinary_inputs,runtime_controls as rc
    rc._require(mode in MODES)
    value=envelope['input']['payload']['component']
    rc._keys(value,('request','controls','snapshot','snapshot_reference','capsule_receipt'))
    original=rc.strict_json(rc.go_json(envelope))
    request=copy.deepcopy(value['request']);controls=copy.deepcopy(value['controls'])
    if mode=='changed-input':controls['reviewers'][1]['agent']['reasoning_effort']='high'
    if mode=='foreign-request':request['instructions']+=' foreign'
    state.mkdir(mode=0o700,exist_ok=True);os.environ[core.STATE_ENV]=str(state)
    core.state_directory(workspace,create=True)
    reference=core.artifact(workspace,request)
    if mode!='foreign-request':rc._require(reference==value['snapshot_reference'])
    before_receipts=sorted(path.name for path in (state/'preparations').glob('*.json'))
    original_rpc=rc._rpc;operations=[];ends=[];last_current=None
    def rpc(descriptor,query,end):
        nonlocal last_current
        operations.append(query['operation']);ends.append(end)
        result=original_rpc(descriptor,query,end)
        if query['operation']=='get_current_run':last_current=copy.deepcopy(result)
        return result
    rc._rpc=rpc
    # Exercise the real production from_engine_envelope call without allowing it
    # to select a different descriptor or constructor. This fixture remaps only
    # the fixed /engine-task-state socket alias onto its actual host endpoint.
    original_factory=rc.RuntimeComponentPort.from_engine_envelope.__func__
    def factory(cls,got):
        rc._require(rc.go_json(got)==rc.go_json(original))
        checked=original_factory(cls,got)
        checked._descriptor={**checked._descriptor,'socket':socket}
        if mode=='stale-owner':checked._owner={**checked._owner,'generation':checked._owner['generation']+1}
        if mode=='expired':checked._caller_end_ns=1
        original_deadline=checked._inspection_deadline
        def inspection_deadline(*args,**kwargs):
            nonlocal started
            end=original_deadline(*args,**kwargs)
            started=rc.time.monotonic_ns()
            return end
        checked._inspection_deadline=inspection_deadline
        return checked
    rc.RuntimeComponentPort.from_engine_envelope=classmethod(factory)
    class Remote:
        def capture(self,pr):
            rc._require(pr['url']==value['request']['pr'])
            repository=pr['owner']+'/'+pr['name'];snapshot=value['snapshot']
            return {'metadata':{'html_url':pr['url'],'number':pr['number'],'state':'open','merged':False,'draft':False,
                'title':'Ordinary capsule fixture','body':'Explicit deterministic remote response.',
                'user':{'id':1,'login':'fixture-owner'},
                'head':{'sha':snapshot['head'],'ref':'fixture-head','repo':{'full_name':repository}},
                'base':{'sha':snapshot['head'],'ref':'fixture-base','repo':{'full_name':repository}}},
                'viewer':{'id':1,'login':'fixture-owner'},'comments':[],'reviews':[],'inline':[],'threads':[]}
    call={'phase':original['phase'],'context':original['context'],'input':{'snapshot':reference,'controls':controls}}
    if mode in ('checkpoint','changed-checkpoint'):
        checkpoint=copy.deepcopy(original['checkpoint'])
        rc._require(checkpoint['result']==json.loads((state/'original-result.json').read_bytes()))
        if mode=='changed-checkpoint':checkpoint['result']['evidence']['input']='0'*64
        call['checkpoint']=checkpoint
    refusal=mode in ('changed-input','foreign-request','stale-owner','expired','changed-mount','final-revoked')
    started=rc.time.monotonic_ns();error=None;result=None
    try:
        result=preparation.handle('prepare',call,workspace,Remote(),engine_envelope=original)
    except (ValueError,OSError) as exc:
        if not refusal:raise
        error=type(exc).__name__
    finally:
        rc._rpc=original_rpc
        rc.RuntimeComponentPort.from_engine_envelope=classmethod(original_factory)
    receipts=sorted(path.name for path in (state/'preparations').glob('*.json'))
    if refusal:
        rc._require(error is not None and result is None and receipts==before_receipts)
        return {'kind':'cf-ordinary-input-capsule-refusal-v1','execution_authority':'none',
            'mode':mode,'refused':True,'error_type':error,'operations':operations,'preparation_receipts':len(receipts)}
    rc._require(error is None and type(result) is dict)
    if mode in ('checkpoint','changed-checkpoint'):
        rc._require(result['valid']==(mode=='checkpoint') and receipts==before_receipts)
        return {'kind':'cf-ordinary-input-capsule-checkpoint-v1','execution_authority':'none',
            'mode':mode,'valid':result['valid'],'operations':operations,'preparation_receipts':len(receipts)}
    saved=result['result'];rc._require(saved['evidence']['ordinary_inputs']==value['capsule_receipt'])
    plan=core.read_artifact(workspace,saved['output']['plan'])
    rc._require(plan['snapshot']['head']==value['snapshot']['head'] and
        plan['snapshot']['local_tree']==value['snapshot']['local_tree'])
    reviews=[task for task in plan['tasks'] if task['kind']=='review']
    rc._require(len(reviews)==3 and reviews[0]['agent']=={'reasoning_effort':'high'} and
        reviews[1]['agent']=={'model':'gpt-5.4-mini','reasoning_effort':'low'} and
        'agent' not in reviews[2] and 'native_control' not in reviews[2])
    verifier=next(task for task in plan['tasks'] if task['id']=='finding_verification')
    rc._require('agent' not in verifier and 'native_control' not in verifier)
    with core.Ledger(workspace,plan['logical_run'],plan['pr']['url']) as ledger:
        claims=ledger.db.execute('SELECT count(*) FROM claims').fetchone()[0]
        accepted=ledger.db.execute('SELECT count(*) FROM accepted_reports').fetchone()[0]
    rc._require(claims==accepted==0 and len(receipts)==1 and ends and len(set(ends))==1)
    if mode=='prepare':core.atomic_json(state/'original-result.json',saved)
    else:rc._require(json.loads((state/'original-result.json').read_bytes())==saved)
    return {'kind':'cf-ordinary-input-capsule-prepared-v1','execution_authority':'none','mode':mode,
        'original_result_sha256':core.digest(saved),'plan':saved['output']['plan'],'plan_sha256':core.digest(plan),
        'capsule_receipt':saved['evidence']['ordinary_inputs'],'action_result':saved,'current_run':last_current,'operations':operations,
        'reader':{'started_ns':started,'finished_ns':rc.time.monotonic_ns(),'end_ns':int(ends[0]*1_000_000_000),
            'caller_end_ns':original['caller_deadline']['end_ns'],'cap_ns':2_000_000_000},
        'review_tasks':[{'id':task['id'],'agent':task.get('agent'),'native_control':task.get('native_control')} for task in reviews],
        'verifier':{'id':verifier['id'],'definition':verifier['definition']},'claims':claims,'accepted_reports':accepted,
        'preparation_receipts':len(receipts),'remote_observation':'scripted-remote-response-original-full-capture'}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('actions-root','state-root','workspace'):parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--socket',required=True);parser.add_argument('--mode',choices=MODES,required=True)
    args=parser.parse_args()
    from_path=args.actions_root/'helpers';sys.path.insert(0,str(from_path))
    from prfix import runtime_controls as rc
    envelope=rc.strict_json(sys.stdin.buffer.read(rc.MAX_BYTES+1))
    print(json.dumps(execute(envelope,actions=args.actions_root,socket=args.socket,state=args.state_root,
        workspace=args.workspace,mode=args.mode),sort_keys=True))


if __name__=='__main__':main()
