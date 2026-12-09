"""Validator codecs and policy checks use values and ports, never workflow setup.

Installed files, admission wiring, durable gates and acceptance reuse remain in
test_validator_binding. These tests exercise the production rules directly.
"""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission, semantic, validator_binding as binding


PROMPT = 'invocation.prompts[0]'
ACCEPTED = {'verdict': 'accepted', 'summary': 'Fine.', 'conflicts': [],
            'uncertainties': [], 'resolved': []}


def policy_receipt(**changes):
    return {'grant': {'mode': 'read-only', 'provider': admission.CLAUDE_PROVIDER,
                      'profile': semantic.VALIDATOR_POLICY_PROFILE, 'native_tools': []},
            'agent': 'agent-ref-1', 'invocation_id': 'message-original',
            'task_attempt_id': 'attempt-original', 'session_fingerprint': 'b' * 64,
            'formatting_tool': True, **changes}


def task_values():
    return {'agent': 'configured-validator', 'provider': admission.CLAUDE_PROVIDER,
            'claim': 'original-claim', 'readable': {}, 'paths': [PROMPT], 'input': {}}


def outcome_values(**outputs):
    return {'run_id': 'original-run', 'status': 'succeeded', 'outputs': {
        'agent': 'agent-ref-1', 'provider': admission.CLAUDE_PROVIDER,
        'verdict': copy.deepcopy(ACCEPTED), **outputs}}


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        # A regression to package staging, a filesystem reader or an engine
        # process must fail here instead of quietly making these integrations.
        for target in ('pathlib.Path.read_bytes', 'subprocess.Popen'):
            guard = patch(target, side_effect=AssertionError('unit rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)


class Capabilities(IsolatedRules):
    def test_engine_contract_names_map_to_suite_capabilities(self):
        engine = Mock(spec=['capabilities'])
        engine.capabilities.return_value = {
            'version': 'fixture-engine',
            'capabilities': ['durable-task-state-v1', 'durable-external-input-v1'], 'providers': {}}
        port = binding.EngineTransport(engine, {})
        self.assertEqual(port.capabilities()['engine'],
                         {'version': 'fixture-engine', 'capabilities': ['durable_input']})
        engine.capabilities.return_value['capabilities'] = ['durable-task-state-v1']
        self.assertEqual(port.capabilities()['engine']['capabilities'], [])
        self.assertEqual(engine.capabilities.call_count, 2)

    def test_engine_provider_record_maps_to_no_suite_capability(self):
        record = dict.fromkeys(binding.ENGINE_PROVIDER_FIELDS, True)
        self.assertEqual(binding.providers({'fixture-provider': record}), {'fixture-provider': []})
        self.assertEqual(binding.providers({'fixture-provider': ['admitted_roles', 'native_session']}),
                         {'fixture-provider': ['admitted_roles', 'native_session']})

    def test_unknown_provider_record_shape_blocks_instead_of_mapping(self):
        self.assertEqual(binding.providers({'fixture-provider': {'sessions': True}}),
                         {'fixture-provider': []})
        for record in ({'sessions': True, 'admitted_roles': True}, {'sessions': 'yes'}):
            with self.subTest(record=record), self.assertRaisesRegex(binding.BindingError, 'ProviderCapabilities'):
                binding.providers({'fixture-provider': record})

    def test_every_required_provider_capability_is_marked_unmapped(self):
        required = {*admission.BASE_CAPABILITIES, admission.MERGE_CAPABILITY,
                    admission.CLAUDE_SKILL_PROFILE, admission.CLAUDE_CHILD_PROFILE,
                    admission.CODEX_SKILL_PROFILE}
        self.assertEqual(set(binding.UNMAPPED_PROVIDER_CAPABILITIES), required)
        self.assertFalse(required & set(binding.ENGINE_PROVIDER_FIELDS))
        self.assertNotIn(admission.INPUT_CAPABILITY, binding.UNMAPPED_PROVIDER_CAPABILITIES)

    def test_non_list_engine_contracts_refuse(self):
        engine = Mock(spec=['capabilities'])
        engine.capabilities.return_value = {'version': 'fixture', 'capabilities': [], 'providers': {}}
        port = binding.EngineTransport(engine, {})
        self.assertEqual(port.capabilities()['engine']['capabilities'], [])
        for value in (None, {}, 'durable-external-input-v1'):
            with self.subTest(value=value), self.assertRaisesRegex(binding.BindingError, 'must be a list'):
                engine.capabilities.return_value['capabilities'] = value
                port.capabilities()


class ValidatorPolicyContradictions(IsolatedRules):
    def test_policy_does_not_hide_simultaneous_operation_evidence(self):
        task = task_values()
        session = binding.session(task, outcome_values(tool_policy=policy_receipt()))
        for operations in (None, []):
            session['observation']['operations'] = operations
            self.assertEqual(semantic.check_session(session, task, [])[2], ACCEPTED)
        for operations in ([{'kind': 'read', 'target': 'repository:AGENTS.md'}],
                           [{'kind': 'read', 'target': 'repository:private.env'}],
                           [{'kind': 'command', 'target': 'make'}],
                           [{'kind': 'publish', 'target': 'pr'}], {}):
            session['observation']['operations'] = operations
            with self.subTest(operations=operations), self.assertRaisesRegex(admission.AdmissionError, 'contradicts') as caught:
                semantic.check_session(session, task, [])
            self.assertEqual(caught.exception.path, 'validator.observation.operations')


class ValidatorTask(IsolatedRules):
    def check(self, outcome):
        task = task_values()
        return semantic.check_session(binding.session(task, outcome), task, [])

    def test_unsupported_validator_provider_blocks_before_dispatch(self):
        engine = Mock(spec=['run'])
        task = {**task_values(), 'provider': 'fixture-provider'}
        with self.assertRaisesRegex(binding.BindingError, 'pinned local Claude'):
            binding.EngineTransport(engine, {}).validator_session(task)
        engine.run.assert_not_called()

    def test_without_an_operation_receipt_the_session_blocks(self):
        self.assertEqual(self.check(outcome_values(tool_policy=policy_receipt()))[2], ACCEPTED)
        with self.assertRaisesRegex(admission.AdmissionError, 'no operation receipt') as caught:
            self.check(outcome_values())
        self.assertEqual(caught.exception.path, 'validator.observation.operations')

    def test_policy_evidence_does_not_replace_semantic_verdicts(self):
        for body in (ACCEPTED, {'verdict': 'rejected', 'summary': 'Conflict.', 'conflicts': [
                {'id': 'conflict', 'paths': [PROMPT], 'detail': 'Contradicts the requirement.'}],
                'uncertainties': [], 'resolved': []},
                {**ACCEPTED, 'verdict': 'needs_clarification', 'uncertainties': [
                    {'id': 'u1', 'paths': [PROMPT], 'question': 'Which change is intended?'}]}):
            with self.subTest(verdict=body['verdict']):
                self.assertEqual(self.check(outcome_values(verdict=body, tool_policy=policy_receipt()))[2], body)

    def test_result_reference_binds_the_original_policy_attempt(self):
        task = task_values()
        original = binding.session(task, outcome_values(tool_policy=policy_receipt()))
        replay = binding.session(task, outcome_values(tool_policy=policy_receipt()))
        changed = binding.session(task, outcome_values(tool_policy=policy_receipt(task_attempt_id='attempt-other')))
        self.assertEqual(original['result_ref'], replay['result_ref'])
        self.assertNotEqual(original['result_ref'], changed['result_ref'])

    def test_broad_malformed_or_foreign_policy_blocks_even_with_self_attested_operations(self):
        self.assertEqual(self.check(outcome_values(tool_policy=policy_receipt()))[2], ACCEPTED)
        policies = [None, {}, policy_receipt(agent='other'), policy_receipt(formatting_tool=False),
                    policy_receipt(invocation_id=''), policy_receipt(task_attempt_id=''),
                    policy_receipt(session_fingerprint='not-a-fingerprint')]
        for field, value in [('mode', 'write'), ('provider', 'codex-app-server'), ('profile', 'unknown'),
                             ('profile', 'claude-sdk@0.3.322/native-task-read-only-v1'),
                             ('native_tools', ['Read']), ('native_tools', ['Glob', 'Grep']),
                             ('native_tools', ['Bash'])]:
            changed = policy_receipt()
            changed['grant'][field] = value
            policies.append(changed)
        for policy in policies:
            with self.subTest(policy=policy), self.assertRaises(admission.AdmissionError):
                self.check(outcome_values(tool_policy=policy, operations=[]))

    def test_business_output_cannot_attest_the_controller_policy(self):
        task = task_values()
        session = binding.session(task, outcome_values(
            verdict={**ACCEPTED, 'tool_policy': policy_receipt()}, operations=[]))
        self.assertIsNone(session['observation']['tool_policy'])
        self.assertIsNone(session['observation']['operations'])
        with self.assertRaisesRegex(admission.AdmissionError, 'no operation receipt'):
            semantic.check_session(session, task, [])

    def test_oversized_assignment_never_reaches_the_engine(self):
        task = {**task_values(), 'input': {'text': 'x' * 2048}}
        self.assertEqual(binding.validate_inputs(task, {}, _reader=Mock())['input']['assignment'], task)
        with patch.object(binding, 'MAILBOX', binding.MAILBOX_RESERVE + 1024), \
                self.assertRaisesRegex(binding.BindingError, 'task mailbox'):
            binding.validate_inputs(task, {}, _reader=Mock())

    def test_failed_foreign_and_missing_agent_results_refuse(self):
        task = task_values()
        self.assertEqual(binding.session(task, outcome_values())['observation']['session_id'], 'agent-ref-1')
        for value, message in ((None, 'did not succeed'), ({'status': 'failed'}, 'did not succeed'),
                               (outcome_values(provider='other'), 'another provider'),
                               (outcome_values(agent=None), 'no agent reference'),
                               (outcome_values(agent=''), 'no agent reference')):
            with self.subTest(value=value), self.assertRaisesRegex(binding.BindingError, message):
                binding.session(task, value)

    def test_readable_bytes_require_matching_digest_and_utf8(self):
        contents = {'repository:AGENTS.md': b'Use the declared rules.\n'}
        task = {**task_values(), 'readable': {
            key: hashlib.sha256(value).hexdigest() for key, value in contents.items()}}
        reader = Mock(side_effect=lambda key, expected: contents[key])
        inputs = binding.validate_inputs(task, {}, _reader=reader)
        self.assertEqual(inputs['input']['files'], {'repository:AGENTS.md': 'Use the declared rules.\n'})
        reader.assert_called_once_with('repository:AGENTS.md', task['readable']['repository:AGENTS.md'])
        contents['repository:AGENTS.md'] = b'Changed.'
        with self.assertRaisesRegex(binding.BindingError, 'changed since admission'):
            binding.validate_inputs(task, {}, _reader=reader)
        task['readable']['repository:AGENTS.md'] = hashlib.sha256(b'\xff').hexdigest()
        contents['repository:AGENTS.md'] = b'\xff'
        with self.assertRaisesRegex(binding.BindingError, 'not UTF-8'):
            binding.validate_inputs(task, {}, _reader=reader)


class Definition(IsolatedRules):
    def test_captured_definition_conversion_rejects_changed_or_missing_bytes(self):
        source = (b'name = "validator"\ndescription = "Check input."\n'
                  b'developer_instructions = "Return a verdict."\n')
        expected = (b'name: "validator"\ndescription: "Check input."\n'
                    b'instructions: "Return a verdict."\ntool-policy: "read-only"\n')
        assets = {'bootstrap/configuration-validator.toml': source, binding.DEFINITION: expected}
        reader = Mock(side_effect=lambda name: assets[name])
        with patch.object(admission, 'BOOTSTRAP_SHA256', hashlib.sha256(source).hexdigest()):
            self.assertEqual(binding.check_definition(Path('/unit/install'), read_asset=reader),
                             hashlib.sha256(expected).hexdigest())
            self.assertEqual([call.args[0] for call in reader.call_args_list], list(assets))
            assets[binding.DEFINITION] += b'changed'
            with self.assertRaisesRegex(binding.BindingError, 'pinned bootstrap'):
                binding.check_definition(Path('/unit/install'), read_asset=reader)
            del assets[binding.DEFINITION]
            with self.assertRaisesRegex(binding.BindingError, 'pinned bootstrap'):
                binding.check_definition(Path('/unit/install'), read_asset=reader)


class Gates(IsolatedRules):
    def test_gate_states_map_and_answers_remain_evidence_bound(self):
        original = {'gate_id': 'gate-1', 'evidence_id': 'evidence-1', 'prompt': 'Clarify.',
                    'payload': {'request_id': 'request-1', 'assessment': {'question': 'Which change?'}},
                    'state': 'pending', 'answer': None}
        waiting = binding.gate(original, 'request-1')
        self.assertEqual((waiting['status'], waiting['answer']), ('waiting', None))
        for state in ('accepted', 'consumed'):
            answered = {**original, 'state': state, 'answer': {
                'evidence_id': 'evidence-1', 'answer_id': 'answer-1', 'value': {'action': 'reject'}}}
            result = binding.gate(answered, 'request-1')
            self.assertEqual((result['status'], result['answer']),
                             ('answered', {'answer_id': 'answer-1', 'value': {'action': 'reject'}}))
            answered['answer']['evidence_id'] = 'foreign'
            with self.assertRaisesRegex(binding.BindingError, 'not pinned'):
                binding.gate(answered, 'request-1')
        for state in ('canceled', 'replaced'):
            self.assertIsNone(binding.gate({**original, 'state': state}, 'request-1'))
        for value in ({**original, 'state': 'unknown'}, {**original, 'payload': None},
                      {**original, 'payload': {**original['payload'], 'extra': True}}):
            with self.subTest(value=value), self.assertRaises(binding.BindingError):
                binding.gate(value, 'request-1')


if __name__ == '__main__':
    unittest.main()
