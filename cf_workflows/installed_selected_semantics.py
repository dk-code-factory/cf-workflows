"""Internal selected-skill structural proof to fixed semantic subsidiaries.

Component evidence is opaque engine-owned structural evidence, never target
execution authority or a provider-wide skill/profile capability. Public
factories deliberately do not select this transport.
"""
import copy
import hashlib
import json
from pathlib import Path

from . import admission, component_controls, derived_package, dk_pr_fix, scoped_admission, semantic, skills, validator_binding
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


def selected_binding(report, *, target, config, selected_role):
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
        'config_sha256': hashlib.sha256(config).hexdigest(),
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
    definition = admission.read_file(Path(target['root']), selected['role'], 'selected_definition')
    _require(report['definition_sha256'] == hashlib.sha256(definition).hexdigest() and
             report['selected_role'] == selected_role and
             report['selected_runtime'] == 'codex-app-server@0.172.0', 'selected component runtime or definition differs')
    controls = _fields(report['effective_controls'], scoped_admission.CONTROL_FIELDS, ('effort_profile',))
    _require(controls['model'] == selected['model'] and controls['effort'] == '' and _empty(controls, 'effort_profile') and
             controls['native_tools'] == [] and controls['broker_grants'] == [] and controls['formatting_tool'] is True and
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

    def _selected_specialization(self, admitted, *, inputs, entry):
        """Project only the current canonical post-semantic result onto its retained target.

        Called by the original preflight after semantic.admit, never by public
        ingress. No acceptance, capture, engine admission or target start occurs.
        """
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
        observed = admitted['admission']
        _require(set(observed) == set(expected) and observed['semantic'] == 'accepted' and
                 all(observed[key] == expected[key] for key in expected if key not in ('semantic', 'evidence_refs')) and
                 observed['evidence_refs'][:len(expected['evidence_refs'])] == expected['evidence_refs'] and
                 len(observed['evidence_refs']) > len(expected['evidence_refs']) and
                 all(isinstance(ref, str) and ref.startswith('native:') and len(ref) > len('native:')
                     for ref in observed['evidence_refs'][len(expected['evidence_refs']):]) and
                 admitted['assessment']['request_id'] == expected['request_id'] and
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
        _require(config == self._selected_config and
                 self.engine.package_identity(root=str(self.install)) == target['manifest']['source_package_identity'],
                 'selected projection source or configuration changed')
        root = Path(target['root'])
        _require(root == self.retained_root / 'selected-targets' / target['manifest']['key'],
                 'selected projection names another retained target')
        identity = derived_package._selected_read(root.with_suffix('.json'), root,
            target['manifest'], target['inputs'], self)
        selected_binding(self._selected_proof['evidence'], target=target, config=config, selected_role=selected_role)
        _require(identity == target['identity'] and
                 admission.read_file(self.roots['repository'], 'agents.yml', 'engine_configuration') == config and
                 self.engine.package_identity(root=str(self.install)) == target['manifest']['source_package_identity'],
                 'selected projection capture changed')
        return copy.deepcopy({'kind': 'installed_selected_skill_projection', 'root': target['root'],
            'manifest': target['manifest'], 'inputs': target['inputs'], 'identity': identity})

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
        _require(config == self._selected_config, 'selected workspace configuration changed')
        report, binding = super()._inspect_semantic(session, scope)
        _require(report['selected_role'] == VALIDATOR_ROLE and
                 report['config_sha256'] == hashlib.sha256(config).hexdigest() and
                 report['inputs_digest'] == component_controls.digest(session['intent']['inputs'], 'dispatcher-pure-v1'),
                 'selected semantic role or inputs differ')
        if session['purpose'] == 'validation':
            occurrence = binding['occurrence']
            _require(occurrence['coordinate'] == 'workflows/assess-validate.yml/jobs/validate/steps/0' and
                     occurrence['effective_controls']['turn_ceiling'] <= 8,
                     'selected validator occurrence or ceiling unsupported')
        else:
            _require(binding['boundary']['coordinate'] == 'workflows/assess-clarify.yml/jobs/clarify/steps/0',
                     'selected question occurrence differs')
        _require(admission.read_file(self.roots['repository'], 'agents.yml', 'engine_configuration') == config,
                 'selected workspace configuration changed')
        return report, binding

    def structural_admission(self, *, defaults=None, **arguments):
        # Revised proposals must never inherit an earlier proof or purpose binding.
        self._selected_proof = self._selected_config = None
        self._selected_prepared = self._selected_target = self._selected_structural = None
        self._selected_proposal = None
        self._validator_binding = self._question_binding = None
        self._providers = {}
        try:
            prepared = admission.prepare(**arguments, defaults=defaults, read_asset=self.read_asset)
            if prepared['preflight'] != 'prepared':
                return prepared
            record = prepared['prepared']
            self.check_enclosing_scope()
            target = derived_package.stage_selected(self, prepared, self.roots)
            config = admission.read_file(self.roots['repository'], 'agents.yml', 'engine_configuration')
            providers = record['runtime']['providers']
            _require(len(providers) == 1 and VALIDATOR_ROLE not in providers,
                     'selected target requires one distinct deployment role')
            selected_role = next(iter(providers))
            component = target['component']
            first = self.engine.inspect_component_controls_v1(component=copy.deepcopy(component))
            proof = selected_binding(first, target=target, config=config, selected_role=selected_role)
            repeated = self.engine.inspect_component_controls_v1(component={**copy.deepcopy(component),
                                                                           'expected_identity': proof['identity']})
            _require(repeated == proof, 'selected component repeat changed')
            selected_binding(repeated, target=target, config=config, selected_role=selected_role)
            _require(derived_package.stage_selected(self, prepared, self.roots) == target and
                     admission.read_file(self.roots['repository'], 'agents.yml', 'engine_configuration') == config,
                     'selected target capture changed')
            self._selected_config = config
            self._selected_proof = {'kind': 'selected_target_structural_proof', 'version': 1,
                'prepared_digest': prepared['prepared_digest'], 'manifest_key': target['manifest']['key'],
                'manifest_sha256': admission.digest(target['manifest']), 'component': copy.deepcopy(component),
                'evidence': proof}
            # This is an expected selection constraint. The engine independently
            # captures the existing role; absence refuses, with no role fallback.
            self._providers = {VALIDATOR_ROLE: admission.CLAUDE_PROVIDER}
            probe = {'domain': 'selected-target-semantic-probe-v1', 'prepared_digest': prepared['prepared_digest'],
                     'target_key': target['manifest']['key'], 'proof_digest': admission.digest(self._selected_proof)}
            session, scope = self._semantic_session({'prompt': validator_binding.PROMPT, 'input': probe},
                                                   'semantic-structural-validator', 'validation')
            _, self._validator_binding = self._inspect_semantic(session, scope)
            session, scope = self._semantic_session({'prompt': 'Resolve the exact proposal.', 'evidence_id': 'structural',
                'payload': {'request_id': 'structural', 'assessment': probe}},
                'semantic-structural-question', 'clarification')
            _, self._question_binding = self._inspect_semantic(session, scope)
            _require(derived_package.stage_selected(self, prepared, self.roots) == target and
                     admission.read_file(self.roots['repository'], 'agents.yml', 'engine_configuration') == config,
                     'selected target changed during semantic proof')
            capabilities = {'engine': target['identity']['engine_version'], 'engine_required': [], 'required': [],
                'bindings': {selected_role: {'provider': admission.CODEX_PROVIDER, 'scoped_evidence': self._selected_proof},
                    VALIDATOR_ROLE: {'provider': admission.CLAUDE_PROVIDER, 'scoped_evidence': {
                        'validator': self.capability(self._validator_binding), 'question': self._question_binding}}},
                'purposes': {'validation': VALIDATOR_ROLE, 'clarification': VALIDATOR_ROLE}}
            result = admission._finish(record, capabilities)
            self.check_enclosing_scope()  # No target reservation is made here.
            self._selected_prepared = copy.deepcopy(prepared)
            self._selected_target = copy.deepcopy(target)
            self._selected_structural = copy.deepcopy(result)
            self._selected_proposal = copy.deepcopy({key: arguments[key] for key in ('configuration', 'invocation')})
            return result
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
