"""Separate exact native-accept capsule reader; ordinary helper parser unchanged."""
import copy
from dataclasses import dataclass
from pathlib import Path
import re

from . import native_controls, ordinary_inputs, retained_source, runtime_controls as rc

_VALIDATED=object()
_WORKFLOW='workflows/native.yml'


@dataclass(frozen=True, init=False)
class NativeAcceptPort:
    _descriptor: dict
    _context: dict
    _owner: dict
    _caller_end_ns: int
    _phase: str
    _operation: str

    def __init__(self,envelope,*,_seal=None):
        rc._require(_seal is _VALIDATED)
        for field,value in (('_descriptor',envelope['task_state']),('_context',envelope['context']),
                            ('_owner',envelope['runtime_owner'])):
            object.__setattr__(self,field,copy.deepcopy(value))
        object.__setattr__(self,'_caller_end_ns',rc._caller_deadline_end(envelope,required=True))
        object.__setattr__(self,'_phase',envelope['phase']);object.__setattr__(self,'_operation','native_accept')

    @classmethod
    def from_engine_envelope(cls,envelope):
        rc._keys(envelope,('protocol','phase','context','runtime_owner','input','task_state','caller_deadline'))
        rc._keys(envelope['input'],('operation','payload'))
        rc._require(envelope['protocol']=='action-v1' and envelope['phase']=='execute' and
            envelope['input']['operation']=='native_accept' and type(envelope['input']['payload']) is dict)
        context=envelope['context'];owner=envelope['runtime_owner'];descriptor=envelope['task_state']
        rc._caller_deadline_end(envelope,required=True)
        rc._require(context['job_id']=='accept' and context['step_id']=='accepted')
        rc._sha(context.get('execution_fingerprint'))
        rc._keys(descriptor,('socket','token'),('group',))
        rc._require(descriptor['socket']=='/engine-task-state/rpc.sock' and
                    type(descriptor['token']) is str and re.fullmatch('[0-9a-f]{64}',descriptor['token']))
        if 'group' in descriptor:rc._text(descriptor['group'])
        return cls(envelope,_seal=_VALIDATED)

    @classmethod
    def from_original_envelope(cls,envelope):
        """Exact native.yml argv native_accept and its flat payload wire.

        The historical private wrapped parser above remains unchanged. Only
        this separate original-declaration path accepts the six native fields.
        """
        rc._keys(envelope.get('input'),('plan','claim','mode','round','publication','results'))
        value=copy.deepcopy(envelope)
        value['input']={'operation':'native_accept','payload':value['input']}
        return cls.from_engine_envelope(value)

    @classmethod
    def from_original_replay_envelope(cls,envelope):
        """Separate original native_accept readonly phases; execute unchanged."""
        rc._keys(envelope,('protocol','phase','context','runtime_owner','input','task_state','caller_deadline'),('checkpoint',))
        rc._keys(envelope['input'],('plan','claim','mode','round','publication','results'))
        rc._require(envelope['protocol']=='action-v1' and envelope['phase'] in ('reconcile','validate_checkpoint'))
        rc._caller_deadline_end(envelope,required=True)
        context=envelope['context'];descriptor=envelope['task_state']
        rc._require(context['job_id']=='accept' and context['step_id']=='accepted')
        rc._sha(context.get('execution_fingerprint'))
        rc._keys(descriptor,('socket','token'),('group',))
        rc._require(descriptor['socket']=='/engine-task-state/rpc.sock' and type(descriptor['token']) is str and
            re.fullmatch('[0-9a-f]{64}',descriptor['token']))
        if 'group' in descriptor:rc._text(descriptor['group'])
        return cls(envelope,_seal=_VALIDATED)


def current(value,port):
    rc._require(type(port) is NativeAcceptPort)
    original=value.get('original_action',{}) if type(value) is dict else {}
    workflow=original.get('workflow');retained_source._path(workflow)
    rc._require(workflow==_WORKFLOW or workflow.endswith('/'+_WORKFLOW))
    rc._require(original.get('job_id')=='accept' and original.get('step_id')=='accepted')
    prefix=workflow[:-len(_WORKFLOW)]
    normalized=copy.deepcopy(value);normalized['original_action']['workflow']='workflows/helper.yml'
    rc._current(normalized,port._context,port._owner,port._phase)
    return prefix


@dataclass(frozen=True, init=False)
class NativeAcceptContext:
    files: tuple
    mounted: tuple
    capsule_json: bytes
    association_json: bytes
    before_json: bytes
    port: NativeAcceptPort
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
        """Owned local bytes/end only; never a remote source/owner lease."""
        rc._require(rc.time.monotonic()<self.deadline and
            native_controls._files(self.actions_root)=={p:(m,b) for p,m,b in self.mounted} and
            rc.time.monotonic()<self.deadline)


def read(port,*,_actions_root=Path('/actions'),_timeout=2.0):
    rc._require(type(port) is NativeAcceptPort)
    end=rc._read_deadline(port._caller_end_ns,_timeout,required=True)
    before=rc._rpc(port._descriptor,{'operation':'get_current_run'},end);prefix=current(before,port)
    proof=rc._rpc(port._descriptor,{'operation':'get_current_source_closure_v1'},end)
    context=_source_context(proof,before,port,_actions_root,end,prefix)
    context.finish();return context


def _source_context(proof,before,port,actions_root,end,prefix):
    rc._keys(proof,('version','kind','execution_authority','current_run','capture_identity',
                    'source_manifest','helper_capture','sources'))
    rc._require(type(proof['version']) is int and proof['version']==1 and
        proof['kind']=='helper-source-closure-v1' and proof['execution_authority']=='none' and
        rc.go_json(proof['current_run'])==rc.go_json(before))
    rc._sha(proof['capture_identity'])
    mounted=native_controls._files(actions_root)
    files,association=retained_source._decode_inventory(proof,before,mounted,ordinary_inputs.PATH,prefix)
    base,capsule=ordinary_inputs.validate(files)
    rc._require(capsule['provenance']=={key:before['provenance'][key] for key in ordinary_inputs._PROVENANCE})
    native=native_controls._json(base[_WORKFLOW][1])
    job=native['jobs']['accept'];step=job['steps']
    definition=native['step-definitions']['retained-helper']['step']
    rc._require(len(step)==1 and step[0]['id']=='accepted' and step[0]['use-definition']=='retained-helper' and
        step[0]['with']['operation']=='native_accept' and definition['protocol']=='action-v1' and
        definition['caller-deadline']=='original-context-v1' and
        definition['argv']==['python3','-B','/actions/helpers/action.py','${{ parameters.operation }}'] and
        definition['input']=='${{ parameters.payload }}' and
        job['container']['files']==['helpers/','agents/','native.yml'] and
        type(job['needs']) is list and set(('initial','retry','checklist'))<=set(job['needs']))
    return NativeAcceptContext(base,mounted,capsule,association,before,port,actions_root,end,_seal=_VALIDATED)


def read_for_checklist_accept(port,*,_actions_root=Path('/actions')):
    """Closed D2 seed, requiring fresh source-associated direct-needs evidence.

    Its typed permit must validate native-dependency-v2 before acceptance and
    before/finally inside the original report transaction. No initial controls
    consumer or other read API opts out of its existing remote guards.
    """
    rc._require(type(port) is NativeAcceptPort)
    end=rc._read_deadline(port._caller_end_ns,2.0,required=True)
    proof=rc._rpc(port._descriptor,{'operation':'get_current_source_closure_v1'},end)
    rc._require(type(proof) is dict)
    before=proof.get('current_run');prefix=current(before,port)
    context=_source_context(proof,before,port,_actions_root,end,prefix)
    context.recheck_local();return context


def read_for_checklist_replay(port,*,_actions_root=Path('/actions')):
    """Closed readonly D2 source seed; no lease or repair authority."""
    rc._require(type(port) is NativeAcceptPort and port._phase in ('reconcile','validate_checkpoint'))
    end=rc._read_deadline(port._caller_end_ns,2.0,required=True)
    proof=rc._rpc(port._descriptor,{'operation':'get_current_source_closure_v1'},end)
    rc._require(type(proof) is dict)
    before=proof.get('current_run');prefix=current(before,port)
    context=_source_context(proof,before,port,_actions_root,end,prefix)
    context.recheck_local();return context
