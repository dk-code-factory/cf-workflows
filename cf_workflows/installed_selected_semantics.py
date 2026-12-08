"""Internal selected-skill structural proof to fixed semantic subsidiaries.

Component evidence is opaque engine-owned structural evidence, never target
execution authority or a provider-wide skill/profile capability. Public
factories deliberately do not select this transport.
"""
import copy
from contextlib import closing
import hashlib
import json
from pathlib import Path

from . import admission, component_controls, derived_package, dk_pr_fix, scoped_admission, semantic, skills, validator_binding, installed_selected_state as selected_state
from .installed_semantics import SemanticTransport
from .validator_binding import BindingError

VALIDATOR_ROLE = 'configuration-validator'
COMPONENT_DOMAIN = 'dispatcher-component-controls-v1'


def _require(condition, code):
    if not condition:
        raise BindingError(code)


def _fields(value, required, optional=()):
    _require(isinstance(value, dict) and set(required) <= set(value) and
             not set(value) - set(required) - set(optional), 'selected component schema differs')
    return value


def _sha(value):
    _require(isinstance(value, str) and admission.SHA256.fullmatch(value), 'selected component identity invalid')


def _empty(value, key):
    return key not in value or (type(value[key]) is str and value[key] == '')


def _selected_projection_start(self, admitted, *, entry):
    prepared, target, structural = self._selected_prepared, self._selected_target, self._selected_structural
    _require(prepared is not None and target is not None and structural is not None and
             self._selected_proof is not None and entry == 'workflows/main.yml',
             'selected projection has no current original preparation')
    _require(admitted.get('preflight') == 'admitted' and admitted.get('structural') == 'accepted' and
             admitted.get('semantic') == 'accepted' and 'error' not in admitted and
             admitted.get('proposal') == self._selected_proposal and
             all(admitted.get(key) == structural[key] for key in
                 ('snapshot', 'snapshot_digest', 'admission_input')),
             'selected projection requires its exact semantically accepted proposal')
    expected = structural['admission']
    return prepared, target, structural, expected


def _selected_projection_finish(self, admitted, *, inputs, prepared, target, structural, expected, expected_request):
    observed = admitted['admission']
    _require(set(observed) == set(expected) and observed['semantic'] == 'accepted' and
             all(observed[key] == expected[key] for key in expected if key not in ('semantic', 'evidence_refs')) and
             observed['evidence_refs'][:len(expected['evidence_refs'])] == expected['evidence_refs'] and
             len(observed['evidence_refs']) > len(expected['evidence_refs']) and
             all(isinstance(ref, str) and ref.startswith('native:') and len(ref) > len('native:')
                 for ref in observed['evidence_refs'][len(expected['evidence_refs']):]) and
             admitted['assessment']['request_id'] == expected_request and
             admitted['assessment']['evidence_id'] == semantic.evidence_id(structural),
             'selected projection lacks its original semantic evidence')
    assessment = _fields(admitted['assessment'], ('request_id', 'evidence_id', 'validator',
        'summary', 'conflicts', 'uncertainties', 'resolved'))
    semantic.check_verdict({'verdict': 'accepted', **{key: assessment[key] for key in
        ('summary', 'conflicts', 'uncertainties', 'resolved')}}, set(semantic.locations(structural)),
        {answer['answer_id'] for answer in admitted['clarifications']})
    reuse = _fields(admitted['reuse'], ('reused', 'subjects', 'invalidated'))
    references = expected['evidence_refs'] + sorted({'native:' + reference for reference in reuse['reused'].values()})
    if assessment['validator'] is not None:
        validator = semantic.check_validator(assessment['validator'], 'selected.validator')
        _require(validator['agent'] == semantic.validator_agent(structural)[0] and
                 validator['claim'] == 'cfg-assess-' + semantic.evidence_id(structural)[4:36],
                 'selected projection validator differs from its exact assignment')
        references.append('native:' + validator['result_ref'])
    else:
        _require(bool(reuse['reused']) and reuse['subjects'] == [],
                 'selected projection has no original validator or reused acceptance')
    _require(observed['evidence_refs'] == references, 'selected projection semantic references differ')
    record = prepared['prepared']
    selected_role = next(iter(record['runtime']['providers']))
    _require(admission.preparation_digest(record) == prepared['prepared_digest'] ==
             target['manifest']['prepared_digest'] == self._selected_proof['prepared_digest'] and
             self._selected_proof['manifest_key'] == target['manifest']['key'] and
             self._selected_proof['manifest_sha256'] == admission.digest(target['manifest']) and
             self._selected_proof['component'] == target['component'] and
             structural['snapshot']['capabilities']['bindings'][selected_role]['scoped_evidence'] ==
                 self._selected_proof and
             skills.session_plan(admitted) == skills.prepared_session_plan(record) and
             dk_pr_fix.workflow_projection(admitted['snapshot']) == dk_pr_fix.prepared_projection(record) and
             inputs == dk_pr_fix.prepared_projection(record)['inputs'],
             'selected projection differs from its original task or inputs')
    self.check_enclosing_scope()
    config = admission.read_file(self.roots['repository'], 'agents.yml', 'engine_configuration')
    _require((config == self._selected_config or self._selected_record is not None and
             hashlib.sha256(config).hexdigest()==self._selected_record['structural']['config_sha256']) and
             self.engine.package_identity(root=str(self.install)) == target['manifest']['source_package_identity'],
             'selected projection source or configuration changed')
    root = Path(target['root'])
    _require(root == self.retained_root / 'selected-targets' / target['manifest']['key'],
             'selected projection names another retained target')
    identity = derived_package._selected_read(root.with_suffix('.json'), root,
        target['manifest'], target['inputs'], self)
    self._bind_selected_preparation(self._selected_proof['evidence'], target, config, selected_role, prepared['prepared'])
    _require(identity == target['identity'] and
             admission.read_file(self.roots['repository'], 'agents.yml', 'engine_configuration') == config and
             self.engine.package_identity(root=str(self.install)) == target['manifest']['source_package_identity'],
             'selected projection capture changed')
    return copy.deepcopy({'kind': 'installed_selected_skill_projection', 'root': target['root'],
        'manifest': target['manifest'], 'inputs': target['inputs'], 'identity': identity})


def _selected_revised_projection(transport, admitted, association, *, inputs, entry):
    """One already authenticated Q2 observation; no request override or cache."""
    from .selected_semantic_revised import _consume_projection_association
    prepared, target, structural, expected = _selected_projection_start(transport, admitted, entry=entry)
    request = _consume_projection_association(transport, admitted, association)
    return _selected_projection_finish(transport, admitted, inputs=inputs, prepared=prepared, target=target,
        structural=structural, expected=expected, expected_request=request)


def selected_binding(report, *, target, config, selected_role, _config_sha256=None, _definition_sha256=None,
                     _prepared=None):
    """Check a trusted port response against independently retained source/intent.

    Full receipt identity binds the outer intent in the engine; the repeat query
    requires that identity. Opaque closure/definition/output/skill digests remain
    engine attestations, not a reconstructed profile or payload validation.
    """
    _fields(report, component_controls.FIELDS, ('reason',))
    _require(type(report['version']) is int and report['version'] == 1 and
             report['kind'] == COMPONENT_DOMAIN and report['status'] == 'controls_admitted' and
             report['execution_authority'] == 'none' and report['task_payload'] == 'not_validated' and
             _empty(report, 'reason'), 'selected component is not admitted structural evidence')
    component, manifest = target['component'], target['manifest']
    scope = component['intent']['scope']
    provenance = {'version': scope['version'], 'request_id': scope['request_id'],
        'request_digest': scope['request_digest'],
        'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
        'source_digest': scope['original_digest'], 'host_digest': scope['host_digest'], 'skill': scope['skill']}
    # DispatchScope.Provenance is a Go struct: its declared field order (not
    # sorted map order) is part of this digest's exact wire representation.
    raw = json.dumps(provenance, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    for char, escaped in (('&', '\\u0026'), ('<', '\\u003c'), ('>', '\\u003e'),
                          ('\u2028', '\\u2028'), ('\u2029', '\\u2029')):
        raw = raw.replace(char, escaped)
    caller_digest = hashlib.sha256(COMPONENT_DOMAIN.encode() + b'\0' + raw.encode()).hexdigest()
    expected = {'caller_digest': caller_digest,
        'original_package_digest': scope['original_digest'],
        'derived_package_digest': component['intent']['derived_digest'],
        'host_digest': scope['host_digest'], 'request_digest': scope['request_digest'],
        'workspace_digest': provenance['workspace_digest'], 'component': 'workflows/native.yml',
        'coordinate': 'workflows/native.yml/jobs/' + component['job'] + '/steps/1',
        'config_sha256': hashlib.sha256(config).hexdigest() if _config_sha256 is None else _config_sha256,
        'inputs_digest': component_controls.digest(component['inputs'], COMPONENT_DOMAIN),
        **{key: component[key] for key in ('original_component_file_sha256', 'derived_component_file_sha256')}}
    actual = _fields(report['provenance'], (*expected, 'original_closure_digest', 'derived_closure_digest',
                                          'catalog_digest', 'sources_digest'))
    _require(all(actual[key] == value for key, value in expected.items()), 'selected component provenance differs')
    for key, value in actual.items():
        if key not in ('component', 'coordinate'):
            _sha(value)
    for key in ('identity', 'definition_sha256', 'definition_digest', 'output_digest'):
        _sha(report[key])
    [selected] = manifest['bindings'].values()
    definition_sha256=_definition_sha256
    if definition_sha256 is None:
        definition_sha256=hashlib.sha256(admission.read_file(Path(target['root']),selected['role'],'selected_definition')).hexdigest()
    # Historical callers without a prepared record remain Codex-only. Claude
    # routing comes exclusively from the independently restored original plan.
    runtime, child = 'codex-app-server@0.172.0', False
    if _prepared is not None:
        record, _, skill = derived_package._selected_plan(_prepared)
        _require(set(record['runtime']['providers']) == {selected_role}, 'selected original role differs')
        if record['runtime']['providers'][selected_role] == admission.CLAUDE_PROVIDER:
            runtime, child = 'claude-sdk@0.3.332', bool(skill['children'])
    _require(report['definition_sha256'] == definition_sha256 and
             report['selected_role'] == selected_role and
             report['selected_runtime'] == runtime, 'selected component runtime or definition differs')
    controls = _fields(report['effective_controls'], scoped_admission.CONTROL_FIELDS, ('effort_profile',))
    tools = controls['native_tools']
    permitted_tools = tools == [] if runtime == 'codex-app-server@0.172.0' else (
        tools == ['Read'] if child else tools in ([], ['Read']))
    _require(controls['model'] == selected['model'] and controls['effort'] == '' and _empty(controls, 'effort_profile') and
             permitted_tools and controls['broker_grants'] == [] and controls['formatting_tool'] is True and
             type(controls['turns']) is int and controls['turns'] == component['inputs']['turns'] and
             type(controls['turn_ceiling']) is int and 0 < controls['turns'] <= controls['turn_ceiling'],
             'selected component controls differ')
    scoped = _fields(report['scoped'], ('version', 'status', 'identity', 'runtime_identity', 'workspace_identity',
                                      'skill_status', 'skill_identity'), ('reason',))
    _require(type(scoped['version']) is int and scoped['version'] == 1 and scoped['status'] == 'admitted' and
             _empty(scoped, 'reason') and scoped['skill_status'] == 'admitted', 'selected skill is not admitted')
    for key in ('identity', 'runtime_identity', 'workspace_identity', 'skill_identity'):
        _sha(scoped[key])
    domain = 'native-occurrence-reuse-v1'
    _require(scoped['workspace_identity'] == component_controls.digest(scope['workspace'], domain) and
             scoped['identity'] == component_controls.digest([scoped['runtime_identity'], scoped['workspace_identity'],
                 'admitted', scoped['skill_identity']], domain), 'selected skill reuse identity differs')
    return copy.deepcopy(report)


def current_selected_binding(report, *, target, config, selected_role, _config_sha256=None, _definition_sha256=None,
                     _prepared=None):
    """Check a trusted port response against independently retained source/intent.

    Full receipt identity binds the outer intent in the engine; the repeat query
    requires that identity. Opaque closure/definition/output/skill digests remain
    engine attestations, not a reconstructed profile or payload validation.
    """
    _fields(report, component_controls.FIELDS, ('reason',))
    _require(type(report['version']) is int and report['version'] == 1 and
             report['kind'] == COMPONENT_DOMAIN and report['status'] == 'controls_admitted' and
             report['execution_authority'] == 'none' and report['task_payload'] == 'not_validated' and
             _empty(report, 'reason'), 'selected component is not admitted structural evidence')
    component, manifest = target['component'], target['manifest']
    scope = component['intent']['scope']
    provenance = {'version': scope['version'], 'request_id': scope['request_id'],
        'request_digest': scope['request_digest'],
        'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
        'source_digest': scope['original_digest'], 'host_digest': scope['host_digest'], 'skill': scope['skill']}
    # DispatchScope.Provenance is a Go struct: its declared field order (not
    # sorted map order) is part of this digest's exact wire representation.
    raw = json.dumps(provenance, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    for char, escaped in (('&', '\\u0026'), ('<', '\\u003c'), ('>', '\\u003e'),
                          ('\u2028', '\\u2028'), ('\u2029', '\\u2029')):
        raw = raw.replace(char, escaped)
    caller_digest = hashlib.sha256(COMPONENT_DOMAIN.encode() + b'\0' + raw.encode()).hexdigest()
    expected = {'caller_digest': caller_digest,
        'original_package_digest': scope['original_digest'],
        'derived_package_digest': component['intent']['derived_digest'],
        'host_digest': scope['host_digest'], 'request_digest': scope['request_digest'],
        'workspace_digest': provenance['workspace_digest'], 'component': 'workflows/native.yml',
        'coordinate': 'workflows/native.yml/jobs/' + component['job'] + '/steps/1',
        'config_sha256': hashlib.sha256(config).hexdigest() if _config_sha256 is None else _config_sha256,
        'inputs_digest': component_controls.digest(component['inputs'], COMPONENT_DOMAIN),
        **{key: component[key] for key in ('original_component_file_sha256', 'derived_component_file_sha256')}}
    actual = _fields(report['provenance'], (*expected, 'original_closure_digest', 'derived_closure_digest',
                                          'catalog_digest', 'sources_digest'))
    _require(all(actual[key] == value for key, value in expected.items()), 'selected component provenance differs')
    for key, value in actual.items():
        if key not in ('component', 'coordinate'):
            _sha(value)
    for key in ('identity', 'definition_sha256', 'definition_digest', 'output_digest'):
        _sha(report[key])
    [selected] = manifest['bindings'].values()
    definition_sha256=_definition_sha256
    if definition_sha256 is None:
        definition_sha256=hashlib.sha256(admission.read_file(Path(target['root']),selected['role'],'selected_definition')).hexdigest()
    # Current routing comes only from the independently captured current compiler.
    _require(_prepared is not None, 'current selected binding requires its original preparation')
    runtime, child = 'codex-app-server@0.173.0', False
    if _prepared is not None:
        record, _, skill = derived_package._current_selected_plan(_prepared)
        _require(set(record['runtime']['providers']) == {selected_role}, 'selected original role differs')
        if record['runtime']['providers'][selected_role] == admission.CLAUDE_PROVIDER:
            runtime, child = 'claude-sdk@0.3.334', bool(skill['children'])
    _require(report['definition_sha256'] == definition_sha256 and
             report['selected_role'] == selected_role and
             report['selected_runtime'] == runtime, 'selected component runtime or definition differs')
    controls = _fields(report['effective_controls'], scoped_admission.CONTROL_FIELDS, ('effort_profile',))
    tools = controls['native_tools']
    permitted_tools = tools == [] if runtime == 'codex-app-server@0.173.0' else (
        tools == ['Read'] if child else tools in ([], ['Read']))
    _require(controls['model'] == selected['model'] and controls['effort'] == '' and _empty(controls, 'effort_profile') and
             permitted_tools and controls['broker_grants'] == [] and controls['formatting_tool'] is True and
             type(controls['turns']) is int and controls['turns'] == component['inputs']['turns'] and
             type(controls['turn_ceiling']) is int and 0 < controls['turns'] <= controls['turn_ceiling'],
             'selected component controls differ')
    scoped = _fields(report['scoped'], ('version', 'status', 'identity', 'runtime_identity', 'workspace_identity',
                                      'skill_status', 'skill_identity'), ('reason',))
    _require(type(scoped['version']) is int and scoped['version'] == 1 and scoped['status'] == 'admitted' and
             _empty(scoped, 'reason') and scoped['skill_status'] == 'admitted', 'selected skill is not admitted')
    for key in ('identity', 'runtime_identity', 'workspace_identity', 'skill_identity'):
        _sha(scoped[key])
    domain = 'native-occurrence-reuse-v1'
    _require(scoped['workspace_identity'] == component_controls.digest(scope['workspace'], domain) and
             scoped['identity'] == component_controls.digest([scoped['runtime_identity'], scoped['workspace_identity'],
                 'admitted', scoped['skill_identity']], domain), 'selected skill reuse identity differs')
    return copy.deepcopy(report)


class SelectedSemanticTransport(SemanticTransport):
    """No public ingress and no target start; reuse the original semantic journal."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._selected_proof = None
        self._selected_config = None
        self._selected_prepared = self._selected_target = self._selected_structural = None
        self._selected_proposal = None
        self._selected_record = None
        self._selected_refs = {}
        self._selected_gates = []
        self._selected_pending_semantic = None

    def _selected_slots(self):
        self.check_enclosing_scope()
        path = self.retained_root / 'semantic/sessions.sqlite3'
        if not path.exists():
            return []
        import sqlite3
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as database:
            self._validate_index_schema(database)
            self._check_index_scope(database)
            rows = database.execute('SELECT sequence, correlation, content FROM session_slots ORDER BY sequence').fetchall()
        slots = []
        for number, (sequence, correlation, content) in enumerate(rows):
            slot = admission.load_json(content)
            _fields(slot, ('application_request','session','attempted','run_id'))
            _require(sequence == number and correlation == slot['session']['correlation_key'] and
                type(slot['attempted']) is bool and
                (slot['run_id'] is None or (slot['attempted'] and isinstance(slot['run_id'],str))) and
                ('expected_identity' in slot['session']) == slot['attempted'], 'selected original slot differs')
            slots.append(slot)
        return slots

    def _retained_session(self,inputs,correlation,purpose):
        value,scope,identity=selected_state.session(self.retained_root,self.context['scope'],inputs,correlation,purpose)
        self._packages[value['result_workflow']] = (value['intent']['derived_root'],identity)
        return value,scope

    def _checked_pure(self,session,report):
        return selected_state.pure_binding(self.retained_root,self.context['scope'],self._selected_target,
            self._selected_record['structural']['config_sha256'],session,report)

    def _restore_selected(self, key):
        value,record,target,bundle,refs = selected_state.load(self.retained_root,key,self.context['scope'],
                                                             selected_state.raw_inputs(self.context))
        proof,bindings,result=selected_state.structure(self.retained_root,value,record,target,bundle)
        return self._install_selected_preparation(value,record,target,refs,proof,bindings,result)

    def _install_selected_preparation(self,value,record,target,refs,proof,bindings,result):
        prepared={'preflight':'prepared','structural':'pending','semantic':None,
                  'prepared':record,'prepared_digest':value['prepared_digest']}
        self._selected_proof=proof
        self._selected_prepared,self._selected_target=prepared,target
        self._selected_record,self._selected_refs=value,refs
        self._validator_binding,self._question_binding=bindings['validator'],bindings['question']
        for purpose in ('validation','clarification'):
            self._retained_session({},'retained-package',purpose)
        _require(set(value['readables'])==set(semantic.readable(result)),'selected readable keys differ')
        for name,sha in semantic.readable(result).items():self._selected_readable(name,sha)
        self._selected_structural,self._selected_proposal=copy.deepcopy(result),copy.deepcopy(value['proposal'])
        self._providers={VALIDATOR_ROLE:admission.CLAUDE_PROVIDER}
        return result

    def _selected_capabilities(self, record, target):
        selected_role=next(iter(record['runtime']['providers']))
        return {'engine':target['identity']['engine_version'],'engine_required':[],'required':[],
            'bindings':{selected_role:{'provider':record['runtime']['providers'][selected_role],'scoped_evidence':self._selected_proof},
                VALIDATOR_ROLE:{'provider':admission.CLAUDE_PROVIDER,'scoped_evidence':{
                    'validator':self.capability(self._validator_binding),'question':self._question_binding}}},
            'purposes':{'validation':VALIDATOR_ROLE,'clarification':VALIDATOR_ROLE}}

    def _selected_readable(self,key,expected):
        return selected_state.readable(self.retained_root,self._selected_record,self._selected_target,
                                       self._selected_refs,key,expected)

    def _receipt(self, slot):
        correlation=slot['session']['correlation_key'];matches=[]
        for path in sorted((self.retained_root/'selected-semantic').glob('*.json')):
            value=selected_state.read(self.retained_root,path.relative_to(self.retained_root).as_posix())
            if value.get('correlation_key')==correlation:matches.append(value)
        _require(len(matches)==1,'attempted selected session lacks its unique original input receipt')
        value=selected_state.semantic_record(self.retained_root,matches[0]['proposal_key'],correlation)
        _require(value['application_request']==slot['application_request'] and
            value['session']=={key:item for key,item in slot['session'].items() if key!='expected_identity'},
            'selected semantic receipt and original slot differ')
        self._restore_selected(value['proposal_key'])
        revision=self._selected_record['revision']
        if revision is not None:
            current=value['proposal_key'];proposal=copy.deepcopy(self._selected_record['proposal'])
            gates=[gate for gate in self._selected_gates if gate['status']=='answered' and
                gate['gate_id']==revision['gate_id'] and gate['evidence_id']==revision['evidence_id'] and
                gate['answer']['answer_id']==revision['answer_id'] and
                admission.digest(gate['answer']['value'])==revision['answer_digest']]
            _require(len(gates)==1,'original revision lacks actual original answered gate')
            previous=self._restore_selected(revision['previous'])
            _require(semantic.reconcile(self._selected_record['proposal'],previous,gates[0])==proposal,
                     'original revision differs from canonical reconciliation')
            self._restore_selected(current)
        binding=self._checked_pure(value['session'],value['pure_report'])
        _require(binding==value['binding'] and value['inputs_digest']==
            component_controls.digest(value['session']['intent']['inputs'],'dispatcher-pure-v1'),
            'selected original request binding differs')
        return value

    def _selected_originals(self,arguments=None):
        self._selected_gates=[]
        self._selected_pending_semantic=None
        slots=self._selected_slots()
        attempted=[slot for slot in slots if slot['attempted']]
        if not attempted:return None
        for slot in attempted:
            receipt=self._receipt(slot);session=receipt['session'];purpose=session['purpose']
            if arguments is not None:
                original=self._selected_record['preparation_inputs']
                _require(all(arguments[name]==original[name] for name in ('request','deployment')) and
                    arguments.get('defaults')==original['defaults'],'selected original fixed arguments differ')
                roots=arguments['roots']
                if 'repository' not in roots:
                    roots={**roots,'repository':arguments['repository'],dk_pr_fix.INSTALL_ROOT:arguments['install']}
                _require({name:str(Path(value)) for name,value in roots.items()}==original['roots'],
                         'selected original roots differ')
                if 'roles' in arguments:_require(arguments['roles']==original['roles'],'selected original roles differ')
            if purpose=='validation':
                task=session['intent']['inputs']['input']['assignment']
                self._check_original_task(task,session['intent']['inputs'])
                configured,run=self._send(session,receipt['pure_report'],slot['application_request'])
                result=self._validator_result(task,configured,receipt['pure_report'],run)
                _,_,verdict=semantic.check_session(result,task,{answer['answer_id'] for answer in task['clarifications']})
                self._selected_pending_semantic=verdict['verdict']
            else:
                mapped,_=self._read_slot(slot)
                for gate in mapped:
                    if gate['status']=='waiting':
                        raise semantic.SessionPending('waiting',{'phase':'question','gates':mapped})
                    answer=gate['answer']
                    self._answered_gates[(gate['gate_id'],answer['answer_id'])]={'gate_id':gate['gate_id'],
                        'evidence_id':gate['evidence_id'],'answer_id':answer['answer_id'],'value':answer['value']}
                self._selected_gates.extend(mapped)
        return self._selected_record

    def _pending_original(self,failure):
        result=semantic.pending(self._selected_structural,failure)
        if failure.evidence.get('phase')=='question' and self._selected_pending_semantic=='needs_clarification':
            result['semantic']='needs_clarification'
        return result

    def _check_original_task(self,task,inputs):
        admitted=self._selected_structural
        expected=semantic.assignment(admitted,admitted['admission']['request_id'],task['clarifications'],
            {'subjects':[],'reused':[]})
        for name in expected:
            if name not in ('subjects','accepted'):
                _require(task[name]==expected[name],'selected canonical original assignment differs')
        _require(set(task)==set(expected) and isinstance(task['subjects'],list) and
            len(task['subjects'])==len(set(task['subjects'])) and set(task['subjects'])<=set(task['paths']) and
            isinstance(task['accepted'],dict) and set(task['accepted'])<=set(task['paths']) and
            not set(task['subjects'])&set(task['accepted']) and all(isinstance(value,str) and value.startswith('native:')
                for value in task['accepted'].values()),'selected subjects or accepted references differ')
        for answer in task['clarifications']:
            authorized=self._answered_gates.get((answer['gate_id'],answer['answer_id']))
            _require(authorized is not None and all(answer[name]==authorized[name] for name in
                ('gate_id','evidence_id','answer_id','value')),'original clarification lacks checked gate')
        _require(validator_binding.validate_inputs(task,self.roots,_reader=self._selected_readable)==inputs,
                 'selected exact original validator inputs differ')

    def _selected_semantic_request(self,purpose,correlation,application_request,request):
        slots=[slot for slot in self._selected_slots() if slot['session']['correlation_key']==correlation]
        if not slots or not slots[0]['attempted']:return None
        receipt=self._receipt(slots[0]);session=receipt['session']
        _require(session['purpose']==purpose and receipt['application_request']==application_request,
                 'selected original purpose differs')
        if purpose=='validation':
            self._check_original_task(request,session['intent']['inputs'])
        else:
            _require(session['intent']['inputs']=={'prompt':request['prompt'],'evidence_id':request['evidence_id'],
                'payload':{'request_id':request['request_id'],'assessment':request['payload']}},
                'selected original question differs')
        return session,receipt['pure_report'],receipt['binding']

    def _selected_before_send(self,session,report,binding,application_request):
        self.check_enclosing_scope()
        _require(self._selected_record is not None,'selected send lacks complete original capture')
        self._restore_selected(self._selected_record['key'])
        _require(self._checked_pure(session,report)==binding,'new selected request binding differs')
        if session['purpose']=='validation':
            self._check_original_task(session['intent']['inputs']['input']['assignment'],session['intent']['inputs'])
        self.verify_installation()
        config=admission.read_file(self.roots['repository'],'agents.yml','engine_configuration')
        _require(hashlib.sha256(config).hexdigest()==self._selected_record['structural']['config_sha256'] and
            self.engine.package_identity(root=str(self.install))==self._selected_target['manifest']['source_package_identity'],
            'new selected action has changed current controls')
        key=self._selected_record['key']
        value={'schema_version':1,'kind':'installed_selected_semantic_input','proposal_key':key,
            'correlation_key':session['correlation_key'],'application_request':application_request,
            'session':{**copy.deepcopy(session),'expected_pure_identity':report['identity']},
            'pure_report':copy.deepcopy(report),'binding':copy.deepcopy(binding),
            'inputs_digest':component_controls.digest(session['intent']['inputs'],'dispatcher-pure-v1')}
        name=admission.digest({'proposal_key':key,'correlation_key':session['correlation_key']})
        selected_state.publish(self.retained_root,'selected-semantic/'+name+'.json',value)

    def _selected_original_preflight(self,**arguments):
        try:
            if not any(slot['attempted'] for slot in self._selected_slots()):return None
            _require(arguments['entry']=='workflows/main.yml' and arguments['mode']=='fix' and
                arguments['workflow']==dk_pr_fix.WORKFLOW and arguments['defaults'] is None and
                str(Path(arguments['install']))==self.context['scope']['original_root'] and
                str(Path(arguments['repository']))==self.context['scope']['workspace'],
                'selected original preflight route differs')
            raw=selected_state.raw_inputs(self.context)
            _require(all(arguments[name]==raw[name] for name in ('request','configuration','invocation','deployment')),
                     'selected original raw preflight differs')
            self._selected_canonical_key=None
            original=self._selected_originals({**arguments,'roots':dict(arguments['roots'] or {})})
            return {'kind':'installed_selected_original_preflight',
                'closure_digest':self._selected_target['manifest']['source_closure_digest'],
                'roles':copy.deepcopy(original['preparation_inputs']['roles']),'proposal_key':original['key']}
        except semantic.SessionPending as failure:
            return self._pending_original(failure)
        except (admission.AdmissionError,BindingError,KeyError,TypeError,ValueError,OSError,RuntimeError):
            return {'preflight':'blocked','structural':'pending','semantic':None,
                'error':{'path':'selected.original','message':'original selected preparation unavailable; restore retained state'}}

    def _selected_specialization(self, admitted, *, inputs, entry):
        """Project only the current canonical post-semantic result onto its retained target.

        Called by the original preflight after semantic.admit, never by public
        ingress. No acceptance, capture, engine admission or target start occurs.
        """
        prepared, target, structural, expected = _selected_projection_start(self, admitted, entry=entry)
        expected_request = expected['request_id']
        from .selected_claim_inputs import SelectedClaimTransport
        if type(self) is SelectedClaimTransport and self._selected_supplement is not None:
            from .selected_semantic_revised import projection_request
            expected_request = projection_request(self)
        return _selected_projection_finish(self, admitted, inputs=inputs, prepared=prepared, target=target,
            structural=structural, expected=expected, expected_request=expected_request)

    def native_session(self, task):
        raise BindingError('selected target execution requires its separate reservation and admission')

    def _semantic_session(self, inputs, correlation, purpose):
        _require(purpose in ('validation', 'clarification'), 'unsupported selected semantic purpose')
        session, scope = super()._semantic_session(inputs, correlation, purpose)
        session['native_role'] = VALIDATOR_ROLE
        return session, scope

    def _inspect_semantic(self, session, scope):
        _require(self._selected_proof is not None and session.get('native_role') == VALIDATOR_ROLE,
                 'selected semantic role lacks original structural proof')
        config = admission.read_file(self.roots['repository'], 'agents.yml', 'engine_configuration')
        _require(config == self._selected_config or self._selected_record is not None and
            hashlib.sha256(config).hexdigest()==self._selected_record['structural']['config_sha256'],
            'selected workspace configuration changed')
        report, binding = super()._inspect_semantic(session, scope)
        _require(report['selected_role'] == VALIDATOR_ROLE and
                 report['config_sha256'] == hashlib.sha256(config).hexdigest() and
                 report['inputs_digest'] == component_controls.digest(session['intent']['inputs'], 'dispatcher-pure-v1'),
                 'selected semantic role or inputs differ')
        if session['purpose'] == 'validation':
            occurrence = binding['occurrence']
            _require(occurrence['coordinate'] == 'workflows/assess-validate.yml/jobs/validate/steps/1' and
                     occurrence['effective_controls']['turn_ceiling'] <= 8,
                     'selected validator occurrence or ceiling unsupported')
        else:
            _require(binding['boundary']['coordinate'] == 'workflows/assess-clarify.yml/jobs/clarify/steps/1',
                     'selected question occurrence differs')
        _require(admission.read_file(self.roots['repository'], 'agents.yml', 'engine_configuration') == config,
                 'selected workspace configuration changed')
        return report, binding

    def _prepare_selected_initial(self, arguments, defaults):
        return admission._prepare_with_facts(**arguments, defaults=defaults, read_asset=self.read_asset)

    def _stage_selected_preparation(self, prepared):
        return derived_package.stage_selected(self, prepared, self.roots)

    def _bind_selected_preparation(self, report, target, config, role, record):
        return selected_binding(report, target=target, config=config, selected_role=role, _prepared=record)

    def _complete_selected_preparation(self, arguments, defaults, captured, prepared, target, revision):
        record = prepared['prepared']
        config = admission.read_file(self.roots['repository'], 'agents.yml', 'engine_configuration')
        providers = record['runtime']['providers']
        _require(len(providers) == 1 and VALIDATOR_ROLE not in providers,
                 'selected target requires one distinct deployment role')
        selected_role = next(iter(providers))
        component = target['component']
        first = self.engine.inspect_component_controls_v1(component=copy.deepcopy(component))
        proof = self._bind_selected_preparation(first, target, config, selected_role, record)
        repeated = self.engine.inspect_component_controls_v1(component={**copy.deepcopy(component),
                                                                       'expected_identity': proof['identity']})
        _require(repeated == proof, 'selected component repeat changed')
        self._bind_selected_preparation(repeated, target, config, selected_role, record)
        _require(self._stage_selected_preparation(prepared) == target and
                 admission.read_file(self.roots['repository'], 'agents.yml', 'engine_configuration') == config,
                 'selected target capture changed')
        capture_result=selected_state.capture(self,arguments,defaults,prepared,captured['facts'],target,revision)
        self._selected_config = config
        self._selected_proof = {'kind': 'selected_target_structural_proof', 'version': 1,
            'prepared_digest': prepared['prepared_digest'], 'manifest_key': target['manifest']['key'],
            'manifest_sha256': admission.digest(target['manifest']), 'component': copy.deepcopy(component),
            'evidence': proof}
        # This is an expected selection constraint. The engine independently
        # captures the existing role; absence refuses, with no role fallback.
        self._providers = {VALIDATOR_ROLE: admission.CLAUDE_PROVIDER}
        probe = {'domain': 'selected-target-semantic-probe-v1', 'prepared_digest': prepared['prepared_digest'],
                 'target_key': target['manifest']['key'], 'proof_digest': admission.digest(self._selected_proof),
                 'preparation_validation_digest':capture_result[2]['key']}
        session, scope = self._semantic_session({'prompt': validator_binding.PROMPT, 'input': probe},
                                               'semantic-structural-validator', 'validation')
        validator_report, self._validator_binding = self._inspect_semantic(session, scope)
        session, scope = self._semantic_session({'prompt': 'Resolve the exact proposal.', 'evidence_id': 'structural',
            'payload': {'request_id': 'structural', 'assessment': probe}},
            'semantic-structural-question', 'clarification')
        question_report, self._question_binding = self._inspect_semantic(session, scope)
        _require(self._stage_selected_preparation(prepared) == target and
                 admission.read_file(self.roots['repository'], 'agents.yml', 'engine_configuration') == config,
                 'selected target changed during semantic proof')
        capabilities=self._selected_capabilities(record,target)
        result = admission._finish(record, capabilities)
        self.check_enclosing_scope()  # No target reservation is made here.
        self._selected_prepared = copy.deepcopy(prepared)
        self._selected_target = copy.deepcopy(target)
        self._selected_structural = copy.deepcopy(result)
        self._selected_proposal = copy.deepcopy({key: arguments[key] for key in ('configuration', 'invocation')})
        structural={'config_sha256':hashlib.sha256(config).hexdigest(),'component':component,
            'component_report':proof,'validator_probe_report':validator_report,'validator_binding':self._validator_binding,
            'question_probe_report':question_report,'question_binding':self._question_binding,'capabilities':capabilities}
        self._selected_record=selected_state.save_proposal(self,arguments,prepared,target,revision,capture_result,structural,result)
        _,checked,_,_,refs=selected_state.load(self.retained_root,self._selected_record['key'],
            self.context['scope'],selected_state.raw_inputs(self.context))
        _require(checked==record,'fresh retained preparation differs')
        self._selected_refs=refs
        return result

    def structural_admission(self, *, defaults=None, **arguments):
        # Revised proposals must never inherit an earlier proof or purpose binding.
        self._selected_proof = self._selected_config = None
        self._selected_prepared = self._selected_target = self._selected_structural = None
        self._selected_proposal = None
        self._validator_binding = self._question_binding = None
        self._providers = {}
        try:
            original=self._selected_originals({**arguments,'defaults':defaults})
            proposal={name:arguments[name] for name in ('configuration','invocation')}
            revision=None
            if original is not None:
                raw=selected_state.raw_inputs(self.context)
                initial={name:raw[name] for name in ('configuration','invocation')}
                initial_key=selected_state.proposal_key(self.context['scope'],raw,initial,None)
                if proposal==initial:
                    self._restore_selected(initial_key)
                    self._selected_canonical_key=initial_key
                else:
                    previous_key=getattr(self,'_selected_canonical_key',None) or initial_key
                    self._restore_selected(previous_key)
                    previous=copy.deepcopy(self._selected_record);admitted=copy.deepcopy(self._selected_structural)
                    for gate in self._selected_gates:
                        if gate['status']=='answered' and gate['evidence_id']==semantic.evidence_id(admitted) and \
                                semantic.reconcile(previous['proposal'],admitted,gate)==proposal:
                            revision={'previous':previous_key,'gate_id':gate['gate_id'],'evidence_id':gate['evidence_id'],
                                'answer_id':gate['answer']['answer_id'],'answer_digest':admission.digest(gate['answer']['value'])}
                            break
                    _require(revision is not None,'new selected proposal lacks original answered revision')
                    key=selected_state.proposal_key(self.context['scope'],raw,proposal,revision)
                    self._selected_canonical_key=key
                    if (self.retained_root/'selected-proposals'/(key+'.json')).exists():self._restore_selected(key)
                if self._selected_record['proposal']==proposal:
                    original=self._selected_record
                    _require(all(arguments[name]==original['preparation_inputs'][name] for name in
                        ('request','deployment','roles')) and defaults==original['preparation_inputs']['defaults'] and
                        {name:str(Path(value)) for name,value in arguments['roots'].items()}==original['preparation_inputs']['roots'],
                        'selected original structural arguments differ')
                    return copy.deepcopy(self._selected_structural)
            captured=self._prepare_selected_initial(arguments, defaults)
            prepared={'preflight':'prepared','structural':'pending','semantic':None,'prepared':captured['prepared'],
                      'prepared_digest':admission.preparation_digest(captured['prepared'])}
            record = prepared['prepared']
            self.check_enclosing_scope()
            target = self._stage_selected_preparation(prepared)
            return self._complete_selected_preparation(arguments, defaults, captured, prepared, target, revision)
        except semantic.SessionPending as failure:
            return self._pending_original(failure)
        except admission.AdmissionError as error:
            self._selected_proof = self._selected_config = None
            self._selected_prepared = self._selected_target = self._selected_structural = None
            self._selected_proposal = None
            self._validator_binding = self._question_binding = None
            return {'preflight': 'rejected', 'structural': 'rejected', 'semantic': None,
                    'error': {'path': error.path, 'message': error.message}}
        except (BindingError, KeyError, TypeError, ValueError, OSError, RuntimeError):
            # Source/config/engine failures expose a bounded code, not private bytes.
            self._selected_proof = self._selected_config = None
            self._selected_prepared = self._selected_target = self._selected_structural = None
            self._selected_proposal = None
            self._validator_binding = self._question_binding = None
            return {'preflight': 'blocked', 'structural': 'pending', 'semantic': None,
                    'error': {'path': 'selected.scoped_evidence', 'message': 'selected structural proof unavailable'}}
