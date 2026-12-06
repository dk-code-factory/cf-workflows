"""Private mounted selected preparation; native dispatch remains HOLD.

One original read window covers source, the original compiler/assignment readers,
and selected controls. The result carries no claim, execution or reuse grant.
"""
import copy
from dataclasses import dataclass
from pathlib import Path

from . import app, core, initial_candidate, prepare, runtime_controls as rc, selected_runtime as runtime

_VALIDATED = object()


@dataclass(frozen=True, init=False)
class SelectedPreparedInitial:
    candidate_json: bytes
    initial_evidence: runtime.SelectedInitialEvidence

    def __init__(self, candidate, evidence, *, _seal=None):
        rc._require(_seal is _VALIDATED and type(evidence) is runtime.SelectedInitialEvidence)
        object.__setattr__(self,'candidate_json',rc.go_json(candidate))
        object.__setattr__(self,'initial_evidence',evidence)


def prepare_initial(port, root, request, controls, *, task, payload, provider,
                    _actions_root=Path('/actions'), _timeout=2.0):
    """Compile original admitted inputs, then inspect the resulting exact call.

    The selected occurrence is an existing source-bound ID. No path, caller
    definition, plan, assignment or call is accepted as source authority.
    """
    try:
        rc._require(type(port) is rc.RuntimeComponentPort and port._phase=='execute' and port._operation=='prepare')
        read=runtime._read_source(port,_actions_root,_timeout)
        contract=rc.strict_json(read.contract_json)
        owned=rc.strict_json(rc.go_json({'request':request,'controls':controls,'task':task,'payload':payload}))
        expected={key:value for key,value in contract['inputs'].items()
                  if key!='request' and (not key.startswith('supplied_') or key=='supplied_bindings')}
        rc._require(owned['controls']==expected and contract['inputs']['request']=='requests/'+core.digest(owned['request'])+'.json')
        selected=rc.strict_json(read.selected_json)
        rc._require(type(task) is str and len([row for row in selected if row['id']==task])==1)
        # This first component supports the existing supplied-skill projection.
        # Model/effort source specialization has its own authenticated context.
        def ordinary(value):
            if type(value) is dict:
                return not ({'agent','native_control'} & set(value)) and all(ordinary(item) for item in value.values())
            return type(value) is not list or all(ordinary(item) for item in value)
        rc._require(ordinary(owned['controls']) and rc.time.monotonic()<read.deadline)
        files={path:(mode,raw) for path,mode,raw in read.files}
        definitions={role:files['workflows/agents/'+role+'.yaml'][1]
                     for role in ('leaf','reviewer','verifier','fixer','audience')}
        execution=port._context.get('execution_fingerprint');rc._sha(execution)
        result=prepare.prepare(root,owned['request'],owned['controls'],execution,provider,definitions=definitions)
        rc._require(rc.time.monotonic()<read.deadline)
        plan=app.load_plan(root,result['plan'])
        helper_manifest={name[len('workflows/helpers/'):]:runtime.hashlib.sha256(raw).hexdigest()
                         for name,(_,raw) in files.items() if name.startswith('workflows/helpers/')}
        rc._require(plan['helper_manifest']==helper_manifest and plan['definitions']==
                    {name:runtime.hashlib.sha256(raw).hexdigest() for name,raw in definitions.items()})
        original=app._task(plan,task)
        rc._require(original.get('supplied_skill')==contract['specialization']['bindings'][task] and
                    original['kind']=='review' and original['writes'] is False)
        # These original readers calculate an initial candidate, without reserving
        # a claim or recording acceptance. The public claim route stays held.
        with core.Ledger(root,plan['logical_run'],plan['pr']['url']) as ledger:
            counts=tuple(ledger.db.execute('SELECT count(*) FROM '+table).fetchone()[0]
                         for table in ('claims','accepted_reports'))
            fingerprint=app._fingerprint(plan['snapshot'],original,ledger)
            if owned['payload']:fingerprint=core.digest([fingerprint,owned['payload']])
            invocation,_,claim=app._claim_route(ledger,plan,original,fingerprint)
            assignment=app._initial_assignment(root,provider,ledger,plan,original,plan['snapshot'],
                                               owned['payload'],claim,invocation)
            inputs={'plan':result['plan'],'task':task,'turns':plan['turns'],'payload':owned['payload']}
            call={'plan':result['plan'],'claim':claim,'mode':'initial','definition':original['definition'],'agent':'',
                  'prompt':initial_candidate.original_prompt(original),
                  'task_input':copy.deepcopy(assignment),'round':0,'publication':'','turns':plan['turns']}
            evidence=runtime._inspect_read(port,read,plan,original,assignment,call,inputs,_actions_root)
            rc._require(counts==tuple(ledger.db.execute('SELECT count(*) FROM '+table).fetchone()[0]
                                     for table in ('claims','accepted_reports')) and counts==(0,0))
        return SelectedPreparedInitial({'kind':'cf-selected-prepared-initial-v1','execution_authority':'none',
            'result':result,'plan':plan,'task':original,'assignment':assignment,'call':call,'inputs':inputs},
            evidence,_seal=_VALIDATED)
    except (OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('selected mounted preparation unavailable') from None
