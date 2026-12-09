"""PRE-P1 genuine cold Claude transcripts; all engine cases are opt-in and unqualified."""
import base64
import copy
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import time
import unittest

from cf_workflows import admission, dk_pr_fix, package, runtime_package
from tests.selected_cold_fixture import cold_fixture, digest, snapshot
from scripts.check_package_build import TOOLCHAIN_COMMIT as ENGINE_COMMIT
from tests.test_plan_admission_engine_runtime import SOURCE_FINGERPRINT
BRIDGE_ASSETS = {'bridge.mjs': '7a0cca533fadb7bee4307445a1cdcd2469f2c990aac7784115e233870df1b46b', 'native-effort.mjs': '8454abcb14a5bbfa0e6c57f885fef70fa73d4f3616825ad878525954544c0d45', 'broker-stream.mjs': 'e36ea030c01e177eeef6c4d38801f98c14f1bd1af5cd8dfa0b1fae8c56d7a9c5', 'isolation.mjs': 'f8d481fc9f7b8837c8ae8d0245f9535bdb2e493ba1c3fafacb6d2e6c74278005'}
HOST = r'''import base64
import copy
import os
import hashlib
import json
from pathlib import Path
import shutil
from cf_workflows import admission, component_controls, derived_package, dk_pr_fix, package, skills, skill_installation
from cf_workflows.installed_sessions import EngineTransport


def dispatch(context, engine):
    # This fixed path belongs to the external cold fixture, never SDK stdout.
    path = Path(context['scope']['original_root']).parent/'profile-cold-operations.jsonl'
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'wb') as stream:
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try: os.fsync(directory)
        finally: os.close(directory)
        def encode(value):
            if isinstance(value, bytes):
                return {'kind':'bytes','base64':base64.b64encode(value).decode('ascii')}
            raise TypeError('unsupported cold observation type')
        def capture(event):
            stream.write((json.dumps(event,ensure_ascii=False,allow_nan=False,default=encode)+'\n').encode())
            stream.flush();os.fsync(stream.fileno())
        try: return _dispatch(context, engine, capture)
        except BaseException as error:
            try: capture({'phase':'host_error','error':{'type':type(error).__name__,'message':str(error)}})
            except BaseException: pass  # Preserve the original host failure and earlier durable frames.
            raise


def _dispatch(context, engine, capture):
    calls, components = [], []
    class ColdOnly:
        def observed(self, operation, request, invoke):
            number = len(calls)-1
            capture({'sequence':number,'phase':'request','operation':operation,'request':copy.deepcopy(request)})
            try: response = invoke()
            except BaseException as error:
                try: capture({'sequence':number,'phase':'error','operation':operation,
                              'error':{'type':type(error).__name__,'message':str(error)}})
                except BaseException: pass
                raise
            capture({'sequence':number,'phase':'response','operation':operation,'response':response})
            return response
        def read_asset(self, name):
            assert name in ('host/cf_workflows/source-installation.json',
                            'host/cf_workflows/bootstrap/configuration-validator.toml'), name
            calls.append({'operation':'read_asset','name':name})
            return self.observed('read_asset', {'name':name}, lambda: engine.read_asset(name))
        def package_identity(self, **kw):
            calls.append({'operation':'package_identity','request':copy.deepcopy(kw)})
            return self.observed('package_identity', kw, lambda: engine.package_identity(**kw))
        def inspect_component_controls_v1(self, *, component):
            call={'request':copy.deepcopy(component)}
            calls.append({'operation':'inspect_component_controls_v1','request':copy.deepcopy(component)})
            try:call['response']=self.observed('inspect_component_controls_v1',component,
                lambda: engine.inspect_component_controls_v1(component=component))
            except BaseException as error:
                call['error']=str(error);components.append(call);raise
            components.append(call)
            return call['response']
        def __getattr__(self,name):
            raise AssertionError('forbidden PRE-P1 engine operation: '+name)

    scope=context['scope'];install=Path(scope['original_root']);workspace=Path(scope['workspace'])
    inputs=context['request']['inputs']
    assert set(inputs)=={'schema_version','kind','phase','request','configuration','invocation','deployment'}
    assert inputs['schema_version']==1 and inputs['kind']=='cf-workflows-admission' and inputs['phase']=='inspect'
    roots={'repository':workspace,dk_pr_fix.INSTALL_ROOT:install};port=ColdOnly()
    transport=EngineTransport(context,port,roots=roots,install=install)
    source_digest=transport.verify_installation()
    original=port.package_identity(root=str(install))
    assert original['digest']==scope['original_digest'] and original['host_digest']==scope['host_digest']
    def asset(name):
        assert name=='bootstrap/configuration-validator.toml'
        return port.read_asset('host/cf_workflows/'+name)
    captured=admission._prepare_with_facts(**{key:copy.deepcopy(inputs[key]) for key in
        ('request','configuration','invocation','deployment')},roles=dk_pr_fix.role_catalog(install),roots=roots,read_asset=asset)
    record=captured['prepared'];prepared_digest=admission.preparation_digest(record)
    assert record['runtime']['providers']=={'task':admission.CLAUDE_PROVIDER}
    plan=skills.prepared_session_plan(record)
    [binding]=[item for item in plan['occurrences'] if item['skills']]
    [sibling]=[item for item in plan['occurrences'] if not item['skills']]
    assert binding['findings']=='independent_verification' and not binding['writes']
    skill=record['skills'][binding['skills'][0]['id']]
    assert skill['model']=='claude-sonnet-4-6' and skill['arguments']=='Inspect only the retained rules.'
    assert len(skill['children']) in (0,1)
    verification=plan['verification'];assert verification['sources']==[binding['occurrence']] and verification['skills']==[]
    original_record=admission.load_json(port.read_asset('host/cf_workflows/source-installation.json'))
    projected=dk_pr_fix.prepared_projection(record)
    assets,final_inputs,metadata,skill_inputs,reads=skill_installation._materialization(
        [binding],record['skills'],record['adapters'],install,original_record['files'],projected['inputs'],'workflows/main.yml')
    materialized_names=list(assets)
    assets.update(skill_installation._capture(reads,roots))
    [input_name]=skill_inputs
    [role]=[name for name in assets if name.startswith('workflows/agents/')]
    assert hashlib.sha256(assets[role]).hexdigest()==metadata[binding['occurrence']]['definition_digest']
    source_files,_=derived_package._files(install)
    target=install.parent/'profile cold derivative'
    assert not target.exists()
    shutil.copytree(install,target)
    descriptor=package.parse_descriptor(source_files['plugin.yaml'][1])
    descriptor['resources']=[name for name in descriptor.get('resources',[]) if package.local_path(name,'cold.resources')!='agents.yml']
    descriptor['resources'] += [name for name in materialized_names if name not in source_files]
    descriptor['resources'] += ['skill-inputs/']
    assets['plugin.yaml']=(json.dumps(descriptor,sort_keys=True,indent=2)+'\n').encode()
    (target/'agents.yml').unlink(missing_ok=True)
    for name,data in assets.items():
        admission.relative(name,'cold.asset');path=target/name;path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(data);path.chmod(source_files[name][0] if name in source_files else 0o644)
    dk_pr_fix.write_closure(target)
    final_inputs[input_name]={'directory':str(target/skill_inputs[input_name])}
    derived=port.package_identity(root=str(target))
    assert all(derived[key]==original[key] for key in ('host_digest','name','version','engine_version','skill','workflow'))
    assert port.package_identity(root=str(install))==original
    component=derived_package._selected_component_record(scope,target,derived,final_inputs,binding,
        {'input_name':input_name},hashlib.sha256(source_files['workflows/native.yml'][1]).hexdigest(),
        hashlib.sha256(assets['workflows/native.yml']).hexdigest())
    config_path=workspace/'agents.yml';config=config_path.read_bytes()
    first=port.inspect_component_controls_v1(component=copy.deepcopy(component))
    assert first['status']=='controls_admitted' and first['execution_authority']=='none' and first['task_payload']=='not_validated'
    assert first['selected_role']=='task' and first['selected_runtime']=='claude-sdk@0.3.332'
    assert first['definition_sha256']==hashlib.sha256(assets[role]).hexdigest()
    controls=first['effective_controls']
    assert controls['model']==skill['model'] and controls['effort']=='' and controls.get('effort_profile','')==''
    assert controls['native_tools']==['Read'] and controls['broker_grants']==[] and controls['formatting_tool'] is True
    assert type(controls['turns']) is int and controls['turns']==final_inputs['turns']
    assert type(controls['turn_ceiling']) is int and 0<controls['turns']<=controls['turn_ceiling']
    evidence=first['scoped'];assert evidence['version']==1 and evidence['status']=='admitted' and evidence['skill_status']=='admitted'
    assert all(admission.SHA256.fullmatch(evidence[key]) for key in ('identity','runtime_identity','workspace_identity','skill_identity'))
    assert evidence['workspace_identity']==component_controls.digest(scope['workspace'],'native-occurrence-reuse-v1')
    assert evidence['identity']==component_controls.digest([evidence['runtime_identity'],evidence['workspace_identity'],
        'admitted',evidence['skill_identity']],'native-occurrence-reuse-v1')
    provenance=first['provenance']
    expected={'original_package_digest':scope['original_digest'],'derived_package_digest':derived['digest'],
        'host_digest':scope['host_digest'],'request_digest':scope['request_digest'],
        'workspace_digest':hashlib.sha256(scope['workspace'].encode()).hexdigest(),
        'component':'workflows/native.yml','coordinate':'workflows/native.yml/jobs/'+component['job']+'/steps/1',
        'original_component_file_sha256':component['original_component_file_sha256'],
        'derived_component_file_sha256':component['derived_component_file_sha256'],
        'config_sha256':hashlib.sha256(config).hexdigest(),
        'inputs_digest':component_controls.digest(component['inputs'],'dispatcher-component-controls-v1')}
    caller={'version':scope['version'],'request_id':scope['request_id'],'request_digest':scope['request_digest'],
        'workspace_digest':expected['workspace_digest'],'source_digest':scope['original_digest'],
        'host_digest':scope['host_digest'],'skill':scope['skill']}
    raw=json.dumps(caller,ensure_ascii=False,separators=(',',':'),allow_nan=False)
    for char,escaped in (('&','\\u0026'),('<','\\u003c'),('>','\\u003e'),('\u2028','\\u2028'),('\u2029','\\u2029')):
        raw=raw.replace(char,escaped)
    expected['caller_digest']=hashlib.sha256(b'dispatcher-component-controls-v1\0'+raw.encode()).hexdigest()
    assert all(provenance[key]==value for key,value in expected.items())
    assert all(admission.SHA256.fullmatch(value) for key,value in provenance.items() if key not in ('component','coordinate'))
    assert all(admission.SHA256.fullmatch(first[key]) for key in ('identity','definition_digest','output_digest'))
    repeated=port.inspect_component_controls_v1(component={**copy.deepcopy(component),'expected_identity':first['identity']})
    assert repeated==first
    native=admission.load_json((target/'workflows/native.yml').read_bytes());plain=[]
    for plain_binding in (sibling,verification):
        definition=plain_binding['definition']
        assert native['jobs']['initial']['steps'][0]['with']['agent']['definitions'][definition]=='agents/'+definition+'.yaml'
        plain_component=copy.deepcopy(component);plain_component['job']='initial'
        plain_component['inputs']={'mode':'initial','definition':definition,'turns':final_inputs['turns'],
            'task_input':{'task':{'id':plain_binding['occurrence']}}}
        report=port.inspect_component_controls_v1(component=plain_component)
        assert report['status']=='controls_admitted' and report['scoped']['skill_status']=='none'
        assert report['execution_authority']=='none' and report['task_payload']=='not_validated'
        assert report['definition_sha256']==hashlib.sha256((target/'workflows/agents'/(definition+'.yaml')).read_bytes()).hexdigest()
        assert port.inspect_component_controls_v1(component={**copy.deepcopy(plain_component),'expected_identity':report['identity']})==report
        plain.append({'binding':plain_binding,'component':plain_component,'report':report})
    negatives=[]
    def refuse(name,request,reason):
        try:report=port.inspect_component_controls_v1(component=request)
        except Exception as error:
            assert reason in str(error),(name,str(error));negatives.append({'name':name,'request':request,'error':str(error)})
        else:raise AssertionError((name,'expected genuine engine refusal',report))
    foreign=copy.deepcopy(component);foreign['inputs'][input_name]={'directory':str(workspace/'supplied/lint')}
    refuse('foreign_skill_directory',foreign,'foreign_component_skill_source')
    wrong=copy.deepcopy(component);wrong['derived_component_file_sha256']='0'*64
    refuse('wrong_component_source',wrong,'component_file_identity_changed')
    try:
        config_path.write_bytes(config.replace(b'model: claude-sonnet-4-6',b'model: changed-model',1))
        assert config_path.read_bytes()!=config
        refuse('changed_configuration_expected_identity',{**copy.deepcopy(component),'expected_identity':first['identity']},
            'component_inspection_identity_changed')
    finally:config_path.write_bytes(config)
    def unsupported_config(name,changed):
        assert changed!=config
        try:
            config_path.write_bytes(changed)
            report=port.inspect_component_controls_v1(component=copy.deepcopy(component))
            assert report['status']=='unsupported' and report.get('reason'),(name,report)
            negatives.append({'name':name,'boundary':'genuine-engine-controls','request':copy.deepcopy(component),
                'config_sha256':hashlib.sha256(changed).hexdigest(),'config':changed.decode(),'response':report})
        finally:config_path.write_bytes(config)
    unsupported_config('undeclared_native_tool',config.replace(b'tools: [Read]',b'tools: [Read, Bash]',1))
    unsupported_config('broker_grant',config.replace(b'tools: [Read]',
        b'tools: [Read]\n    mcp-grants: [{server: fixture, tool: unsafe}]',1))
    if skill['children']:
        unsupported_config('child_parent_missing_Read',config.replace(b'tools: [Read]',b'tools: []',1))
    # Authored effort is a real owned role-source variant, not a changed response.
    role_path=target/role;role_bytes=role_path.read_bytes();effort_bytes=role_bytes+b'reasoning-effort: high\n'
    try:
        role_path.write_bytes(effort_bytes);dk_pr_fix.write_closure(target)
        effort_identity=port.package_identity(root=str(target))
        effort_component=copy.deepcopy(component);effort_component['intent']['derived_digest']=effort_identity['digest']
        report=port.inspect_component_controls_v1(component=effort_component)
        assert report['status']=='unsupported' and report.get('reason'),report
        negatives.append({'name':'authored_effort','boundary':'genuine-engine-controls','request':effort_component,
            'role':role,'role_bytes':effort_bytes.decode(),'response':report})
    finally:
        role_path.write_bytes(role_bytes);dk_pr_fix.write_closure(target)
    # Declare impossible children honestly at the canonical source boundary, never as a fabricated engine receipt.
    if skill['children']:
        for name in ('duplicate_children','foreign_resource','extra_child_control','unsupported_child_model'):
            changed=copy.deepcopy(inputs);declared=changed['invocation']['skills'][0]
            if name=='duplicate_children':declared['children']*=2
            elif name=='foreign_resource':declared['children'][0]['resources']=['outside.md']
            elif name=='extra_child_control':declared['children'][0]['max_turns']=3
            else:declared['model']='other-model'
            try:
                invalid=admission._prepare_with_facts(**{key:changed[key] for key in
                    ('request','configuration','invocation','deployment')},roles=dk_pr_fix.role_catalog(install),
                    roots=roots,read_asset=asset)['prepared']
                invalid_bindings=[item for item in skills.prepared_session_plan(invalid)['occurrences'] if item['skills']]
                skill_installation._materialization(invalid_bindings,invalid['skills'],invalid['adapters'],install,
                    original_record['files'],dk_pr_fix.prepared_projection(invalid)['inputs'],'workflows/main.yml')
            except (admission.AdmissionError,ValueError) as error:
                negatives.append({'name':name,'boundary':'canonical-local-refusal','invocation':changed['invocation'],
                    'error':str(error)})
            else:raise AssertionError((name,'invalid declared child admitted'))
    assert port.package_identity(root=str(install))==original and port.package_identity(root=str(target))==derived
    assert config_path.read_bytes()==config
    final_files,_=derived_package._files(target)
    expected_files={name:(mode,data) for name,(mode,data) in source_files.items() if name not in ('agents.yml','closure.json')}
    expected_files.update({name:(source_files[name][0] if name in source_files else 0o644,data) for name,data in assets.items()})
    assert {name:value for name,value in final_files.items() if name!='closure.json'}==expected_files
    return {'qualification':'cold-source-controls-only','execution_authority':'none','target_execution':'not_requested',
        'prepared_digest':prepared_digest,'source_closure_digest':source_digest,'plan':plan,'selected':binding,
        'skill':{key:skill[key] for key in ('id','name','sha256','files','model','arguments','children')},
        'materialized_bindings':metadata,'original_identity':original,'derived_identity':derived,
        'target':{'root':str(target),'inputs':final_inputs,'component':component,'role':role,'input_name':input_name},
        'calls':calls,'components':components,'plain':plain,'negatives':negatives,
        'asset_records':{name:{'sha256':hashlib.sha256(data).hexdigest(),'mode':final_files[name][0]} for name,data in assets.items()},
        'installed_admission_created':False,'semantic_or_target_journal_created':False}
'''


def retained_files(root):
    """Retain complete noncredential cold source bytes before successful fixture disposal."""
    result = {}
    for name, (mode, expected) in snapshot(root).items():
        if expected is None:
            result[name] = {'mode': mode, 'kind': 'directory'}
        else:
            data = (root / name).read_bytes()
            if digest(data) != expected:
                raise ValueError('cold source changed during capture')
            result[name] = {'mode': mode, 'kind': 'file', 'sha256': expected,
                            'base64': base64.b64encode(data).decode()}
    return result




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
