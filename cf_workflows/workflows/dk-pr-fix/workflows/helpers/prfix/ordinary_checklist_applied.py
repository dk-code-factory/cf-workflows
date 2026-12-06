"""First readonly ordinary checklist native acceptance, not an active route.

The original action/process HOLD remains unchanged. This permit joins an actual
direct-needs native result to its original D1 prompt and original app SQL.
"""
import copy
from dataclasses import dataclass
import hashlib
from pathlib import Path
import re
import sqlite3

from . import (app,capture,checklist,core,native_accept_source as source,native_controls,
    ordinary_applied as initial,ordinary_baseline_applied as baseline,
    ordinary_checklist as predecessor,ordinary_checklist_checkpoint as checkpoint,
    ordinary_continuation as continuation,runtime_controls as rc)

_SEAL=object()
_KIND='ordinary-checklist-applied-v1'
_FIELDS=('version','kind','execution_authority','operation','fingerprint','wire','inputs','prepared_reference',
    'prepared_operation','claim_record','prior_claim','ordinary_inputs','source','native')


def _application_json(raw):
    # Original app/core storage accepts ordinary JSON values, not the private
    # token-preserving _Number string subclass. Never normalize a different
    # numeric token into the authenticated report: the exact wire must survive
    # the ORIGINAL parser and encoding before it can enter original app SQL.
    value=core.bounded_json(raw)
    rc._require(rc.go_json(value)==raw)
    return value


def _wire(envelope):
    # The actual authored native.yml invokes native_accept with SIX flat fields.
    # No wrapped/private initial wire or caller-supplied selector is accepted.
    rc._keys(envelope.get('input'),('plan','claim','mode','round','publication','results'))
    wire=_application_json(rc.go_json(envelope['input']))
    rc._require(wire['mode']=='checklist' and type(wire['round']) is int and wire['round']==1 and wire['publication']=='')
    rows=wire['results'];rc._require(type(rows) is dict and {'initial','retry','checklist'}<=set(rows) and
        all(k in ('initial','retry','checklist') or re.fullmatch('initial_[a-f0-9]{20}',k) for k in rows))
    for name,row in rows.items():
        rc._keys(row,('status','output'))
        rc._require(row['status']==('succeeded' if name=='checklist' else 'skipped'))
    selected=rows['checklist']['output'];rc._keys(selected,('agent','report','status','error','failure_class','unsafe_failure_class'))
    rc._require(selected['status']=='succeeded' and all(selected[k]=='' for k in ('error','failure_class','unsafe_failure_class')))
    inputs={k:wire[k] for k in ('plan','claim','round','publication')}
    inputs.update(selected);inputs['retried']=False
    return wire,inputs


def _receipt(context):
    capsule=rc.strict_json(context.capsule_json)
    return {k:capsule[k] for k in ('key','input_identity','base_manifest','prepared_digest','request_reference','provenance')}


def _basis(context,root,ledger,plan,inputs):
    claim=app._active(app._claim(ledger,inputs['claim']))
    assignment=core.read_artifact(root,claim['assignment'])
    result=_prepared_basis(context,root,ledger,plan,inputs,claim,assignment)
    history=ledger.db.execute('SELECT round FROM submissions WHERE claim_id=? UNION ALL SELECT round FROM report_rejections WHERE claim_id=?',
        (claim['id'],claim['id'])).fetchall();rc._require([tuple(r) for r in history]==[(0,)])
    return result


def _prepared_basis(context,root,ledger,plan,inputs,claim,assignment):
    # Original round1 current native-child association remains exact. The
    # historical pure validator never supplies current-owner/dispatch authority.
    rc._require(type(context) is source.NativeAcceptContext)
    result=_historical_prepared(context,root,ledger,plan,inputs,claim,assignment)
    prepared=result[-1];before=rc.strict_json(context.before_json)
    rc._require(prepared['native']['current_run']['original_action']['run_id']==before['original_action']['run_id'] and
        prepared['native']['continuation']=={'workflow':before['original_action']['workflow'],
        'run_id':before['original_action']['run_id'],'job_id':'checklist','step_id':'task','iteration':1})
    return result


def _historical_prepared(context,root,ledger,plan,inputs,claim,assignment):
    rc._require(type(context) in (source.NativeAcceptContext,predecessor.source.CheckPrepareContext) and type(ledger) is core.Ledger and
        inputs['plan']=='artifacts/'+core.digest(plan)+'.json' and core.read_artifact(root,inputs['plan'])==plan and
        ledger.logical_run==plan['logical_run'] and plan['execution_fingerprint']==context.port._context['execution_fingerprint'])
    task=app._task(plan,claim['task'])
    rc._require(claim['state']=='incomplete' and claim['agent']==inputs['agent'] and task['writes'] is False and
        task['kind'] in ('review','verification') and 'supplied_skill' not in task)
    baseline._independent(ledger,claim,inputs)
    rc._require(assignment['task']==task and assignment['claim']==claim['id'])
    d1inputs={k:inputs[k] for k in ('plan','claim','agent','round','publication')}
    row,record,controlled=predecessor._claim_record(context,root,ledger,plan,claim,assignment,d1inputs)
    operation='ordinary_checklist_'+core.digest([claim['id'],1])
    prepared_row=ledger.db.execute('SELECT id,kind,input,state,result FROM operations WHERE id=?',(operation,)).fetchone()
    rc._require(prepared_row and prepared_row['kind']==checkpoint._KIND and prepared_row['state']=='complete')
    prepared_row=dict(prepared_row);prepared=core.read_artifact(root,prepared_row['result']);rc._keys(prepared,checkpoint._FIELDS)
    rc._require(type(prepared['version']) is int and prepared['version']==1 and prepared['kind']==checkpoint._RECORD and
        prepared['execution_authority']=='none' and prepared_row['input']==core.digest(prepared) and
        prepared['inputs']==d1inputs and prepared['ordinary_inputs']==_receipt(context))
    old=prepared['source'];association=rc.strict_json(context.association_json)
    rc._require(all(old[k]==association[k] for k in ('capture_identity','source_manifest_id','native_plan_identity','package_prefix')))
    before=rc.strict_json(context.before_json);predecessor._scope(prepared['native']['current_run'],before)
    rc._require(prepared['native']['current_run']['phase']=='execute' and
        prepared['native']['current_run']['original_action']['job_id']=='prepare' and
        prepared['native']['current_run']['original_action']['step_id']=='check' and
        prepared['native']['current_run']['original_action']['workflow']==before['original_action']['workflow'] and
        prepared['native']['continuation']=={'workflow':before['original_action']['workflow'],
        'run_id':prepared['native']['current_run']['original_action']['run_id'],
        'job_id':'checklist','step_id':'task','iteration':1})
    facts=prepared['predecessor'];rc._keys(facts,('kind','execution_authority','inputs','claim','assignment_reference',
        'claim_operation','applied_operation','initial_native','prior_report_reference','delivery_call_sha256'))
    rc._require(facts['kind']=='cf-ordinary-initial-checklist-predecessor-v1' and facts['execution_authority']=='none' and
        facts['claim']==claim and facts['inputs']==d1inputs and
        facts['claim_operation']==row and facts['assignment_reference']==claim['assignment'] and
        facts['prior_report_reference']==claim['report'] and facts['delivery_call_sha256']==core.digest(record['projection']['delivery_call']))
    saved=ledger.db.execute('SELECT id,kind,input,state,result FROM operations WHERE id=?',(facts['applied_operation']['id'],)).fetchone()
    rc._require(saved and dict(saved)==facts['applied_operation'])
    prior=core.read_artifact(root,saved['result']);rc._keys(prior,predecessor._APPLIED_FIELDS)
    expected_kind='ordinary-applied-v1' if controlled else 'ordinary-baseline-applied-v1'
    base={k:v for k,v in prior.items() if k not in ('result','report_reference','claim_row')}
    rc._require(saved['kind']==expected_kind and saved['state']=='complete' and saved['input']==core.digest(base) and
        prior['native']==facts['initial_native'] and prior['claim_row']==claim and prior['claim_record']==row['result'] and
        prior['inputs']['round']==0 and type(prior['inputs']['round']) is int and prior['inputs']['claim']==claim['id'] and
        prior['inputs']['plan']==inputs['plan'] and prior['inputs']['agent']==inputs['agent'] and prior['report_reference']==claim['report'])
    initial._delivery_evidence(prior['native'],context,record,prior['inputs'])
    initial._retained_result(root,ledger,claim,assignment,prior['inputs'],prior['result'])
    observed=prepared['native'];rc._keys(observed,continuation._FIELDS,('applied_effort','applied_policy'))
    rc._require(type(observed['version']) is int and observed['version']==1 and
        observed['kind']=='helper-native-continuation-v1' and observed['execution_authority']=='none' and
        observed['capture_identity']==association['capture_identity'] and type(observed['messages']) is list and
        len(observed['messages'])==1 and observed['original']==observed['latest']==observed['messages'][0] and
        observed['output_contract_sha256']==prior['native']['output_sha256'] and
        all(observed[k]==prior['native'][k] for k in ('agent','session_fingerprint','definition_sha256','definition_identity','delivery')))
    continuation._message(observed['original'])
    rc._require(all(observed['original'][k]==prior['native'][k] for k in
        ('message_owner_attempt_id','invocation_id')+continuation._MESSAGE[6:]) and
        all(observed['original'][k]==prior['native']['message'][k] for k in ('sequence','generation','status')))
    rc._require(observed['role']==record['inspection']['controls']['selected_role'])
    rc._keys(observed['worker'],('task_turns','remaining_turns','status'))
    rc._integer(observed['worker']['task_turns'],1);rc._integer(observed['worker']['remaining_turns'],1)
    rc._require(observed['worker']['status']=='idle' and observed['worker']['task_turns']==observed['delivery']['turns'] and
        observed['worker']['remaining_turns']<=observed['worker']['task_turns'])
    rc._keys(observed['uncertainty'],('active','uncertain','failure_class'))
    rc._require(observed['uncertainty']['active'] is False and observed['uncertainty']['uncertain'] is False and
        observed['uncertainty']['failure_class']=='')
    continuation._usage(observed['usage'],1);continuation._receipts(observed,record['inspection']['controls'])
    outer=ledger.db.execute('SELECT kind,input,state,result FROM operations WHERE id=?',(prepared['operation'],)).fetchone()
    rc._require(outer and tuple(outer)[:3]==('check_prepare',prepared['fingerprint'],'complete'))
    wrapper,result=checkpoint._result(root,outer['result'])
    rc._require(wrapper['operation']==prepared['operation'] and wrapper['input']==prepared['fingerprint'] and
        prepared['fingerprint']==core.digest([plan['fingerprint'],d1inputs]) and result['output']==prepared['output'] and
        result['evidence']['ordinary_checklist']=={'version':1,'kind':checkpoint._RECORD,'reference':prepared_row['result'],
        'capsule_key':_receipt(context)['key'],'wire_inputs_sha256':core.digest(d1inputs)})
    files={p:(m,b) for p,m,b in context.files}
    rc._require(plan['helper_manifest']=={p.removeprefix('helpers/'):hashlib.sha256(b).hexdigest()
        for p,m,b in context.mounted if p.startswith('helpers/')} and
        plan['definitions']=={role:hashlib.sha256(files['workflows/agents/'+role+'.yaml'][1]).hexdigest()
        for role in ('leaf','reviewer','verifier','fixer','audience')})
    return claim,assignment,record,prepared_row,prepared


def _native(value,context,prepared,inputs):
    initial._evidence_header(value,context);source.current(value['current_run'],context.port)
    return _native_delivery(value,context,prepared,inputs)


def _native_delivery(value,context,prepared,inputs):
    # Fixed historical delivery projection only; current source/owner is a
    # separate mandatory guard of the live caller, never granted here.
    old=prepared['native'];future=old['continuation']
    rc._require(value['coordinate']==future['workflow']+'/jobs/'+future['job_id']+'/steps/'+future['step_id'] and
        value['current_run']['original_action']['run_id']==future['run_id'] and
        value['skill_identity']=='' and all(value[k]==old[k] for k in
        ('agent','session_fingerprint','definition_sha256','definition_identity','delivery')) and value['agent']==inputs['agent'])
    rc._require(value['attempt_id']==value['selected_attempt_id'] and value['task_attempt_id']==value['message_owner_attempt_id'])
    rc._keys(value['delivery'],('model','effort','turns'));rc._integer(value['delivery']['turns'],1)
    for k in ('attempt_id','task_attempt_id','invocation_id'):rc._text(value[k],256)
    for k in ('operation_digest','dispatch_input_digest','structured_sha256','prompt_sha256','input_sha256','output_sha256'):rc._sha(value[k])
    rc._require(value['invocation_id']!=old['latest']['invocation_id'] and
        value['message_owner_attempt_id']!=old['latest']['message_owner_attempt_id'])
    rc._keys(value['message'],('sequence','generation','status'));rc._integer(value['message']['sequence'],1);rc._integer(value['message']['generation'],1)
    rc._require(value['message']['sequence']==old['latest']['sequence']+1 and value['message']['status']=='succeeded')
    # Sequence binds the actual next durable message; it is NEVER a turn debit
    # or 8-minus-sequence allowance calculation. Remaining comes from worker.
    rc._keys(value['worker'],('task_turns','remaining_turns','status'))
    rc._integer(value['worker']['task_turns'],1);rc._integer(value['worker']['remaining_turns'])
    rc._require(value['worker']['status']=='idle' and value['worker']['task_turns']==old['worker']['task_turns']==value['delivery']['turns'] and
        value['worker']['remaining_turns']<=value['worker']['task_turns'])
    files={p:(m,b) for p,m,b in context.files};schema=native_controls._json(files['workflows/native.yml'][1])['schemas']['task-report']
    call={'prompt':prepared['output']['prompt'],'task_input':prepared['output']['task_input']}
    for k,digest in initial.delivery_digests(call,schema).items():rc._require(value[k]==digest)
    rc._require(value['output_sha256']==old['output_contract_sha256'] and
        value['structured_sha256']==hashlib.sha256(rc.go_json(inputs['report'])).hexdigest())
    initial._observations(value);return value


def _result_rows(root,ledger,claim,assignment,inputs,result):
    # Preserve the original app.accept wire decoding, including its failure
    # path: a decoder error leaves the raw report for original rejection SQL.
    original=copy.deepcopy(inputs['report'])
    try:original=app.decode_native_report(original)
    except app.ReportContractError:pass
    report=core.read_artifact(root,claim['report']);rc._require(report['claim']==claim['id'] and report['agent']==inputs['agent'] and
        type(report['round']) is int and report['round']==1 and rc.go_json(report['report'])==rc.go_json(original))
    rejected=ledger.db.execute('SELECT agent,report,reason FROM report_rejections WHERE claim_id=? AND round=1',(claim['id'],)).fetchone()
    submitted=ledger.db.execute('SELECT agent,report FROM submissions WHERE claim_id=? AND round=1',(claim['id'],)).fetchone()
    feedback={'checklist':assignment['task']['checklist'],'prior_report':claim['report'],'original_findings':assignment['findings']}
    if 'contract_error' in report:
        rc._require(rejected and not submitted and tuple(rejected)==(inputs['agent'],core.canonical(original).decode(),report['contract_error']) and
            claim['state']=='incomplete' and claim['coverage']=='')
        feedback['contract_error']=report['contract_error'];complete=False
    else:
        rc._require(submitted and not rejected and tuple(submitted)==(inputs['agent'],core.canonical(original).decode()) and claim['state'] in ('complete','incomplete'))
        complete=claim['state']=='complete'
        if complete:
            accepted=ledger.db.execute('SELECT task,kind,fingerprint,agent,report FROM accepted_reports WHERE reference=?',(claim['report'],)).fetchone()
            rc._require(accepted and tuple(accepted)==(claim['task'],assignment['task']['kind'],claim['coverage'],inputs['agent'],core.canonical(original).decode()))
    rc._require(result=={'claim':claim['id'],'complete':complete,'agent':inputs['agent'],'settled':complete,'feedback':feedback,'report':claim['report']})


@dataclass(frozen=True,init=False)
class _Intent:
    context: source.NativeAcceptContext
    root: Path
    ledger: object
    binding_json: bytes
    prior_claim_json: bytes
    base_json: bytes
    prepared_json: bytes
    outer: str
    inner: str
    def __init__(self,context,root,ledger,plan,inputs,claim,base,prepared,outer,inner,*,_seal=None):
        rc._require(_seal is _SEAL)
        for k,v in (('context',context),('root',Path(root)),('ledger',ledger),('outer',outer),('inner',inner)):
            object.__setattr__(self,k,v)
        for k,v in (('binding_json',[plan,inputs]),('prior_claim_json',claim),('base_json',base),('prepared_json',prepared)):
            object.__setattr__(self,k,rc.go_json(v))

    def current(self):
        plan,inputs=_application_json(self.binding_json);base=_application_json(self.base_json)
        actual=_native(rc._rpc(self.context.port._descriptor,{'operation':'get_current_native_dependency_v2'},self.context.deadline),
            self.context,rc.strict_json(self.prepared_json),inputs)
        rc._require(rc.go_json(actual)==rc.go_json(base['native']));self.context.recheck_local()

    def before_update(self):
        rc._require(self.ledger.db.in_transaction)
        plan,inputs=_application_json(self.binding_json)
        claim,assignment,record,row,prepared=_basis(self.context,self.root,self.ledger,plan,inputs)
        rc._require(rc.go_json(claim)==self.prior_claim_json and rc.go_json(prepared)==self.prepared_json)
        self.outer_current()
        self.current()
        fresh,_,_,_,prepared=_basis(self.context,self.root,self.ledger,plan,inputs)
        rc._require(rc.go_json(fresh)==self.prior_claim_json and rc.go_json(prepared)==self.prepared_json)

    def outer_current(self):
        base=_application_json(self.base_json)
        row=self.ledger.db.execute('SELECT kind,input,state,result FROM operations WHERE id=?',(self.outer,)).fetchone()
        rc._require(row and tuple(row)==('native_accept',base['fingerprint'],'uncertain','') and
            not self.ledger.db.execute('SELECT 1 FROM operations WHERE id=?',(self.inner,)).fetchone())

    def commit(self,result,reference):
        rc._require(self.ledger.db.in_transaction)
        plan,inputs=_application_json(self.binding_json);base=_application_json(self.base_json)
        claim=app._claim(self.ledger,inputs['claim']);old=rc.strict_json(self.prior_claim_json)
        rc._require(claim['id']==old['id'] and claim['assignment']==old['assignment'] and claim['report']==reference and claim['agent']==inputs['agent'])
        assignment=core.read_artifact(self.root,claim['assignment']);_result_rows(self.root,self.ledger,claim,assignment,inputs,result)
        self.outer_current()
        record={**base,'result':result,'report_reference':reference,'claim_row':claim}
        artifact=core.artifact(self.root,record)
        self.ledger.db.execute('INSERT INTO operations(id,kind,input,state,result) VALUES(?,?,?,?,?)',
            (self.inner,_KIND,core.digest(base),'complete',artifact))
        output=copy.deepcopy(result);output.pop('feedback');output['native_report']=inputs['report']
        response={'output':output,'evidence':{'operation':self.outer,'input':base['fingerprint'],
            'ordinary_checklist_applied':{'version':1,'kind':_KIND,'reference':artifact}}}
        outer_artifact=core.artifact(self.root,{'operation':self.outer,'input':base['fingerprint'],'result':response})
        self.ledger.db.execute("UPDATE operations SET state='complete',result=? WHERE id=? AND kind='native_accept' AND input=? AND state='uncertain' AND result=''",
            (outer_artifact,self.outer,base['fingerprint']))
        rc._require(self.ledger.db.execute('SELECT changes()').fetchone()[0]==1)
        self.current()
        rc._require(app._claim(self.ledger,inputs['claim'])==claim)
        _result_rows(self.root,self.ledger,claim,assignment,inputs,result)


def _validate(intent,root,ledger,plan,inputs,claim):
    rc._require(type(intent) is _Intent and intent.root==Path(root) and intent.ledger is ledger and
        intent.binding_json==rc.go_json([plan,inputs]) and intent.prior_claim_json==rc.go_json(claim))
    intent.context.recheck_local();return intent


def accept(envelope,root,provider,ledger,plan,*,_actions_root=Path('/actions')):
    """Private pending original round1 producer, no action routing activation."""
    try:
        wire,inputs=_wire(envelope);port=source.NativeAcceptPort.from_original_envelope(envelope)
        rc._require(type(ledger) is core.Ledger and not ledger.read_only and not ledger.db.in_transaction)
        context=source.read_for_checklist_accept(port,_actions_root=_actions_root)
        with capture._read_deadline(context.deadline),ledger._read_before_end():
            claim,assignment,record,row,prepared=_basis(context,root,ledger,plan,inputs)
            rc._require(prepared['output']==checklist.prepare(root,provider,ledger,plan,prepared['inputs']))
            native=_native(rc._rpc(port._descriptor,{'operation':'get_current_native_dependency_v2'},context.deadline),context,prepared,inputs)
            outer=core.digest([plan['logical_run'],'native_accept',port._context['operation_key']])
            fingerprint=core.digest([plan['fingerprint'],wire]);inner='ordinary_checklist_applied_'+core.digest([claim['id'],1])
            base={'version':1,'kind':'cf-ordinary-checklist-applied-v1','execution_authority':'none','operation':outer,
                'fingerprint':fingerprint,'wire':wire,'inputs':inputs,'prepared_reference':row['result'],
                'prepared_operation':row,'claim_record':prepared['predecessor']['claim_operation']['result'],
                'prior_claim':claim,'ordinary_inputs':_receipt(context),'source':rc.strict_json(context.association_json),'native':native}
            # Completed replay is deliberately not guessed from a changed
            # terminal claim. D2b supplies historical recovery separately.
            rc._require(not ledger.db.execute('SELECT 1 FROM operations WHERE id IN (?,?)',(outer,inner)).fetchone())
            intent=_Intent(context,root,ledger,plan,inputs,claim,base,prepared,outer,inner,_seal=_SEAL)
            with ledger.transaction():
                current_claim,_,_,_,current_prepared=_basis(context,root,ledger,plan,inputs)
                rc._require(rc.go_json(current_claim)==intent.prior_claim_json and rc.go_json(current_prepared)==intent.prepared_json)
                context.recheck_local()
                ledger.db.execute('INSERT INTO operations(id,kind,input,state) VALUES(?,?,?,?)',(outer,'native_accept',fingerprint,'uncertain'))
            result=app.accept(root,provider,ledger,plan,inputs,_ordinary_checklist=intent)
            saved=ledger.db.execute('SELECT state,result FROM operations WHERE id=?',(outer,)).fetchone()
            rc._require(saved and saved['state']=='complete')
            wrapper=core.read_artifact(root,saved['result']);rc._keys(wrapper,('operation','input','result'))
            response=wrapper['result'];rc._keys(response,('output','evidence'))
            rc._keys(response['evidence'],('operation','input','ordinary_checklist_applied'))
            rc._require(wrapper['operation']==outer and wrapper['input']==fingerprint and
                response['evidence']['operation']==outer and response['evidence']['input']==fingerprint)
            response['evidence']['artifact']=saved['result']
            return {'result':response}
    except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('original checklist applied result unavailable') from None
