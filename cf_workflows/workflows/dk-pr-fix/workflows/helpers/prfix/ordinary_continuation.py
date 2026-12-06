"""Closed current-worker join for the original first checklist round.

This observation does not release a prompt, debit allowance or reopen a worker.
The original action checkpoint and subsequent native admission remain required.
"""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import hashlib
import re
import sqlite3

from . import capture,core,ordinary_checklist as checklist,runtime_controls as rc

_SEAL=object()
_FIELDS=('version','kind','execution_authority','current_run','capture_identity','parent','producer',
    'continuation','original','latest','agent','role','session_fingerprint','definition_sha256',
    'definition_identity','delivery','output_contract_sha256','native_effort_profile','native_policy_identity',
    'worker','messages','usage','uncertainty')
_MESSAGE=('selected_attempt_id','message_owner_attempt_id','invocation_id','sequence','generation','status',
    'operation_digest','dispatch_input_digest','structured_sha256','prompt_sha256','input_sha256','output_sha256')


def _message(value):
    rc._keys(value,_MESSAGE)
    for k in ('selected_attempt_id','message_owner_attempt_id','invocation_id'):rc._text(value[k],256)
    for k in ('sequence','generation'):rc._integer(value[k],1)
    rc._require(value['status']=='succeeded')
    for k in _MESSAGE[6:]:rc._sha(value[k])


def _usage(value,count):
    rc._keys(value,('input_tokens','cached_input_tokens','output_tokens','cost_usd','known_cost_usd',
        'cost_complete','complete','invocations','incomplete_invocations'),('overflow',))
    for k in ('input_tokens','cached_input_tokens','output_tokens'):
        if value[k] is not None:rc._integer(value[k])
    for k in ('cost_usd','known_cost_usd'):
        if value[k] is not None:
            rc._require(type(value[k]) in (int,float,rc._Number))
            try:number=Decimal(str(value[k]))
            except InvalidOperation:raise rc.RuntimeUnavailable('invalid original usage cost') from None
            rc._require(number.is_finite() and number>=0)
    for k in ('complete','cost_complete'):rc._require(type(value[k]) is bool)
    if 'overflow' in value:rc._require(type(value['overflow']) is bool)
    rc._integer(value['invocations']);rc._integer(value['incomplete_invocations'])
    rc._require(value['invocations']==count and value['incomplete_invocations']<=count)
    # Completeness concerns provider accounting, independently of known worker
    # turns. Keep nulls and exact number tokens; never replace missing with zero.
    if value['complete']:rc._require(value['incomplete_invocations']==0)
    if value['cost_complete']:rc._require(value['cost_usd'] is not None)


def _receipts(value,inspection):
    latest=value['latest']
    rc._require(value['native_effort_profile']==inspection['effective_controls'].get('effort_profile',''))
    if value['native_effort_profile']:
        rc._require(value['native_effort_profile']==inspection['effective_controls'].get('effort_profile') and
            'applied_effort' in value)
    else:rc._require('applied_effort' not in value)
    if 'applied_effort' in value:
        e=value['applied_effort'];rc._keys(e,('profile','model','requested','applied','definition_identity',
            'agent','invocation_id','task_attempt_id','session_fingerprint'))
        rc._require(e['profile']==value['native_effort_profile'] and e['model']==value['delivery']['model'] and
            e['requested']==e['applied']==value['delivery']['effort']=='high' and
            e['definition_identity']==value['definition_identity'])
        _receipt_owner(e,value,latest)
    if value['native_policy_identity']:
        rc._sha(value['native_policy_identity']);rc._require('applied_policy' in value)
    else:rc._require('applied_policy' not in value)
    if 'applied_policy' in value:
        e=value['applied_policy'];rc._keys(e,('grant','agent','invocation_id','task_attempt_id',
            'session_fingerprint','formatting_tool'),('native_role',))
        rc._require(e.get('native_role',value['role'])==value['role'] and e['formatting_tool'] is True)
        g=e['grant'];rc._keys(g,('mode','provider','profile','native_tools'))
        rc._text(g['provider']);rc._text(g['profile'])
        rc._require(g['mode']=='read-only' and type(g['native_tools']) is list and
            g['native_tools']==inspection['effective_controls']['native_tools'] and
            all(type(t) is str and t in ('Read','Glob','Grep') for t in g['native_tools']) and
            len(set(g['native_tools']))==len(g['native_tools']))
        # This is a typed Go struct, whose declaration order is intentional.
        raw=b'{'+b','.join(rc.go_json(k)+b':'+rc.go_json(g[k]) for k in
            ('mode','provider','profile','native_tools'))+b'}'
        rc._require(hashlib.sha256(raw).hexdigest()==value['native_policy_identity'])
        _receipt_owner(e,value,latest)


def _receipt_owner(e,value,latest):
    rc._require(e['agent']==value['agent'] and e['session_fingerprint']==value['session_fingerprint'] and
        e['invocation_id']==latest['invocation_id'] and e['task_attempt_id']==latest['message_owner_attempt_id'])


def _validate(value,predecessor):
    rc._require(type(predecessor) is checklist.InitialPredecessor)
    context=predecessor.context;facts=rc.strict_json(predecessor.facts_json);old=facts['initial_native']
    rc._keys(value,_FIELDS,('applied_effort','applied_policy'))
    rc._require(type(value['version']) is int and value['version']==1 and
        value['kind']=='helper-native-continuation-v1' and value['execution_authority']=='none' and
        rc.go_json(value['current_run'])==context.before_json and
        value['capture_identity']==rc.strict_json(context.association_json)['capture_identity'])
    checklist.source.current(value['current_run'],context.port)
    for k in ('session_fingerprint','definition_sha256','definition_identity','output_contract_sha256'):rc._sha(value[k])
    rc._require(all(value[k]==old[k] for k in ('agent','session_fingerprint','definition_sha256','definition_identity','delivery')) and
        value['output_contract_sha256']==old['output_sha256'])
    rc._require(type(value['agent']) is str and re.fullmatch('agent_[a-f0-9]{32}',value['agent']))
    record=core.read_artifact(predecessor.root,facts['claim_operation']['result']);inspection=record['inspection']['controls']
    rc._require(value['role']==inspection['selected_role'] and
        type(value['native_effort_profile']) is str and type(value['native_policy_identity']) is str)
    rc._keys(value['delivery'],('model','effort','turns'));rc._integer(value['delivery']['turns'],1)
    prefix=rc.strict_json(context.association_json)['package_prefix']
    parent=value['parent'];rc._keys(parent,('workflow','run_id','job_id','iteration'));rc._text(parent['run_id'])
    rc._require(parent['workflow']==prefix+'workflows/task.yml' and parent['job_id']=='checklist' and
        type(parent['iteration']) is int and parent['iteration']==facts['inputs']['round']==1)
    current=rc.strict_json(context.before_json)['original_action']
    workflow,job=old['coordinate'].split('/jobs/',1);job,step=job.split('/steps/',1)
    for k in ('producer','continuation'):
        rc._keys(value[k],('workflow','run_id','job_id','step_id','iteration'))
        rc._text(value[k]['run_id']);rc._integer(value[k]['iteration'],1)
    rc._require(value['producer']=={'workflow':workflow,'run_id':old['current_run']['original_action']['run_id'],
        'job_id':job,'step_id':step,'iteration':1} and
        value['continuation']=={'workflow':current['workflow'],'run_id':current['run_id'],
        'job_id':'checklist','step_id':'task','iteration':1})
    rc._require(type(value['messages']) is list and len(value['messages'])==1)
    _message(value['messages'][0]);_message(value['original']);_message(value['latest'])
    rc._require(value['original']==value['latest']==value['messages'][0])
    message=value['original']
    rc._require(all(message[k]==old[k] for k in ('message_owner_attempt_id','invocation_id')+_MESSAGE[6:]) and
        all(message[k]==old['message'][k] for k in ('sequence','generation','status')) and message['sequence']==1)
    # The selected physical attempt may become an authenticated recovery alias.
    # The actual original message owner/ID/generation/digests must stay exact.
    worker=value['worker'];rc._keys(worker,('task_turns','remaining_turns','status'))
    rc._integer(worker['task_turns'],1);rc._integer(worker['remaining_turns'],1)
    rc._require(worker['status']=='idle' and worker['task_turns']==value['delivery']['turns'] and
        worker['remaining_turns']<=worker['task_turns'])
    uncertainty=value['uncertainty'];rc._keys(uncertainty,('active','uncertain','failure_class'))
    rc._require(uncertainty['active'] is False and uncertainty['uncertain'] is False and uncertainty['failure_class']=='')
    _usage(value['usage'],len(value['messages']));_receipts(value,inspection)
    return value


@dataclass(frozen=True,init=False)
class CurrentContinuation:
    predecessor: checklist.InitialPredecessor
    evidence_json: bytes

    def __init__(self,predecessor,evidence,*,_seal=None):
        rc._require(_seal is _SEAL)
        object.__setattr__(self,'predecessor',predecessor)
        object.__setattr__(self,'evidence_json',rc.go_json(evidence))

    def recheck(self,plan):
        fresh=observe(self.predecessor,plan)
        rc._require(fresh.evidence_json==self.evidence_json)

    def recheck_checkpoint(self,plan):
        fresh=observe_checkpoint(self.predecessor,plan)
        rc._require(fresh.evidence_json==self.evidence_json)


def observe(predecessor,plan):
    """Observe only the closed operation; no helper-supplied query selectors."""
    try:
        rc._require(type(predecessor) is checklist.InitialPredecessor)
        context=predecessor.context
        with capture._read_deadline(context.deadline),predecessor.ledger._read_before_end():
            predecessor.recheck(plan)
            value=rc._rpc(context.port._descriptor,{'operation':'get_current_native_continuation_v1'},context.deadline)
            _validate(value,predecessor)
            predecessor.recheck(plan)
            return CurrentContinuation(predecessor,value,_seal=_SEAL)
    except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('original current checklist worker unavailable') from None


def observe_checkpoint(predecessor,plan):
    """One fresh engine frame plus original SQL and local-mount/end checks.

    The closed engine operation independently verifies installed/current full
    source and family at entry and before its final worker/message SQL fence.
    Its exact current_run/capture must match the authenticated source seed.
    No observation is cached between requests; this remains an observation.
    """
    try:
        rc._require(type(predecessor) is checklist.InitialPredecessor)
        context=predecessor.context
        with capture._read_deadline(context.deadline),predecessor.ledger._read_before_end():
            predecessor.recheck_sql(plan)
            value=rc._rpc(context.port._descriptor,{'operation':'get_current_native_continuation_v1'},context.deadline)
            _validate(value,predecessor)
            predecessor.recheck_sql(plan)
            return CurrentContinuation(predecessor,value,_seal=_SEAL)
    except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('original checkpoint worker unavailable') from None
