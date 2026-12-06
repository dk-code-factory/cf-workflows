"""Exact original checklist source read, without continuation/dispatch authority.

The engine's separate operation-only current-worker evidence and original SQL
predecessor joins remain mandatory. This context alone cannot release a prompt.
"""
import copy
from dataclasses import dataclass
from pathlib import Path
import re

from . import native_controls,ordinary_inputs,retained_source,runtime_controls as rc

_VALIDATED=object()
_WORKFLOW='workflows/native.yml'


@dataclass(frozen=True,init=False)
class CheckPreparePort:
    _descriptor: dict
    _inputs_json: bytes
    _context: dict
    _owner: dict
    _caller_end_ns: int
    _phase: str
    _operation: str

    def __init__(self,envelope,*,_seal=None):
        rc._require(_seal is _VALIDATED)
        object.__setattr__(self,'_inputs_json',rc.go_json(envelope['input']))
        for name,value in (('_descriptor',envelope['task_state']),('_context',envelope['context']),
            ('_owner',envelope['runtime_owner']),('_phase',envelope['phase']),('_operation','check_prepare'),
            ('_caller_end_ns',rc._caller_deadline_end(envelope,required=True))):
            object.__setattr__(self,name,copy.deepcopy(value))

    @classmethod
    def from_original_envelope(cls,envelope):
        return _parse(envelope,('execute',))

    @classmethod
    def from_recovery_envelope(cls,envelope):
        return _parse(envelope,('reconcile','validate_checkpoint'))


def _parse(envelope,phases):
    rc._keys(envelope,('protocol','phase','context','runtime_owner','input','task_state','caller_deadline'),
        ('checkpoint',) if 'execute' not in phases else ())
    rc._require(envelope['protocol']=='action-v1' and envelope['phase'] in phases)
    inputs=envelope['input'];rc._keys(inputs,('plan','claim','agent','round','publication'))
    rc._require(type(inputs['plan']) is str and re.fullmatch(r'artifacts/[0-9a-f]{64}\.json',inputs['plan']) and
        type(inputs['agent']) is str and re.fullmatch(r'agent_[0-9a-f]{32}',inputs['agent']) and
        type(inputs['round']) is int and 1<=inputs['round']<=3 and inputs['publication']=='')
    rc._text(inputs['claim'],256)
    rc._caller_deadline_end(envelope,required=True)
    context=envelope['context'];rc._require(context['job_id']=='prepare' and context['step_id']=='check')
    rc._sha(context.get('execution_fingerprint'))
    descriptor=envelope['task_state'];rc._keys(descriptor,('socket','token'),('group',))
    rc._require(descriptor['socket']=='/engine-task-state/rpc.sock' and type(descriptor['token']) is str and
        re.fullmatch(r'[0-9a-f]{64}',descriptor['token']))
    if 'group' in descriptor:rc._text(descriptor['group'])
    return CheckPreparePort(envelope,_seal=_VALIDATED)


def current(value,port):
    rc._require(type(port) is CheckPreparePort)
    original=value.get('original_action',{}) if type(value) is dict else {}
    workflow=original.get('workflow');retained_source._path(workflow)
    rc._require((workflow==_WORKFLOW or workflow.endswith('/'+_WORKFLOW)) and
        original.get('job_id')=='prepare' and original.get('step_id')=='check')
    normalized=copy.deepcopy(value);normalized['original_action']['workflow']='workflows/helper.yml'
    rc._current(normalized,port._context,port._owner,port._phase)
    return workflow[:-len(_WORKFLOW)]


@dataclass(frozen=True,init=False)
class CheckPrepareContext:
    files: tuple
    mounted: tuple
    capsule_json: bytes
    association_json: bytes
    before_json: bytes
    port: CheckPreparePort
    actions_root: Path
    deadline: float

    def __init__(self,files,mounted,capsule,association,before,port,actions_root,deadline,*,_seal=None):
        rc._require(_seal is _VALIDATED)
        for field,value in (('files',files),('mounted',mounted)):
            object.__setattr__(self,field,tuple((p,m,b) for p,(m,b) in sorted(value.items())))
        for field,value in (('capsule_json',capsule),('association_json',association),('before_json',before)):
            object.__setattr__(self,field,rc.go_json(value))
        for field,value in (('port',port),('actions_root',actions_root),('deadline',deadline)):
            object.__setattr__(self,field,value)

    def finish(self):
        rc._require(rc.time.monotonic()<self.deadline)
        after=rc._rpc(self.port._descriptor,{'operation':'get_current_run'},self.deadline)
        current(after,self.port)
        rc._require(rc.go_json(after)==self.before_json)
        self.recheck_local()

    def recheck_local(self):
        """Owned mounted bytes/end only; never remote owner freshness."""
        rc._require(rc.time.monotonic()<self.deadline and
            native_controls._files(self.actions_root)=={p:(m,b) for p,m,b in self.mounted} and
            rc.time.monotonic()<self.deadline)


def _declarations(base):
    native=native_controls._json(base[_WORKFLOW][1])
    graph=native_controls._json(base['skill-graph.json'][1])
    original=graph[_WORKFLOW]['document']
    # Complete ORIGINAL prepare/checklist jobs are preserved by v2, not copied
    # substitutes or caller-selected coordinates. The shared helper opt-in is
    # the independently validated derived deadline extension only.
    rc._require(native['jobs']['prepare']==original['jobs']['prepare'] and
        native['jobs']['checklist']==original['jobs']['checklist'])
    job=native['jobs']['prepare'];step=job['steps'];definition=native['step-definitions']['retained-helper']['step']
    rc._require(job['if']=="${{ inputs.mode == 'checklist' }}" and 'needs' not in job and
        job['container']['files']==['helpers/','agents/'] and len(step)==1 and
        step[0]['id']=='check' and step[0]['use-definition']=='retained-helper' and
        step[0]['with']=={'operation':'check_prepare','payload':{
            'plan':'${{ inputs.plan }}','claim':'${{ inputs.claim }}','agent':'${{ inputs.agent }}',
            'round':'${{ inputs.round }}','publication':'${{ inputs.publication }}'}} and
        definition['protocol']=='action-v1' and definition['caller-deadline']=='original-context-v1' and
        definition['argv']==['python3','-B','/actions/helpers/action.py','${{ parameters.operation }}'] and
        definition['input']=='${{ parameters.payload }}')


def read(port,*,_actions_root=Path('/actions'),_timeout=2.0):
    """Source-only prerequisite; no current-worker evidence or output grant."""
    rc._require(type(port) is CheckPreparePort)
    end=rc._read_deadline(port._caller_end_ns,_timeout,required=True)
    before=rc._rpc(port._descriptor,{'operation':'get_current_run'},end);prefix=current(before,port)
    proof=rc._rpc(port._descriptor,{'operation':'get_current_source_closure_v1'},end)
    result=_source_context(proof,before,port,_actions_root,end,prefix)
    result.finish();return result


def _source_context(proof,before,port,actions_root,end,prefix):
    """One unchanged closed source decoder for the two fixed call paths."""
    rc._keys(proof,('version','kind','execution_authority','current_run','capture_identity',
        'source_manifest','helper_capture','sources'))
    rc._require(type(proof['version']) is int and proof['version']==1 and
        proof['kind']=='helper-source-closure-v1' and proof['execution_authority']=='none' and
        rc.go_json(proof['current_run'])==rc.go_json(before))
    rc._sha(proof['capture_identity']);mounted=native_controls._files(actions_root)
    files,association=retained_source._decode_inventory(proof,before,mounted,ordinary_inputs.PATH,prefix)
    base,capsule=ordinary_inputs.validate(files)
    rc._require(capsule['provenance']=={k:before['provenance'][k] for k in ordinary_inputs._PROVENANCE})
    _declarations(base)
    return CheckPrepareContext(base,mounted,capsule,association,before,port,actions_root,end,_seal=_VALIDATED)


def read_for_checkpoint(port,*,_actions_root=Path('/actions')):
    """Closed D1 seed; a subsequent authenticated worker read is mandatory.

    The source endpoint already authenticates and fences its own current_run.
    This method supplies no standalone remote freshness after reconstruction;
    the typed checkpoint join must compare a fresh current-worker/capture frame
    before the formatter and around its final SQL transaction.
    """
    rc._require(type(port) is CheckPreparePort)
    end=rc._read_deadline(port._caller_end_ns,2.0,required=True)
    proof=rc._rpc(port._descriptor,{'operation':'get_current_source_closure_v1'},end)
    rc._require(type(proof) is dict)
    before=proof.get('current_run');prefix=current(before,port)
    result=_source_context(proof,before,port,_actions_root,end,prefix)
    result.recheck_local();return result
