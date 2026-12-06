"""Private initial native result/claim join; no public execution activation."""
import sqlite3
import copy
from dataclasses import dataclass
import hashlib
from pathlib import Path
import re

from . import app,capture,core,native_accept_source as source,native_controls,prepare,runtime_controls as rc

_VALIDATED=object()
_FIELDS=('version','kind','execution_authority','current_run','coordinate','attempt_id','task_attempt_id',
    'agent','invocation_id','operation_digest','dispatch_input_digest','definition_sha256','definition_identity',
    'skill_identity','session_fingerprint','delivery','structured_sha256','selected_attempt_id','message_owner_attempt_id',
    'prompt_sha256','input_sha256','output_sha256','message','worker')


def _hash(domain,raw):return hashlib.sha256(domain.encode()+b'\0'+raw).hexdigest()


def _indent(raw):
    """Go MarshalIndent for already validated canonical JSON, retaining tokens."""
    out=[];depth=0;quoted=False;escaped=False;text=raw.decode()
    for i,char in enumerate(text):
        if quoted:
            out.append(char)
            if escaped:escaped=False
            elif char=='\\':escaped=True
            elif char=='"':quoted=False
        elif char=='"':quoted=True;out.append(char)
        elif char in '{[':
            out.append(char)
            if text[i+1] not in '}]':depth+=1;out.append('\n'+'  '*depth)
        elif char in '}]':
            if text[i-1] not in '{[':depth-=1;out.append('\n'+'  '*depth)
            out.append(char)
        elif char==',':out.append(',\n'+'  '*depth)
        elif char==':':out.append(': ')
        else:out.append(char)
    return ''.join(out).encode()


def delivery_digests(call,schema):
    instruction=(b'Structured output contract:\n- Return only valid JSON.\n'
        b'- Do not wrap the JSON in markdown.\n- Do not include prose before or after the JSON.\n'
        b'- The JSON must match this schema:\n'+_indent(rc.go_json(schema))+b'\n')
    output=b'{"format":"json","schema":'+rc.go_json(schema)+b'}'
    return {'prompt_sha256':_hash('helper-native-dependency-prompt-v2',call['prompt'].encode()+b'\n\n'+instruction),
        'input_sha256':_hash('helper-native-dependency-task-input-v2',rc.go_json(call['task_input'])),
        'output_sha256':_hash('helper-native-dependency-output-contract-v2',output)}


def _evidence(value,context,record,inputs):
    _evidence_header(value,context)
    source.current(value['current_run'],context.port)
    return _delivery_evidence(value,context,record,inputs)


def _recovery_evidence(value,context,record,inputs):
    # The ORIGINAL readonly flat native_accept wire has its own sealed port;
    # it must never impersonate an execute NativeAcceptPort or change phase.
    from . import ordinary_action
    rc._require(type(context.port) is ordinary_action._ReadPort and
        context.port._operation=='native_accept' and context.port._phase in ('reconcile','validate_checkpoint'))
    _evidence_header(value,context)
    ordinary_action._current(value['current_run'],context.port)
    return _delivery_evidence(value,context,record,inputs)


def _evidence_header(value,context):
    rc._keys(value,_FIELDS,('provider_model_observation','effort'))
    rc._require(type(value['version']) is int and value['version']==2 and value['kind']=='helper-native-dependency-v2' and
        value['execution_authority']=='none' and rc.go_json(value['current_run'])==context.before_json)


def _delivery_evidence(value,context,record,inputs):
    projection=record['projection'];call=projection['delivery_call']
    prefix=rc.strict_json(context.association_json)['package_prefix']
    expected=prefix+projection['prospective_component']['workflow']+'/jobs/'+projection['prospective_component']['job']+'/steps/task'
    rc._require(value['coordinate']==expected and value['agent']==inputs['agent'] and
        type(value['agent']) is str and re.fullmatch('agent_[a-f0-9]{32}',value['agent']) and
        value['attempt_id']==value['selected_attempt_id'] and value['task_attempt_id']==value['message_owner_attempt_id'] and
        value['skill_identity']=='' and value['definition_sha256']==projection['definition_sha256'])
    for name in ('attempt_id','task_attempt_id','invocation_id'):rc._text(value[name],256)
    for name in ('operation_digest','dispatch_input_digest','definition_identity','session_fingerprint','structured_sha256',
                 'prompt_sha256','input_sha256','output_sha256'):rc._sha(value[name])
    files={p:(m,b) for p,m,b in context.files}
    raw=files[projection['definition_path']][1];definition=prepare.agent_definition(raw)
    effective={'model':projection['requested_model'] or definition.get('model'),'effort':definition.get('reasoning-effort',''),'turns':call['turns']}
    if not effective['model']:effective['model']=record['inspection']['controls']['effective_controls']['model']
    rc._keys(value['delivery'],('model','effort','turns'))
    rc._require(value['delivery']=={k:effective[k] for k in ('model','effort','turns')} and
                type(value['delivery']['turns']) is int and value['delivery']['turns']==call['turns'])
    schema=native_controls._json(files['workflows/native.yml'][1])['schemas']['task-report']
    for key,expected in delivery_digests(call,schema).items():rc._require(value[key]==expected)
    rc._require(value['structured_sha256']==hashlib.sha256(rc.go_json(inputs['report'])).hexdigest())
    rc._keys(value['message'],('sequence','generation','status'));rc._keys(value['worker'],('task_turns','remaining_turns','status'))
    rc._integer(value['message']['sequence'],1);rc._integer(value['message']['generation'],1)
    rc._integer(value['worker']['task_turns'],1);rc._integer(value['worker']['remaining_turns'])
    rc._require(value['message']['status']=='succeeded' and value['worker']['status']=='idle' and
        value['worker']['task_turns']==call['turns'] and value['worker']['remaining_turns']<=value['worker']['task_turns'])
    _observations(value)
    # Message generation is historical; recovery can advance the current owner.
    # Remaining is current allowance, never inferred per-message consumption.
    return value


def _observations(value):
    # Optional provider scope is retained, never elevated to serving attestation.
    if 'provider_model_observation' in value:
        observation=value['provider_model_observation']
        rc._keys(observation,('version','provider','scope','source','model','provider_version','session_fingerprint'),('turn_id','response_id'))
        rc._require(type(observation['version']) is int and observation['version']==1 and
            observation['session_fingerprint']==value['session_fingerprint'])
        rc._text(observation['model'],512);rc._text(observation['provider_version'],256)
        if observation['provider']=='codex-app-server':
            rc._require(observation['scope']=='thread_configuration' and
                observation['source'] in ('thread/start.model','thread/resume.model') and
                observation['provider_version'].startswith('codex_cli_rs/') and 'response_id' not in observation)
            rc._text(observation['turn_id'],256)
        else:
            rc._require(observation['provider']=='claude-sdk' and observation['scope']=='last_parent_response' and
                observation['source']=='sdk.assistant.message.model' and observation['provider_version']=='claude-agent-sdk@0.3.332' and
                'turn_id' not in observation)
            rc._text(observation['response_id'],256)
    if 'effort' in value:
        effort=value['effort']
        rc._keys(effort,('profile','model','requested','applied','definition_identity','agent','invocation_id','task_attempt_id','session_fingerprint'))
        rc._require(effort['profile']=='claude-sdk@0.3.332/cli-2.1.332/sonnet46-native-high-v1' and
            effort['model']==value['delivery']['model']=='claude-sonnet-4-6' and
            effort['requested']==effort['applied']==value['delivery']['effort']=='high' and
            all(effort[key]==value[key] for key in ('definition_identity','agent','invocation_id','task_attempt_id','session_fingerprint')))


@dataclass(frozen=True,init=False)
class AppliedResult:
    result_json: bytes
    evidence_json: bytes
    reentry: bool
    def __init__(self,result,evidence,reentry,*,_seal=None):
        rc._require(_seal is _VALIDATED)
        object.__setattr__(self,'result_json',rc.go_json(result));object.__setattr__(self,'evidence_json',rc.go_json(evidence))
        object.__setattr__(self,'reentry',reentry)


@dataclass(frozen=True,init=False)
class _Intent:
    context: source.NativeAcceptContext
    root: Path
    ledger: object
    binding_json: bytes
    original_claim_json: bytes
    base_json: bytes
    operation: str
    action_binding: object
    def __init__(self,context,root,ledger,plan,inputs,claim,base,operation,action_binding=None,*,_seal=None):
        rc._require(_seal is _VALIDATED)
        for field,value in (('context',context),('root',Path(root)),('ledger',ledger),('operation',operation),('action_binding',action_binding)):
            object.__setattr__(self,field,value)
        for field,value in (('binding_json',[plan,inputs]),('original_claim_json',claim),('base_json',base)):
            object.__setattr__(self,field,rc.go_json(value))

    def before_update(self):
        rc._require(self.ledger.db.in_transaction and
            rc.go_json(app._claim(self.ledger,rc.strict_json(self.original_claim_json)['id']))==self.original_claim_json)

    def commit(self,result,reference):
        rc._require(self.ledger.db.in_transaction)
        old=rc.strict_json(self.original_claim_json);row=app._claim(self.ledger,old['id'])
        rc._require(row['assignment']==old['assignment'] and row['task']==old['task'] and row['fingerprint']==old['fingerprint'] and
            row['agent']==rc.strict_json(self.binding_json)[1]['agent'] and row['report']==reference and
            row['state'] in ('complete','incomplete','optional_failed'))
        base=rc.strict_json(self.base_json);record={**base,'result':result,'report_reference':reference,'claim_row':row}
        artifact=core.artifact(self.root,record)
        rc._require(not self.ledger.db.execute('SELECT 1 FROM operations WHERE id=?',(self.operation,)).fetchone())
        self.ledger.db.execute('INSERT INTO operations(id,kind,input,state,result) VALUES(?,?,?,?,?)',
            (self.operation,'ordinary-applied-v1',core.digest(base),'complete',artifact))
        if self.action_binding is not None:
            from . import ordinary_action
            ordinary_action.commit_accept(self.action_binding,self.context,artifact,result)
        self.context.finish()


def _retained_result(root,ledger,claim,assignment,inputs,retained):
    report=core.read_artifact(root,claim['report'])
    rc._keys(report,('claim','agent','round','report'),('contract_error',))
    original=copy.deepcopy(inputs['report'])
    try:original=app.decode_native_report(original)
    except app.ReportContractError:pass
    rc._require(report['claim']==claim['id'] and report['agent']==inputs['agent'] and
        type(report['round']) is int and report['round']==0 and rc.go_json(report['report'])==rc.go_json(original))
    rejected=ledger.db.execute('SELECT agent,report,reason FROM report_rejections WHERE claim_id=? AND round=0',(claim['id'],)).fetchone()
    submitted=ledger.db.execute('SELECT agent,report FROM submissions WHERE claim_id=? AND round=0',(claim['id'],)).fetchone()
    feedback={'checklist':assignment['task']['checklist'],'prior_report':claim['report'],'original_findings':assignment['findings']}
    if 'contract_error' in report:
        rc._require(rejected and not submitted and tuple(rejected)==(inputs['agent'],core.canonical(original).decode(),report['contract_error']) and
            claim['state']=='incomplete' and claim['coverage']=='')
        feedback['contract_error']=report['contract_error'];complete=False
    else:
        rc._require(submitted and not rejected and tuple(submitted)==(inputs['agent'],core.canonical(original).decode()) and
            claim['state'] in ('complete','incomplete'))
        complete=claim['state']=='complete'
        if complete:
            row=ledger.db.execute('SELECT task,kind,fingerprint,agent,report FROM accepted_reports WHERE reference=?',(claim['report'],)).fetchone()
            rc._require(row and tuple(row)==(claim['task'],assignment['task']['kind'],claim['coverage'],inputs['agent'],core.canonical(original).decode()))
    rc._require(retained=={'claim':claim['id'],'complete':complete,'agent':inputs['agent'],
        'settled':complete,'feedback':feedback,'report':claim['report']})


def _validate(intent,root,ledger,plan,inputs,claim):
    rc._require(type(intent) is _Intent and intent.ledger is ledger and intent.root==Path(root) and
        intent.binding_json==rc.go_json([plan,inputs]) and intent.original_claim_json==rc.go_json(claim))
    intent.context.finish();return intent


def accept(port,root,ledger,plan,inputs,*,provider,_actions_root=Path('/actions'),_timeout=2.0,_action_binding=None):
    """Initial round0 only. Original checklist continuation remains held."""
    try:
        rc._require(type(port) is source.NativeAcceptPort and type(provider) is capture.GitHub and
                    type(ledger) is core.Ledger and not ledger.read_only and not ledger.db.in_transaction)
        owned=rc.strict_json(rc.go_json({'plan':plan,'inputs':inputs}));plan,inputs=owned['plan'],owned['inputs']
        rc._keys(inputs,('plan','claim','agent','report','round'))
        rc._require(type(inputs['round']) is int and inputs['round']==0 and
            inputs['plan']=='artifacts/'+core.digest(plan)+'.json' and core.read_artifact(root,inputs['plan'])==plan)
        if _action_binding is not None:
            from . import ordinary_action
            ordinary_action._binding(_action_binding,root,ledger,'native_accept')
            rc._require(_action_binding.normalized_json==rc.go_json(inputs))
        context=source.read(port,_actions_root=_actions_root,_timeout=_timeout)
        with capture._read_deadline(context.deadline), ledger._read_before_end():
            claim=app._active(app._claim(ledger,inputs['claim']));task=app._task(plan,claim['task'])
            assignment=core.read_artifact(root,claim['assignment'])
            rc._require(task['kind']=='review' and task['writes'] is False and 'supplied_skill' not in task and
                task.get('native_control') and assignment['task']==task and assignment['claim']==claim['id'] and
                ledger.logical_run==plan['logical_run'] and plan['execution_fingerprint']==port._context['execution_fingerprint'])
            rows=ledger.db.execute("SELECT input,result FROM operations WHERE kind='ordinary-claim-source-v1' AND state='complete' LIMIT 41").fetchall()
            rc._require(len(rows)<=40)
            records=[(row,core.read_artifact(root,row['result'])) for row in rows]
            matches=[(row,record) for row,record in records if record['result']['claim']==claim['id']]
            rc._require(len(matches)==1);row,record=matches[0]
            rc._keys(record,('version','kind','execution_authority','input_identity','ordinary_inputs','projection','source','inspection','result','applied_evidence'))
            rc._sha(record['input_identity'])
            rc._require(type(record['version']) is int and record['version']==1 and
                record['applied_evidence']=='required-before-acceptance' and record['kind']=='cf-ordinary-claimed-delivery-v1' and record['execution_authority']=='none' and
                row['input']==record['input_identity'] and record['projection']['original_call']['task_input']==assignment and
                record['projection']['original_call']['plan']==inputs['plan'])
            files={p:(m,b) for p,m,b in context.files}
            manifest=native_controls._validate_v2(files)
            call=record['projection']['original_call']
            original_inputs={'plan':inputs['plan'],'task':task['id'],'turns':plan['turns'],'payload':{}}
            expected_projection=native_controls._project_call_manifest(plan,task,assignment,call,original_inputs,manifest)
            rc._require(record['projection']==expected_projection and record['result']=={
                'claim':claim['id'],'invoke':True,'complete':False,'definition':expected_projection['delivery_call']['definition'],
                'prompt':call['prompt'],'task_input':assignment,'report':''})
            rc._require(plan['helper_manifest']=={p.removeprefix('helpers/'):hashlib.sha256(b).hexdigest()
                for p,m,b in context.mounted if p.startswith('helpers/')})
            capsule=rc.strict_json(context.capsule_json)
            receipt={k:capsule[k] for k in ('key','input_identity','base_manifest','prepared_digest','request_reference','provenance')}
            rc._require(record['ordinary_inputs']==receipt)
            association=rc.strict_json(context.association_json);old_source=record['source']['authenticated_source']
            rc._require(all(old_source[k]==association[k] for k in
                ('capture_identity','source_manifest_id','native_plan_identity','package_prefix')))
            before=rc.strict_json(context.before_json);old_current=record['inspection']['current_run']
            rc._require(old_current['root_run_id']==before['root_run_id'] and old_current['native_plan_identity']==before['native_plan_identity'] and
                old_current['package']==before['package'] and old_current['provenance']==before['provenance'])
            evidence=_evidence(rc._rpc(port._descriptor,{'operation':'get_current_native_dependency_v2'},context.deadline),context,record,inputs)
            context.finish()
            operation='ordinary_applied_'+core.digest([claim['id'],inputs['round']])
            base={'version':1,'kind':'cf-ordinary-applied-native-v1','execution_authority':'none',
                'claim_record':row['result'],'claim':claim['id'],'round':0,'inputs':inputs,'native':evidence,
                'accept_operation_key':port._context['operation_key'],
                'ordinary_inputs':receipt,'source':association}
            saved=ledger.db.execute('SELECT kind,state,result,input FROM operations WHERE id=?',(operation,)).fetchone()
            if saved:
                rc._require(tuple(saved)[:2]==('ordinary-applied-v1','complete'))
                old=core.read_artifact(root,saved['result']);historical=copy.deepcopy(old['native']);actual=copy.deepcopy(evidence)
                old_owner=historical['current_run'].pop('runtime_owner');new_owner=actual['current_run'].pop('runtime_owner')
                rc._require(old_owner['run_id']==new_owner['run_id'] and old_owner['generation']<=new_owner['generation'])
                rc._require(historical==actual and all(old[k]==base[k] for k in base if k!='native') and
                    old['report_reference']==claim['report'] and claim['agent']==inputs['agent'] and old['claim_row']==claim)
                rc._require(saved['input']==core.digest({key:old[key] for key in base}))
                _retained_result(root,ledger,claim,assignment,inputs,old['result'])
                context.finish()
                return AppliedResult(old['result'],old,True,_seal=_VALIDATED)
            rc._require(claim['state']=='claimed' and not claim['agent'] and
                not ledger.db.execute('SELECT 1 FROM submissions WHERE claim_id=?',(claim['id'],)).fetchone() and
                not ledger.db.execute('SELECT 1 FROM report_rejections WHERE claim_id=?',(claim['id'],)).fetchone())
            intent=_Intent(context,root,ledger,plan,inputs,claim,base,operation,_action_binding,_seal=_VALIDATED)
            result=app.accept(root,provider,ledger,plan,inputs,_ordinary_applied=intent)
            context.finish()
            saved=ledger.db.execute('SELECT result FROM operations WHERE id=?',(operation,)).fetchone()
            retained=core.read_artifact(root,saved['result'])
            rc._require(retained['result']==result)
            return AppliedResult(result,retained,False,_seal=_VALIDATED)
    except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('ordinary applied native evidence unavailable') from None
