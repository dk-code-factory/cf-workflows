"""Controlled inspection/fence decisions using literal sources and read ports.

Source parsing and native controls execute unchanged. These scripted inspection
observations assert policy behavior and grant no runtime qualification.
"""
import copy
import hashlib
from dataclasses import FrozenInstanceError
from pathlib import Path
import unittest
from unittest.mock import patch

from tests.test_native_materialization_rules import materialization_values
from prfix import controlled_runtime as runtime, native_controls, native_control_contract, initial_candidate

rc = runtime.rc
SOURCE, ACTIONS = Path('/unit/source'), Path('/unit/actions')


def controlled_values():
    _, _, _, bindings, _, manifest, files = materialization_values([
        {'model': 'fixture-model', 'reasoning_effort': 'low'}])
    binding = bindings[0]; control = binding['native_control']
    task = {'id': binding['occurrence'], 'kind': 'review', 'writes': False, 'skill': 'review',
        'definition': 'reviewer', 'definition_digest': control['base_sha256'],
        'assignment': 'Independently review the exact scope.', 'agent': copy.deepcopy(control['requested'])}
    task['native_control'] = native_controls._project_task(task, task['agent'], manifest)
    plan = {'format': 'cf-task-assignment-v1', 'instructions': 'Review the exact original request.',
            'tasks': [task], 'stages': [{'kind': 'reviews'}], 'turns': 8, 'settings': {}, 'authorizations': {}}
    assignment = {'format': plan['format'], 'claim': 'original-claim', 'task': copy.deepcopy(task),
        'snapshot': {'head': 'a' * 40}, 'instructions': plan['instructions'], 'settings': {}, 'findings': [],
        'verified_existing_fixes': [], 'payload': {'original': ['preserved']}, 'invocation': 0,
        'authorization': {}, 'report_contract': {}}
    reference = 'artifacts/' + native_controls.digest(plan) + '.json'
    call = {'plan': reference, 'claim': assignment['claim'], 'mode': 'initial', 'definition': 'reviewer', 'agent': '',
        'prompt': initial_candidate.original_prompt(task), 'task_input': copy.deepcopy(assignment), 'round': 0,
        'publication': '', 'turns': 8}
    inputs = {'task': task['id'], 'plan': reference, 'turns': 8, 'payload': copy.deepcopy(assignment['payload'])}
    projection = native_controls._project_call_manifest(plan, task, assignment, call, inputs, manifest)
    mounted = {name.removeprefix('workflows/'): (0o555 if mode & 0o111 else 0o444, raw)
        for name, (mode, raw) in files.items() if name == 'workflows/native.yml' or
        name.startswith(('workflows/helpers/', 'workflows/agents/'))}
    context = {'run_id': 'a' * 32, 'job_id': 'action', 'step_id': 'action', 'iteration': 0,
        'attempt_id': 'original-attempt', 'attempt': 1, 'generation': 1, 'operation_key': 'original-operation',
        'execution_fingerprint': 'f' * 64}
    owner = {'run_id': 'b' * 32, 'generation': 3}
    envelope = {'protocol': 'action-v1', 'phase': 'execute', 'context': context, 'runtime_owner': owner,
        'input': {'operation': 'claim', 'payload': {}}, 'task_state': {'socket': '/engine-task-state/rpc.sock', 'token': 'c' * 64},
        'caller_deadline': {'version': 1, 'clock': 'linux-clock-monotonic-v1', 'end_ns': 105_000_000_000,
            'scope': {'phase': 'execute', 'context': {k: v for k, v in context.items() if k != 'execution_fingerprint'},
                      'runtime_owner': copy.deepcopy(owner)}}}
    before = {'version': 1, 'phase': 'execute', 'original_action': {'workflow': 'workflows/helper.yml',
        **{k: v for k, v in context.items() if k not in ('execution_fingerprint', 'operation_key')}},
        'runtime_owner': owner, 'root_run_id': 'd' * 32, 'native_plan_identity': 'e' * 64,
        'package': {'name': 'cf-workflows', 'version': '1.0', 'engine_version': 'unit-version', 'skill': 'dk-pr-fix',
            'workflow': 'workflows/main.yml', 'digest': '1' * 64, 'host_digest': '2' * 64},
        'provenance': {'version': 1, 'purpose': 'workflow', 'request_id': 'original-request',
            'request_digest': '3' * 64, 'workspace_digest': '4' * 64, 'source_digest': '5' * 64,
            'host_digest': '2' * 64, 'skill': 'dk-pr-fix'}}
    return files, mounted, (plan, task, assignment, call), inputs, projection, envelope, before


class ControlledRuntimeRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('controlled runtime attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        for name, value in (('monotonic', 100.0), ('monotonic_ns', 100_000_000_000)):
            clock = patch.object(rc.time, name, return_value=value); clock.start(); self.addCleanup(clock.stop)
        (self.files, self.mounted, self.args, self.inputs, self.projection,
         self.envelope, self.before) = controlled_values()
        self.calls, self.reads = [], []
        self.injury = None
        read = patch.object(native_controls, '_files', side_effect=self.read_inventory)
        read.start(); self.addCleanup(read.stop)
        read = patch.object(rc, '_read_file', side_effect=self.read_file)
        read.start(); self.addCleanup(read.stop)
        rpc = patch.object(rc, '_rpc', side_effect=self.rpc)
        rpc.start(); self.addCleanup(rpc.stop)

    def read_inventory(self, root):
        self.reads.append(root)
        if root == SOURCE: return copy.deepcopy(self.files)
        if root == ACTIONS:
            mounted = copy.deepcopy(self.mounted)
            if self.injury == 'source-after' and len(self.calls) == 3:
                mounted['native.yml'] = (0o644, mounted['native.yml'][1])
            return mounted
        raise AssertionError('unexpected inventory root')

    def read_file(self, root, relative):
        self.assertEqual(root, ACTIONS)
        self.assertIn(relative, (self.projection['definition_path'].removeprefix('workflows/'),
                                 'helpers/prfix/native_control_contract.json'))
        return self.mounted[relative][1]

    def port(self, carried=True):
        envelope = copy.deepcopy(self.envelope)
        if not carried: envelope.pop('caller_deadline')
        return rc.RuntimeComponentPort.from_engine_envelope(envelope)

    def evidence(self, query):
        component = query['component']; inputs = component['inputs']
        contract = rc.strict_json(self.files[native_control_contract.PATH][1])
        raw = self.files[self.projection['definition_path']][1]
        return {'version': 1, 'kind': 'helper-component-controls-v1', 'execution_authority': 'none',
            'task_payload': 'not_validated', 'current_run': copy.deepcopy(self.before),
            'coordinate': component['workflow'] + '/jobs/' + component['job'] + '/steps/' + str(component['step']),
            'component_file_sha256': contract['native_sha256'], 'inputs_digest': rc._digest(rc._QUERY_DOMAIN, rc.go_json(inputs)),
            'controls': {'status': 'controls_admitted', 'definition_sha256': self.projection['definition_sha256'],
                'definition_digest': rc.definition_digest(raw), 'output_digest': rc.output_digest({
                    'format': 'json', 'schema': contract['output_contract']}),
                'selected_role': 'reader', 'selected_runtime': 'fixture-runtime@1',
                'effective_controls': {'model': 'fixture-model', 'effort': 'low', 'native_tools': ['read'],
                    'broker_grants': [], 'turns': inputs['turns'], 'turn_ceiling': 16, 'formatting_tool': True},
                'scoped': {'version': 1, 'status': 'admitted', 'skill_status': 'none', 'identity': '6' * 64,
                    'runtime_identity': '7' * 64, 'workspace_identity': '8' * 64}}}

    def rpc(self, descriptor, query, deadline):
        self.assertEqual(descriptor, self.port()._descriptor)
        self.calls.append((copy.deepcopy(query), deadline))
        if query['operation'] == 'get_current_run':
            result = copy.deepcopy(self.before)
            if self.injury == 'after' and len(self.calls) == 3: result['runtime_owner']['generation'] += 1
            return result
        self.assertEqual(query['operation'], 'inspect_component_controls_v1')
        result = self.evidence(query); controls = result['controls']; injury = self.injury
        if injury == 'coordinate': result['coordinate'] += 'foreign'
        elif injury == 'native': result['component_file_sha256'] = '0' * 64
        elif injury == 'inputs': result['inputs_digest'] = '0' * 64
        elif injury == 'version': result['version'] = True
        elif injury == 'authority': result['execution_authority'] = 'execute'
        elif injury == 'role': controls['selected_role'] = 'foreign role'
        elif injury == 'definition': controls['definition_sha256'] = '0' * 64
        elif injury == 'output': controls['output_digest'] = '0' * 64
        elif injury == 'model': controls['effective_controls']['model'] = 'foreign'
        elif injury == 'effort': controls['effective_controls']['effort'] = 'high'
        elif injury == 'profile': controls['effective_controls']['effort_profile'] = 'foreign'
        elif injury == 'null-profile': controls['effective_controls']['effort_profile'] = None
        elif injury == 'turns': controls['effective_controls']['turns'] += 1
        elif injury == 'skill': controls['scoped']['skill_status'] = 'admitted'
        elif injury == 'current': result['current_run']['native_plan_identity'] = '0' * 64
        return result

    def inspect(self, port=None, args=None):
        return runtime.inspect(self.port() if port is None else port, *(self.args if args is None else args),
            original_inputs=self.inputs, _source_root=SOURCE, _actions_root=ACTIONS)

    def test_foreign_controls_owner_and_source_changes_refuse(self):
        self.assertIs(type(self.inspect()), runtime.ControlledInitialEvidence)
        for injury in ('coordinate', 'native', 'inputs', 'version', 'authority', 'role', 'definition',
                       'output', 'model', 'effort', 'profile', 'null-profile', 'turns', 'skill', 'current', 'after', 'source-after'):
            self.injury = injury; self.calls.clear()
            with self.subTest(injury=injury), self.assertRaises(rc.RuntimeUnavailable): self.inspect()

    def test_missing_original_deadline_source_or_original_assignment_refuses_before_rpc(self):
        with self.assertRaises(rc.RuntimeUnavailable): self.inspect(port=self.port(carried=False))
        self.assertEqual(self.calls, []); self.assertEqual(self.reads, [])
        for injury in ('assignment', 'selected-skill'):
            args = copy.deepcopy(self.args)
            if injury == 'assignment': args[2]['payload']['foreign'] = True
            else: args[1]['supplied_skill'] = {'directory': 'foreign'}
            with self.subTest(injury=injury), self.assertRaises(rc.RuntimeUnavailable): self.inspect(args=args)
        self.assertEqual(self.calls, [])
        self.assertIs(type(self.inspect()), runtime.ControlledInitialEvidence)

    def test_closed_controlled_fence_seals_only_read_evidence_with_one_original_end(self):
        port = self.port(); checked = self.inspect(port=port)
        self.assertEqual(rc.strict_json(checked.projection_json), self.projection)
        self.assertEqual(rc.strict_json(checked.source_json)['execution_authority'], 'none')
        self.assertEqual(rc.strict_json(checked.evidence_json)['execution_authority'], 'none')
        self.assertEqual([q['operation'] for q, _ in self.calls],
                         ['get_current_run', 'inspect_component_controls_v1', 'get_current_run'])
        self.assertEqual(self.calls[1][0]['component']['inputs'], self.projection['delivery_call'])
        self.assertEqual({end for _, end in self.calls}, {102.0})
        self.assertLessEqual(self.calls[0][1], port._caller_end_ns / 1_000_000_000)
        self.assertEqual(self.reads, [SOURCE, SOURCE, ACTIONS, SOURCE, SOURCE, ACTIONS, SOURCE])
        with self.assertRaises(rc.RuntimeUnavailable): runtime.ControlledInitialEvidence(b'{}', b'{}', b'{}')
        with self.assertRaises(FrozenInstanceError): checked.source_json = b'foreign'
        self.assertFalse(hasattr(checked, 'reuse_allowed'))

    def test_pinned_claude_high_profile_requires_exact_model_runtime_and_effort(self):
        inputs = self.projection['delivery_call']
        raw = self.files[self.projection['definition_path']][1].replace(b'reasoning-effort: "low"', b'reasoning-effort: "high"')
        raw += b'model: "claude-sonnet-4-6"\n'
        contract = rc.strict_json(self.files[native_control_contract.PATH][1])
        controls = self.evidence({'component': {**self.projection['prospective_component'], 'inputs': inputs}})['controls']
        controls.update(selected_runtime='claude-sdk@0.3.332',
                        definition_sha256=hashlib.sha256(raw).hexdigest(),
                        definition_digest=rc.definition_digest(raw))
        controls['effective_controls'].update(model='claude-sonnet-4-6', effort='high', effort_profile=runtime._CLAUDE_HIGH)
        saved = copy.deepcopy(controls)
        self.assertIsNone(runtime._controls(controls, raw, contract, inputs, None, self.before['provenance']))
        self.assertEqual(controls, saved)
        for injury in ('missing', 'null', 'foreign', 'runtime', 'model', 'effort'):
            changed = copy.deepcopy(controls); effective = changed['effective_controls']
            if injury == 'missing': effective.pop('effort_profile')
            elif injury == 'null': effective['effort_profile'] = None
            elif injury == 'foreign': effective['effort_profile'] = 'foreign'
            elif injury == 'runtime': changed['selected_runtime'] = 'foreign-runtime'
            elif injury == 'model': effective['model'] = 'foreign-model'
            else: effective['effort'] = 'low'
            with self.subTest(injury=injury), self.assertRaises(rc.RuntimeUnavailable):
                runtime._controls(changed, raw, contract, inputs, None, self.before['provenance'])

    def test_expiry_during_component_or_final_fence_discards_evidence(self):
        for position in (2, 3):
            self.calls.clear()
            original = self.rpc
            def expire(descriptor, query, deadline):
                result = original(descriptor, query, deadline)
                if len(self.calls) == position:
                    rc.time.monotonic.return_value = 103.0
                return result
            with patch.object(rc, '_rpc', side_effect=expire), self.assertRaises(rc.RuntimeUnavailable): self.inspect()
            rc.time.monotonic.return_value = 100.0
