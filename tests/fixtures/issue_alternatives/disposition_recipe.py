"""One fixed derived race graph; never a public workflow or caller option."""
import ast
import copy
import hashlib
import json
from pathlib import Path
import shutil

import yaml
from cf_workflows import dk_pr_fix, package

ROOT='workflows/issue-alternatives-repository.yml'


def stage(destination):
    destination=Path(destination);shutil.copytree(package.ROOT,destination)
    path=destination/ROOT;before=path.read_bytes();graph=yaml.safe_load(before)
    jobs=graph['jobs'];final=jobs['finalize_assessments']
    if final['if']!='${{ false }}' or [step['id'] for step in final['steps']]!=['finalize','commit_finalization']:
        raise ValueError('original held finalize/commit association differs')
    close,commit=final['steps']
    if close['native-handles']!='close-direct-needs-v1' or commit['input']['payload']['closure']!='${{ steps.finalize.outputs }}':
        raise ValueError('original finalizer source differs')
    final['if']='${{ true }}'
    final['steps'].append({'id':'disposition_gate','uses':'input/wait','with':{
        'prompt':'Release the fixed original assessment disposition component',
        'evidence-id':'issue-original-disposition-v1','payload':{'component':'issue-original-disposition-v1'}}})
    dispose=copy.deepcopy(commit);dispose.update(id='dispose',**{
        'native-handles':'inspect-prior-finalizer-v1','finalizer-step':'finalize'})
    dispose['input']['operation']='issue_alternatives_dispose_finalized'
    del dispose['input']['payload']['closure']
    final['steps'].append(dispose)
    # Host input/wait cannot live in a shared-container job. Preserve the
    # original physical job/step association with separate Docker actions.
    files=final.pop('container')['files']
    image='docker://ghcr.io/fixture/helper@sha256:'+'a'*64
    for step in final['steps']:
        if step.get('protocol')!='action-v1':continue
        if step.pop('argv')!=['python3','-B','/actions/helpers/action.py','invoke']:
            raise ValueError('fixed original helper command differs')
        step.update(uses=image,files=copy.deepcopy(files),**{'with':{
            'entrypoint':'python3','args':'-B /actions/helpers/action.py invoke'}})
    jobs['writer_reentry']={'needs':['analysis'],'uses':'workflows/component-writer-reentry.yml',
        'with':{'plan':'${{ needs.analysis.outputs.plan }}','task':'${{ needs.analysis.outputs.task }}'},
        'secrets':{'github_token':'${{ secrets.github_token }}'}}
    writer=destination/'workflows/component-writer-reentry.yml'
    writer.write_bytes(Path(__file__).with_name('writer_reentry.yml').read_bytes())
    descriptor=destination/'plugin.yaml';text=descriptor.read_text()
    anchor='  - workflows/issue-alternatives-repository.yml\n'
    if text.count(anchor)!=1:raise ValueError('private original root resource differs')
    descriptor.write_text(text.replace(anchor,anchor+'  - workflows/component-writer-reentry.yml\n'))
    after=yaml.safe_dump(graph,sort_keys=False).encode();path.write_bytes(after)
    root_sha=hashlib.sha256(after).hexdigest()
    # Only this owned generated root joins the existing finite commit allowlist.
    source=destination/'workflows/helpers/prfix/issue_finalization_commit.py'
    lines=source.read_text().splitlines(keepends=True)
    indexes=[i for i,line in enumerate(lines) if line.startswith('ROOT_SOURCE_HASHES=')]
    if len(indexes)!=1:raise ValueError('finite receipt source binding differs')
    index=indexes[0];original=ast.literal_eval(lines[index].split('=',1)[1])
    if type(original) is not tuple or len(original)!=2 or any(type(v) is not str or len(v)!=64 for v in original):
        raise ValueError('original receipt root allowlist differs')
    lines[index]='ROOT_SOURCE_HASHES='+repr((*original,root_sha))+'\n';source.write_text(''.join(lines))
    manifest=destination/'skill-graph.json';records=json.loads(manifest.read_bytes())
    if records[ROOT]['sha256']!=hashlib.sha256(before).hexdigest():raise ValueError('original root graph differs')
    for file in (path,writer):
        raw=file.read_bytes();records[file.relative_to(destination).as_posix()]={
            'sha256':hashlib.sha256(raw).hexdigest(),'document':yaml.safe_load(raw)}
    manifest.write_text(json.dumps(records,ensure_ascii=False,separators=(',',':'))+'\n')
    dk_pr_fix.write_closure(destination);package.check(destination)
    return {'version':1,'kind':'issue-original-writer-disposition-derived-v1','workflow':ROOT,
        'before_sha256':hashlib.sha256(before).hexdigest(),'after_sha256':root_sha,
        'writer_sha256':hashlib.sha256(writer.read_bytes()).hexdigest(),
        'gate_ids':['issue-original-writer-reentry-v1','issue-original-disposition-v1'],
        'original_caller_seconds':180,'piece_seconds':240,'audit_seconds':2,'transaction_hold_seconds':0.5,
        'public_activation':False,'runtime':'unrun'}
