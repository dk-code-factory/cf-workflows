"""Authenticated selected controls only; original execution remains HOLD."""
import copy
from dataclasses import dataclass
import hashlib
from pathlib import Path

from . import native_controls, prepare, retained_source, runtime_controls as rc, selected_source
from .core import canonical, digest

_DOMAIN = 'helper-selected-component-controls-v1'
_PLAN_DOMAIN = b'native-plan-structural-v2\0'
_VALIDATED = object()


@dataclass(frozen=True, init=False)
class SelectedInitialEvidence:
    projection_json: bytes
    source_json: bytes
    evidence_json: bytes

    def __init__(self, projection, source, evidence, *, _seal=None):
        rc._require(_seal is _VALIDATED)
        for name, value in (('projection_json', projection), ('source_json', source), ('evidence_json', evidence)):
            object.__setattr__(self, name, rc.go_json(value))


def project(contract, selected, plan, task, assignment, call, inputs):
    native_controls._associate_call(plan, task, assignment, call, inputs)
    rc._require(task.get('supplied_skill') == contract['specialization']['bindings'].get(task['id']))
    rows = [row for row in selected if row['id'] == task['id']]
    rc._require(len(rows) == 1 and rows[0]['definition'] == task['definition'])
    [row] = rows
    [binding] = [item for item in contract['sessions']['occurrences'] if item['occurrence'] == task['id']]
    rc._require(prepare.TASK_ALIASES.get(binding['adapter'], binding['adapter']) ==
                prepare.TASK_ALIASES.get(task['skill'], task['skill']) and binding['definition'] == task['definition'])
    delivery = copy.deepcopy(call)
    for key, value in contract['inputs'].items():
        if key.startswith('supplied_'): delivery[key] = copy.deepcopy(value)
    return {'version': 1, 'kind': 'cf-selected-call-projection-v1', 'execution_authority': 'none',
        'source_anchor': contract['anchor'], 'task': task['id'], 'binding': row['binding'],
        'original_assignment_sha256': digest(assignment), 'original_call': copy.deepcopy(call),
        'delivery_call': delivery, 'component': {'workflow': 'workflows/native.yml', 'job': row['job'], 'step': 1},
        'definition_path': 'workflows/' + row['role'], 'selection': copy.deepcopy(row['selection']),
        'model': contract['resolved_skills'][binding['skills'][0]['id']]['model']}


def _children_digest(selection, model):
    children = []
    for child in selection['children']:
        values = {'name': child['name'], 'type': 'aw-child-' + child['name'], 'prompt': child['prompt'],
            'description': child['description'], 'tools': child['tools'], 'resources': child['resources'],
            'model': model, 'effort': 'high', 'max_turns': child['max-turns'],
            'max_calls': child['max-calls'], 'background': child['background']}
        # SkillChild is a typed Go struct; its declared order is part of this
        # structural digest, unlike JSON objects supplied as workflow inputs.
        children.append(b'{' + b','.join(rc.go_json(k) + b':' + rc.go_json(v) for k,v in values.items()) + b'}')
    raw = b'[' + b','.join(children) + b']' if children else b'null'
    return rc._digest(_PLAN_DOMAIN, raw)


def controls(value, definition, output_contract, inputs, projection, provenance):
    rc._keys(value, ('status',), ('reason', 'definition_sha256', 'definition_digest', 'output_digest',
        'selected_role', 'selected_runtime', 'effective_controls', 'scoped', 'selected_skill'))
    copied = rc.strict_json(rc.go_json(value))
    effective = copied.get('effective_controls', {})
    rc._require('effort_profile' not in effective)
    rc._common_controls(copied, definition, {'output_contract': {'format': 'json', 'schema': output_contract}},
                        inputs, provenance)
    scoped = value['scoped']
    rc._require(scoped['skill_status'] == 'admitted'); rc._sha(scoped.get('skill_identity'))
    skill = value['selected_skill']
    rc._keys(skill, ('identity', 'binding_ref', 'profile', 'arguments_digest', 'children_digest', 'resources',
                    'effective_parent_tools', 'resolved_effort', 'continuation_requires_evidence'))
    rc._sha(skill['identity']); rc._sha(skill['binding_ref'])
    selection = projection['selection']; children = bool(selection['children'])
    runtime = value['selected_runtime']
    if runtime == 'codex-app-server@0.172.0':
        rc._require(not children and selection['arguments'] == '')
        profile, tools, effort, continuation = 'codex-app-server@0.172.0/local-skill-no-delegation-v1', [], '', True
    else:
        rc._require(runtime == 'claude-sdk@0.3.332')
        profile = 'claude-sdk@0.3.332/' + ('sonnet46-one-read-child-v1' if children else 'local-skill-v1')
        tools, effort, continuation = (['Read'], 'high', True) if children else ([], '', False)
    if children: permitted_tools = effective['native_tools'] == ['Read']
    elif runtime == 'claude-sdk@0.3.332': permitted_tools = all(tool == 'Read' for tool in effective['native_tools'])
    else: permitted_tools = effective['native_tools'] == []
    rc._require(skill['profile'] == profile and skill['resources'] == selection['resources'] and
        skill['effective_parent_tools'] == tools and skill['resolved_effort'] == effort and
        type(skill['continuation_requires_evidence']) is bool and skill['continuation_requires_evidence'] == continuation and
        skill['arguments_digest'] == rc._digest(_PLAN_DOMAIN, rc.go_json(selection['arguments'])) and
        skill['children_digest'] == _children_digest(selection, projection['model']) and
        effective['model'] == projection['model'] and effective['effort'] == '' and
        effective['broker_grants'] == [] and permitted_tools)


@dataclass(frozen=True, init=False)
class _SelectedRead:
    port: object
    deadline: float
    files: tuple
    mounted: tuple
    before_json: bytes
    association_json: bytes
    contract_json: bytes
    selected_json: bytes

    def __init__(self, port, deadline, files, mounted, before, association, contract, selected, *, _seal=None):
        rc._require(_seal is _VALIDATED)
        object.__setattr__(self, 'port', port)
        object.__setattr__(self, 'deadline', deadline)
        for name, value in (('files', files), ('mounted', mounted)):
            object.__setattr__(self, name, tuple((path, mode, raw) for path,(mode,raw) in sorted(value.items())))
        for name,value in (('before_json',before),('association_json',association),
                           ('contract_json',contract),('selected_json',selected)):
            object.__setattr__(self,name,rc.go_json(value))


def _read_source(port, actions_root, timeout):
    rc._require(type(port) is rc.RuntimeComponentPort)
    deadline=port._inspection_deadline(timeout,require_caller=True)
    before=rc._rpc(port._descriptor,{'operation':'get_current_run'},deadline)
    retained_source.current(before,port)
    files,mounted,association,contract,selected=retained_source.read_selected(
        port,before,deadline,_actions_root=actions_root)
    return _SelectedRead(port,deadline,files,mounted,before,association,contract,selected,_seal=_VALIDATED)


def _inspect_read(port, read, plan, task, assignment, call, original_inputs, actions_root):
    rc._require(type(read) is _SelectedRead and read.port is port and rc.time.monotonic()<read.deadline)
    deadline=read.deadline
    files={path:(mode,raw) for path,mode,raw in read.files}
    mounted={path:(mode,raw) for path,mode,raw in read.mounted}
    before,association,contract,selected=(rc.strict_json(raw) for raw in
        (read.before_json,read.association_json,read.contract_json,read.selected_json))
    owned=rc.strict_json(rc.go_json({'plan':plan,'task':task,'assignment':assignment,'call':call,'inputs':original_inputs}))
    projection=project(contract,selected,owned['plan'],owned['task'],owned['assignment'],owned['call'],owned['inputs'])
    component={**projection['component'],'workflow':association['package_prefix']+projection['component']['workflow']}
    inputs=projection['delivery_call']
    rc._require(not rc._credential_material(inputs) and rc.time.monotonic()<deadline)
    evidence=rc._rpc(port._descriptor,{'operation':'inspect_selected_component_controls_v1',
        'component':{**component,'inputs_classification':'nonsecret','inputs':inputs}},deadline)
    rc._keys(evidence,('version','kind','execution_authority','task_payload','current_run','coordinate',
                      'component_file_sha256','inputs_digest','controls'))
    rc._require(type(evidence['version']) is int and evidence['version']==1 and evidence['kind']==_DOMAIN and
        evidence['execution_authority']=='none' and evidence['task_payload']=='not_validated' and
        rc.go_json(evidence['current_run'])==rc.go_json(before) and
        evidence['coordinate']==component['workflow']+'/jobs/'+component['job']+'/steps/1' and
        evidence['component_file_sha256']==hashlib.sha256(files['workflows/native.yml'][1]).hexdigest() and
        evidence['inputs_digest']==rc._digest(_DOMAIN.encode()+b'\0',rc.go_json(inputs)))
    native=rc.strict_json(files['workflows/native.yml'][1])
    controls(evidence['controls'],files[projection['definition_path']][1],native['schemas']['task-report'],
             inputs,projection,before['provenance'])
    after=rc._rpc(port._descriptor,{'operation':'get_current_run'},deadline)
    retained_source.current(after,port)
    rc._require(rc.go_json(after)==rc.go_json(before) and rc.time.monotonic()<deadline and
                native_controls._files(actions_root)==mounted and rc.time.monotonic()<deadline)
    return SelectedInitialEvidence(projection,association,evidence,_seal=_VALIDATED)


def inspect_retained(port, plan, task, assignment, call, *, original_inputs,
                     _actions_root=Path('/actions'), _timeout=2.0):
    try:
        read=_read_source(port,_actions_root,_timeout)
        return _inspect_read(port,read,plan,task,assignment,call,original_inputs,_actions_root)
    except (OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('selected runtime component evidence unavailable') from None


def _current_controls(value, definition, output_contract, inputs, projection, provenance):
    rc._keys(value, ('status',), ('reason', 'definition_sha256', 'definition_digest', 'output_digest',
        'selected_role', 'selected_runtime', 'effective_controls', 'scoped', 'selected_skill'))
    copied = rc.strict_json(rc.go_json(value))
    effective = copied.get('effective_controls', {})
    rc._require('effort_profile' not in effective)
    rc._common_controls(copied, definition, {'output_contract': {'format': 'json', 'schema': output_contract}},
                        inputs, provenance)
    scoped = value['scoped']
    rc._require(scoped['skill_status'] == 'admitted'); rc._sha(scoped.get('skill_identity'))
    skill = value['selected_skill']
    rc._keys(skill, ('identity', 'binding_ref', 'profile', 'arguments_digest', 'children_digest', 'resources',
                    'effective_parent_tools', 'resolved_effort', 'continuation_requires_evidence'))
    rc._sha(skill['identity']); rc._sha(skill['binding_ref'])
    selection = projection['selection']; children = bool(selection['children'])
    runtime = value['selected_runtime']
    if runtime == 'codex-app-server@0.173.0':
        rc._require(not children and selection['arguments'] == '')
        profile, tools, effort, continuation = 'codex-app-server@0.173.0/local-skill-no-delegation-v1', [], '', True
    else:
        rc._require(runtime == 'claude-sdk@0.3.334')
        profile = 'claude-sdk@0.3.334/' + ('sonnet46-one-read-child-v1' if children else 'local-skill-v1')
        tools, effort, continuation = (['Read'], 'high', True) if children else ([], '', False)
    if children: permitted_tools = effective['native_tools'] == ['Read']
    elif runtime == 'claude-sdk@0.3.334': permitted_tools = all(tool == 'Read' for tool in effective['native_tools'])
    else: permitted_tools = effective['native_tools'] == []
    rc._require(skill['profile'] == profile and skill['resources'] == selection['resources'] and
        skill['effective_parent_tools'] == tools and skill['resolved_effort'] == effort and
        type(skill['continuation_requires_evidence']) is bool and skill['continuation_requires_evidence'] == continuation and
        skill['arguments_digest'] == rc._digest(_PLAN_DOMAIN, rc.go_json(selection['arguments'])) and
        skill['children_digest'] == _children_digest(selection, projection['model']) and
        effective['model'] == projection['model'] and effective['effort'] == '' and
        effective['broker_grants'] == [] and permitted_tools)


def inspect_mounted(port, context, plan, task, assignment, call, inputs):
    from .selected_mounted_inputs import SelectedMountedInputContext
    rc._require(type(context) is SelectedMountedInputContext)
    return _inspect_mounted(port, context, plan, task, assignment, call, inputs)


def inspect_current_mounted(port, context, plan, task, assignment, call, inputs):
    from .selected_current_mounted_inputs import CurrentSelectedMountedInputContext
    rc._require(type(context) is CurrentSelectedMountedInputContext)
    return _inspect_mounted(port, context, plan, task, assignment, call, inputs)


def _inspect_mounted(port, context, plan, task, assignment, call, inputs):
    """Current strict controls at the existing mounted-v2 context end only."""
    from . import selected_mounted_inputs as source
    source._family(context)
    from . import selected_current_action
    current_read = (source._family(context) is source._CURRENT and
                    type(port) is selected_current_action.ClaimReadPort)
    if current_read:
        selected_current_action.current_claim_port(port)
    rc._require(context.port is port and
                (current_read or type(port) is rc.RuntimeComponentPort and port._phase == "execute" and
                port._operation == "claim") and port._caller_end_ns == context.caller_end_ns and
                rc.time.monotonic() < context.deadline)
    files = {p: (m, b) for p, m, b in context.files}
    contract, selected = selected_source.validate(files)
    association = rc.strict_json(context.association_json); before = association["current_run"]
    projection = project(contract, selected, plan, task, assignment, call, inputs)
    component = {**projection["component"], "workflow": association["package_prefix"] +
                 projection["component"]["workflow"]}
    delivery = projection["delivery_call"]
    rc._require(not rc._credential_material(delivery))
    evidence = rc._rpc(port._descriptor, {"operation": "inspect_selected_component_controls_v1",
        "component": {**component, "inputs_classification": "nonsecret", "inputs": delivery}}, context.deadline)
    rc._keys(evidence, ("version", "kind", "execution_authority", "task_payload", "current_run",
        "coordinate", "component_file_sha256", "inputs_digest", "controls"))
    rc._require(type(evidence["version"]) is int and evidence["version"] == 1 and
        evidence["kind"] == _DOMAIN and evidence["execution_authority"] == "none" and
        evidence["task_payload"] == "not_validated" and
        rc.go_json(evidence["current_run"]) == rc.go_json(before) and
        evidence["coordinate"] == component["workflow"] + "/jobs/" + component["job"] + "/steps/1" and
        evidence["component_file_sha256"] == hashlib.sha256(files["workflows/native.yml"][1]).hexdigest() and
        evidence["inputs_digest"] == rc._digest(_DOMAIN.encode() + b"\0", rc.go_json(delivery)))
    native = rc.strict_json(files["workflows/native.yml"][1])
    if source._family(context) is source._CURRENT:
        _current_tuple(context, evidence['controls'])
    _current_controls(evidence["controls"], files[projection["definition_path"]][1],
        native["schemas"]["task-report"], delivery, projection, before["provenance"])
    context.finish()
    return SelectedInitialEvidence(projection, association, evidence, _seal=_VALIDATED)


def _current_tuple(context, controls):
    original = context.original_inputs()
    prepared = original['prepared']; providers = prepared['runtime']['providers']
    rc._require(type(providers) is dict and len(providers) == 1)
    role, provider = next(iter(providers.items()))
    structural = original['source_proposal']['structural']['component_report']
    profiles = prepared['profiles']
    rc._require(set(profiles) == {role} and type(profiles[role]) is list and len(profiles[role]) == 1)
    runtime = {'codex-app-server': 'codex-app-server@0.173.0', 'claude-sdk': 'claude-sdk@0.3.334'}.get(provider)
    rc._require(runtime is not None and structural['selected_role'] == role == controls['selected_role'] and
        structural['selected_runtime'] == runtime == controls['selected_runtime'] and
        controls['selected_skill']['profile'] == profiles[role][0])
