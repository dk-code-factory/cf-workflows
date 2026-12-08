"""Closed current initial selected input capsule; no claim or observed execution authority."""
import hashlib

from . import native_controls, retained_source, runtime_controls as rc, selected_source
from .core import canonical, digest

PATH = 'workflows/helpers/prfix/selected_current_input_capsule.json'
ORIGINAL_CLOSURE = '.selected-current-input-originals/closure.json'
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
        capsule['kind']=='cf-selected-current-input-capsule-v1' and capsule['execution_authority']=='none' and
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
        value['kind']=='cf-selected-current-original-inputs-v1' and value['execution_authority']=='none' and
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
    # The canonical current compiler emitted these profiles before capture.
    # No legacy profile conversion or child execution is inferred here.
    rc._require(len(selected)==1 and admitted['clarifications']==[] and semantic['answered_gates']==[] and
        admitted['reuse']['reused']=={} and admitted['reuse']['invalidated']=={})
    providers=value['prepared']['runtime']['providers']
    rc._require(type(providers) is dict and len(providers)==1)
    role,provider=next(iter(providers.items()))
    children=bool(selected[0]['selection']['children'])
    if provider=='codex-app-server':
        rc._require(not children and selected[0]['selection']['arguments']=='')
        runtime='codex-app-server@0.173.0'
        profile=runtime+'/local-skill-no-delegation-v1'
    else:
        rc._require(provider=='claude-sdk')
        runtime='claude-sdk@0.3.334'
        profile=runtime+('/sonnet46-one-read-child-v1' if children else '/local-skill-v1')
    rc._require(value['prepared']['profiles']=={role:[profile]} and
        proposal['structural']['component_report']['selected_role']==role and
        proposal['structural']['component_report']['selected_runtime']==runtime)
    return base,capsule


def validate_package(root):
    return validate(native_controls._files(root))


