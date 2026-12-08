"""Claude selected-input policy without staging a package or running a workflow.

Inputs are explicit already-acquired records. Actual compiler, journal, retained
bytes, original seals and restored transport wiring stay in the integration
suite. No synthetic record here is promoted to a workflow acceptance proof.
"""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import patch

from cf_workflows import admission, component_controls, derived_package, semantic, skill_installation, skills
from cf_workflows.installed_selected_semantics import COMPONENT_DOMAIN, VALIDATOR_ROLE, selected_binding
from cf_workflows.validator_binding import BindingError
from tests.test_installed_semantic_rules import result_value, transport_value

CONFIG = b'{"agent-runtime":"task","agents":{"task":{"provider":"claude-sdk"}}}'
DEFINITION_SHA = hashlib.sha256(b'explicit selected definition bytes').hexdigest()


def child_declaration():
    return {'name': 'reader', 'prompt': 'Read the declared rules.', 'description': 'Read rules',
            'resources': ['refs/rules.md']}


def prepared_value(*, child=False, model='claude-sonnet-4-6', arguments=''):
    children = admission.skill_children([child_declaration()] if child else [], ['refs/rules.md'], 'skill.children')
    skill = {'id': 'lint-skill', 'name': 'lint', 'root': 'skills', 'path': 'lint', 'entry': 'SKILL.md',
             'sha256': 'd' * 64, 'files': {'SKILL.md': 'e' * 64, 'refs/rules.md': 'f' * 64},
             'resources': ['refs/rules.md'], 'arguments': arguments, 'model': model, 'children': children}
    selected = {'id': 'selected-reviewer', 'kind': 'review', 'phase': 'tasks', 'adapter': 'review',
                'instructions': None, 'skill': 'lint-skill', 'definition': 'reviewer', 'writes': False,
                'path': 'invocation.options.tasks[0].reviewers[0][0]'}
    sibling = {**selected, 'id': 'ordinary-reviewer', 'skill': None,
               'path': 'invocation.options.tasks[0].reviewers[0][1]'}
    return {'custom': {'prompts': [], 'policy_text': [], 'instructions': [], 'adapters': []},
            'tasks': [selected, sibling],
            'stages': [{'kind': 'reviews', 'groups': [[selected['id'], sibling['id']]]}],
            'skills': {'lint-skill': skill}, 'effective_permissions': {'push': {'effective': False}},
            'runtime': {'providers': {'task': admission.CLAUDE_PROVIDER}},
            'profiles': {'task': {admission.CLAUDE_CHILD_PROFILE if child else admission.CLAUDE_SKILL_PROFILE}}}


def binding_values(*, child=False):
    scope = {'version': 1, 'request_id': 'original', 'request_digest': 'c' * 64,
             'workspace': '/unit/workspace', 'original_digest': 'a' * 64,
             'host_digest': 'b' * 64, 'skill': 'dk-pr-fix'}
    component = {'intent': {'scope': scope, 'derived_digest': '2' * 64},
                 'job': 'initial-review', 'inputs': {'turns': 8},
                 'original_component_file_sha256': '3' * 64, 'derived_component_file_sha256': '4' * 64}
    target = {'root': '/unit/selected', 'component': component,
              'manifest': {'bindings': {'selected': {'model': 'claude-sonnet-4-6',
                                                     'role': 'workflows/agents/selected.yaml'}}}}
    domain = 'native-occurrence-reuse-v1'
    workspace_identity = component_controls.digest(scope['workspace'], domain)
    report = {'version': 1, 'kind': COMPONENT_DOMAIN, 'identity': '5' * 64,
        'status': 'controls_admitted', 'execution_authority': 'none', 'task_payload': 'not_validated',
        'provenance': {
            # Fixed independently calculated DispatchProvenance struct digest.
            'caller_digest': '9e1608a620b3341a98ee45091dd753bc512b9dd73b2a647144dd885571267b2e',
            'original_package_digest': scope['original_digest'], 'derived_package_digest': '2' * 64,
            'host_digest': scope['host_digest'], 'request_digest': scope['request_digest'],
            'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
            'component': 'workflows/native.yml', 'coordinate': 'workflows/native.yml/jobs/initial-review/steps/1',
            'config_sha256': hashlib.sha256(CONFIG).hexdigest(),
            'inputs_digest': component_controls.digest(component['inputs'], COMPONENT_DOMAIN),
            'original_component_file_sha256': '3' * 64, 'derived_component_file_sha256': '4' * 64,
            'original_closure_digest': '6' * 64, 'derived_closure_digest': '7' * 64,
            'catalog_digest': '8' * 64, 'sources_digest': '9' * 64},
        'definition_sha256': DEFINITION_SHA, 'definition_digest': '1' * 64, 'output_digest': '2' * 64,
        'selected_role': 'task', 'selected_runtime': 'claude-sdk@0.3.332',
        'effective_controls': {'model': 'claude-sonnet-4-6', 'effort': '',
            'native_tools': ['Read'] if child else [], 'broker_grants': [], 'turns': 8,
            'turn_ceiling': 8, 'formatting_tool': True},
        'scoped': {'version': 1, 'status': 'admitted', 'runtime_identity': '3' * 64,
            'workspace_identity': workspace_identity, 'skill_status': 'admitted', 'skill_identity': '4' * 64,
            'identity': component_controls.digest(['3' * 64, workspace_identity, 'admitted', '4' * 64], domain)}}
    return report, target, prepared_value(child=child)


class ClaudeInputRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('Claude input unit rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

    def bind(self, report, target, record):
        # The digest parameter is the production entry for already-acquired
        # definition bytes. No file or package reader is needed for field rules.
        return selected_binding(report, target=target, config=CONFIG, selected_role='task',
                                _definition_sha256=DEFINITION_SHA, _prepared=record)

    def assert_injury_refused(self, injury, *, child=False, fragment=None):
        report, target, record = binding_values(child=child)
        original = copy.deepcopy(report)
        self.assertEqual(self.bind(report, target, record), report)
        injury(report)
        with self.assertRaisesRegex(BindingError, fragment or 'selected'):
            self.bind(report, target, record)
        self.assertNotEqual(report, original)

    def test_local_and_child_bindings_return_detached_structural_data_only(self):
        for child in (False, True):
            with self.subTest(child=child):
                report, target, record = binding_values(child=child)
                accepted = self.bind(report, target, record)
                self.assertEqual(accepted, report)
                self.assertIsNot(accepted, report)
                accepted['effective_controls']['native_tools'].append('Bash')
                self.assertNotIn('Bash', report['effective_controls']['native_tools'])
                self.assertEqual(accepted['execution_authority'], 'none')
                self.assertEqual(accepted['task_payload'], 'not_validated')

    def test_wrong_selected_runtime_refuses_before_validator(self):
        self.assert_injury_refused(lambda report: report.update(selected_runtime='codex-app-server@0.172.0'))

    def test_child_missing_read_tool_refuses_before_validator(self):
        self.assert_injury_refused(lambda report: report['effective_controls'].update(native_tools=[]), child=True)

    def test_extra_selected_tool_refuses_before_validator(self):
        self.assert_injury_refused(lambda report: report['effective_controls'].update(native_tools=['Read', 'Bash']))

    def test_declared_high_effort_refuses_instead_of_faking_resolved_child_effort(self):
        self.assert_injury_refused(lambda report: report['effective_controls'].update(effort='high'), child=True)

    def test_broker_grant_refuses_before_validator(self):
        self.assert_injury_refused(lambda report: report['effective_controls'].update(broker_grants=['write']))

    def test_wrong_turns_refuse_before_validator(self):
        self.assert_injury_refused(lambda report: report['effective_controls'].update(turns=99))

    def test_wrong_selected_role_refuses_before_validator(self):
        self.assert_injury_refused(lambda report: report.update(selected_role=VALIDATOR_ROLE))

    def test_wrong_selected_definition_refuses_before_validator(self):
        self.assert_injury_refused(lambda report: report.update(definition_sha256='0' * 64))

    def test_wrong_selected_model_refuses_before_validator(self):
        self.assert_injury_refused(lambda report: report['effective_controls'].update(model='foreign-model'))

    def test_scoped_workspace_injury_refuses_before_validator(self):
        self.assert_injury_refused(lambda report: report['scoped'].update(workspace_identity='0' * 64))

    def test_unsupported_profile_refuses_before_capture(self):
        record = prepared_value()
        self.assertEqual(derived_package._selected_plan(record)[2]['id'], 'lint-skill')
        record['profiles']['task'] = {admission.CODEX_SKILL_PROFILE}
        with self.assertRaisesRegex(ValueError, 'profile differs'):
            derived_package._selected_plan(record)

    def test_original_local_preparer_refuses_unsupported_child_shapes(self):
        valid = child_declaration()
        accepted = admission.skill_children([valid], ['refs/rules.md'], 'skill.children')
        self.assertEqual({key: accepted[0][key] for key in ('tools', 'max_turns', 'max_calls', 'background')},
                         {'tools': ['Read'], 'max_turns': 2, 'max_calls': 1, 'background': False})
        for changes in ({'background': True}, {'tools': ['Bash']}, {'max_calls': 2}, {'resources': ['foreign.md']}):
            with self.subTest(changes=changes), self.assertRaises(admission.AdmissionError):
                admission.skill_children([{**valid, **changes}], ['refs/rules.md'], 'skill.children')

    def test_legacy_no_prepared_binding_stays_codex_only(self):
        report, target, record = binding_values()
        self.assertEqual(self.bind(report, target, record), report)
        with self.assertRaisesRegex(BindingError, 'runtime or definition'):
            selected_binding(report, target=target, config=CONFIG, selected_role='task', _definition_sha256=DEFINITION_SHA)
        report['selected_runtime'] = 'codex-app-server@0.172.0'
        self.assertEqual(selected_binding(report, target=target, config=CONFIG, selected_role='task',
                                         _definition_sha256=DEFINITION_SHA), report)

    def test_child_nonsonnet_model_refuses_before_semantic_start(self):
        # A small explicit recipe is enough to exercise model policy and literal
        # role generation. Package topology and shipped recipe bytes are covered
        # by the integration compiler scenario; neither is needed by this rule.
        recipe = {'schema_version': 1, 'kind': 'supplied_skill_materialization',
                  'role': {'name': 'selected', 'model': {'$value': 'model'}},
                  'forwarding': [{'document': 'workflows/main.yml'}], 'operations': []}
        recipe_bytes = admission.canonical(recipe)
        digest = hashlib.sha256(recipe_bytes).hexdigest()
        templates = admission.canonical({skill_installation.MATERIALIZATION: {'sha256': digest, 'document': recipe}})
        install = Path('/unit/install')
        def read_template(path):
            self.assertEqual(path, install / skill_installation.TEMPLATE)
            return templates
        def read_asset(root, name, purpose):
            self.assertEqual((root, name), (install, skill_installation.MATERIALIZATION))
            return recipe_bytes
        with patch.object(Path, 'read_bytes', read_template), patch.object(admission, 'read_file', side_effect=read_asset):
            for model in ('claude-sonnet-4-6', 'claude-opus-4-6'):
                record = prepared_value(child=True, model=model)
                binding = next(row for row in skills.prepared_session_plan(record)['occurrences'] if row['skills'])
                args = ([binding], record['skills'], {'review': {'kind': 'review'}}, install,
                        {skill_installation.MATERIALIZATION: digest}, {}, 'workflows/main.yml')
                if model == 'claude-opus-4-6':
                    with self.assertRaisesRegex(ValueError, 'requires model claude-sonnet-4-6'):
                        skill_installation._materialization(*args)
                else:
                    assets = skill_installation._materialization(*args)[0]
                    self.assertEqual(len(assets), 1)
                    self.assertIn(b'claude-sonnet-4-6', next(iter(assets.values())))

    def test_selected_role_cannot_impersonate_original_skill_free_validator(self):
        port = transport_value()
        result = result_value()
        result.update(selected_role=VALIDATOR_ROLE)
        result['policy']['native_role'] = VALIDATOR_ROLE
        session = {'native_role': VALIDATOR_ROLE}
        port.engine.session_result.return_value = result
        self.assertEqual(port._session_result(session, 'original-run'), result)
        result['policy']['native_role'] = 'task'
        with self.assertRaisesRegex(BindingError, 'another configured role'):
            port._session_result(session, 'original-run')

    def test_validator_child_tool_policy_refuses_original_result(self):
        policy = result_value()['policy']
        task = {'provider': admission.CLAUDE_PROVIDER, 'agent': VALIDATOR_ROLE}
        semantic.check_tool_policy(policy, 'worker-1', task)
        policy['grant']['native_tools'] = ['Read', 'Task']
        with self.assertRaisesRegex(admission.AdmissionError, 'no native tools'):
            semantic.check_tool_policy(policy, 'worker-1', task)

    def test_sibling_and_independent_verifier_are_exact_session_projection(self):
        record = prepared_value(child=True)
        expected = skills.prepared_session_plan(record)
        admitted = {'structural': 'accepted', 'snapshot': {'plan': {
            'tasks': record['tasks'], 'stages': record['stages']}, 'resources': {'skills': record['skills']}}}
        sessions = skills.session_plan(admitted)
        self.assertEqual(sessions, expected)
        self.assertEqual(len([row for row in sessions['occurrences'] if row['skills']]), 1)
        self.assertTrue(any(not row['skills'] for row in sessions['occurrences']))
        self.assertEqual(sessions['verification']['skills'], [])
        self.assertEqual(sessions['verification']['sources'], sessions['with_skills'])
