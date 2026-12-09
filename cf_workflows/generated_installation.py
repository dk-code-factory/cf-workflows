"""Read-only verification of a toolchain-generated installed package for recovery."""
from . import persistence
import hashlib
import json
from pathlib import Path

from . import admission, derived_package, dk_pr_fix, package
from .installed_sessions import verify_source_installation

RECORD = 'host/cf_workflows/source-installation.json'
GENERATED = {'plugin.json','compatibility.json','scripts/agent-workflow','scripts/engine_bootstrap.py'}


def identity(root):
    """Bind the preserved developer closure and every immutable shipped byte/mode."""
    root=Path(root)
    files,directories=derived_package._files(root)
    dk_pr_fix._files(root)  # Retain the installation's bytecode/cache prohibition.
    read=lambda name: admission.read_file(root,name,'generated_installation')
    original=admission.load_json(read(RECORD))
    admission.require(isinstance(original,dict) and isinstance(original.get('descriptor'),str) and
        isinstance(original.get('entries'),dict) and all(isinstance(v,str) for v in original['entries'].values()),
        'generated_installation','invalid original descriptor or entry bytes')
    source_digest=verify_source_installation(root,read)
    package.validate_descriptor(package.parse_descriptor(original['descriptor'].encode()))
    descriptor=package.parse_descriptor(read('plugin.yaml'))
    closure=admission.load_json(read(dk_pr_fix.CLOSURE))
    admission.fields(closure,'generated_closure',('schema_version','kind','suite','workflow','entry','files'))
    admission.require(type(closure['schema_version']) is int and closure['schema_version']==1 and
        closure['kind']=='resource_closure' and closure['suite']==admission.SUITE and
        closure['workflow']==dk_pr_fix.WORKFLOW and closure['entry']==dk_pr_fix.ENTRY and
        isinstance(closure['files'],dict),'generated_closure','unsupported original staged closure')
    hosts=descriptor['hosts']
    generated=GENERATED|{'.'+host+'-plugin/plugin.json' for host in hosts}
    dispatchers={s['name']:s for s in descriptor['skills'] if 'host-dispatcher' in s}
    generated|={'dispatchers/'+name+'.json' for name in dispatchers}
    admission.require(set(files)==set(closure['files'])|{dk_pr_fix.CLOSURE}|generated,
        'generated_closure','shipped files differ from the original closure and declared generated assets')
    rewritten={'plugin.yaml':original['descriptor'].encode(),
        **{name:value.encode() for name,value in original['entries'].items()}}
    for name,digest in closure['files'].items():
        admission.require(package.local_path(name,'generated_closure')==name and
            isinstance(digest,str) and admission.SHA256.fullmatch(digest),
            'generated_closure','invalid staged file identity')
        content=rewritten.get(name,files[name][1])
        admission.require(hashlib.sha256(content).hexdigest()==digest,'generated_closure',
            'original staged file differs: '+name)
    # The existing build contract declares every shipped file and only its parents.
    resources={package.local_path(name,'generated_resources') for name in descriptor['resources']}
    members=set(files)-{'plugin.yaml'}
    parents={p.as_posix() for name in members for p in Path(name).parents if p.as_posix()!='.'}
    admission.require(members<=resources<=members|parents and set(directories)==parents,
        'generated_resources','generated payload declarations or directories differ')
    description='Engine-backed workflow skills for '+descriptor['name']+'.'
    host_manifest={'name':descriptor['name'],'version':descriptor['version'],'description':description,'skills':'./skills/'}
    for host in hosts:
        admission.require(admission.load_json(read('.'+host+'-plugin/plugin.json'))==host_manifest,
            'generated_host','generated host manifest differs')
    admission.require(admission.load_json(read('plugin.json'))=={'$schema':'https://agent-plugins.org/schemas/1.0.0/plugin.schema.json',
        **{k:v for k,v in host_manifest.items() if k!='skills'}},'generated_host','portable manifest differs')
    admission.require(admission.canonical(admission.load_json(read('compatibility.json')))==admission.canonical({'schema_version':1,
        'engine_version':descriptor['engine-version'],'repository':'dk-code-factory/agent-workflow',
        'release_workflow':'dk-code-factory/agent-workflow/.github/workflows/release.yml'}),
        'generated_host','generated exact engine compatibility differs')
    host_digests={}
    for name,skill in dispatchers.items():
        path='dispatchers/'+name+'.json';manifest=admission.load_json(read(path))
        admission.require(admission.canonical(manifest)==admission.canonical(package.dispatcher_manifest(root,skill,build_modes=True)) and not files[path][0]&0o111,
            'generated_host','generated dispatcher differs from declared host bytes')
        host_digests[name]=hashlib.sha256(persistence.dumps(manifest,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
    admission.require(files['scripts/agent-workflow'][0]==0o755 and
        all(mode==0o644 for name,(mode,_) in files.items() if name in generated-{'scripts/agent-workflow'}),
        'generated_host','generated asset modes differ')
    # Re-capture after validation; a concurrent package change never becomes a
    # recovery identity. No import, build, dispatcher, engine or source write runs.
    admission.require(derived_package._files(root)==(files,directories),'generated_installation','installed bytes changed during verification')
    return {'version':descriptor['version'],'closure':admission.digest({
        'files':{name:{'mode':mode,'sha256':hashlib.sha256(data).hexdigest()} for name,(mode,data) in files.items()},
        'directories':directories}),'helpers':admission.digest({name[len('workflows/helpers/'):]:hashlib.sha256(data).hexdigest()
            for name,(_,data) in files.items() if name.startswith('workflows/helpers/')}),
        'kind':'generated_installation_v1','engine_version':descriptor['engine-version'],
        'source_closure':source_digest,'host_digests':host_digests}
