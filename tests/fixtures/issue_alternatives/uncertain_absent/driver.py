"""One fixed post-rmdir original transaction fault; no runtime authority."""
import io
import json
from pathlib import Path
import runpy
import sys
observe=runpy.run_path(str(Path(__file__).with_name('observer.py')))['observe']

# The sole entry calls run with a literal; no caller/env injection option.
def run(injury):
    if injury!='post-rmdir-rollback':raise ValueError('fixed injury required')
    spec_path,operation,actual_socket=sys.argv[1:];raw=sys.stdin.read((1<<20)+1)
    if len(raw.encode())>1<<20:raise ValueError('original helper envelope bound')
    envelope=json.loads(raw);spec=json.loads(Path(spec_path).read_bytes());sys.path.insert(0,spec['helpers'])
    import action
    from prfix import issue_disposition, runtime_controls, core, capture, issue_deadline
    original=action.handle;control=Path(spec['workspace'])/'.git/cf-fixture/uncertain-absent-control'
    def dispatch(selected,request,root=None,provider=None):
        if request!=envelope:raise ValueError('original helper envelope changed')
        invoked=request.get('input',{}).get('operation') if selected=='invoke' else selected
        if invoked!='issue_alternatives_dispose_finalized':return original(selected,request,root,provider)
        if selected!='invoke':raise ValueError('original invoke envelope required')
        inputs=request['input']['payload'];plan=action.app.load_plan(root,inputs['plan'])
        with observe(runtime_controls,issue_disposition,core,capture,issue_deadline,control,request) as response:
            return response(issue_disposition.handle(root,plan,inputs,request))
    action.handle=dispatch;helper=Path(__file__).with_name('original_helper.py')
    sys.argv=[str(helper),spec_path,operation,actual_socket];sys.stdin=io.StringIO(raw)
    runpy.run_path(str(helper),run_name='__main__')
