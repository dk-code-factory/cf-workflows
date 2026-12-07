"""One fixed same-job disposal recovery recipe; public source remains held."""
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
    final=graph['jobs']['finalize_assessments']
    if final['if']!='${{ false }}' or final['needs']!=['analysis'] or [s['id'] for s in final['steps']]!=['finalize','commit_finalization']:
        raise ValueError('original held finalize/commit source differs')
    close,commit=final['steps']
    if close['native-handles']!='close-direct-needs-v1' or commit['input']['payload']['closure']!='${{ steps.finalize.outputs }}':
        raise ValueError('original finalizer association differs')
    final['if']='${{ true }}';dispose=copy.deepcopy(commit)
    dispose.update(id='dispose',**{'native-handles':'inspect-prior-finalizer-v1','finalizer-step':'finalize'})
    dispose['input']['operation']='issue_alternatives_dispose_finalized';del dispose['input']['payload']['closure']
    final['steps'].append(dispose);files=final.pop('container')['files']
    for step in final['steps']:
        if step.pop('argv')!=['python3','-B','/actions/helpers/action.py','invoke']:
            raise ValueError('fixed original action argv differs')
        step.update(uses='docker://ghcr.io/fixture/helper@sha256:'+'a'*64,files=copy.deepcopy(files),
            **{'with':{'entrypoint':'python3','args':'-B /actions/helpers/action.py invoke'}})
    after=yaml.safe_dump(graph,sort_keys=False).encode();path.write_bytes(after);root_sha=hashlib.sha256(after).hexdigest()
    source=destination/'workflows/helpers/prfix/issue_finalization_commit.py';lines=source.read_text().splitlines(keepends=True)
    indexes=[i for i,line in enumerate(lines) if line.startswith('ROOT_SOURCE_HASHES=')]
    if len(indexes)!=1:raise ValueError('finite root declaration differs')
    index=indexes[0];original=ast.literal_eval(lines[index].split('=',1)[1])
    if type(original) is not tuple or len(original)!=2:raise ValueError('original finite root declaration differs')
    lines[index]='ROOT_SOURCE_HASHES='+repr((*original,root_sha))+'\n';source.write_text(''.join(lines))
    manifest=destination/'skill-graph.json';records=json.loads(manifest.read_bytes())
    if records[ROOT]['sha256']!=hashlib.sha256(before).hexdigest():raise ValueError('original root graph differs')
    records[ROOT]={'sha256':root_sha,'document':graph};manifest.write_text(json.dumps(records,ensure_ascii=False,separators=(',',':'))+'\n')
    dk_pr_fix.write_closure(destination);package.check(destination)
    return {'version':1,'kind':'issue-original-disposition-recovery-derived-v1','before_sha256':hashlib.sha256(before).hexdigest(),
        'after_sha256':root_sha,'jobs_unchanged':True,'extra_native_tasks':0,'steps':['finalize','commit_finalization','dispose'],
        'original_caller_seconds':180,'piece_seconds':240,'authenticated_read_seconds':2,'public_activation':False}
