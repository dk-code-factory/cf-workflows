"""One original answered supplement, preparation only; no semantic acceptance.

The actual validator and question journal precede any interpretation of revised
structure. All supplied bytes come from the original owned capture.
"""
import copy
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path

from . import admission, derived_package, dk_pr_fix, semantic, skills, validator_binding
from . import installed_selected_state as state
from .installed_selected_semantics import SelectedSemanticTransport, selected_binding
from .installed_semantics import SemanticTransport
from .validator_binding import BindingError

_SEAL = object()
_FIELDS = ('version','kind','execution_authority','scope','raw_request_value_sha256',
    'previous_proposal_key','previous_semantic','answered_gate','revision','proposal','proposal_key',
    'prepared_digest','target','preparation_validation','sessions_digest','workflow_projection_digest',
    'semantic_status','key')


def _require(value, message):
    if not value:
        raise BindingError(message)


@dataclass(frozen=True, init=False)
class _AnsweredSupplement:
    content: bytes
    end_ns: int

    def __init__(self, value, end, *, _seal=None):
        _require(_seal is _SEAL, 'answered supplement requires its original journal')
        object.__setattr__(self,'content',admission.canonical(value))
        object.__setattr__(self,'end_ns',end)


@dataclass(frozen=True, init=False)
class SelectedSupplementPreparation:
    content: bytes

    def __init__(self,value,*,_seal=None):
        _require(_seal is _SEAL,'supplement preparation requires its original compiler')
        object.__setattr__(self,'content',admission.canonical(value))

    def document(self):
        return admission.load_json(self.content)


def _transport(transport):
    from .selected_claim_inputs import SelectedClaimTransport
    _require(type(transport) is SelectedClaimTransport and not transport.inspect_only,
             'supplement requires its exact canonical transport')


def _end(transport,end):
    _require(transport.caller_end_ns()==end,'original supplement caller end changed')


def _location(transport):
    raw=state.raw_inputs(transport.context)
    proposal={name:copy.deepcopy(raw[name]) for name in ('configuration','invocation')}
    previous=state.proposal_key(transport.context['scope'],raw,proposal,None)
    fixed={'scope':copy.deepcopy(transport.context['scope']),
        'raw_request_value_sha256':admission.digest(transport.context['request']),
        'previous_proposal_key':previous,'supplement_ordinal':1}
    stem='selected-answered-supplement/'+admission.digest(fixed)
    return stem,fixed


def _present(transport,stem):
    flags=[os.path.lexists(transport.retained_root/(stem+suffix)) for suffix in ('.reserved','.json')]
    _require(all(flags) or not any(flags),'partial supplement publication; restore retained evidence')
    return all(flags)


def _observe_original(transport,proposal,end):
    _transport(transport);_end(transport,end)
    slots=transport._selected_slots()
    _require(len(slots)==2 and all(slot['attempted'] and slot['run_id'] for slot in slots) and
        [slot['session']['purpose'] for slot in slots]==['validation','clarification'],
        'supplement needs exactly the original validator and question')
    value=_observe_pair(transport,proposal,end)
    _require(transport._selected_slots()==value['previous_semantic']['slots'],
             'supplement needs exactly the original validator and question')
    return value


def _observe_pair(transport,proposal,end):
    """Original pair body; only the strict Q1 and closed Q2 readers call it."""
    _transport(transport);_end(transport,end)
    _,fixed=_location(transport);key=fixed['previous_proposal_key']
    # These are the original strict readers, not an answered dictionary supplied
    # by the caller or a reconstruction of an accepted Ledger result.
    SelectedSemanticTransport._restore_selected(transport,key)
    previous=copy.deepcopy(transport._selected_record)
    structural=copy.deepcopy(transport._selected_structural)
    record=transport._selected_prepared['prepared']
    derived_package._selected_plan(record)
    _require(previous['revision'] is None,'only the original first supplement is supported')
    slots=transport._selected_slots()[:2]
    _require(len(slots)==2 and all(slot['attempted'] and slot['run_id'] for slot in slots) and
        [slot['session']['purpose'] for slot in slots]==['validation','clarification'],
        'supplement needs exactly the original validator and question')
    receipts=[]
    for slot in slots:
        receipt=transport._receipt(slot)
        _require(receipt['proposal_key']==key,'supplement has a foreign or revised semantic slot')
        receipts.append(receipt)
    task=slots[0]['session']['intent']['inputs']['input']['assignment']
    _require(task['clarifications']==[],'supplement original validator is already revised')
    transport._check_original_task(task,slots[0]['session']['intent']['inputs'])
    result=SemanticTransport._validator_result(transport,task,slots[0]['session'],
        receipts[0]['pure_report'],{'run_id':slots[0]['run_id']})
    reference,session_id,verdict=semantic.check_session(result,task,set())
    _require(verdict['verdict']=='needs_clarification','original validator did not request clarification')
    validator={'role':task['role'],'definition_sha256':task['definition_sha256'],'agent':task['agent'],
        'session_id':session_id,'result_ref':reference,'claim':task['claim']}
    mapped,raw=SemanticTransport._read_slot(transport,slots[1])
    gates=semantic.check_gates(mapped,structural['admission']['request_id'])
    _require(len(gates)==1 and gates[0]['status']=='answered','original answered gate is missing')
    gate=gates[0]
    payload={'verdict':verdict,'validator':validator,'editable':semantic.editable(structural),
             'actions':list(semantic.ANSWERS),'retry':None}
    _require(gate['evidence_id']==semantic.evidence_id(structural) and
        gate['request']['payload']==payload and gate['answer']['value'].get('action')=='supplement' and
        semantic.reconcile(previous['proposal'],structural,gate)==proposal,
        'supplement differs from the actual original answer or validator')
    revision={'previous':key,'gate_id':gate['gate_id'],'evidence_id':gate['evidence_id'],
        'answer_id':gate['answer']['answer_id'],'answer_digest':admission.digest(gate['answer']['value'])}
    _current(transport,previous,end)
    value={'previous':key,'proposal':copy.deepcopy(proposal),'revision':revision,
        'previous_semantic':{'slots':slots,'receipts':receipts,'observed_result':result,
            'result_ref':reference,'configured_inputs_digest':receipts[0]['inputs_digest']},
        'answered_gate':{'value':gate,'raw_sha256':admission.digest(raw)}}
    _end(transport,end)
    return value


def _current(transport,previous,end):
    _end(transport,end)
    transport.check_enclosing_scope();transport.verify_installation()
    config=admission.read_file(transport.roots['repository'],'agents.yml','engine_configuration')
    _require(hashlib.sha256(config).hexdigest()==previous['structural']['config_sha256'] and
        transport.engine.package_identity(root=str(transport.install))==
        state.read(transport.retained_root,'selected-targets/'+previous['target']['manifest_key']+'.json')['manifest']['source_package_identity'],
        'supplement original source or configuration changed')
    _end(transport,end)


def _seal(transport):
    _transport(transport)
    seal=transport._selected_supplement
    _require(type(seal) is _AnsweredSupplement,'supplement lacks its sealed original association')
    _end(transport,seal.end_ns)
    return seal,admission.load_json(seal.content)


def _previous(transport,association):
    return state.load(transport.retained_root,association['previous'],transport.context['scope'],
                      state.raw_inputs(transport.context))


def _profile(transport,record):
    _,association=_seal(transport)
    previous,old,target,bundle,_=_previous(transport,association)
    _require(previous['revision'] is None,'supplement previous proposal is not original')
    # The entire new record must be the original compiler output from retained
    # facts; a profile comparison alone never authorizes custom prompts.
    facts=state._map_reads(bundle['facts'],lambda ref:state.owned_bytes(transport.retained_root,ref,target))
    original=previous['preparation_inputs']
    expected=admission._prepare_from_facts(**{name:original[name] for name in ('request','deployment','roles','defaults')},
        **association['proposal'],root_facts=facts['roots'],facts=facts)
    _require(expected==record,'supplement differs from the entire original retained compiler')
    _,binding,skill=derived_package._selected_profile(record)
    _,old_binding,old_skill=derived_package._selected_plan(old)
    _require(binding==old_binding and skill==old_skill and
        record['runtime']==old['runtime'] and record['catalog']==old['catalog'] and
        record['effective_permissions']==old['effective_permissions'],
        'supplement changed original selected controls or siblings')
    return binding,skill,old


def stage(transport,prepared):
    seal,association=_seal(transport)
    record=derived_package._selected_preparation_context(transport,prepared)
    binding,skill,_=_profile(transport,record)
    previous,_,old_target,_,refs=_previous(transport,association)
    material=derived_package._selected_material(transport,prepared,prepared['prepared'],binding,skill)
    parent,destination,receipt=derived_package._selected_stage_location(transport,material)
    with derived_package.lock(parent/(material['manifest']['key']+'.lock')):
        if os.path.lexists(receipt):
            identity=derived_package._selected_read(receipt,destination,material['manifest'],material['inputs'],transport)
        else:
            _require(not os.path.lexists(destination),'unowned supplement target; restore retained evidence')
            captured={}
            [old_binding]=old_target['manifest']['bindings'].values()
            for name,(_,relative,sha) in material['captured'].items():
                old_name='skill-inputs/'+old_binding['input_name']+'/'+relative
                _require(old_binding['files'][relative]==sha and
                    old_target['manifest']['assets'][old_name]['sha256']==sha,
                    'supplement skill is outside the original capture')
                candidates=[ref for ref in refs.values() if ref['sha256']==sha]
                _require(bool(candidates),'supplement lacks retained original size evidence')
                sizes={ref['size'] for ref in candidates}
                _require(len(sizes)==1,'supplement original byte sizes differ')
                ref={'relative':'selected-targets/'+old_target['manifest']['key']+'/'+old_name,
                    'sha256':sha,'mode':old_target['manifest']['assets'][old_name]['mode'],'size':sizes.pop()}
                captured[name]=state.owned_bytes(transport.retained_root,ref,old_target)
            _end(transport,seal.end_ns)
            identity=derived_package._publish_selected(transport,material,captured)
        _end(transport,seal.end_ns)
        return derived_package._selected_stage_result(transport,material,identity)


def binding(transport,report,target,config,role,record):
    _,_,old=_profile(transport,record)
    return selected_binding(report,target=target,config=config,selected_role=role,_prepared=old)


def restore(transport,key):
    _,association=_seal(transport)
    value,record,target,bundle,refs=state.load(transport.retained_root,key,transport.context['scope'],
                                            state.raw_inputs(transport.context))
    _require(value['proposal']==association['proposal'] and value['revision']==association['revision'],
             'supplement retained revision differs from original answer')
    native_binding,_,old=_profile(transport,record)
    proof,bindings,result=state._structure(transport.retained_root,value,record,target,bundle,native_binding,old)
    return transport._install_selected_preparation(value,record,target,refs,proof,bindings,result)


def _document(transport,association):
    record=transport._selected_record;prepared=transport._selected_prepared['prepared']
    value={'version':1,'kind':'cf-selected-answered-supplement-preparation-v1','execution_authority':'none',
        'scope':copy.deepcopy(transport.context['scope']),
        'raw_request_value_sha256':admission.digest(transport.context['request']),
        'previous_proposal_key':association['previous'],'previous_semantic':association['previous_semantic'],
        'answered_gate':association['answered_gate'],'revision':association['revision'],
        'proposal':association['proposal'],'proposal_key':record['key'],'prepared_digest':record['prepared_digest'],
        'target':copy.deepcopy(record['target']),'preparation_validation':record['preparation_validation'],
        'sessions_digest':admission.digest(skills.prepared_session_plan(prepared)),
        'workflow_projection_digest':admission.digest(dk_pr_fix.prepared_projection(prepared)),
        'semantic_status':'revised-assessment-required'}
    value['key']=admission.digest(value)
    _require(len(admission.canonical(value))<=1<<20,'supplement receipt exceeds its fixed bound')
    return value


def prepare(transport,arguments,defaults):
    _transport(transport)
    transport._selected_supplement=None;transport._selected_supplement_preparation=None
    transport._selected_claim_inputs=transport._selected_ledger_inputs=transport._selected_reuse_inputs=None
    end=transport.caller_end_ns();stem,fixed=_location(transport)
    parent=derived_package.safe_directory(transport.retained_root/'selected-answered-supplement')
    with state.lock(parent/(Path(stem).name+'.publication.lock')):
        _end(transport,end)
        present=_present(transport,stem)
        if present:
            _require(state.read(transport.retained_root,stem+'.reserved')==fixed,'supplement witness differs')
        else:
            state.publish(transport.retained_root,stem+'.reserved',fixed)
        proposal={name:copy.deepcopy(arguments[name]) for name in ('configuration','invocation')}
        association=_observe_original(transport,proposal,end)
        previous,_,old_target,bundle,_=_previous(transport,association)
        original=previous['preparation_inputs']
        _require(defaults==original['defaults'] and all(arguments[name]==original[name] for name in
            ('request','deployment','roles')) and {name:str(Path(value)) for name,value in arguments['roots'].items()}==original['roots'],
            'supplement original compiler arguments differ')
        facts=state._map_reads(bundle['facts'],lambda ref:state.owned_bytes(transport.retained_root,ref,old_target))
        record=admission._prepare_from_facts(**{name:original[name] for name in ('request','deployment','roles','defaults')},
            **proposal,root_facts=facts['roots'],facts=facts)
        _end(transport,end)
        transport._selected_supplement=_AnsweredSupplement(association,end,_seal=_SEAL)
        prepared={'preflight':'prepared','structural':'pending','semantic':None,'prepared':record,
                  'prepared_digest':admission.preparation_digest(record)}
        key=state.proposal_key(transport.context['scope'],state.raw_inputs(transport.context),proposal,association['revision'])
        if present:
            result=restore(transport,key)
        else:
            target=stage(transport,prepared)
            result=transport._complete_selected_preparation(arguments,defaults,{'facts':facts},prepared,target,association['revision'])
        # A second actual journal/source observation supplies freshness, never a
        # second seal from a local receipt's self-hash.
        _require(_observe_original(transport,proposal,end)==association,'supplement original evidence changed')
        restore(transport,key)
        value=_document(transport,association)
        if present:
            _require(state.read(transport.retained_root,stem+'.json')==value,'supplement retained preparation differs')
        else:
            _end(transport,end);state.publish(transport.retained_root,stem+'.json',value)
        _current(transport,previous,end)
        transport._selected_supplement_preparation=SelectedSupplementPreparation(value,_seal=_SEAL)
        return result


def observe(transport):
    _transport(transport)
    transport._selected_supplement_preparation=None
    end=transport.caller_end_ns();stem,fixed=_location(transport)
    _require(_present(transport,stem),'supplement preparation is missing')
    _require(state.read(transport.retained_root,stem+'.reserved')==fixed,'supplement witness differs')
    value=state.read(transport.retained_root,stem+'.json');admission.fields(value,'supplement',_FIELDS)
    association=_observe_original(transport,value['proposal'],end)
    _end(transport,end);transport._selected_supplement=_AnsweredSupplement(association,end,_seal=_SEAL)
    restore(transport,value['proposal_key'])
    _require(_document(transport,association)==value,'supplement original preparation changed')
    previous,_,_,_,_=_previous(transport,association)
    _current(transport,previous,end)
    proof=SelectedSupplementPreparation(value,_seal=_SEAL)
    transport._selected_supplement_preparation=proof
    return proof
