"""Second checklist history observation, without prompt/dispatch authority.

Round three refuses until a genuine later-accept producer/proof exists. The
original round-one APIs and immutable records are never widened or rewritten.
"""
from dataclasses import dataclass
from pathlib import Path
import sqlite3

from . import (app,capture,core,ordinary_checklist_applied as applied,
    ordinary_checklist_replay as replay,ordinary_checklist_source as source,
    ordinary_continuation as continuation,runtime_controls as rc)

_SEAL=object()


def _facts(context,root,ledger,plan):
    rc._require(type(context) is source.CheckPrepareContext and type(ledger) is core.Ledger)
    inputs=rc.strict_json(context.port._inputs_json)
    # Literal round3 needs an actual round2 producer/proof first. Do not seed a
    # plausible row, reinterpret round1 evidence, or guess a later formatter.
    rc._require(type(inputs['round']) is int and inputs['round']==2 and inputs['publication']=='')
    claim=app._active(app._claim(ledger,inputs['claim']))
    rc._require(claim['state']=='incomplete' and claim['agent']==inputs['agent'])
    inner='ordinary_checklist_applied_'+core.digest([claim['id'],1])
    row=ledger.db.execute('SELECT id,kind,input,state,result FROM operations WHERE id=?',(inner,)).fetchone()
    rc._require(row and row['kind']==applied._KIND and row['state']=='complete')
    record=core.read_artifact(root,row['result'])
    old_wire,old_inputs=applied._wire({'input':record['wire']})
    rc._require(all(old_inputs[k]==inputs[k] for k in ('plan','claim','agent','publication')) and
        record['fingerprint']==core.digest([plan['fingerprint'],old_wire]))
    saved,prepared,result,reference=replay._historical_stored(context,root,ledger,plan,old_wire,old_inputs,
        record['operation'],record['fingerprint'],inner)
    rc._require(saved==record and record['claim_row']==claim and result['output']['complete'] is False and
        result['output']['settled'] is False)
    original=prepared['predecessor']['initial_native'];latest=record['native']
    # The actual prior helper result remains bound to its own native child,
    # independently of the different current round2 child being prepared.
    before=latest['current_run'];applied.predecessor._scope(before,rc.strict_json(context.before_json))
    rc._require(before['phase']=='execute' and before['original_action']['workflow']==
        rc.strict_json(context.before_json)['original_action']['workflow'] and
        before['original_action']['job_id']=='accept' and before['original_action']['step_id']=='accepted' and
        before['original_action']['run_id']==prepared['native']['continuation']['run_id'])
    for value in (original,latest):
        rc._require(all(value[k]==original[k] for k in ('agent','session_fingerprint','definition_sha256','definition_identity','delivery')))
    return {'version':1,'kind':'cf-ordinary-round2-checklist-history-v1','execution_authority':'none',
        'inputs':inputs,'claim':claim,'assignment_reference':claim['assignment'],'prior_operation':dict(row),
        'prior_reference':row['result'],'prepared_reference':record['prepared_reference'],
        'claim_reference':record['claim_record'],'parent':prepared['native']['parent'],
        'native_messages':[original,latest],'source':rc.strict_json(context.association_json)}


def _native(value,context,facts,root):
    rc._keys(value,continuation._FIELDS,('applied_effort','applied_policy'))
    rc._require(type(value['version']) is int and value['version']==1 and value['kind']=='helper-native-continuation-v1' and
        value['execution_authority']=='none' and rc.go_json(value['current_run'])==context.before_json and
        value['capture_identity']==facts['source']['capture_identity'])
    source.current(value['current_run'],context.port)
    old=facts['native_messages'][0]
    rc._require(all(value[k]==old[k] for k in ('agent','session_fingerprint','definition_sha256','definition_identity','delivery')) and
        value['output_contract_sha256']==old['output_sha256'])
    for k in ('session_fingerprint','definition_sha256','definition_identity','output_contract_sha256'):rc._sha(value[k])
    inspection=core.read_artifact(root,facts['claim_reference'])['inspection']['controls']
    rc._require(value['role']==inspection['selected_role'] and
        type(value['native_effort_profile']) is str and type(value['native_policy_identity']) is str)
    rc._keys(value['delivery'],('model','effort','turns'));rc._integer(value['delivery']['turns'],1)
    parent={**facts['parent'],'iteration':2}
    rc._require(value['parent']==parent)
    rc._keys(parent,('workflow','run_id','job_id','iteration'));rc._text(parent['run_id'])
    rc._require(parent['workflow']==facts['source']['package_prefix']+'workflows/task.yml' and
        parent['job_id']=='checklist' and type(parent['iteration']) is int)
    workflow,job=old['coordinate'].split('/jobs/',1);job,step=job.split('/steps/',1)
    current=rc.strict_json(context.before_json)['original_action']
    rc._require(value['producer']=={'workflow':workflow,'run_id':old['current_run']['original_action']['run_id'],
        'job_id':job,'step_id':step,'iteration':1} and value['continuation']=={'workflow':current['workflow'],
        'run_id':current['run_id'],'job_id':'checklist','step_id':'task','iteration':1})
    for key in ('producer','continuation'):
        rc._keys(value[key],('workflow','run_id','job_id','step_id','iteration'));rc._text(value[key]['run_id'])
        rc._require(type(value[key]['iteration']) is int)
    rc._require(type(value['messages']) is list and len(value['messages'])==2 and
        value['original']==value['messages'][0] and value['latest']==value['messages'][-1])
    for message,native in zip(value['messages'],facts['native_messages']):
        continuation._message(message)
        rc._require(all(message[k]==native[k] for k in ('message_owner_attempt_id','invocation_id')+continuation._MESSAGE[6:]) and
            all(message[k]==native['message'][k] for k in ('sequence','generation','status')))
    rc._require([row['sequence'] for row in value['messages']]==[1,2])
    # Message sequence associates every actual retained native call. It never
    # calculates a debit or turns-before/after receipt. Remaining is current.
    worker=value['worker'];rc._keys(worker,('task_turns','remaining_turns','status'))
    rc._integer(worker['task_turns'],1);rc._integer(worker['remaining_turns'],1)
    rc._require(worker['status']=='idle' and worker['task_turns']==value['delivery']['turns'] and
        worker['remaining_turns']<=worker['task_turns'])
    rc._keys(value['uncertainty'],('active','uncertain','failure_class'))
    rc._require(value['uncertainty']['active'] is False and value['uncertainty']['uncertain'] is False and
        value['uncertainty']['failure_class']=='')
    continuation._usage(value['usage'],2);continuation._receipts(value,inspection)
    return value


@dataclass(frozen=True,init=False)
class Round2History:
    context: source.CheckPrepareContext
    root: Path
    ledger: object
    facts_json: bytes
    evidence_json: bytes

    def __init__(self,context,root,ledger,facts,evidence,*,_seal=None):
        rc._require(_seal is _SEAL)
        for key,value in (('context',context),('root',Path(root)),('ledger',ledger),
            ('facts_json',rc.go_json(facts)),('evidence_json',rc.go_json(evidence))):
            object.__setattr__(self,key,value)

    def recheck_sql(self,plan):
        try:
            actual=_facts(self.context,self.root,self.ledger,plan)
            rc._require(rc.go_json(actual)==self.facts_json);self.context.recheck_local()
        except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,IndexError,AttributeError):
            raise rc.RuntimeUnavailable('original checklist history SQL guard unavailable') from None


def observe(port,root,ledger,plan,*,_actions_root=Path('/actions')):
    """Observe exact round2 history/current worker; no formatter or write path."""
    try:
        rc._require(type(port) is source.CheckPreparePort and
            rc.strict_json(port._inputs_json)['round']==2)
        context=source.read_for_checkpoint(port,_actions_root=_actions_root)
        with capture._read_deadline(context.deadline),ledger._read_before_end():
            facts=_facts(context,root,ledger,plan)
            first=rc._rpc(port._descriptor,{'operation':'get_current_native_continuation_v1'},context.deadline)
            _native(first,context,facts,root)
            rc._require(rc.go_json(_facts(context,root,ledger,plan))==rc.go_json(facts));context.recheck_local()
            final=rc._rpc(port._descriptor,{'operation':'get_current_native_continuation_v1'},context.deadline)
            rc._require(rc.go_json(final)==rc.go_json(first));_native(final,context,facts,root)
            rc._require(rc.go_json(_facts(context,root,ledger,plan))==rc.go_json(facts));context.recheck_local()
            return Round2History(context,root,ledger,facts,final,_seal=_SEAL)
    except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('original later checklist history unavailable') from None
