"""Installed semantic binding rules with value records and explicit result ports.

Real package staging, subsidiary SQLite reservations, restarts and canonical
acceptance-store wiring remain in test_installed_semantics. These checks never
construct an installed transport or ask agent-workflow to execute a workflow.
"""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission, installed_admission, scoped_admission, semantic
from cf_workflows.installed_semantics import SemanticTransport, VALIDATION
from cf_workflows.validator_binding import BindingError
from tests.test_semantic_rules import admitted_value, gate_value, proposal_value


def plan_report():
    scope = {key: hashlib.sha256(key.encode()).hexdigest() for key in scoped_admission.SCOPE_FIELDS}
    return {**scope, 'version': 1, 'kind': 'dispatcher-plan-pure-v1',
            'selection_binding': 'captured-config-only', 'execution_authority': 'none',
            'local_runtime': 'not_checked', 'live_conformance': 'not_checked',
            'bound': True, 'pending': False, 'admitted': True,
            'selected_role': 'reader', 'selected_runtime': scoped_admission.RUNTIME,
            'policy_revision': scoped_admission.POLICY_REVISION,
            'identity': '1' * 64, 'config_sha256': '2' * 64, 'sources_digest': '3' * 64,
            'inputs_digest': '4' * 64, 'occurrences': [{
                'coordinate': 'workflows/configure-explain.yml/jobs/explain/steps/0',
                'status': 'admitted', 'role_identity': '5' * 64,
                'definition_sha256': 'd' * 64, 'definition_digest': '6' * 64,
                'controls_digest': '7' * 64, 'output_digest': '8' * 64,
                'runtime_policy': {'mode': 'read-only', 'provider': admission.CLAUDE_PROVIDER,
                                   'profile': semantic.VALIDATOR_POLICY_PROFILE, 'native_tools': []},
                'effective_controls': {'model': 'reader-model', 'effort': '', 'native_tools': [],
                    'broker_grants': [], 'turns': 8, 'turn_ceiling': 32, 'formatting_tool': True}}]}


def result_value(status='running'):
    return {'version': 1, 'session': {'run_id': 'original-run', 'status': status},
            'plan_identity': 'a' * 64, 'ready': True, 'definition_sha256': 'd' * 64,
            'model': 'reader-model', 'agent': 'worker-1', 'task_attempt_id': 'attempt-1',
            'invocation_id': 'invocation-1', 'policy': {
                'grant': {'mode': 'read-only', 'provider': admission.CLAUDE_PROVIDER,
                          'profile': semantic.VALIDATOR_POLICY_PROFILE, 'native_tools': []},
                'agent': 'worker-1', 'invocation_id': 'invocation-1', 'task_attempt_id': 'attempt-1',
                'session_fingerprint': 'f' * 64, 'formatting_tool': True},
            'structured': {'verdict': 'accepted', 'summary': 'Retained assessment.',
                           'conflicts': [], 'uncertainties': [], 'resolved': []}}


def transport_value():
    # The constructor owns filesystem admission. Keep the real type and methods
    # while supplying only the in-memory fields needed by the rule under test.
    port = object.__new__(SemanticTransport)
    port.engine = Mock(spec=['session_result'])
    port.roots = {}
    port._validator_binding = {'exact': True}
    port._answered_gates = {}
    port._packages = {VALIDATION: ('/unit/derived', {'digest': 'e' * 64})}
    port.context = {'scope': {'original_digest': 'a' * 64, 'host_digest': 'b' * 64,
                             'request_digest': 'c' * 64, 'workspace': '/unit/workspace'}}
    return port


def admission_context(name):
    return {'skill': name, 'scope': {'skill': name, 'original_root': '/unit/install',
                                   'workspace': '/unit/workspace'},
            'request': {'inputs': {'schema_version': 1, 'kind': 'cf-workflows-admission', 'phase': 'admit',
                'request': {'pr': 'https://github.com/owner/repo/pull/7', 'instructions': 'Explain this request.'},
                'deployment': {'controller': {'run-timeout': '2h'},
                    'execution': {'mode': 'container', 'image': 'fixture/helper@sha256:' + 'a' * 64},
                    'agents': {'native': {'provider': admission.CLAUDE_PROVIDER}}},
                'configuration': None}}}


class InstalledSemanticRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('installed semantic unit rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

    def test_reusable_controls_exclude_outer_provenance_but_retain_model_and_grants(self):
        evidence = plan_report()
        scope = {name: evidence[name] for name in scoped_admission.SCOPE_FIELDS}
        original = scoped_admission.binding(evidence, scope=scope)
        changed = copy.deepcopy(evidence)
        for name in (*scoped_admission.SCOPE_FIELDS, 'identity', 'config_sha256', 'sources_digest', 'inputs_digest'):
            changed[name] = 'f' * 64
        changed['occurrences'][0]['role_identity'] = 'e' * 64
        newer = scoped_admission.binding(changed)
        self.assertEqual(SemanticTransport.capability(original), SemanticTransport.capability(newer))
        changed['occurrences'][0]['effective_controls']['model'] = 'new-model'
        self.assertNotEqual(SemanticTransport.capability(original),
                            SemanticTransport.capability(scoped_admission.binding(changed)))
        changed['occurrences'][0]['effective_controls']['native_tools'] = ['Read']
        with self.assertRaises(admission.AdmissionError):
            scoped_admission.binding(changed)

    def test_capability_copies_nested_controls_without_aliasing(self):
        binding = scoped_admission.binding(plan_report())
        original = copy.deepcopy(binding)
        projected = SemanticTransport.capability(binding)
        projected['occurrence']['effective_controls']['native_tools'].append('Read')
        self.assertEqual(binding, original)
        self.assertNotIn('config_sha256', projected)
        self.assertNotIn('request_digest', projected)

    def test_question_envelope_accepts_pending_boundary_without_authority(self):
        evidence = plan_report()
        scope = {name: evidence[name] for name in scoped_admission.SCOPE_FIELDS}
        evidence.update(admitted=False, pending=True, occurrences=[], boundaries=[{
            'coordinate': 'workflows/assess-clarify.yml/jobs/clarify/steps/0', 'kind': 'external-input',
            'identity': 'e' * 64, 'status': 'pending_execution_admission'}])
        accepted = scoped_admission.question_binding(evidence, scope=scope,
                                                     providers={'reader': admission.CLAUDE_PROVIDER})
        self.assertEqual(accepted['boundary'], evidence['boundaries'][0])
        self.assertNotIn('execution_authority', accepted)
        for field, value in (('bound', False), ('execution_authority', 'execution'), ('selected_runtime', 'codex')):
            candidate = {**evidence, field: value}
            with self.subTest(field=field), self.assertRaises(admission.AdmissionError):
                scoped_admission.question_binding(candidate, scope=scope,
                                                  providers={'reader': admission.CLAUDE_PROVIDER})

    def test_validator_slot_changes_only_from_verified_answer_lifecycle(self):
        port = transport_value()
        task = {'provider': admission.CLAUDE_PROVIDER, 'claim': 'same-proposal', 'request_id': 'application',
                'readable': {}, 'clarifications': [{'gate_id': 'gate-1', 'evidence_id': 'evidence-1',
                    'answer_id': 'answer-1', 'value': {'action': 'supplement', 'text': 'Clarified.'}}]}
        with self.assertRaisesRegex(BindingError, 'original answered gate'):
            port.validator_session(task)
        # Keep the real input conversion and session construction. Only the
        # plan-read and persisted-send ports are replaced for this policy rule.
        with patch.object(port, '_inspect_semantic', return_value=(plan_report(), port._validator_binding)), \
                patch.object(port, '_send', side_effect=semantic.SessionPending('waiting', {})) as send:
            for number in (1, 2):
                answer = {**task['clarifications'][0], 'answer_id': 'answer-' + str(number)}
                task['clarifications'] = [answer]
                port._answered_gates = {(answer['gate_id'], answer['answer_id']): answer}
                with self.assertRaises(semantic.SessionPending):
                    port.validator_session(task)
        sessions = [call.args[0] for call in send.call_args_list]
        self.assertEqual(len(sessions), 2)
        self.assertNotEqual(sessions[0]['correlation_key'], sessions[1]['correlation_key'])
        self.assertEqual(sessions[0]['intent']['inputs']['input']['assignment']['clarifications'][0]['answer_id'],
                         'answer-1')
        self.assertEqual(sessions[1]['intent']['inputs']['input']['assignment']['clarifications'][0]['answer_id'],
                         'answer-2')

    def test_ready_validator_reference_survives_enclosing_status_finalization(self):
        port = transport_value()
        task = {'provider': admission.CLAUDE_PROVIDER, 'agent': 'reader'}
        session = {'expected_identity': 'a' * 64, 'purpose': 'validation', 'correlation_key': 'original'}
        run = {'run_id': 'original-run'}
        running, succeeded = result_value(), result_value('succeeded')
        original = copy.deepcopy(running)
        port.engine.session_result.side_effect = [running, succeeded]
        first = port._validator_result(task, session, plan_report(), run)
        second = port._validator_result(task, session, plan_report(), run)
        self.assertEqual(second, first)
        self.assertTrue(first['result_ref'].startswith('agent-run:'))
        self.assertEqual(first['output'], running['structured'])
        self.assertEqual(running, original)
        self.assertEqual([call.kwargs for call in port.engine.session_result.call_args_list],
                         [{'session': session, 'run_id': 'original-run'}] * 2)

    def test_validator_result_requires_original_plan_run_definition_model_and_attempt(self):
        port = transport_value()
        task = {'provider': admission.CLAUDE_PROVIDER, 'agent': 'reader'}
        session, run = {'expected_identity': 'a' * 64}, {'run_id': 'original-run'}
        for field, value in (('version', 2), ('plan_identity', 'f' * 64),
                             ('session', {'run_id': 'foreign-run'}), ('definition_sha256', 'f' * 64),
                             ('model', 'foreign-model'), ('invocation_id', 'foreign-invocation'),
                             ('task_attempt_id', 'foreign-attempt')):
            port.engine.session_result.return_value = {**result_value(), field: value}
            with self.subTest(field=field), self.assertRaises(BindingError):
                port._validator_result(task, session, plan_report(), run)
        port.engine.session_result.return_value = result_value()
        self.assertEqual(port._validator_result(task, session, plan_report(), run)['output']['verdict'], 'accepted')

    def test_each_revised_proposal_reenters_exact_structural_target_admission(self):
        admitted, proposal = admitted_value(), proposal_value()
        proposal['invocation']['prompts'][0]['text'] = 'Initial.'
        gate = gate_value(admitted)
        transport = Mock(spec=['input_gates', 'validator_session'])
        transport.input_gates.return_value = [gate]
        seen = []
        def structural(**arguments):
            seen.append(copy.deepcopy(arguments['invocation']))
            if arguments['invocation']['prompts'][0]['text'] == 'Revised.':
                return {'preflight': 'blocked', 'error': {'path': 'target.procedure', 'message': 'unsupported revision'}}
            return copy.deepcopy(admitted)
        arguments = {'request': {}, 'deployment': {}, 'roles': {}, 'roots': {}, 'transport': transport,
                     'structural_admission': structural, **proposal}
        self.assertEqual(semantic.admit(**arguments)['preflight'], 'waiting')
        gate.update(status='answered', answer={'answer_id': 'answer-1', 'value': {
            'action': 'replace', 'path': 'invocation.prompts[0].text', 'text': 'Revised.'}})
        result = semantic.admit(**arguments)
        self.assertEqual((result['preflight'], result['error']['path']), ('blocked', 'target.procedure'))
        self.assertEqual([item['prompts'][0]['text'] for item in seen], ['Initial.', 'Initial.', 'Revised.'])
        transport.validator_session.assert_not_called()
        self.assertEqual(proposal['invocation']['prompts'][0]['text'], 'Initial.')

    def test_all_public_routes_reject_unknown_fields_and_internal_authority_inputs(self):
        for name in installed_admission.PROCEDURES:
            for extra in ({'workflow_inputs': {'assignment': 'bypass'}}, {'schema_version': True},
                          {'entry_inputs': {'policy': 'waive'}}, {'phase': 'unsupported'}):
                context = admission_context(name)
                context['request']['inputs'].update(extra)
                with self.subTest(name=name, extra=extra), self.assertRaises(admission.AdmissionError):
                    installed_admission.dispatch(context, object(), retained_root=Path('/unit/retained'))
        # Positive controls prove that the same explicit input reaches the
        # transport boundary once its invalid extension is removed.
        boundary = AssertionError('transport constructor reached')
        with patch.object(installed_admission, 'SemanticTransport', side_effect=boundary) as transport:
            for name in installed_admission.PROCEDURES:
                with self.subTest(name=name), self.assertRaisesRegex(AssertionError, 'transport constructor reached'):
                    installed_admission.dispatch(admission_context(name), object(), retained_root=Path('/unit/retained'))
        self.assertEqual(transport.call_count, len(installed_admission.PROCEDURES))
