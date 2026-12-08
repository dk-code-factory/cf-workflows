"""Configuration binding rules with memory assets and session-result ports.

No repository, installation, ledger, workflow or native session is constructed.
The real definition checks, input codec, result codec and policy guard execute.
"""
import copy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

from cf_workflows import admission, configuration, configuration_binding as binding, semantic, validator_binding

INSTALL = Path('/unit/configuration-install')
DEFINITION = b'name: leaf\ndescription: Unit role\ninstructions: Inspect the exact assignment.\n'
ENABLE = ({'op': 'add_scope', 'scope': 'repo', 'selector': {'kind': 'repository', 'id': 'github.com/owner/repo'}},
          {'op': 'set_permission', 'scope': 'repo', 'action': 'push', 'value': True})


def task_values(mode='change'):
    return {'skill': 'cf-workflows:dk-config', 'mode': mode, 'role': 'leaf', 'agent': 'configured-reader',
        'provider': admission.CLAUDE_PROVIDER, 'definition_sha256': hashlib.sha256(DEFINITION).hexdigest(),
        'claim': 'original-claim', 'readable': {}, 'context': {}}


def policy_receipt():
    return {'grant': {'mode': 'read-only', 'provider': admission.CLAUDE_PROVIDER,
        'profile': semantic.VALIDATOR_POLICY_PROFILE, 'native_tools': []},
        'agent': 'agent-ref-1', 'invocation_id': 'message-original', 'task_attempt_id': 'attempt-original',
        'session_fingerprint': 'b' * 64, 'formatting_tool': True}


def change_result():
    return {'outcome': 'proposal', 'summary': 'Exact change as asked.',
        'operations': [json.dumps(item) for item in ENABLE], 'questions': [], 'resolutions': []}


def outcome_values(mode='change', **step_changes):
    return {'run_id': 'original-run', 'status': 'succeeded', 'outputs': {mode: {
        'agent': 'agent-ref-1', 'provider': admission.CLAUDE_PROVIDER, 'structured': change_result(),
        'tool_policy': policy_receipt(), **step_changes}}}


class BindingRules(unittest.TestCase):
    def setUp(self):
        self.assets = {binding.ADMITTED_DEFINITION: DEFINITION, binding.DEFINITION: DEFINITION + binding.POLICY}
        self.reader = Mock(side_effect=lambda name: self.assets[name])

    def transport(self, outcome=None):
        engine = Mock(spec=['run'])
        engine.run.return_value = outcome_values() if outcome is None else outcome
        return binding.EngineTransport(engine, {}, install=INSTALL, read_asset=self.reader)

    def run_result(self, task, outcome):
        raw = binding.session(task, outcome)
        return configuration.run_session(SimpleNamespace(native_session=lambda _: raw), task)

    def test_valid_definition_and_inputs_use_exact_memory_assets(self):
        task = task_values()
        transport = self.transport()
        observed = transport.native_session(task)
        self.assertEqual(observed['output']['operations'], list(ENABLE))
        self.assertEqual(self.reader.call_args_list, [call(binding.ADMITTED_DEFINITION),
                                                    call(binding.DEFINITION)])
        transport.engine.run.assert_called_once_with(binding.SESSION_WORKFLOWS['change'],
            {'prompt': binding.PROMPTS['change'], 'model': '', 'input': {'assignment': task, 'files': {}}}, task['claim'])

    def test_unsupported_provider_blocks_before_native_dispatch(self):
        transport = self.transport()
        task = {**task_values(), 'provider': 'fixture-provider'}
        with self.assertRaisesRegex(validator_binding.BindingError, 'local Claude SDK provider'):
            transport.native_session(task)
        transport.engine.run.assert_not_called()
        self.reader.assert_not_called()

    def test_broad_malformed_and_foreign_controller_policies_cannot_authorize_reports_or_writes(self):
        task = task_values()
        self.assertEqual(self.run_result(task, outcome_values())[2]['operations'], list(ENABLE))
        changes = [lambda value: value.clear(),
                   lambda value: value.update(agent='foreign-agent'),
                   lambda value: value.update(invocation_id=''),
                   lambda value: value.update(task_attempt_id=''),
                   lambda value: value.update(session_fingerprint='invalid'),
                   lambda value: value.update(formatting_tool=False),
                   lambda value: value['grant'].update(profile='unknown'),
                   lambda value: value['grant'].update(profile='fixture-local-claude-read-only-v1'),
                   lambda value: value['grant'].update(provider='codex-app-server'),
                   lambda value: value['grant'].update(native_tools=['Read']),
                   lambda value: value['grant'].update(native_tools=['Bash'])]
        for number, mutate in enumerate(changes):
            outcome = outcome_values()
            mutate(outcome['outputs']['change']['tool_policy'])
            with self.subTest(case=number), self.assertRaises(configuration.Blocked) as caught:
                self.run_result(task, outcome)
            self.assertTrue(caught.exception.path.startswith('session.observation.tool_policy'))

    def test_business_output_and_hypothetical_operations_cannot_attest_controller_policy(self):
        task = task_values()
        for output in ({**change_result(), 'tool_policy': policy_receipt()}, change_result()):
            outcome = outcome_values(structured=output, operations=[], tool_policy=None)
            raw = binding.session(task, outcome)
            self.assertIsNone(raw['observation']['operations'])
            self.assertIsNone(raw['observation']['tool_policy'])
            with self.assertRaises(configuration.Blocked) as caught:
                configuration.run_session(SimpleNamespace(native_session=lambda _: raw), task)
            self.assertEqual(caught.exception.path, 'session.observation.operations')

    def test_generic_policy_receipt_rejects_contradictory_observed_operations(self):
        task = task_values('explain')
        observation = {'session_id': 'agent-ref-1', 'agent': task['agent'], 'role': task['role'],
            'definition_sha256': task['definition_sha256'], 'skills_loaded': [], 'operations': None,
            'claim': task['claim'], 'tool_policy': policy_receipt()}
        raw = {'result_ref': 'native-1', 'output': {}, 'observation': observation}
        for operations in (None, []):
            observation['operations'] = operations
            self.assertEqual(configuration.run_session(SimpleNamespace(native_session=lambda _: raw), task),
                             ('native-1', 'agent-ref-1', {}))
        for operations in ([{'kind': 'read', 'target': 'repository:AGENTS.md'}],
                           [{'kind': 'command', 'target': 'make'}], {}):
            observation['operations'] = operations
            with self.subTest(operations=operations), self.assertRaisesRegex(configuration.Blocked, 'contradicts'):
                configuration.run_session(SimpleNamespace(native_session=lambda _: raw), task)

    def test_retained_reference_binds_original_policy_attempt(self):
        task = task_values()
        outcome = outcome_values()
        first = binding.session(task, outcome)['result_ref']
        outcome['outputs']['change']['tool_policy']['task_attempt_id'] = 'another-original-attempt'
        self.assertNotEqual(binding.session(task, outcome)['result_ref'], first)
        self.assertEqual(binding.session(task, copy.deepcopy(outcome))['result_ref'],
                         binding.session(task, outcome)['result_ref'])

    def test_model_control_is_the_step_model_and_must_be_reported(self):
        task = {**task_values(), 'native': {'model': 'chosen-model'}}
        outcome = outcome_values(model='chosen-model')
        transport = self.transport(outcome)
        raw = transport.native_session(task)
        self.assertEqual(transport.engine.run.call_args.args[1]['model'], 'chosen-model')
        self.assertEqual(raw['observation']['native'], {'model': 'chosen-model'})
        for name, model in (('unreported', None), ('another model', 'different-model')):
            with self.subTest(name=name), self.assertRaisesRegex(validator_binding.BindingError, 'chosen model'):
                binding.session(task, outcome_values(model=model))
        transport = self.transport()
        with self.assertRaisesRegex(validator_binding.BindingError, 'reasoning effort'):
            transport.native_session({**task_values(), 'native': {'reasoning_effort': 'high'}})
        transport.engine.run.assert_not_called()

    def test_definition_mode_mailbox_provider_and_output_checks_block(self):
        task = task_values()
        cases = [('another definition', {**task, 'definition_sha256': '0' * 64}, 'leaf definition differs'),
            ('another role', {**task, 'role': 'fixer'}, 'leaf role only'),
            ('mode outside entry', {**task, 'skill': 'cf-workflows:dk-preferences', 'mode': 'explain'},
             'no installed configuration workflow'),
            ('unknown entry', {**task, 'skill': 'cf-workflows:dk-pr-fix'}, 'no installed configuration workflow'),
            ('oversized input', {**task, 'context': {'blob': 'x' * validator_binding.MAILBOX}}, 'mailbox'),
            ('reasoning effort', {**task, 'native': {'reasoning_effort': 'low'}}, 'reasoning effort')]
        for name, changed, message in cases:
            transport = self.transport()
            with self.subTest(name=name), self.assertRaisesRegex(validator_binding.BindingError, message):
                transport.native_session(changed)
            transport.engine.run.assert_not_called()
        outcome = outcome_values(tool_policy=None)
        self.assertEqual(binding.session(task, outcome)['output']['operations'], list(ENABLE))
        self.assertIsNone(binding.session(task, outcome)['observation']['operations'])
        step = outcome['outputs']['change']
        cases = [('failed run', {**outcome, 'status': 'failed'}, 'did not succeed'),
            ('another mode', {**outcome, 'outputs': {'explain': step}}, 'no agent'),
            ('another provider', {**outcome, 'outputs': {'change': {**step, 'provider': 'other'}}}, 'another provider'),
            ('object operations', {**outcome, 'outputs': {'change': {**step, 'structured': {
                **change_result(), 'operations': list(ENABLE)}}}}, 'JSON strings'),
            ('invalid JSON', {**outcome, 'outputs': {'change': {**step, 'structured': {
                **change_result(), 'operations': ['{']}}}}, 'not JSON')]
        for name, broken, message in cases:
            with self.subTest(name=name), self.assertRaisesRegex(validator_binding.BindingError, message):
                binding.session(task, broken)

    def test_policy_wrapper_is_exact_and_reader_failure_has_no_filesystem_fallback(self):
        task = task_values()
        for content in (DEFINITION, DEFINITION + b'tool-policy: "write"\n', DEFINITION + binding.POLICY + b'\n'):
            self.assets[binding.DEFINITION] = content
            with self.subTest(content=content), self.assertRaisesRegex(validator_binding.BindingError, 'policy definition differs'):
                binding.check_definition(task, INSTALL, read_asset=self.reader)
        self.assets[binding.DEFINITION] = DEFINITION + binding.POLICY
        binding.check_definition(task, INSTALL, read_asset=self.reader)
        for missing in (binding.DEFINITION, binding.ADMITTED_DEFINITION):
            with self.subTest(missing=missing):
                assets = {name: content for name, content in self.assets.items() if name != missing}
                with self.assertRaises(validator_binding.BindingError):
                    binding.check_definition(task, INSTALL, read_asset=lambda name: assets[name])

    def test_readable_inputs_use_the_real_digest_and_utf8_decoder(self):
        content = b'Exact unit source.\n'
        task = {**task_values(), 'readable': {'repository:AGENTS.md': hashlib.sha256(content).hexdigest()}}
        with patch.object(admission, 'read_file', return_value=content) as reader:
            inputs = binding.session_inputs(task, {'repository': Path('/unit/repository')})
        self.assertEqual(inputs['input']['files'], {'repository:AGENTS.md': content.decode()})
        reader.assert_called_once_with(Path('/unit/repository'), 'AGENTS.md', 'readable.repository:AGENTS.md')
        with patch.object(admission, 'read_file', return_value=b'Changed'):
            with self.assertRaisesRegex(validator_binding.BindingError, 'changed since admission'):
                binding.session_inputs(task, {'repository': Path('/unit/repository')})
        task['readable']['repository:AGENTS.md'] = hashlib.sha256(b'\xff').hexdigest()
        with patch.object(admission, 'read_file', return_value=b'\xff'):
            with self.assertRaisesRegex(validator_binding.BindingError, 'not UTF-8'):
                binding.session_inputs(task, {'repository': Path('/unit/repository')})

    def test_json_operation_decoding_is_closed_and_does_not_mutate_the_original(self):
        task = task_values()
        result = change_result()
        saved = copy.deepcopy(result)
        self.assertEqual(binding.output(task, result)['operations'], list(ENABLE))
        self.assertEqual(result, saved)
        for operations in (None, {}, [{}], ['{"x":1,"x":2}'], ['{"x":NaN}'], ['{"x":1e999}']):
            with self.subTest(operations=operations), self.assertRaises(validator_binding.BindingError):
                binding.output(task, {**result, 'operations': operations})
        for mode in ('onboard', 'explain'):
            self.assertIs(binding.output({**task, 'mode': mode}, result), result)

    def test_entry_mode_selection_is_exact_without_a_session(self):
        for skill, (_, modes) in binding.WORKFLOWS.items():
            for mode in ('onboard', 'explain', 'change'):
                task = {**task_values(mode), 'skill': skill}
                if mode in modes:
                    self.assertEqual(binding.workflow(task), 'workflows/configure-' + mode + '.yml')
                else:
                    with self.assertRaises(validator_binding.BindingError):
                        binding.workflow(task)
