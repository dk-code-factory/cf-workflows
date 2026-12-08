"""One fresh clarified assessment, bound to the original configured input/result.

Historical semantic evidence only: no claim, current reuse or execution grant.
The original Ledger, validator and question implementations perform all writes.
"""
import copy
from contextlib import closing
from dataclasses import dataclass
import os
from pathlib import Path
import sqlite3

from . import acceptance, admission, derived_package, dk_pr_fix, semantic, skills, validator_binding
from . import installed_selected_state as state
from . import selected_semantic_ledger as original
from . import selected_semantic_revision as revision
from .installed_selected_semantics import _selected_revised_projection
from .installed_semantics import SemanticTransport

_SEAL = object()
_require = revision._require
_PLAN_FIELDS = ('version','kind','scope','raw_request','q1_receipt_key','q1_original_proposal_key',
    'proposal_key','proposal','revision','prepared_digest','ledger','application_request','structural_request','correlation',
    'clarifications','split','assignment','key')


@dataclass(frozen=True, init=False)
class _ProjectionAssociation:
    """Stack-local identity from this observer's actual predecessor and rows."""
    transport: object
    content: dict
    application_request: str
    end_ns: int
    used: bool

    def __init__(self,transport,outcome,application_request,end,*,_seal=None):
        _require(_seal is _SEAL,'projection association requires the actual Q2 observation')
        object.__setattr__(self,'transport',transport)
        object.__setattr__(self,'content',_projection_values(transport,outcome))
        object.__setattr__(self,'application_request',application_request)
        object.__setattr__(self,'end_ns',end)
        object.__setattr__(self,'used',False)


def _projection_values(transport,outcome):
    return copy.deepcopy({'outcome':outcome,'context':transport.context,
        'proposal':transport._selected_proposal,'prepared':transport._selected_prepared,
        'structural':transport._selected_structural,'target':transport._selected_target,
        'proof':transport._selected_proof,'record':transport._selected_record})


def _consume_projection_association(transport,outcome,association):
    revision._transport(transport)
    _require(type(association) is _ProjectionAssociation and association.transport is transport and
        not association.used,'projection association is absent, foreign or already consumed')
    revision._end(transport,association.end_ns)
    _require(association.content==_projection_values(transport,outcome) and
        association.application_request==outcome['assessment']['request_id'],
        'projection association changed after the actual Q2 checks')
    object.__setattr__(association,'used',True)
    return association.application_request


@dataclass(frozen=True, init=False)
class _CapturedRevisedAssessment:
    content: bytes
    end_ns: int

    def __init__(self,value,end,*,_seal=None):
        _require(_seal is _SEAL,'revised assessment requires its original planning boundary')
        object.__setattr__(self,'content',admission.canonical(value))
        object.__setattr__(self,'end_ns',end)


@dataclass(frozen=True, init=False)
class SelectedRevisedInputs:
    content: bytes

    def __init__(self,value,*,_seal=None):
        _require(_seal is _SEAL,'revised inputs require their original committed assessment')
        object.__setattr__(self,'content',admission.canonical(value))

    def document(self):
        return admission.load_json(self.content)


def _location(transport):
    _,fixed=revision._location(transport)
    fixed={**fixed,'assessment_ordinal':1}
    return 'selected-revised-assessments/'+admission.digest(fixed),fixed


def _planning(transport):
    revision._transport(transport)
    stem,fixed=_location(transport)
    value=state.read(transport.retained_root,stem+'.json')
    admission.fields(value,'revised planning',_PLAN_FIELDS)
    _require(type(value['version']) is int and value['version']==1 and
        value['kind']=='selected-revised-assessment-split-v1' and
        value['key']==admission.digest({k:v for k,v in value.items() if k!='key'}) and
        state.read(transport.retained_root,stem+'.reserved')=={**fixed,'key':value['key']} and
        value['scope']==transport.context['scope'] and value['raw_request']==transport.context['request'] and
        value['q1_original_proposal_key']==fixed['previous_proposal_key'],
        'revised planning identity differs')
    return value


def _clarifications(association):
    gate=association['answered_gate']['value']
    verdict=gate['request']['payload']['verdict']
    return [{'gate_id':gate['gate_id'],'evidence_id':gate['evidence_id'],
        'answer_id':gate['answer']['answer_id'],'value':copy.deepcopy(gate['answer']['value']),
        'conflicts':copy.deepcopy(verdict['conflicts']),'uncertainties':copy.deepcopy(verdict['uncertainties'])}]


def _request_ids(transport,association):
    previous,record,target,bundle,_=revision._previous(transport,association)
    _,_,initial=state.structure(transport.retained_root,previous,record,target,bundle)
    [validator,question]=association['previous_semantic']['slots']
    gate=association['answered_gate']['value']
    request=initial['admission']['request_id']
    _check_original_request(request,validator,question,gate)
    revision._profile(transport,transport._selected_prepared['prepared'])
    return request,transport._selected_structural['admission']['request_id']


def _check_original_request(request,validator,question,gate):
    """Join compiler, validator and question identities after their readers authenticate them."""
    _require(validator['application_request']==request and question['application_request']==request and
        validator['session']['intent']['inputs']['input']['assignment']['request_id']==request and
        gate['request_id']==request and gate['request']['request_id']==request,
        'original semantic request differs from original compiler/validator/question')


def observe_revised_predecessor(transport):
    """Closed Q2 reader, not a relaxed version of Q1's strict two-slot getter."""
    revision._transport(transport)
    end=transport.caller_end_ns();stem,fixed=revision._location(transport)
    _require(revision._present(transport,stem),'revised assessment lacks its Q1 preparation')
    _require(state.read(transport.retained_root,stem+'.reserved')==fixed,'Q1 witness differs')
    value=state.read(transport.retained_root,stem+'.json')
    admission.fields(value,'supplement',revision._FIELDS)
    # Authenticate the actual ORIGINAL result and gate before any revised data.
    association=revision._observe_pair(transport,value['proposal'],end)
    slots=transport._selected_slots();pair=association['previous_semantic']['slots']
    _require((slots==pair or len(slots)==3 and slots[:2]==pair),
             'revised predecessor requires the original pair and only its third validator')
    transport._selected_gates=[copy.deepcopy(association['answered_gate']['value'])]
    answer=_clarifications(association)[0]
    transport._answered_gates[(answer['gate_id'],answer['answer_id'])]={
        name:copy.deepcopy(answer[name]) for name in ('gate_id','evidence_id','answer_id','value')}
    revision._end(transport,end)
    transport._selected_supplement=revision._AnsweredSupplement(association,end,_seal=revision._SEAL)
    revision.restore(transport,value['proposal_key'])
    _require(revision._document(transport,association)==value,'original Q1 preparation changed')
    if len(slots)==3:
        plan=_planning(transport);slot=slots[2];session=slot['session']
        _check_third_slot(slot,plan,value)
        check_inputs(transport,plan['assignment'],session['intent']['inputs'])
    previous,_,_,_,_=revision._previous(transport,association)
    revision._current(transport,previous,end)
    revision._end(transport,end)
    return value,association


def _check_third_slot(slot,plan,q1):
    session=slot['session']
    _require(slot['attempted'] and bool(slot['run_id']) and session['purpose']=='validation' and
        slot['application_request']==plan['application_request'] and
        session['correlation_key']==plan['correlation'] and q1['key']==plan['q1_receipt_key'],
        'third slot is not the original revised validator')


def capture_original_split(transport,ledger,admitted,proposal,request_id,clarifications,split):
    # Copy the actual plan BEFORE I/O. Never regenerate invalidated reasons.
    saved=copy.deepcopy(split)
    revision._transport(transport)
    transport._selected_revised_assessment=None
    _require(ledger is transport._selected_original_ledger,'revised assessment uses another original Ledger')
    end=transport.caller_end_ns();stem,fixed=_location(transport)
    parent=derived_package.safe_directory(transport.retained_root/'selected-revised-assessments')
    with state.lock(parent/(Path(stem).name+'.publication.lock')):
        # Reject partial publication BEFORE current mutable source consultation.
        present=[os.path.lexists(transport.retained_root/(stem+suffix)) for suffix in ('.reserved','.json')]
        _require(all(present) or not any(present),'partial revised planning publication; restore retained evidence')
        q1,association=observe_revised_predecessor(transport)
        _,path,identity=original._ledger(transport)
        record=transport._selected_record
        application_request,structural_request=_request_ids(transport,association)
        units=acceptance.units(admitted)  # Pure projection, not acceptance.plan.
        _require(admitted==transport._selected_structural and proposal==record['proposal'] and
            record['revision']==association['revision'] and clarifications==_clarifications(association) and
            request_id==application_request and admitted['admission']['request_id']==structural_request and saved['units']==units and
            saved['subjects']==units and units and saved['reused']==[] and
            set(saved['invalidated'])=={unit['identity'] for unit in units},
            'revised assessment is not the exact fresh clarified proposal')
        task=semantic.assignment(admitted,request_id,clarifications,saved)
        lifecycle=[{name:answer[name] for name in ('gate_id','evidence_id','answer_id','value')}
                   for answer in clarifications]
        correlation='cfg-validation-'+admission.digest({'claim':task['claim'],'answers':lifecycle})[:40]
        value={'version':1,'kind':'selected-revised-assessment-split-v1',
            'scope':copy.deepcopy(transport.context['scope']),'raw_request':copy.deepcopy(transport.context['request']),
            'q1_receipt_key':q1['key'],'q1_original_proposal_key':association['previous'],
            'proposal_key':record['key'],'proposal':copy.deepcopy(proposal),'revision':copy.deepcopy(record['revision']),
            'prepared_digest':record['prepared_digest'],'ledger':str(path),'application_request':request_id,
            'structural_request':structural_request,
            'correlation':correlation,'clarifications':copy.deepcopy(clarifications),'split':saved,'assignment':task}
        value['key']=admission.digest(value)
        if all(present):
            _require(_planning(transport)==value,'original revised split changed')
        else:
            _require(not any(row['attempted'] and row['session']['correlation_key']==correlation
                for row in transport._selected_slots()),'attempted revised validator lacks original plan')
            revision._end(transport,end)
            state.publish(transport.retained_root,stem+'.reserved',{**fixed,'key':value['key']})
            revision._end(transport,end)
            state.publish(transport.retained_root,stem+'.json',value)
        _require(original._ledger(transport)[2]==identity,'revised planning Ledger file changed')
        _require(_planning(transport)==value and observe_revised_predecessor(transport)==(q1,association),
                 'revised planning publication/source association changed')
        revision._end(transport,end)
        transport._selected_revised_assessment=_CapturedRevisedAssessment(value,end,_seal=_SEAL)


def _typed_inputs(task,legacy,plan):
    _require(task==plan['assignment'],'revised assignment differs from original plan')
    result=copy.deepcopy(legacy)
    result['input']['original_revision_assessment']={'version':1,
        'kind':'selected-revised-assessment-input-v1','planning_key':plan['key'],
        'q1_preparation_key':plan['q1_receipt_key']}
    _require(len(admission.canonical(result))<=validator_binding.MAILBOX-validator_binding.MAILBOX_RESERVE,
             'revised assignment exceeds original mailbox')
    return result


def assessment_inputs(transport,task,legacy):
    revision._transport(transport)
    captured=transport._selected_revised_assessment
    _require(type(captured) is _CapturedRevisedAssessment,'revised assessment lacks its fresh captured split')
    revision._end(transport,captured.end_ns)
    plan=_planning(transport)
    _require(captured.content==admission.canonical(plan) and plan['ledger']==str(original._ledger(transport)[1]),
             'original revised captured bytes or Ledger changed')
    return _typed_inputs(task,legacy,plan)


def check_inputs(transport,task,inputs):
    revision._transport(transport)
    plan=_planning(transport)
    admission.fields(inputs,'revised inputs',('prompt','input'))
    admission.fields(inputs['input'],'revised input',('assignment','files','original_revision_assessment'))
    marker=inputs['input']['original_revision_assessment']
    admission.fields(marker,'revised marker',('version','kind','planning_key','q1_preparation_key'))
    _require(type(marker['version']) is int and marker['version']==1 and
        marker['kind']=='selected-revised-assessment-input-v1' and marker['planning_key']==plan['key'] and
        marker['q1_preparation_key']==plan['q1_receipt_key'],'revised typed input binding differs')
    legacy=validator_binding.validate_inputs(task,transport.roots,_reader=transport._selected_readable)
    _,association=revision._seal(transport)
    application_request,structural_request=_request_ids(transport,association)
    _require(plan['application_request']==application_request and plan['structural_request']==structural_request and
        plan['proposal_key']==transport._selected_record['key'] and
        plan['clarifications']==_clarifications(association) and task==semantic.assignment(
            transport._selected_structural,application_request,plan['clarifications'],plan['split']),
        'revised whole assignment or independently compiled request identities differ')
    for answer in task['clarifications']:
        _require(transport._answered_gates.get((answer['gate_id'],answer['answer_id']))=={
            name:answer[name] for name in ('gate_id','evidence_id','answer_id','value')},
            'revised assignment lacks actual original answer')
    _require(inputs==_typed_inputs(task,legacy,plan),'revised typed validator inputs differ')


def projection_request(transport):
    """Fixed Q2 association; never an arbitrary task request override."""
    _,association=observe_revised_predecessor(transport)
    plan=_planning(transport)
    request,structural_request=_request_ids(transport,association)
    _require(plan['application_request']==request and plan['structural_request']==structural_request,
             'revised projection request identities differ')
    check_inputs(transport,plan['assignment'],transport._selected_slots()[2]['session']['intent']['inputs'])
    return request


def before_send(transport,session):
    captured=transport._selected_revised_assessment
    _require(type(captured) is _CapturedRevisedAssessment,'revised send lacks original planning seal')
    revision._end(transport,captured.end_ns)
    plan=_planning(transport)
    _require(captured.content==admission.canonical(plan) and session['purpose']=='validation' and
        session['correlation_key']==plan['correlation'],'revised planning or physical correlation changed')
    check_inputs(transport,plan['assignment'],session['intent']['inputs'])
    revision._end(transport,captured.end_ns)


def _committed(transport,plan,validator):
    ledger,path,identity=original._ledger(transport);task=plan['assignment']
    association={'reference':validator['result_ref'],'evidence':task['evidence_id'],'request':task['request_id']}
    rows=original._rows(ledger.db,association)
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as current:
        current.row_factory=sqlite3.Row
        _require(current.execute('PRAGMA user_version').fetchone()[0]==acceptance.SCHEMA_VERSION and
            dict(current.execute('SELECT key,value FROM meta').fetchall())==
            {'suite':admission.SUITE,'kind':acceptance.KIND} and original._rows(current,association)==rows,
            'revised original Ledger/current file differs')
    _check_committed_rows(rows,plan,validator)
    _require(original._ledger(transport)[2]==identity,'revised judged units or Ledger changed')
    return rows


def _check_committed_rows(rows,plan,validator):
    """Check row content separately from the live connection/file agreement."""
    expected={unit['key']:unit for unit in plan['split']['subjects']}
    requires=acceptance.dumps(sorted(expected))
    answers=acceptance.dumps([{name:answer[name] for name in ('gate_id','answer_id','value')}
                              for answer in plan['clarifications']])
    _require(len(rows['acceptances'])==len(expected) and len(rows['assessments'])==1,
             'revised committed assessment is missing or duplicated')
    for row in rows['acceptances']:
        admission.fields(row,'revised acceptance',('seq','unit','identity','components','requires',
            'evidence_id','request_id','result_ref','session_id','answers'))
        unit=expected.pop(row['unit'],None)
        _require(unit is not None and row['identity']==unit['identity'] and
            row['components']==acceptance.dumps(unit['components']) and row['requires']==requires and
            row['answers']==answers and row['session_id']==validator['session_id'],
            'revised acceptance differs from actual clarified assessment')
    row=rows['assessments'][0]
    admission.fields(row,'revised assessment',('seq','evidence_id','result_ref','units','requires'))
    _require(not expected and row['units']==acceptance.dumps(sorted(unit['key'] for unit in plan['split']['units'])) and
        row['requires']==requires,'revised judged units or Ledger changed')


def _check_plan_record(plan,q1,record):
    _require(plan['q1_receipt_key']==q1['key'] and plan['proposal_key']==record['key'] and
        plan['proposal']==record['proposal'] and plan['revision']==record['revision'] and
        plan['prepared_digest']==record['prepared_digest'],
        'revised original plan differs from Q1 compiler/source')


def _check_plan_assignment(plan,structural,application_request,structural_request,association):
    """Compare the plan with independently compiled values, without opening its Ledger."""
    split=plan['split']
    _require(plan['application_request']==application_request and plan['structural_request']==structural_request and
        plan['clarifications']==_clarifications(association) and split['units']==acceptance.units(structural) and
        split['subjects']==split['units'] and split['units'] and split['reused']==[] and
        set(split['invalidated'])=={unit['identity'] for unit in split['units']} and
        plan['assignment']==semantic.assignment(structural,application_request,plan['clarifications'],split),
        'revised original plan differs from Q1 compiler/source')


def _check_correlation(plan,task):
    lifecycle=[{name:answer[name] for name in ('gate_id','evidence_id','answer_id','value')}
               for answer in plan['clarifications']]
    _require(plan['application_request']==task['request_id'] and plan['correlation']==
        'cfg-validation-'+admission.digest({'claim':task['claim'],'answers':lifecycle})[:40],
        'revised assignment correlation differs')


def _check_revised_result(result,task,answers):
    reference,session_id,verdict=semantic.check_session(result,task,answers)
    _require(verdict['verdict']=='accepted','revised original validator did not accept')
    return reference,session_id,verdict


def observe(transport,admitted=None,projection=None):
    """Read original committed Q2 history, never start, retry or reaccept."""
    revision._transport(transport);transport._selected_revised_inputs=None
    end=transport.caller_end_ns()
    plan=_planning(transport)
    q1,association=observe_revised_predecessor(transport)
    slots=transport._selected_slots()
    _require(len(slots)==3,'revised assessment lacks its actual third validator')
    record=copy.deepcopy(transport._selected_record);structural=copy.deepcopy(transport._selected_structural)
    application_request,structural_request=_request_ids(transport,association)
    split=plan['split'];admission.fields(split,'revised captured split',('units','reused','subjects','invalidated'))
    _check_plan_record(plan,q1,record)
    _require(plan['ledger']==str(original._ledger(transport)[1]),'revised original plan differs from Q1 compiler/source')
    _check_plan_assignment(plan,structural,application_request,structural_request,association)
    task=plan['assignment'];slot=slots[2]
    _check_correlation(plan,task)
    receipt=transport._receipt(slot)
    _require(receipt['proposal_key']==record['key'],'third validator belongs to another proposal')
    check_inputs(transport,task,slot['session']['intent']['inputs'])
    result=SemanticTransport._validator_result(transport,task,slot['session'],receipt['pure_report'],{'run_id':slot['run_id']})
    reference,session_id,verdict=_check_revised_result(result,task,{answer['answer_id'] for answer in plan['clarifications']})
    validator={'role':task['role'],'definition_sha256':task['definition_sha256'],'agent':task['agent'],
        'session_id':session_id,'result_ref':reference,'claim':task['claim']}
    outcome=semantic.outcome(structural,plan['proposal'],task['request_id'],verdict,plan['clarifications'],validator,split=split)
    _require(admitted is None or admitted==outcome,'revised original outcome differs')
    rows=_committed(transport,plan,validator)
    association_frame=_ProjectionAssociation(transport,outcome,application_request,end,_seal=_SEAL)
    actual=_selected_revised_projection(transport,outcome,association_frame,
        inputs=dk_pr_fix.prepared_projection(transport._selected_prepared['prepared'])['inputs'],entry='workflows/main.yml')
    _require(projection is None or projection==actual,'revised original projection differs')
    _require(_planning(transport)==plan and observe_revised_predecessor(transport)==(q1,association) and
        transport._selected_slots()==slots and _committed(transport,plan,validator)==rows,
        'revised source/journal/committed association changed')
    revision._end(transport,end)
    value={'version':1,'kind':'cf-selected-revised-original-inputs-v1','execution_authority':'none',
        'scope':copy.deepcopy(transport.context['scope']),'raw_request':copy.deepcopy(transport.context['request']),
        'q1_preparation':q1,'q1_association':association,'planning':plan,'original_outcome':outcome,
        'semantic':{'slot':slot,'receipt':receipt,'observed_result':result,'committed':rows},
        'source_proposal':record,'projection':actual,'sessions':skills.prepared_session_plan(transport._selected_prepared['prepared']),
        'claim_authority':'not_granted','current_reuse_authority':'not_granted','response_acknowledgement':'not_attested'}
    value['key']=admission.digest(value)
    _require(len(admission.canonical(value))<=1<<20,'revised original proof exceeds fixed bound')
    revision._end(transport,end)
    proof=SelectedRevisedInputs(value,_seal=_SEAL);transport._selected_revised_inputs=proof
    return proof
