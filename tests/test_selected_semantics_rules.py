"""Selected semantic policies on acquired records, without installed workflow setup."""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission, component_controls, installed_selected_state, scoped_admission, semantic, validator_binding
from cf_workflows.installed_selected_semantics import SelectedSemanticTransport, VALIDATOR_ROLE, selected_binding
from cf_workflows.validator_binding import BindingError
from tests.test_claude_input_rules import CONFIG, DEFINITION_SHA, binding_values
from tests.test_definition_asset_rules import BOOTSTRAP, BOOTSTRAP_BYTES, VALIDATOR_BYTES
from tests.test_installed_semantic_rules import plan_report, result_value
from tests.test_scoped_admission_rules import report as pure_report

COORDINATES = {'validation': 'workflows/assess-validate.yml/jobs/validate/steps/1',
               'clarification': 'workflows/assess-clarify.yml/jobs/clarify/steps/1'}


def component_values():
    report, target, record = binding_values()
    record['runtime']['providers'] = {'task': admission.CODEX_PROVIDER}
    record['profiles'] = {'task': {admission.CODEX_SKILL_PROFILE}}
    record['skills']['lint-skill']['model'] = 'gpt-5.4'
    report['selected_runtime'] = 'codex-app-server@0.172.0'
    report['effective_controls']['model'] = 'gpt-5.4'
    target['manifest']['bindings']['selected']['model'] = 'gpt-5.4'
    return report, target, record


def inspector_values(purpose):
    definition = VALIDATOR_BYTES
    report = pure_report(hashlib.sha256(definition).hexdigest())
    session = {'purpose': purpose, 'native_role': VALIDATOR_ROLE,
               'intent': {'inputs': {'assignment': {'original': True}}}}
    report.update(selected_role=VALIDATOR_ROLE, config_sha256=hashlib.sha256(CONFIG).hexdigest(),
        inputs_digest=component_controls.digest(session['intent']['inputs'], 'dispatcher-pure-v1'))
    report['occurrences'][0]['coordinate'] = COORDINATES['validation']
    report['occurrences'][0]['effective_controls']['turn_ceiling'] = 8
    if purpose == 'clarification':
        report.update(admitted=False, pending=True, occurrences=[], boundaries=[{
            'coordinate': COORDINATES[purpose], 'kind': 'external-input',
            'identity': 'e' * 64, 'status': 'pending_execution_admission'}])
    port = object.__new__(SelectedSemanticTransport)
    port._selected_proof, port._selected_config, port._selected_record = {'original': True}, CONFIG, None
    port.roots, port.install = {'repository': Path('/unit/repository')}, Path('/unit/install')
    port._providers = {VALIDATOR_ROLE: admission.CLAUDE_PROVIDER}
    port.engine = Mock(spec=['inspect_plan_pure_v1'])
    port.engine.inspect_plan_pure_v1.return_value = report
    def read_asset(name):
        if name == BOOTSTRAP:
            return BOOTSTRAP_BYTES
        if name == validator_binding.DEFINITION:
            return definition
        raise AssertionError('unexpected validator asset: ' + name)
    port.read_asset = read_asset
    return port, session, report, {key: report[key] for key in scoped_admission.SCOPE_FIELDS}


class SelectedSemanticRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.Popen', 'sqlite3.connect', 'pathlib.Path.read_bytes', 'pathlib.Path.read_text'):
            guard = patch(target, side_effect=AssertionError('selected semantic rule crossed I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

    def bind_component(self, report, target, record):
        return selected_binding(report, target=target, config=CONFIG, selected_role='task',
                                _definition_sha256=DEFINITION_SHA, _prepared=record)

    def test_component_envelope_controls_and_scoped_identity_require_original_admission(self):
        mutations = [((), 'version', True), ((), 'kind', 'dispatcher-plan-pure-v1'), ((), 'extra', 1),
            ((), 'execution_authority', 'start'), ((), 'task_payload', 'validated'), ((), 'status', 'pending'),
            ((), 'identity', ''), ((), 'selected_role', VALIDATOR_ROLE), ((), 'selected_runtime', 'claude-sdk@0.3.332'),
            ((), 'definition_sha256', '0' * 64), (('scoped',), 'skill_status', 'none'),
            (('scoped',), 'skill_identity', ''), (('scoped',), 'identity', '0' * 64),
            (('scoped',), 'workspace_identity', '0' * 64), (('scoped',), 'reason', False),
            (('effective_controls',), 'model', 'wrong'), (('effective_controls',), 'effort', 'high'),
            (('effective_controls',), 'effort_profile', 'high'), (('effective_controls',), 'native_tools', ['Read']),
            (('effective_controls',), 'broker_grants', ['remote']), (('effective_controls',), 'turns', True)]
        original, target, record = component_values()
        self.assertEqual(self.bind_component(original, target, record), original)
        for path, key, value in mutations:
            changed = copy.deepcopy(original)
            node = changed
            for part in path:
                node = node[part]
            node[key] = value
            with self.subTest(path=path, key=key), self.assertRaises(BindingError):
                self.bind_component(changed, target, record)

    def test_component_provenance_binds_original_source_inputs_and_definition_bytes(self):
        original, target, record = component_values()
        self.assertEqual(self.bind_component(original, target, record), original)
        for key in ('caller_digest', 'original_package_digest', 'derived_package_digest', 'host_digest',
                    'request_digest', 'workspace_digest', 'component', 'coordinate', 'config_sha256',
                    'inputs_digest', 'original_component_file_sha256', 'derived_component_file_sha256'):
            changed = copy.deepcopy(original)
            changed['provenance'][key] = '0' * 64
            with self.subTest(key=key), self.assertRaises(BindingError):
                self.bind_component(changed, target, record)

    def inspect(self, port, session, scope):
        def read(root, name, purpose):
            self.assertEqual((root, name, purpose), (port.roots['repository'], 'agents.yml', 'engine_configuration'))
            return CONFIG
        with patch.object(admission, 'read_file', side_effect=read):
            return port._inspect_semantic(session, scope)

    def test_validator_and_question_proofs_require_original_role_inputs_policy_and_coordinates(self):
        for purpose in COORDINATES:
            port, session, report, scope = inspector_values(purpose)
            self.assertEqual(self.inspect(port, session, scope)[0], report)
        for field in ('role', 'runtime', 'inputs', 'config', 'definition', 'ceiling', 'tools', 'policy', 'question'):
            purpose = 'clarification' if field == 'question' else 'validation'
            port, session, report, scope = inspector_values(purpose)
            if field == 'role': report['selected_role'] = 'task'
            elif field == 'runtime': report['selected_runtime'] = 'codex-app-server@0.172.0'
            elif field == 'inputs': report['inputs_digest'] = '0' * 64
            elif field == 'config': report['config_sha256'] = '0' * 64
            elif field == 'question': report['boundaries'][0]['coordinate'] = 'foreign'
            else:
                occurrence = report['occurrences'][0]
                if field == 'definition': occurrence['definition_sha256'] = '0' * 64
                elif field == 'ceiling': occurrence['effective_controls']['turn_ceiling'] = 32
                elif field == 'tools': occurrence['effective_controls']['native_tools'] = ['Read']
                elif field == 'policy': occurrence['runtime_policy']['mode'] = 'workspace-write'
            with self.subTest(field=field), self.assertRaises((BindingError, admission.AdmissionError)):
                self.inspect(port, session, scope)

    def test_retained_binding_coordinates_use_first_step_and_validator_ceiling(self):
        for purpose in COORDINATES:
            binding = {'occurrence': {'coordinate': COORDINATES['validation'],
                                     'effective_controls': {'turn_ceiling': 8}},
                       'boundary': {'coordinate': COORDINATES['clarification']}}
            self.assertIs(installed_selected_state._binding_coordinate({'purpose': purpose}, binding), binding)
            injuries = [COORDINATES[purpose][:-1] + '0', COORDINATES[purpose][:-1] + '2',
                        COORDINATES[purpose].replace('workflows/assess-', 'workflows/foreign-'),
                        COORDINATES[purpose].replace('/jobs/', '/jobs/foreign-')]
            for coordinate in injuries:
                changed = copy.deepcopy(binding)
                changed['occurrence' if purpose == 'validation' else 'boundary']['coordinate'] = coordinate
                with self.subTest(purpose=purpose, coordinate=coordinate), self.assertRaises(admission.AdmissionError):
                    installed_selected_state._binding_coordinate({'purpose': purpose}, changed)
        binding['occurrence']['effective_controls']['turn_ceiling'] = 9
        with self.assertRaises(admission.AdmissionError):
            installed_selected_state._binding_coordinate({'purpose': 'validation'}, binding)

    def test_native_validator_results_cannot_change_role_plan_attempt_or_grant_authority(self):
        port = object.__new__(SelectedSemanticTransport)
        port.engine = Mock(spec=['session_result'])
        session = {'native_role': VALIDATOR_ROLE, 'expected_identity': 'a' * 64}
        task = {'provider': admission.CLAUDE_PROVIDER, 'agent': VALIDATOR_ROLE}
        original = result_value()
        original['selected_role'] = VALIDATOR_ROLE
        original['policy']['native_role'] = VALIDATOR_ROLE
        def validate(result):
            port.engine.session_result.return_value = result
            observation = port._validator_result(task, session, plan_report(), {'run_id': 'original-run'})
            return semantic.check_verdict(observation['output'], set(), set())
        self.assertEqual(validate(original)['verdict'], 'accepted')
        for field in ('grant', 'plan', 'role', 'attempt', 'authority', 'policy-role'):
            result = copy.deepcopy(original)
            if field == 'grant': result['policy']['grant']['native_tools'] = ['Read']
            elif field == 'plan': result['plan_identity'] = '0' * 64
            elif field == 'role': result['selected_role'] = 'task'
            elif field == 'attempt': result['task_attempt_id'] = 'another-attempt'
            elif field == 'policy-role': result['policy']['native_role'] = 'task'
            else: result['structured']['execution_authority'] = 'target'
            with self.subTest(field=field), self.assertRaises((BindingError, admission.AdmissionError)):
                validate(result)
