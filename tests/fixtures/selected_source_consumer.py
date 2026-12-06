#!/usr/bin/env python3
"""Explicit host socket/mount boundary for authenticated selected component."""
import argparse
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--actions-root', type=Path, required=True)
    parser.add_argument('--socket', required=True)
    parser.add_argument('--mode', choices=('selected', 'selected-stale-owner', 'selected-expired',
                        'selected-remap', 'selected-final-revoked', 'selected-prepare'), required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.actions_root / 'helpers'))
    from prfix import runtime_controls as rc, selected_runtime
    envelope = rc.strict_json(sys.stdin.buffer.read(rc.MAX_BYTES + 1))
    port = rc.RuntimeComponentPort.from_engine_envelope(envelope)
    port._descriptor = {**port._descriptor, 'socket': args.socket}
    started_ns = rc.time.monotonic_ns()
    original_deadline, read_end = port._inspection_deadline, []
    def inspection_deadline(*args, **kwargs):
        nonlocal started_ns
        end = original_deadline(*args, **kwargs)
        started_ns = rc.time.monotonic_ns()
        read_end.append(end)
        return end
    port._inspection_deadline = inspection_deadline
    value = envelope['input']['payload']['component']
    rc._keys(value, ('plan', 'task', 'assignment', 'call', 'inputs'),
             ('preparation',) if args.mode=='selected-prepare' else ())
    if args.mode == 'selected-stale-owner': port._owner = {**port._owner, 'generation': port._owner['generation'] + 1}
    if args.mode == 'selected-expired': port._caller_end_ns = 1
    original_rpc, operations = rc._rpc, []
    def rpc(descriptor, query, end):
        operations.append(query['operation'])
        if args.mode == 'selected-remap' and query['operation'] == 'inspect_selected_component_controls_v1':
            query = rc.strict_json(rc.go_json(query))
            inputs = query['component']['inputs']
            [name] = [key for key in inputs if key.startswith('supplied_') and key != 'supplied_bindings']
            inputs[name] = {'directory': '/foreign/selected-skill'}
        return original_rpc(descriptor, query, end)
    rc._rpc = rpc
    try:
        candidate=None
        if args.mode=='selected-prepare':
            result,candidate=prepare_mounted(port,value['preparation'],args.actions_root)
        else:
            result = selected_runtime.inspect_retained(port, value['plan'], value['task'], value['assignment'], value['call'],
                original_inputs=value['inputs'], _actions_root=args.actions_root)
    except rc.RuntimeUnavailable:
        if args.mode in ('selected','selected-prepare'): raise
        expected = {'selected-expired': [], 'selected-stale-owner': ['get_current_run'],
            'selected-remap': ['get_current_run', 'get_current_source_closure_v1', 'inspect_selected_component_controls_v1'],
            'selected-final-revoked': ['get_current_run', 'get_current_source_closure_v1',
                'inspect_selected_component_controls_v1', 'get_current_run']}
        rc._require(operations == expected[args.mode])
        print(json.dumps({'kind': 'cf-retained-selected-refusal-fixture-v1', 'execution_authority': 'none',
            'injury': args.mode, 'refused': True, 'operations': operations,
            'caller_end_ns': envelope['caller_deadline']['end_ns']}, sort_keys=True))
        return
    rc._require(args.mode in ('selected','selected-prepare') and operations == ['get_current_run', 'get_current_source_closure_v1',
                'inspect_selected_component_controls_v1', 'get_current_run'])
    evidence = rc.strict_json(result.evidence_json)
    projection = rc.strict_json(result.projection_json)
    print(json.dumps({'kind': 'cf-retained-selected-component-fixture-v1', 'execution_authority': 'none',
        'source': rc.strict_json(result.source_json), 'task': projection['task'], 'binding': projection['binding'],
        'definition_sha256': evidence['controls']['definition_sha256'], 'coordinate': evidence['coordinate'],
        'controls': evidence['controls'], **({'prepared':candidate} if candidate is not None else {}), 'reader': {'started_ns': started_ns,
            'finished_ns': rc.time.monotonic_ns(), 'end_ns': int(read_end[0] * 1_000_000_000),
            'caller_end_ns': envelope['caller_deadline']['end_ns'], 'cap_ns': 2_000_000_000}},
        ensure_ascii=False, sort_keys=True))


def prepare_mounted(port, value, actions):
    """Explicit deterministic Git/remote observation fixture, no provider turn."""
    import base64
    import os
    import subprocess
    import tempfile
    from prfix import runtime_controls as rc, selected_prepare, capture, core
    rc._keys(value,('request','controls','task','payload','snapshot','repository_bundle'))
    raw=base64.b64decode(value['repository_bundle'],validate=True)
    rc._require(len(raw)<=1<<20)
    with tempfile.TemporaryDirectory(prefix='cf-selected-prepare-') as directory:
        base=Path(directory);bundle=base/'repository.bundle';bundle.write_bytes(raw)
        root=base/'target'
        subprocess.run(['git','clone','-q',str(bundle),str(root)],check=True,timeout=2,capture_output=True)
        def git(*args):
            return subprocess.check_output(['git','-C',str(root),*args],timeout=2,text=True).strip()
        git('config','user.name','Fixture');git('config','user.email','fixture@example.invalid')
        snapshot={'head':git('rev-parse','HEAD'),'local_tree':git('rev-parse','HEAD^{tree}'),'paths':['AGENTS.md']}
        rc._require(snapshot==value['snapshot'])
        # Only the remote service response is scripted. The original full
        # capture (including all Git observations) and compiler run unchanged.
        class Remote:
            def capture(self,pr):
                rc._require(pr['url']==value['request']['pr'])
                repository=pr['owner']+'/'+pr['name']
                return {'metadata':{'html_url':pr['url'],'number':pr['number'],'state':'open','merged':False,
                    'draft':False,'title':'Selected component fixture','body':'Explicit scripted remote response.',
                    'user':{'id':1,'login':'fixture-owner'},
                    'head':{'sha':snapshot['head'],'ref':'fixture-head','repo':{'full_name':repository}},
                    'base':{'sha':snapshot['head'],'ref':'fixture-base','repo':{'full_name':repository}}},
                    'viewer':{'id':1,'login':'fixture-owner'},'comments':[],'reviews':[],'inline':[],'threads':[]}
        (base/'state').mkdir(mode=0o700)
        os.environ[core.STATE_ENV]=str(base/'state')
        prepared=selected_prepare.prepare_initial(port,root,value['request'],value['controls'],
            task=value['task'],payload=value['payload'],provider=Remote(),_actions_root=actions)
        rc._require(type(prepared) is selected_prepare.SelectedPreparedInitial)
        candidate=rc.strict_json(prepared.candidate_json)
        plan=candidate['plan'];task=candidate['task'];call=candidate['call']
        rc._require(core.digest({k:v for k,v in plan.items() if k!='fingerprint'})==plan['fingerprint'] and
            core.read_artifact(root,candidate['result']['plan'])==plan and call['task_input']==candidate['assignment'])
        with core.Ledger(root,plan['logical_run'],plan['pr']['url']) as ledger:
            rc._require(ledger.db.execute('SELECT count(*) FROM claims').fetchone()[0]==0 and
                        ledger.db.execute('SELECT count(*) FROM accepted_reports').fetchone()[0]==0)
        return prepared.initial_evidence,{'kind':candidate['kind'],'execution_authority':'none',
            'plan':candidate['result']['plan'],'plan_sha256':core.digest(plan),'fingerprint':plan['fingerprint'],
            'task':task['id'],'assignment_sha256':core.digest(candidate['assignment']),
            'call_sha256':core.digest(call),'helper_manifest_sha256':core.digest(plan['helper_manifest']),
            'local_git_head':snapshot['head'],'local_git_tree':snapshot['local_tree'],
            'claims':0,'accepted_reports':0,'remote_observation':'scripted-remote-response-original-full-capture'}


if __name__ == '__main__': main()
