"""Fixed original-main source capture; no admission, dispatch or package claim.

The internal request uses the existing full PlanAdmissionRequest source surface.
The public plugin collector does not yet declare all ordinary capsule originals;
this producer must not relabel its full explicit source as that package closure.
"""
import base64
import copy
import hashlib
import os
from pathlib import Path

from . import admission, derived_package, dk_pr_fix, installed_plans, ordinary_inputs

KIND='cf-ordinary-original-main-source-v1'
CONFIG='workspace-agents.yml'
_ROUTES={'workflows/main.yml':('cycles','workflows/cycle.yml'),
    'workflows/cycle.yml':('stages','workflows/stage.yml'),
    'workflows/stage.yml':('tasks','workflows/batch.yml'),
    'workflows/batch.yml':('groups','workflows/group.yml'),
    'workflows/group.yml':('tasks','workflows/task.yml'),
    'workflows/task.yml':('native','workflows/native.yml')}


def _require(value):
    if not value:raise ValueError('original ordinary main capture differs')


def _sha(raw):return hashlib.sha256(raw).hexdigest()


def _identity(value):
    admission.fields(value,'ordinary.main.identity',('name','version','engine_version','skill','workflow','digest','host_digest'))
    _require(value['name']=='cf-workflows' and value['skill']=='dk-pr-fix' and value['workflow']=='workflows/main.yml')
    for key in ('digest','host_digest'):_require(type(value[key]) is str and admission.SHA256.fullmatch(value[key]))
    for key in ('version','engine_version'):_require(type(value[key]) is str and bool(value[key]))
    return copy.deepcopy(value)


def _request(staged,projection,scope,configuration):
    consumer=ordinary_inputs._consumer();rc=consumer.rc
    files=consumer.native_controls._files(Path(staged['root']))
    base,capsule=consumer.validate(files);manifest=consumer.native_controls._validate_v2(base)
    _require(capsule==staged['capsule'] and manifest['key']==staged['base_manifest'] and
        capsule['request']==projection['request_document'] and
        capsule['controls']=={k:v for k,v in projection['inputs'].items() if k!='request'})
    graph=rc.strict_json(base['skill-graph.json'][1])
    for name,(job,target) in _ROUTES.items():
        row=graph[name]
        _require(set(row)=={'sha256','document'} and row['sha256']==_sha(base[name][1]) and
            manifest['source_files'][name]=={'mode':base[name][0],'sha256':_sha(base[name][1])} and
            row['document']['jobs'][job]['uses']==target)
    # These original expressions keep actual review groups and the independent
    # verifier reachable; neither a false scope nor a copied step is inserted.
    _require(graph['workflows/stage.yml']['document']['jobs']['tasks']['if']==
        "${{ inputs.stage.kind == 'tasks' or inputs.stage.kind == 'reviews' }}" and
        graph['workflows/batch.yml']['document']['jobs']['verify']['uses']=='workflows/task.yml' and
        graph['workflows/batch.yml']['document']['jobs']['verify']['with']['task']=='finding_verification' and
        graph['workflows/task.yml']['document']['jobs']['prepare']['with']['operation']=='claim')
    _require(CONFIG not in files)
    rc._keys(configuration,('mode','data','sha256'));rc._integer(configuration['mode'])
    _require(configuration['mode']<=0o777 and type(configuration['data']) is str)
    raw=base64.b64decode(configuration['data'],validate=True)
    _require(_sha(raw)==configuration['sha256'] and len(raw)<=admission.MAX_FILE)
    sources=[{'classification':'nonsecret','input':{'Path':name,'Mode':mode,'Data':base64.b64encode(data).decode()}}
        for name,(mode,data) in sorted(files.items())]
    sources.append({'classification':'nonsecret','input':{'Path':CONFIG,'Mode':configuration['mode'],'Data':configuration['data']}})
    request={'schema_version':1,'config':CONFIG,'workspace_classification':'nonsecret','workspace':scope['workspace'],
        'workflow':'workflows/main.yml','sources':sources,'inputs_classification':'nonsecret',
        'inputs':copy.deepcopy(projection['inputs']),'native_role':'coder',
        'envelope':{'version':1,'secret_refs':{'github_token':installed_plans.SECRET_REFERENCE}}}
    _require(len(admission.canonical(request))<=16<<20)
    return request,{'capsule_key':capsule['key'],'base_manifest':manifest['key'],
        'source_records':consumer.native_controls.records(files),
        'original_route_sha256':{name:_sha(base[name][1]) for name in _ROUTES}}


def _capture(prepared,source_root,retained_root,*,original_scope,engine):
    """Retain one exact full-source original-main request, never start/admit it.

    Source roots/configuration are fixed by the original dispatcher scope, not
    caller-selected workflow or Sources options. Restoring an existing request
    consumes only its retained original source/configuration and engine identity.
    """
    owned=copy.deepcopy(prepared);scope=copy.deepcopy(original_scope)
    _require(set(owned)=={'preflight','structural','semantic','prepared','prepared_digest'} and
        owned['preflight']=='prepared' and owned['structural']=='pending' and owned['semantic'] is None and
        admission.preparation_digest(owned['prepared'])==owned['prepared_digest'] and not owned['prepared']['skills'])
    admission.fields(scope,'ordinary.main.scope',('version','skill','request_id','request_digest','workspace','original_root','original_digest','host_digest'))
    _require(scope['original_root']==str(source_root))
    projection=dk_pr_fix.prepared_projection(owned['prepared'])
    key=admission.digest({'prepared_digest':owned['prepared_digest'],'scope':scope,'projection':projection})
    parent=derived_package.safe_directory(Path(retained_root)/'ordinary-main-sources');receipt=parent/(key+'.json')
    witness=parent/key
    with derived_package.lock(parent/(key+'.lock')):
        if receipt.exists() or receipt.is_symlink():
            saved=derived_package.read(receipt)
            admission.fields(saved,'ordinary.main.source',('version','kind','execution_authority','key','prepared_digest','scope',
                'original_identity','identity','configuration','request_sha256','source'))
            _require(type(saved['version']) is int and saved['version']==1 and saved['kind']==KIND and
                saved['execution_authority']=='none' and saved['key']==key and saved['scope']==scope and
                saved['prepared_digest']==owned['prepared_digest'])
            _require(witness.is_dir() and not witness.is_symlink() and
                set(p.name for p in witness.iterdir())=={'source.json'} and
                derived_package.read(witness/'source.json')==saved)
            original=_identity(saved['original_identity']);identity=_identity(saved['identity'])
            _require(original['digest']==scope['original_digest'] and original['host_digest']==identity['host_digest']==scope['host_digest'] and
                all(identity[k]==original[k] for k in ('name','version','engine_version','skill','workflow')))
            staged=ordinary_inputs.stage(owned,source_root,retained_root,original_scope=scope)
            request,source=_request(staged,projection,scope,saved['configuration'])
            _require(admission.digest(request)==saved['request_sha256'] and source==saved['source'] and
                engine.package_identity(root=staged['root'])==identity)
        else:
            # The stable original-input witness survives receipt-only loss.
            # Refuse it before consulting the mutable source or configuration.
            _require(not os.path.lexists(witness))
            original=_identity(engine.package_identity(root=str(source_root)))
            _require(original['digest']==scope['original_digest'] and original['host_digest']==scope['host_digest'])
            repository=Path(scope['workspace'])
            raw=admission.read_file(repository,'agents.yml','engine_configuration')
            mode=(repository/'agents.yml').stat().st_mode&0o777
            configuration={'mode':mode,'data':base64.b64encode(raw).decode(),'sha256':_sha(raw)}
            staged=ordinary_inputs.stage(owned,source_root,retained_root,original_scope=scope)
            request,source=_request(staged,projection,scope,configuration)
            identity=_identity(engine.package_identity(root=staged['root']))
            _require(engine.package_identity(root=str(source_root))==original and
                admission.read_file(repository,'agents.yml','engine_configuration')==raw and
                ((repository/'agents.yml').stat().st_mode&0o777)==mode and identity['host_digest']==scope['host_digest'] and
                all(identity[k]==original[k] for k in ('name','version','engine_version','skill','workflow')))
            saved={'version':1,'kind':KIND,'execution_authority':'none','key':key,'prepared_digest':owned['prepared_digest'],
                'scope':scope,'original_identity':original,'identity':identity,'configuration':configuration,
                'request_sha256':admission.digest(request),'source':source}
            _require(len(admission.canonical(saved))<=1<<20)
            with derived_package._tree({'source.json':(0o600,admission.canonical(saved))},{},parent) as temporary:
                os.rename(temporary,witness)
                derived_package.write(receipt,saved)
    return {'version':1,'kind':KIND,'execution_authority':'none','root':staged['root'],'request':request,
        'request_sha256':saved['request_sha256'],'source':source,'original_identity':original,'identity':identity,
        'scope':scope,'public_package_capture':'HOLD: capsule originals not declared by the unchanged descriptor'}


def capture(prepared,source_root,retained_root,*,original_scope,engine):
    """Closed original-main source producer; missing retained inputs refuse."""
    try:
        return _capture(prepared,source_root,retained_root,original_scope=original_scope,engine=engine)
    except (OSError,ValueError,TypeError,KeyError,IndexError,AttributeError):
        raise ValueError('original ordinary main capture unavailable; restore original retained evidence') from None
