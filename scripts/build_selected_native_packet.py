#!/usr/bin/env python3
"""Freeze original CF calls for the separate stock-native loopback component.

No native binary is executed. Structural/semantic fixture admission remains
explicitly scripted; the original compiler, Git capture and assignment readers
produce the packet. This packet grants no public workflow authority.
"""
import argparse
import base64
import copy
import hashlib
import importlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'tests')]
sys.dont_write_bytecode=True
from scripts.build_selected_source_request import build


def freeze(output, *, child=False):
    output=Path(output).absolute()
    prepared=build(output,child=child,prepare=True)
    request=json.loads((output/'request.json').read_bytes())
    original=request['inputs']['component'];preparation=original['preparation']
    source=output/'stage/workflows/helpers/prfix'
    name='cf_native_packet_prfix'
    spec=importlib.util.spec_from_file_location(name,source/'__init__.py',submodule_search_locations=[str(source)])
    module=importlib.util.module_from_spec(spec);sys.modules[name]=module;spec.loader.exec_module(module)
    core=importlib.import_module(name+'.core');compiler=importlib.import_module(name+'.prepare')
    app=importlib.import_module(name+'.app');renderer=importlib.import_module(name+'.initial_candidate')
    runtime=importlib.import_module(name+'.selected_runtime');reader=importlib.import_module(name+'.selected_source')
    target=output/'compiler-target'
    subprocess.run(['git','clone','-q',str(output/'repository.bundle'),str(target)],check=True,timeout=2)
    def git(*args):return subprocess.check_output(['git','-C',str(target),*args],text=True,timeout=2).strip()
    git('config','user.name','Fixture');git('config','user.email','fixture@example.invalid')
    head=git('rev-parse','HEAD');tree=git('rev-parse','HEAD^{tree}')
    assert (head,tree)==(preparation['snapshot']['head'],preparation['snapshot']['local_tree'])
    class Remote:
        def capture(self,pr):
            assert pr['url']==preparation['request']['pr']
            repository=pr['owner']+'/'+pr['name']
            return {'metadata':{'html_url':pr['url'],'number':pr['number'],'state':'open','merged':False,
                'draft':False,'title':'Selected native component','body':'Scripted loopback fixture service metadata.',
                'user':{'id':1,'login':'fixture-owner'},
                'head':{'sha':head,'ref':'fixture-head','repo':{'full_name':repository}},
                'base':{'sha':head,'ref':'fixture-base','repo':{'full_name':repository}}},
                'viewer':{'id':1,'login':'fixture-owner'},'comments':[],'reviews':[],'inline':[],'threads':[]}
    state=output/'compiler-state';state.mkdir(mode=0o700)
    old=os.environ.get(core.STATE_ENV);os.environ[core.STATE_ENV]=str(state)
    try:
        definitions={role:(output/'stage/workflows/agents'/f'{role}.yaml').read_bytes()
                     for role in ('leaf','reviewer','verifier','fixer','audience')}
        result=compiler.prepare(target,preparation['request'],preparation['controls'],'f'*64,Remote(),definitions=definitions)
        plan=app.load_plan(target,result['plan'])
        contract,selected=reader.validate(runtime.native_controls._files(output/'stage'))
        selected_task=next(t for t in plan['tasks']if 'supplied_skill'in t)
        sibling=next(t for t in plan['tasks']if t['kind']=='review'and 'supplied_skill'not in t)
        verifier=next(t for t in plan['tasks']if t['id']=='finding_verification')
        rows={}
        with core.Ledger(target,plan['logical_run'],plan['pr']['url'])as ledger:
            for label,task in [('selected',selected_task),('sibling',sibling),('verifier',verifier)]:
                payload=copy.deepcopy(preparation['payload'])
                fingerprint=app._fingerprint(plan['snapshot'],task,ledger)
                if payload:fingerprint=core.digest([fingerprint,payload])
                invocation,_,claim=app._claim_route(ledger,plan,task,fingerprint)
                assignment=app._initial_assignment(target,Remote(),ledger,plan,task,plan['snapshot'],payload,claim,invocation)
                inputs={'plan':result['plan'],'task':task['id'],'turns':plan['turns'],'payload':payload}
                call={'plan':result['plan'],'claim':claim,'mode':'initial','definition':task['definition'],'agent':'',
                    'prompt':renderer.original_prompt(task),'task_input':copy.deepcopy(assignment),'round':0,
                    'publication':'','turns':plan['turns']}
                runtime.native_controls._associate_call(plan,task,assignment,call,inputs)
                if label=='selected':
                    projection=runtime.project(contract,selected,plan,task,assignment,call,inputs)
                    delivery=projection['delivery_call'];component=projection['component']
                else:
                    delivery={**copy.deepcopy(call),**{k:v for k,v in contract['inputs'].items()if k.startswith('supplied_')}}
                    component={'workflow':'workflows/native.yml','job':'initial','step':1}
                rows[label]={'task':task,'assignment':assignment,'call':call,'delivery_call':delivery,
                    'inputs':inputs,'component':component,'call_sha256':core.digest(call),
                    'assignment_sha256':core.digest(assignment)}
            assert all(ledger.db.execute('SELECT count(*) FROM '+t).fetchone()[0]==0 for t in ('claims','accepted_reports'))
        assert plan['turns']==8
        packet={'version':1,'kind':'cf-selected-stock-native-packet-v1','execution_authority':'none',
            'request':request,'source_component_request_sha256':prepared['request_sha256'],
            'source_contract_anchor':contract['anchor'],'source_native_sha256':hashlib.sha256((output/'stage/workflows/native.yml').read_bytes()).hexdigest(),
            'plan':plan,'plan_reference':result['plan'],'calls':rows,'required_child':child,
            'repository_bundle':base64.b64encode((output/'repository.bundle').read_bytes()).decode(),
            'local_head':head,'local_tree':tree,'claims':0,'accepted_reports':0,
            'cf_source_commit':subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
            'cf_source_dirty':bool(subprocess.check_output(['git','status','--porcelain'],cwd=ROOT)),
            'semantic_assessment':'scripted-fixture-only','remote_observation':'scripted-response-original-full-capture'}
        raw=(json.dumps(packet,ensure_ascii=False,separators=(',',':'))+'\n').encode()
        if len(raw)>16<<20:raise ValueError('native component packet exceeds finite16MiB bound')
        (output/'native-packet.json').write_bytes(raw)
        return {'kind':packet['kind'],'sha256':hashlib.sha256(raw).hexdigest(),'required_child':child,
                'source_request_sha256':prepared['request_sha256'],'native_sha256':packet['source_native_sha256']}
    finally:
        if old is None:os.environ.pop(core.STATE_ENV,None)
        else:os.environ[core.STATE_ENV]=old


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--required-child',action='store_true');args=parser.parse_args()
    print(json.dumps(freeze(args.out,child=args.required_child),sort_keys=True))
