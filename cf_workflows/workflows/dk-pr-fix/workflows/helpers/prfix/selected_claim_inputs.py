"""Closed original selected input capsule; no claim or observed execution authority."""
from dataclasses import dataclass
import hashlib
from pathlib import Path

from . import native_controls, retained_source, runtime_controls as rc, selected_source
from .core import canonical, digest

PATH = 'workflows/helpers/prfix/selected_input_capsule.json'
ORIGINAL_CLOSURE = '.selected-input-originals/closure.json'
_FIELDS = ('version','kind','execution_authority','input_key','original','source_anchor','original_closure','key')
_ORIGINAL = ('version','kind','execution_authority','scope','raw_request','raw_request_value_sha256',
    'proposal_key','proposal','revision','prepared_digest','prepared','semantic','projection','workflow_projection',
    'sessions','source_proposal','claim_authority','applied_evidence','key')
_VALIDATED = object()


def validate(files):
    """Restore EXACT old inventory before unchanged selected-source validation.

    This validates captured provenance, not an engine attestation of semantic
    judgment. Only the original canonical host producer publishes this closure.
    """
    capsule = native_controls._json(files[PATH][1]); rc._keys(capsule,_FIELDS)
    rc._require(canonical(capsule)==files[PATH][1])
    rc._require(type(capsule['version']) is int and capsule['version']==1 and
        capsule['kind']=='cf-selected-input-capsule-v1' and capsule['execution_authority']=='none' and
        files[PATH][0]==0o644 and capsule['key']==digest({k:v for k,v in capsule.items() if k!='key'}))
    rc._keys(capsule['original_closure'],('mode','sha256'))
    original_closure = files[ORIGINAL_CLOSURE]
    rc._require(type(capsule['original_closure']['mode']) is int and
        original_closure[0]==capsule['original_closure']['mode'] and
        hashlib.sha256(original_closure[1]).hexdigest()==capsule['original_closure']['sha256'])
    closure = rc.strict_json(original_closure[1])
    rc._require(files['closure.json'][0]==original_closure[0] and
        rc.strict_json(files['closure.json'][1])=={**closure,'files':{p:hashlib.sha256(b).hexdigest()
            for p,(_,b) in files.items() if p!='closure.json'}})
    base = {p:row for p,row in files.items() if p not in (PATH,ORIGINAL_CLOSURE)}
    base['closure.json'] = original_closure
    contract, selected = selected_source.validate(base)
    value = capsule['original']; rc._keys(value,_ORIGINAL)
    rc._require(type(value['version']) is int and value['version']==1 and
        value['kind']=='cf-selected-claim-original-inputs-v1' and value['execution_authority']=='none' and
        value['claim_authority']=='not_granted' and value['applied_evidence']=='required-before-acceptance' and
        value['key']==digest({k:v for k,v in value.items() if k!='key'}) and
        value['raw_request_value_sha256']==digest(value['raw_request']) and
        capsule['input_key']==digest({'scope':value['scope'],'raw_request':value['raw_request']}) and
        capsule['source_anchor']==contract['anchor'])
    admitted = value['semantic']['admitted']; proposal = value['source_proposal']
    rc._require(value['revision'] is None and proposal['revision'] is None and
        admitted['preflight']=='admitted' and admitted['structural']=='accepted' and admitted['semantic']=='accepted' and
        admitted['snapshot_digest']==contract['admission_digest'] and
        value['sessions']==contract['sessions'] and value['prepared_digest']==digest(value['prepared']) and
        proposal['prepared']==value['prepared'] and proposal['prepared_digest']==value['prepared_digest'] and
        value['proposal_key']==proposal['key'] and value['proposal']==proposal['proposal'] and
        value['scope']==proposal['scope'] and value['projection']['manifest']['scope']==value['scope'] and
        value['projection']['inputs']==contract['inputs'] and
        value['projection']['manifest']['prepared_digest']==value['prepared_digest'] and
        {p:row['sha256'] for p,row in value['projection']['manifest']['source_files'].items()}==contract['source_files'])
    raw_inputs=value['raw_request']['inputs']
    rc._require(all(raw_inputs[name]==proposal['preparation_inputs'][name]
        for name in ('request','deployment')) and
        value['proposal']=={name:raw_inputs[name] for name in ('configuration','invocation')})
    semantic = value['semantic']; slot=semantic['slot']; receipt=semantic['receipt']; task=semantic['task']
    rc._require(slot['attempted'] is True and type(slot['run_id']) is str and bool(slot['run_id']) and
        receipt['proposal_key']==value['proposal_key'] and
        receipt['session']=={k:v for k,v in slot['session'].items() if k!='expected_identity'} and
        receipt['application_request']==slot['application_request'] and
        task==slot['session']['intent']['inputs']['input']['assignment'] and task['skills']==[] and
        task['tools']=='read-only' and task['publication'] is False and admitted['assessment']['validator'] is not None)
    # This component intentionally retains the canonical Codex producer's exact
    # first, unrevised assessment; Claude/reused/revised positives remain owed.
    rc._require(len(selected)==1 and all(not row['selection']['children'] and
        row['selection']['arguments']=='' for row in selected) and
        set(value['prepared']['runtime']['providers'].values())=={'codex-app-server'})
    return base,capsule


def validate_package(root):
    return validate(native_controls._files(root))


@dataclass(frozen=True,init=False)
class SelectedInputContext:
    """One source/owner observation window; not an application claim permit."""
    files: tuple
    capsule_json: bytes
    association_json: bytes
    before_json: bytes
    mounted: tuple
    port: object
    actions_root: Path
    deadline: float

    def __init__(self,files,capsule,association,before,mounted,port,actions_root,deadline,*,_seal=None):
        rc._require(_seal is _VALIDATED)
        object.__setattr__(self,'files',tuple((p,m,b) for p,(m,b) in sorted(files.items())))
        object.__setattr__(self,'mounted',tuple((p,m,b) for p,(m,b) in sorted(mounted.items())))
        for name,value in (('capsule_json',capsule),('association_json',association),('before_json',before)):
            object.__setattr__(self,name,rc.go_json(value))
        for name,value in (('port',port),('actions_root',actions_root),('deadline',deadline)):
            object.__setattr__(self,name,value)

    def original_inputs(self):
        rc._require(rc.time.monotonic()<self.deadline)
        return native_controls._json(self.capsule_json)['original']

    def finish(self):
        try:
            rc._require(rc.time.monotonic()<self.deadline)
            after=rc._rpc(self.port._descriptor,{'operation':'get_current_run'},self.deadline)
            retained_source.current(after,self.port)
            rc._require(rc.go_json(after)==self.before_json and rc.time.monotonic()<self.deadline and
                native_controls._files(self.actions_root)=={p:(m,b) for p,m,b in self.mounted} and
                rc.time.monotonic()<self.deadline)
        except (OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,rc.http.client.HTTPException):
            raise rc.RuntimeUnavailable('selected original input capsule unavailable') from None


def read(port,raw_request,*,_actions_root=Path('/actions'),_timeout=2.0):
    """Finite original claim observation only; no action route is enabled."""
    try:
        rc._require(type(port) is rc.RuntimeComponentPort and port._phase=='execute' and port._operation=='claim')
        deadline=port._inspection_deadline(_timeout,require_caller=True)
        before=rc._rpc(port._descriptor,{'operation':'get_current_run'},deadline)
        retained_source.current(before,port)
        proof=rc._rpc(port._descriptor,{'operation':'get_current_source_closure_v1'},deadline)
        mounted=native_controls._files(_actions_root)
        files,association=retained_source._decode_owned(proof,before,port,mounted,PATH)
        base,capsule=validate(files); original=capsule['original']; scope=original['scope']
        provenance={'version':scope['version'],'purpose':'workflow','skill':scope['skill'],
            'request_id':scope['request_id'],'request_digest':scope['request_digest'],
            'source_digest':scope['original_digest'],'host_digest':scope['host_digest'],
            'workspace_digest':hashlib.sha256(scope['workspace'].encode()).hexdigest()}
        rc._require(before['provenance']==provenance and scope['skill']=='dk-pr-fix' and
            rc.go_json(raw_request)==rc.go_json(original['raw_request']) and
            original['raw_request_value_sha256']==digest(raw_request) and rc.time.monotonic()<deadline)
        result=SelectedInputContext(base,capsule,association,before,mounted,port,_actions_root,deadline,_seal=_VALIDATED)
        result.finish()
        return result
    except (OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('selected original input capsule unavailable') from None
