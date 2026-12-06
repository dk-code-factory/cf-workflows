"""Fixed derived finalizer-only source recipe; never an installed option."""
import hashlib
import json
import shutil
import yaml
from cf_workflows import dk_pr_fix, package
ROOT="workflows/issue-alternatives-repository.yml"

def source_variant(destination):
    """One fixed test recipe; neither caller options nor installed bytes enable it."""
    shutil.copytree(package.ROOT,destination)
    path=destination/ROOT;before=path.read_bytes()
    marker=b'    if: ${{ false }}\n'
    if before.count(marker)!=1:raise ValueError('original finalizer hold differs')
    after=before.replace(marker,b'    if: ${{ true }}\n')
    path.write_bytes(after)
    graph=destination/'skill-graph.json';value=json.loads(graph.read_bytes())
    if value[ROOT]['sha256']!=hashlib.sha256(before).hexdigest():raise ValueError('original graph record differs')
    value[ROOT]={'sha256':hashlib.sha256(after).hexdigest(),'document':yaml.safe_load(after)}
    graph.write_text(json.dumps(value,ensure_ascii=False,separators=(',',':'))+'\n')
    dk_pr_fix.write_closure(destination);package.check(destination)
    return {'kind':'original-issue-finalizer-component-v1','workflow':ROOT,
        'before_sha256':hashlib.sha256(before).hexdigest(),'after_sha256':hashlib.sha256(after).hexdigest(),
        'changes':['jobs.finalize_assessments.if: false -> true'],'disposal':'held'}
