"""Closed owned E2 preparation facts and semantic inputs; never acceptance authority."""
import copy
import contextlib
import fcntl
import hashlib
import os
from pathlib import Path
import stat
import tempfile

from . import admission, derived_package, dk_pr_fix, semantic, component_controls, scoped_admission, validator_binding

PROPOSAL_FIELDS = ('schema_version','kind','scope','request_inputs_digest','proposal','revision','key',
    'preparation_inputs','preparation_validation','prepared','prepared_digest','target','structural','readables')
FACT_FIELDS = ('schema_version','kind','key','scope','request_inputs_digest','proposal_key','prepared_digest','manifest_key','facts')
SEMANTIC_FIELDS = ('schema_version','kind','proposal_key','correlation_key','application_request','session','pure_report','binding','inputs_digest')


def fields(value, names):
    admission.fields(value,'selected.state',names)


def digest(value):
    admission.require(isinstance(value,str) and admission.SHA256.fullmatch(value),'selected.state','invalid digest')
    return value


def _content(root,relative,mode,limit):
    dk_pr_fix._state_directory_chain(root)
    relative=admission.relative(relative,'selected.state')
    root=Path(root);names=(*root.parts[1:],*relative.split('/')[:-1])
    descriptors=[];identities=[]
    def identity(info):
        return (info.st_dev,info.st_ino,info.st_mode,info.st_uid,info.st_gid)
    def association():
        for index,descriptor in enumerate(descriptors):
            current=os.fstat(descriptor)
            admission.require(identity(current)==identities[index][0],'selected.state','retained directory changed')
            if index>=len(root.parts)-1:
                admission.require((current.st_mtime_ns,current.st_ctime_ns)==identities[index][1],
                                  'selected.state','retained directory changed during read')
            if index:
                linked=os.stat(names[index-1],dir_fd=descriptors[index-1],follow_symlinks=False)
                admission.require(identity(linked)==identity(current),'selected.state','retained directory association changed')
    try:
        descriptor=os.open('/',os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        descriptors.append(descriptor)
        info=os.fstat(descriptor);identities.append((identity(info),(info.st_mtime_ns,info.st_ctime_ns)))
        for index,name in enumerate(names,1):
            descriptor=os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=descriptors[-1])
            descriptors.append(descriptor);info=os.fstat(descriptor)
            admission.require(index<len(root.parts)-1 or info.st_uid==os.getuid(),
                              'selected.state','retained directory owner differs')
            identities.append((identity(info),(info.st_mtime_ns,info.st_ctime_ns)))
        descriptor=os.open(relative.split('/')[-1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,
                           dir_fd=descriptors[-1])
        with os.fdopen(descriptor,'rb') as stream:
            association()
            before=os.fstat(stream.fileno())
            admission.require(stat.S_ISREG(before.st_mode) and before.st_nlink==1 and before.st_uid==os.getuid() and
                stat.S_IMODE(before.st_mode)==mode and before.st_size<=limit,
                'selected.state','retained file mode, links, owner or bound differ')
            content=stream.read(limit+1)
            after=os.fstat(stream.fileno())
            current=os.stat(relative.split('/')[-1],dir_fd=descriptors[-1],follow_symlinks=False)
            same=lambda info:(identity(info),info.st_nlink,info.st_size,info.st_mtime_ns,info.st_ctime_ns)
            admission.require(len(content)==before.st_size and same(before)==same(after)==same(current),
                              'selected.state','retained file changed during read')
            association()
        dk_pr_fix._state_directory_chain(root)
        return content
    except (FileNotFoundError,NotADirectoryError):
        raise admission.AdmissionError('selected.state','missing or changed resource '+relative) from None
    finally:
        for descriptor in reversed(descriptors):os.close(descriptor)


def read(root,relative):
    return admission.load_json(_content(root,relative,0o600,1<<20))


@contextlib.contextmanager
def lock(path):
    derived_package.safe_directory(path.parent)
    descriptor=os.open(path,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK,0o600)
    try:
        info=os.fstat(descriptor)
        admission.require(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and info.st_size==0 and
            stat.S_IMODE(info.st_mode)==0o600,'selected.state','unsafe selected publication lock')
        fcntl.flock(descriptor,fcntl.LOCK_EX)
        yield
    finally:os.close(descriptor)


def publish(root,relative,value):
    admission.require(len(admission.canonical(value))<=1<<20,'selected.state','retained record exceeds bound')
    path=root/admission.relative(relative,'selected.state')
    derived_package.safe_directory(path.parent)
    with lock(path.with_suffix('.lock')):
        if os.path.lexists(path):
            admission.require(read(root,relative)==value,'selected.state','immutable retained record differs')
        else:derived_package.write(path,value)


def raw_inputs(context):
    value=context['request']['inputs']
    admission.require(isinstance(value,dict),'selected.state','missing raw request inputs')
    return value


def proposal_key(scope,inputs,proposal,revision):
    return admission.digest({'scope':scope,'request_inputs_digest':admission.digest(inputs),
                             'proposal':proposal,'revision':revision})


def _map_reads(value,convert):
    if isinstance(value,dict):
        if set(value)=={'path','source_mode','bytes'}:
            return {**value,'bytes':convert(value['bytes'])}
        return {key:_map_reads(item,convert) for key,item in value.items()}
    if isinstance(value,list):return [_map_reads(item,convert) for item in value]
    return copy.deepcopy(value)


def owned_bytes(root,ref,target):
    dk_pr_fix._state_directory_chain(root)
    fields(ref,('relative','sha256','size','mode'));digest(ref['sha256'])
    relative=admission.relative(ref['relative'],'selected.bytes')
    admission.require(type(ref['size']) is int and 0<=ref['size']<=admission.MAX_FILE and
        type(ref['mode']) is int and 0<=ref['mode']<=0o7777,'selected.bytes','invalid byte reference')
    prefix='selected-targets/'+target['manifest']['key']+'/'
    if relative.startswith(prefix):
        rel=relative[len(prefix):]
        allowed={**target['manifest']['source_files'],**target['manifest']['assets']}
        admission.require(rel in allowed and allowed[rel]=={'mode':ref['mode'],'sha256':ref['sha256']},
                          'selected.bytes','reference is outside selected manifest')
    else:
        admission.require(relative=='selected-preparation-blobs/'+ref['sha256'] and ref['mode']==0o600,
                          'selected.bytes','reference is outside owned pool')
    if not os.path.lexists(root/relative):
        raise derived_package.SelectedCaptureMissing('retained preparation bytes are missing: '+relative)
    content=_content(root,relative,ref['mode'],admission.MAX_FILE)
    admission.require(len(content)==ref['size'] and hashlib.sha256(content).hexdigest()==ref['sha256'],
                      'selected.bytes','retained bytes differ; restore original capture')
    return content


def capture(transport,arguments,defaults,prepared,facts,target,revision):
    root=transport.retained_root;scope=transport.context['scope'];inputs=raw_inputs(transport.context)
    proposal={name:copy.deepcopy(arguments[name]) for name in ('configuration','invocation')}
    key=proposal_key(scope,inputs,proposal,revision)
    original={name:copy.deepcopy(arguments[name]) for name in ('request','deployment','roles')}
    original.update(roots={name:str(Path(path).resolve()) for name,path in arguments['roots'].items()},defaults=defaults)
    files,_=derived_package._files(Path(target['root']))
    existing={}
    allowed={**target['manifest']['source_files'],**target['manifest']['assets']}
    for rel,(mode,content) in files.items():
        sha=hashlib.sha256(content).hexdigest()
        if allowed.get(rel)=={'mode':mode,'sha256':sha}:
            existing.setdefault(sha,{'relative':'selected-targets/'+target['manifest']['key']+'/'+rel,
                                    'sha256':sha,'size':len(content),'mode':mode})
    blobs={}
    def retain(content):
        admission.require(type(content) is bytes and len(content)<=admission.MAX_FILE,'selected.bytes','invalid original bytes')
        sha=hashlib.sha256(content).hexdigest()
        if sha in existing:return existing[sha]
        blobs[sha]=content
        return {'relative':'selected-preparation-blobs/'+sha,'sha256':sha,'size':len(content),'mode':0o600}
    wire=_map_reads(facts,retain)
    admission.require(len(files)+len(blobs)<=derived_package.MAX_FILES and
        sum(len(content) for _,content in files.values())+sum(map(len,blobs.values()))<=derived_package.MAX_BYTES,
        'selected.state','complete preparation capture exceeds bounds')
    bundle={'schema_version':1,'kind':'installed_selected_preparation_validation','scope':copy.deepcopy(scope),
        'request_inputs_digest':admission.digest(inputs),'proposal_key':key,'prepared_digest':prepared['prepared_digest'],
        'manifest_key':target['manifest']['key'],'facts':wire}
    bundle['key']=admission.digest(bundle)
    admission.require(len(admission.canonical(bundle))<=1<<20,'selected.state','complete facts exceed record bound')
    parent=derived_package.safe_directory(root/'selected-preparation-blobs')
    with lock(parent/'pool.lock'):
        for sha,content in blobs.items():
            path=parent/sha
            if os.path.lexists(path):
                ref={'relative':'selected-preparation-blobs/'+sha,'sha256':sha,'size':len(content),'mode':0o600}
                admission.require(owned_bytes(root,ref,target)==content,'selected.bytes','pool content differs')
            else:
                descriptor,temporary=tempfile.mkstemp(prefix='.pending-',dir=parent)
                try:
                    with os.fdopen(descriptor,'wb') as stream:
                        stream.write(content);stream.flush();os.fsync(stream.fileno())
                    os.replace(temporary,path)
                    directory=os.open(parent,os.O_RDONLY|os.O_DIRECTORY)
                    try:os.fsync(directory)
                    finally:os.close(directory)
                finally:Path(temporary).unlink(missing_ok=True)
    publish(root,'selected-preparations/'+bundle['key']+'.json',bundle)
    return key,original,bundle


def save_proposal(transport,arguments,prepared,target,revision,capture_result,structural,result):
    key,original,bundle=capture_result
    wire=copy.deepcopy(prepared['prepared']);wire['profiles']={name:sorted(value) for name,value in wire['profiles'].items()}
    references={}
    def collect(ref):
        references.setdefault(ref['sha256'],ref);return ref
    _map_reads(bundle['facts'],collect)
    readables={}
    for name,sha in semantic.readable(result).items():
        ref=references[sha]
        if name.startswith('skill:'):
            skill_id,rel=name[6:].split('/',1)
            selected=next(value for value in target['manifest']['bindings'].values() if value['name']==prepared['prepared']['skills'][skill_id]['name'] and
                value['sha256']==prepared['prepared']['skills'][skill_id]['sha256'])
            path='selected-targets/'+target['manifest']['key']+'/skill-inputs/'+selected['input_name']+'/'+rel
            record=target['manifest']['assets'][path.split('/'+target['manifest']['key']+'/',1)[1]]
            ref={'relative':path,'sha256':sha,'size':ref['size'],'mode':record['mode']}
        owned_bytes(transport.retained_root,ref,target)
        readables[name]={key:ref[key] for key in ('relative','sha256','mode')}
    proposal={'schema_version':1,'kind':'installed_selected_proposal','scope':transport.context['scope'],
        'request_inputs_digest':admission.digest(raw_inputs(transport.context)),
        'proposal':{name:arguments[name] for name in ('configuration','invocation')},'revision':revision,'key':key,
        'preparation_inputs':original,'preparation_validation':{'key':bundle['key'],'digest':bundle['key']},
        'prepared':wire,'prepared_digest':prepared['prepared_digest'],
        'target':{'manifest_key':target['manifest']['key'],'manifest_digest':admission.digest(target['manifest']),
                  'identity':target['identity']},'structural':structural,'readables':readables}
    publish(transport.retained_root,'selected-proposals/'+key+'.json',proposal)
    return proposal


def load(root,key,scope,inputs=None,*,archive=False,_missing=None):
    digest(key);value=read(root,'selected-proposals/'+key+'.json');fields(value,PROPOSAL_FIELDS)
    admission.require(type(value['schema_version']) is int and value['schema_version']==1 and
        value['kind']=='installed_selected_proposal' and value['scope']==scope and value['key']==key and
        (inputs is None or value['request_inputs_digest']==admission.digest(inputs)) and
        admission.digest({'scope':scope,'request_inputs_digest':value['request_inputs_digest'],
            'proposal':value['proposal'],'revision':value['revision']})==key,'selected.state','proposal identity differs')
    digest(value['request_inputs_digest'])
    fields(value['proposal'],('configuration','invocation'));original=value['preparation_inputs']
    if value['revision'] is None:
        admission.require(inputs is None or value['proposal']=={name:inputs[name] for name in ('configuration','invocation')},
            'selected.state','original raw proposal differs')
    else:
        fields(value['revision'],('previous','gate_id','evidence_id','answer_id','answer_digest'))
        digest(value['revision']['previous']);digest(value['revision']['answer_digest'])
        admission.require(value['revision']['previous']!=key,'selected.state','cyclic proposal revision')
        for name in ('gate_id','evidence_id','answer_id'):admission.text(value['revision'][name],'selected.revision')
    fields(original,('request','deployment','roles','roots','defaults'))
    admission.require((inputs is None or original['request']==inputs['request'] and original['deployment']==inputs['deployment']) and
        original['defaults'] is None and original['roots']['repository']==scope['workspace'] and
        original['roots'][dk_pr_fix.INSTALL_ROOT]==scope['original_root'],'selected.state','original local inputs differ')
    expected_roles={name:{'root':dk_pr_fix.INSTALL_ROOT,'path':path} for name,path in dk_pr_fix.ROLES.items()}
    admission.require(set(original['roles'])==set(expected_roles),'selected.state','original role catalog differs')
    target_ref=value['target'];fields(target_ref,('manifest_key','manifest_digest','identity'));digest(target_ref['manifest_key'])
    target_root=root/'selected-targets'/target_ref['manifest_key']
    receipt=read(root,'selected-targets/'+target_ref['manifest_key']+'.json')
    fields(receipt,('manifest','inputs','identity'));manifest=receipt['manifest']
    admission.require(manifest['scope']==scope and manifest['key']==target_ref['manifest_key'] and
        admission.digest(manifest)==target_ref['manifest_digest'] and receipt['identity']==target_ref['identity'] and
        manifest['prepared_digest']==value['prepared_digest'],'selected.state','target/proposal association differs')
    try:identity=derived_package._selected_check(target_root.with_suffix('.json'),target_root,manifest,receipt['inputs'])
    except derived_package.SelectedCaptureMissing:
        if _missing is None:raise
        _missing.add('selected-targets/'+manifest['key']);identity=receipt['identity']
    target={'root':str(target_root),'manifest':manifest,'inputs':receipt['inputs'],'identity':identity,
            'component':value['structural']['component']}
    for name,spec in expected_roles.items():
        admission.require({key:original['roles'][name][key] for key in ('root','path')}==spec and
            original['roles'][name]['sha256']==manifest['source_files'][spec['path']]['sha256'],
            'selected.state','role source differs')
    ref=value['preparation_validation'];fields(ref,('key','digest'));digest(ref['key'])
    admission.require(ref['key']==ref['digest'],'selected.state','facts reference differs')
    bundle=read(root,'selected-preparations/'+ref['key']+'.json');fields(bundle,FACT_FIELDS)
    admission.require(type(bundle['schema_version']) is int and bundle['schema_version']==1 and
        bundle['kind']=='installed_selected_preparation_validation' and bundle['key']==ref['key'] and
        admission.digest({key:item for key,item in bundle.items() if key!='key'})==bundle['key'] and
        all(bundle[name]==expected for name,expected in {'scope':scope,'request_inputs_digest':value['request_inputs_digest'],
        'proposal_key':key,'prepared_digest':value['prepared_digest'],'manifest_key':manifest['key']}.items()),
        'selected.state','facts association differs')
    refs={}
    def hydrate(ref):
        try:content=owned_bytes(root,ref,target)
        except derived_package.SelectedCaptureMissing:
            if _missing is None:raise
            _missing.add(ref['relative']);content=None
        refs[ref['relative']]=ref;return content
    facts=_map_reads(bundle['facts'],hydrate)
    admission.require({item['name']:item['path'] for item in facts['roots']}==original['roots'],
                      'selected.state','original roots differ')
    if _missing:
        _fact_shapes(bundle['facts'])
        prepared=copy.deepcopy(value['prepared'])
        fields(prepared,('original','config','runtime','catalog','resources','options','effective_permissions','tasks',
            'stages','prompts','preferences','custom_adapters','adapters','limits','custom','profiles','validator',
            'invocation','locations','guidance','skills','semantic_required','scopes','required','engine_required'))
        admission.require(isinstance(prepared['profiles'],dict),'selected.state','invalid profile map')
        for name,items in prepared['profiles'].items():
            admission.require(isinstance(items,list) and all(isinstance(item,str) for item in items) and
                items==sorted(set(items)),'selected.state','invalid profile wire values')
            prepared['profiles'][name]=set(items)
        admission.require(admission.preparation_digest(prepared)==value['prepared_digest'],
                          'selected.state','retained prepared digest differs')
    else:
        replay = (admission._prepare_current_selected_from_facts
                  if admission._selected_profile_epoch(value['prepared']) == 'current-initial'
                  else admission._prepare_from_facts)
        prepared=replay(**{name:original[name] for name in ('request','deployment','roles','defaults')},
            **value['proposal'],root_facts=facts['roots'],facts=facts)
        wire=copy.deepcopy(prepared);wire['profiles']={name:sorted(item) for name,item in wire['profiles'].items()}
        admission.require(wire==value['prepared'] and admission.preparation_digest(prepared)==value['prepared_digest'],
                          'selected.state','entire original preparation differs')
        selected_files,_=derived_package._files(target_root)
        pool={ref['sha256']:ref for ref in refs.values() if ref['relative'].startswith('selected-preparation-blobs/')}
        admission.require(len(selected_files)+len(pool)<=derived_package.MAX_FILES and
            sum(len(data) for _,data in selected_files.values())+sum(ref['size'] for ref in pool.values())<=derived_package.MAX_BYTES,
                          'selected.state','complete capture exceeds bounds')
    return value,prepared,target,bundle,refs


def readable(root,value,target,refs,key,expected):
    admission.require(key in value['readables'],'selected.readable','undeclared key')
    ref=value['readables'][key];fields(ref,('relative','sha256','mode'))
    admission.require(ref['sha256']==expected,'selected.readable','digest differs')
    if key.startswith('skill:'):
        _,rel=key[6:].split('/',1);[selected]=target['manifest']['bindings'].values()
        path='selected-targets/'+target['manifest']['key']+'/skill-inputs/'+selected['input_name']+'/'+rel
        admission.require(ref['relative']==path,'selected.readable','selected skill path differs')
    matches=[item for item in refs.values() if item['sha256']==expected]
    admission.require(bool(matches),'selected.readable','readable lacks complete original bytes')
    return owned_bytes(root,{**ref,'size':matches[0]['size']},target)


def semantic_record(root,proposal,correlation):
    key=admission.digest({'proposal_key':proposal,'correlation_key':correlation})
    value=read(root,'selected-semantic/'+key+'.json');fields(value,SEMANTIC_FIELDS)
    admission.require(type(value['schema_version']) is int and value['schema_version']==1 and
        value['kind']=='installed_selected_semantic_input' and value['proposal_key']==proposal and
        value['correlation_key']==correlation and value['session']['correlation_key']==correlation and
        'expected_identity' not in value['session'] and value['session']['expected_pure_identity']==value['pure_report']['identity'],
        'selected.state','semantic input association differs')
    return value


def _session_package(root,scope,purpose):
    admission.require(purpose in ('validation','clarification'),'selected.session','unsupported purpose')
    target=validator_binding.VALIDATION if purpose=='validation' else validator_binding.CLARIFICATION
    key=admission.digest({'source':scope['original_digest'],'host':scope['host_digest'],'skill':scope['skill'],'target':target})
    package_root=root/'packages'/key;receipt=read(root,'packages/'+key+'.json')
    fields(receipt,('schema_version','key','identity'));identity=receipt['identity']
    admission.require(type(receipt['schema_version']) is int and receipt['schema_version']==1 and receipt['key']==key and
        identity['workflow']==target and identity['skill']=='dk-pr-fix' and identity['host_digest']==scope['host_digest'],
        'selected.session','semantic package differs')
    return package_root, identity


def _session_value(root,scope,inputs,correlation,purpose,package_root,identity,original_root):
    key=package_root.name
    target=validator_binding.VALIDATION if purpose=='validation' else validator_binding.CLARIFICATION
    value={'intent':{'scope':copy.deepcopy(scope),'derived_root':str((original_root or root)/'packages'/key),
            'derived_digest':identity['digest'],'inputs':copy.deepcopy(inputs)},
        'correlation_key':correlation,'purpose':purpose,'result_workflow':target,
        'result_job':'validate' if purpose=='validation' else 'clarify',
        'result_step':'validator' if purpose=='validation' else 'question','native_role':'configuration-validator'}
    report_scope={'original_package_digest':scope['original_digest'],'derived_package_digest':identity['digest'],
        'host_digest':scope['host_digest'],'request_digest':scope['request_digest'],
        'workspace_digest':hashlib.sha256(scope['workspace'].encode()).hexdigest()}
    return value,report_scope,identity


def _session_template(root,scope,inputs,correlation,purpose,*,original_root=None):
    """Untrusted intent only; pure_binding must freshly verify it before use."""
    package_root,identity=_session_package(root,scope,purpose)
    return _session_value(root,scope,inputs,correlation,purpose,package_root,identity,original_root)


def session(root,scope,inputs,correlation,purpose,*,original_root=None):
    package_root,identity=_session_package(root,scope,purpose)
    dk_pr_fix.verify_installation(package_root)
    return _session_value(root,scope,inputs,correlation,purpose,package_root,identity,original_root)


def pure_binding(root,scope,target,config_sha256,value,report,*,archive=False,_incomplete=False):
    report_scope,providers,definition_sha=_pure_geometry(root,scope,target,config_sha256,value,report,
        archive=archive,_incomplete=_incomplete)
    if value['purpose']=='validation':
        binding=scoped_admission.binding(report,scope=report_scope,
            definition_sha256=definition_sha,providers=providers,purpose='validation')
    else:
        binding=scoped_admission.question_binding(report,scope=report_scope,providers=providers)
    return _binding_coordinate(value,binding)


def _audit_pure_binding(root,scope,target,config_sha256,value,report,*,archive=False,_incomplete=False):
    report_scope,providers,definition_sha=_pure_geometry(root,scope,target,config_sha256,value,report,
        archive=archive,_incomplete=_incomplete)
    if value['purpose']=='validation':
        binding=scoped_admission._retained_binding(report,scope=report_scope,
            definition_sha256=definition_sha,providers=providers)
    else:
        binding=scoped_admission._retained_question_binding(report,scope=report_scope,providers=providers)
    return _binding_coordinate(value,binding)


def _binding_coordinate(value,binding):
    if value['purpose']=='validation':
        admission.require(binding['occurrence']['coordinate']=='workflows/assess-validate.yml/jobs/validate/steps/1' and
            binding['occurrence']['effective_controls']['turn_ceiling']<=8,'selected.session','validator coordinates differ')
    else:
        admission.require(binding['boundary']['coordinate']=='workflows/assess-clarify.yml/jobs/clarify/steps/1',
                          'selected.session','question coordinates differ')
    return binding


def _pure_geometry(root,scope,target,config_sha256,value,report,*,archive=False,_incomplete=False):
    original=Path(value['intent']['derived_root'])
    suffix=Path('installed-sessions')/root.name/'packages'/original.name
    admission.require(original.is_absolute() and original.parts[-len(suffix.parts):]==suffix.parts and
        str(original)==value['intent']['derived_root'] and '..' not in original.parts and
        (archive or original.parent.parent==root),'selected.session','original package suffix differs')
    expected,report_scope,_=session(root,scope,value['intent']['inputs'],value['correlation_key'],value['purpose'],
                                  original_root=original.parent.parent)
    admission.require({key:item for key,item in value.items() if key!='expected_pure_identity'}==expected and
        value.get('expected_pure_identity',report['identity'])==report['identity'] and
        report['inputs_digest']==component_controls.digest(value['intent']['inputs'],'dispatcher-pure-v1') and
        report['config_sha256']==config_sha256 and report['selected_role']=='configuration-validator',
        'selected.session','original pure input differs')
    providers={'configuration-validator':admission.CLAUDE_PROVIDER}
    definition_sha=None
    if value['purpose']=='validation':
        definition_sha=target['manifest']['source_files'][validator_binding.DEFINITION]['sha256']
        if not _incomplete:
            definition=admission.read_file(Path(target['root']),validator_binding.DEFINITION,'selected.validator')
            admission.require(hashlib.sha256(definition).hexdigest()==definition_sha,'selected.session','definition differs')
    return report_scope,providers,definition_sha



def structure(root,value,record,target,bundle,*,archive=False,_incomplete=False):
    _,binding,_=derived_package._selected_plan(record)
    return _structure(root,value,record,target,bundle,binding,record,
                      archive=archive,_incomplete=_incomplete)


def _structure(root,value,record,target,bundle,binding,profile_record,*,archive=False,_incomplete=False):
    structural,proof,probe,original_root=_structure_geometry(root,value,record,target,bundle,binding,profile_record,
        archive=archive,_incomplete=_incomplete)
    bindings={}
    for purpose,inputs,correlation,label in (
        ('validation',{'prompt':validator_binding.PROMPT,'input':probe},'semantic-structural-validator','validator'),
        ('clarification',{'prompt':'Resolve the exact proposal.','evidence_id':'structural',
            'payload':{'request_id':'structural','assessment':probe}},'semantic-structural-question','question')):
        value_session,_,_=_session_template(root,value['scope'],inputs,correlation,purpose,original_root=original_root.parent.parent)
        checked=pure_binding(root,value['scope'],target,structural['config_sha256'],value_session,
                             structural[label+'_probe_report'],archive=archive,_incomplete=_incomplete)
        admission.require(checked==structural[label+'_binding'],'selected.state','structural binding differs')
        bindings[label]=checked
    capabilities=_structure_capabilities(record,target,structural,proof,bindings)
    return proof,bindings,None if _incomplete else admission._finish(record,capabilities)


def current_structure(root,value,record,target,bundle):
    _,binding,_=derived_package._current_selected_plan(record)
    return _current_structure(root,value,record,target,bundle,binding,record)


def _current_structure(root,value,record,target,bundle,binding,profile_record,*,archive=False,_incomplete=False):
    structural,proof,probe,original_root=_current_structure_geometry(root,value,record,target,bundle,binding,profile_record,
        archive=archive,_incomplete=_incomplete)
    bindings={}
    for purpose,inputs,correlation,label in (
        ('validation',{'prompt':validator_binding.PROMPT,'input':probe},'semantic-structural-validator','validator'),
        ('clarification',{'prompt':'Resolve the exact proposal.','evidence_id':'structural',
            'payload':{'request_id':'structural','assessment':probe}},'semantic-structural-question','question')):
        value_session,_,_=_session_template(root,value['scope'],inputs,correlation,purpose,original_root=original_root.parent.parent)
        checked=pure_binding(root,value['scope'],target,structural['config_sha256'],value_session,
                             structural[label+'_probe_report'],archive=archive,_incomplete=_incomplete)
        admission.require(checked==structural[label+'_binding'],'selected.state','structural binding differs')
        bindings[label]=checked
    capabilities=_structure_capabilities(record,target,structural,proof,bindings)
    return proof,bindings,None if _incomplete else admission._finish(record,capabilities)


def _audit_structure(root,value,record,target,bundle,*,archive=False,_incomplete=False):
    if admission._selected_profile_epoch(record) == 'current-initial':
        return _audit_current_structure(root,value,record,target,bundle,
            archive=archive,_incomplete=_incomplete)
    _,binding,_=derived_package._selected_plan(record)
    structural,proof,probe,original_root=_structure_geometry(root,value,record,target,bundle,binding,record,
        archive=archive,_incomplete=_incomplete)
    bindings={}
    for purpose,inputs,correlation,label in (
        ('validation',{'prompt':validator_binding.PROMPT,'input':probe},'semantic-structural-validator','validator'),
        ('clarification',{'prompt':'Resolve the exact proposal.','evidence_id':'structural',
            'payload':{'request_id':'structural','assessment':probe}},'semantic-structural-question','question')):
        value_session,_,_=_session_template(root,value['scope'],inputs,correlation,purpose,original_root=original_root.parent.parent)
        checked=_audit_pure_binding(root,value['scope'],target,structural['config_sha256'],value_session,
                             structural[label+'_probe_report'],archive=archive,_incomplete=_incomplete)
        admission.require(checked==structural[label+'_binding'],'selected.state','structural binding differs')
        bindings[label]=checked
    # A question has no native grant. Its original runtime must nevertheless be
    # the same epoch as the independently checked retained validator report.
    admission.require(bindings['validator']['selected_runtime']==bindings['question']['selected_runtime'],
        'selected.state','retained validator/question epochs differ')
    _structure_capabilities(record,target,structural,proof,bindings)
    # Audit returns only immutable source readables, never admission._finish.
    files={key:item['sha256'] for key,item in record['resources'].items()}
    files.update({'repository:'+rel:sha for rel,sha in record['guidance']['files'].items()})
    for key in record['custom']['skills']:
        files.update({f'skill:{key}/{rel}':sha for rel,sha in record['skills'][key]['files'].items()})
    return dict(sorted(files.items()))


def _audit_current_structure(root,value,record,target,bundle,*,archive=False,_incomplete=False):
    _,binding,_=derived_package._current_selected_plan(record)
    structural,proof,probe,original_root=_current_structure_geometry(root,value,record,target,bundle,binding,record,
        archive=archive,_incomplete=_incomplete)
    bindings={}
    for purpose,inputs,correlation,label in (
        ('validation',{'prompt':validator_binding.PROMPT,'input':probe},'semantic-structural-validator','validator'),
        ('clarification',{'prompt':'Resolve the exact proposal.','evidence_id':'structural',
            'payload':{'request_id':'structural','assessment':probe}},'semantic-structural-question','question')):
        value_session,_,_=_session_template(root,value['scope'],inputs,correlation,purpose,original_root=original_root.parent.parent)
        checked=_audit_pure_binding(root,value['scope'],target,structural['config_sha256'],value_session,
                             structural[label+'_probe_report'],archive=archive,_incomplete=_incomplete)
        admission.require(checked==structural[label+'_binding'],'selected.state','structural binding differs')
        bindings[label]=checked
    admission.require(bindings['validator']['selected_runtime']==bindings['question']['selected_runtime'],
        'selected.state','retained validator/question epochs differ')
    _structure_capabilities(record,target,structural,proof,bindings)
    files={key:item['sha256'] for key,item in record['resources'].items()}
    files.update({'repository:'+rel:sha for rel,sha in record['guidance']['files'].items()})
    for key in record['custom']['skills']:
        files.update({f'skill:{key}/{rel}':sha for rel,sha in record['skills'][key]['files'].items()})
    return dict(sorted(files.items()))


def _structure_geometry(root,value,record,target,bundle,binding,profile_record,*,archive=False,_incomplete=False):
    from .installed_selected_semantics import selected_binding
    structural=value['structural'];fields(structural,('config_sha256','component','component_report',
        'validator_probe_report','validator_binding','question_probe_report','question_binding','capabilities'))
    digest(structural['config_sha256'])
    [selected]=target['manifest']['bindings'].values()
    original=target['manifest']['source_files']['workflows/native.yml']['sha256']
    derived=target['manifest']['assets']['workflows/native.yml']['sha256']
    if not _incomplete:
        actual=admission.read_file(Path(target['root']),'workflows/native.yml','selected.component')
        admission.require(hashlib.sha256(actual).hexdigest()==derived,'selected.state','derived component differs')
    original_root=Path(structural['component']['intent']['derived_root'])
    suffix=Path('installed-sessions')/root.name/'selected-targets'/target['manifest']['key']
    admission.require(original_root.is_absolute() and original_root.parts[-len(suffix.parts):]==suffix.parts and
        str(original_root)==structural['component']['intent']['derived_root'] and '..' not in original_root.parts and
        (archive or original_root==Path(target['root'])),'selected.state','original selected suffix differs')
    component=derived_package._selected_component_record(value['scope'],original_root,target['identity'],
        target['inputs'],binding,selected,original,derived)
    admission.require(component==structural['component'],'selected.state','component intent differs')
    proof=selected_binding(structural['component_report'],target=target,config=None,
        selected_role=next(iter(record['runtime']['providers'])),_prepared=profile_record,_config_sha256=structural['config_sha256'],
        _definition_sha256=target['manifest']['assets'][selected['role']]['sha256'] if _incomplete else None)
    proof={'kind':'selected_target_structural_proof','version':1,'prepared_digest':value['prepared_digest'],
        'manifest_key':target['manifest']['key'],'manifest_sha256':admission.digest(target['manifest']),
        'component':copy.deepcopy(component),'evidence':proof}
    probe={'domain':'selected-target-semantic-probe-v1','prepared_digest':value['prepared_digest'],
        'target_key':target['manifest']['key'],'proof_digest':admission.digest(proof),
        'preparation_validation_digest':bundle['key']}
    return structural,proof,probe,original_root


def _current_structure_geometry(root,value,record,target,bundle,binding,profile_record,*,archive=False,_incomplete=False):
    from .installed_selected_semantics import current_selected_binding
    structural=value['structural'];fields(structural,('config_sha256','component','component_report',
        'validator_probe_report','validator_binding','question_probe_report','question_binding','capabilities'))
    digest(structural['config_sha256'])
    [selected]=target['manifest']['bindings'].values()
    original=target['manifest']['source_files']['workflows/native.yml']['sha256']
    derived=target['manifest']['assets']['workflows/native.yml']['sha256']
    if not _incomplete:
        actual=admission.read_file(Path(target['root']),'workflows/native.yml','selected.component')
        admission.require(hashlib.sha256(actual).hexdigest()==derived,'selected.state','derived component differs')
    original_root=Path(structural['component']['intent']['derived_root'])
    suffix=Path('installed-sessions')/root.name/'selected-targets'/target['manifest']['key']
    admission.require(original_root.is_absolute() and original_root.parts[-len(suffix.parts):]==suffix.parts and
        str(original_root)==structural['component']['intent']['derived_root'] and '..' not in original_root.parts and
        (archive or original_root==Path(target['root'])),'selected.state','original selected suffix differs')
    component=derived_package._selected_component_record(value['scope'],original_root,target['identity'],
        target['inputs'],binding,selected,original,derived)
    admission.require(component==structural['component'],'selected.state','component intent differs')
    proof=current_selected_binding(structural['component_report'],target=target,config=None,
        selected_role=next(iter(record['runtime']['providers'])),_prepared=profile_record,_config_sha256=structural['config_sha256'],
        _definition_sha256=target['manifest']['assets'][selected['role']]['sha256'] if _incomplete else None)
    proof={'kind':'selected_target_structural_proof','version':1,'prepared_digest':value['prepared_digest'],
        'manifest_key':target['manifest']['key'],'manifest_sha256':admission.digest(target['manifest']),
        'component':copy.deepcopy(component),'evidence':proof}
    probe={'domain':'selected-target-semantic-probe-v1','prepared_digest':value['prepared_digest'],
        'target_key':target['manifest']['key'],'proof_digest':admission.digest(proof),
        'preparation_validation_digest':bundle['key']}
    return structural,proof,probe,original_root


def _structure_capabilities(record,target,structural,proof,bindings):
    role=next(iter(record['runtime']['providers']))
    capability={key:copy.deepcopy(bindings['validator'][key]) for key in
        ('kind','version','policy_revision','selected_role','selected_runtime','occurrence') if key in bindings['validator']}
    capabilities={'engine':target['identity']['engine_version'],'engine_required':[],'required':[],
        'bindings':{role:{'provider':record['runtime']['providers'][role],'scoped_evidence':proof},
            'configuration-validator':{'provider':admission.CLAUDE_PROVIDER,'scoped_evidence':{
                'validator':capability,'question':bindings['question']}}},
        'purposes':{'validation':'configuration-validator','clarification':'configuration-validator'}}
    admission.require(capabilities==structural['capabilities'],'selected.state','capabilities differ from reports')
    return capabilities



def audit(root,scope=None,*,archive=False,holds=None):
    proposals={};receipts={};used_facts=set();used_pool=set();used_targets=set();missing_by_key={}
    for path in sorted((root/'selected-proposals').glob('*.json')):
        raw=read(root,path.relative_to(root).as_posix())
        if scope is None:scope=raw['scope']
        missing=set()
        value,record,target,bundle,refs=load(root,path.stem,scope,archive=archive,_missing=missing)
        retained_readables=_audit_structure(root,value,record,target,bundle,archive=archive,_incomplete=bool(missing))
        if missing:
            missing_by_key[path.stem]=missing
            if holds is not None:holds[path.stem]=sorted(missing)
        admission.require(bool(missing) or set(value['readables'])==set(retained_readables),
                          'selected.state','readable set differs')
        expected=retained_readables if not missing else {name:ref['sha256'] for name,ref in value['readables'].items()}
        for name,sha in expected.items():
            try:readable(root,value,target,refs,name,sha)
            except derived_package.SelectedCaptureMissing:
                admission.require(bool(missing),'selected.state','untracked missing readable')
        proposals[path.stem]=(value,record,target,bundle)
        used_facts.add(bundle['key']);used_targets.add(target['manifest']['key'])
        used_pool.update(ref['sha256'] for ref in refs.values() if ref['relative'].startswith('selected-preparation-blobs/'))
    for key,(value,_,_,_) in proposals.items():
        seen={key};revision=value['revision']
        while revision is not None:
            previous=revision['previous']
            admission.require(previous in proposals and previous not in seen,'selected.state','missing or cyclic revision')
            seen.add(previous);revision=proposals[previous][0]['revision']
    for path in sorted((root/'selected-semantic').glob('*.json')):
        value=read(root,path.relative_to(root).as_posix());fields(value,SEMANTIC_FIELDS)
        admission.require(value['proposal_key'] in proposals,'selected.state','semantic receipt lacks proposal')
        checked=semantic_record(root,value['proposal_key'],value['correlation_key'])
        admission.require(checked==value and path.stem==admission.digest({'proposal_key':value['proposal_key'],
            'correlation_key':value['correlation_key']}),'selected.state','semantic receipt name differs')
        proposal,_,target,_=proposals[value['proposal_key']]
        binding=_audit_pure_binding(root,scope,target,proposal['structural']['config_sha256'],value['session'],
                             value['pure_report'],archive=archive,_incomplete=value['proposal_key'] in missing_by_key)
        admission.require(binding['selected_runtime']==proposal['structural']['validator_binding']['selected_runtime'],
            'selected.state','retained receipt runtime differs from original structure')
        admission.require(binding==value['binding'] and value['inputs_digest']==
            component_controls.digest(value['session']['intent']['inputs'],'dispatcher-pure-v1') and
            value['correlation_key'] not in receipts,'selected.state','semantic receipt binding differs')
        receipts[value['correlation_key']]=value
    for container,expected,suffix in (('selected-preparations',used_facts,'.json'),
        ('selected-preparation-blobs',used_pool,''),('selected-targets',used_targets,'.json')):
        for path in (root/container).glob('*'):
            if path.name.endswith('.lock') or path.name.startswith('.pending-') or path.name.startswith('.package-'):continue
            if path.is_dir() and container=='selected-targets':
                admission.require(path.name in expected,'selected.state','unowned selected target tree');continue
            name=path.stem if suffix else path.name
            admission.require(path.name==name+suffix and name in expected,'selected.state','unreferenced retained selected data')
    return scope,receipts,bool(proposals)


def _fact_shapes(facts):
    fields(facts,('roots','roles','resources','skills','guidance','bootstrap'))
    def reads(value,asset=False):
        fields(value,('path','source_mode','bytes'));admission.relative(value['path'],'selected.fact')
        admission.require(type(value['source_mode']) is int and 0<=value['source_mode']<=0o7777 or
            asset and value['source_mode'] is None,'selected.fact','invalid original mode metadata')
    def closure(values):
        admission.require(isinstance(values,list),'selected.fact','closure must be an array')
        for value in values:
            admission.require(isinstance(value,dict) and isinstance(value.get('kind'),str),'selected.fact','invalid closure')
            kind=value['kind'];fields(value,('path','kind',*({'file':('read',),'alias':('resolved',),'directory':()}.get(kind,()))))
            admission.require(kind in ('file','alias','directory'),'selected.fact','unknown closure kind')
            admission.relative(value['path'],'selected.fact')
            if kind=='file':reads(value['read'])
            elif kind=='alias':admission.relative(value['resolved'],'selected.fact')
    for name,names in (('roots',('name','path','kind')),('roles',('name','root','path','read')),
                       ('resources',('index','root','path','read'))):
        admission.require(isinstance(facts[name],list),'selected.fact','fact collection must be an array')
        for value in facts[name]:
            fields(value,names)
            if name!='roots':reads(value['read'])
    admission._root_names(facts['roots'])
    for value in facts['roles']:
        for name in ('name','root','path'):admission.text(value[name],'selected.fact')
    for position,value in enumerate(facts['resources']):
        admission.require(type(value['index']) is int and value['index']==position,'selected.fact','resource index differs')
        admission.text(value['root'],'selected.fact');admission.relative(value['path'],'selected.fact')
    admission.require(isinstance(facts['skills'],list),'selected.fact','skills must be an array')
    for skill in facts['skills']:
        fields(skill,('path_ref','source','active','raw_digest','root','base','base_chain','base_is_directory',
                      'walk','skipped_directories','closure','reads'))
        admission.require(type(skill['active']) is bool and skill['base_is_directory'] is True and
            isinstance(skill['base_chain'],list) and isinstance(skill['reads'],list),'selected.fact','invalid skill metadata')
        for name in ('path_ref','source','root'):admission.text(skill[name],'selected.fact')
        digest(skill['raw_digest']);admission.relative(skill['base'],'selected.fact')
        for base in skill['base_chain']:
            fields(base,('path','exists','missing_symlink','symlink'));admission.relative(base['path'],'selected.fact')
            admission.require(type(base['exists']) is bool and base['symlink'] is False and
                (base['missing_symlink'] is None if base['exists'] else base['missing_symlink'] is True),
                'selected.fact','base observation differs')
        admission.require(admission._skill_walk_membership(skill['walk'],'selected.fact')==skill['skipped_directories'],
                          'selected.fact','walk membership differs')
        closure(skill['closure'])
        for value in skill['reads']:reads(value)
    fields(facts['guidance'],('starts','closure'))
    admission.require(isinstance(facts['guidance']['starts'],list) and len(facts['guidance']['starts'])==len(admission.GUIDANCE),
                      'selected.fact','guidance starts differ')
    for name,start in zip(admission.GUIDANCE,facts['guidance']['starts']):
        fields(start,('path','present'))
        admission.require(start['path']==name and type(start['present']) is bool,'selected.fact','guidance presence differs')
    closure(facts['guidance']['closure'])
    if facts['bootstrap'] is not None:
        fields(facts['bootstrap'],('asset','source','read'))
        admission.require(facts['bootstrap']['asset']=='bootstrap/configuration-validator.toml' and
            facts['bootstrap']['source'] in ('file','asset'),'selected.fact','invalid bootstrap metadata')
        reads(facts['bootstrap']['read'],facts['bootstrap']['source']=='asset')
