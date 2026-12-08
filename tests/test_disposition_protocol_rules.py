"""Private disposition protocol identities on literal authenticated read values."""
import copy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import tests.dk_pr_fix
from prfix import capture, issue_native_handles as handles, issue_prior_finalizer as prior, runtime_controls as runtime


def protocol_values(phase='bindings'):
    context = {'run_id': 'a' * 32, 'job_id': handles.JOB, 'step_id': handles.DISPOSE_STEP,
        'iteration': 1, 'attempt_id': 'd' * 32, 'attempt': 1, 'generation': 1,
        'operation_key': 'original-dispose', 'execution_fingerprint': 'b' * 64}
    runtime_owner = {'run_id': 'a' * 32, 'generation': 2}
    inputs = {'plan': 'artifacts/' + '1' * 64 + '.json', 'task': 'alternatives-original',
        'terminal': 'artifacts/' + '2' * 64 + '.json'}
    envelope = {'protocol': 'action-v1', 'phase': phase, 'context': context,
        'runtime_owner': runtime_owner, 'input': {'operation': prior.OPERATION, 'payload': inputs},
        'task_state': {'socket': '/engine-task-state/rpc.sock', 'token': 'c' * 64},
        'caller_deadline': {'version': 1, 'clock': 'linux-clock-monotonic-v1', 'end_ns': 102_000_000_000,
            'scope': {'phase': phase, 'context': {key: item for key, item in context.items()
                if key != 'execution_fingerprint'}, 'runtime_owner': copy.deepcopy(runtime_owner)}}}
    owner = {'root_run_id': context['run_id'], 'native_plan_identity': '3' * 64,
        'package': {'workflow': handles.ROOT, 'digest': '4' * 64}, 'provenance': {'capture': 'original'}}
    current = {'version': 1, 'phase': phase, 'original_action': {'workflow': handles.ROOT,
        **{key: context[key] for key in ('run_id', 'job_id', 'step_id', 'iteration', 'attempt_id', 'attempt', 'generation')}},
        'runtime_owner': runtime_owner, **copy.deepcopy(owner)}
    action = {**current['original_action'], 'step_id': handles.STEP, 'attempt_id': 'e' * 32}
    native = {'version': 1, 'kind': 'helper-native-handles-v1', 'execution_authority': 'none',
        'current_run': {**copy.deepcopy(current), 'original_action': action}, 'scope_digest': '5' * 64,
        'capture_identity': '6' * 64, 'finalized': True, 'handles': [{
            'run_id': 'f' * 32, 'workflow': handles.STAGE, 'job': 'native', 'step': 'stage', 'iteration': 1,
            'attempt_id': '7' * 32, 'attempt': 1, 'agent': 'agent_' + '8' * 32, 'attempt_status': 'succeeded',
            'message_owner_attempt_id': '7' * 32, 'worker_present': True, 'closed': True,
            'messages': [{'message_id': '9' * 32, 'sequence': 1, 'generation': 1, 'status': 'succeeded',
                'session_fingerprint': 'a' * 64, 'result_sha256': 'b' * 64, 'terminal': True, 'cleanup_confirmed': True}]}]}
    proof = {'version': 1, 'kind': 'helper-prior-finalizer-v1', 'execution_authority': 'none',
        'current_run': current, 'finalizer_action': action, 'native_handles': native}
    return envelope, inputs, owner, current, proof


class DispositionProtocolRules(unittest.TestCase):
    def setUp(self):
        clock = patch.object(runtime, 'time', SimpleNamespace(monotonic=lambda: 100., monotonic_ns=lambda: 100_000_000_000))
        clock.start(); self.addCleanup(clock.stop)
        self.envelope, self.inputs, self.owner, self.current, self.proof = protocol_values()

    def test_preadmission_bindings_uses_only_actual_current_dispose_identity(self):
        def read(descriptor, query, deadline):
            self.assertEqual(descriptor, self.envelope['task_state'])
            self.assertEqual(query, {'operation': 'get_current_run'})
            self.assertLessEqual(deadline, 102.); self.assertGreater(deadline, 101.999)
            return copy.deepcopy(self.current)
        with patch.object(runtime, '_rpc', side_effect=read) as rpc:
            result = handles.inspect_current(self.envelope, self.owner, step=handles.DISPOSE_STEP)
            self.assertEqual(result, self.current); rpc.assert_called_once()

    def test_foreign_source_owner_or_dispose_coordinate_cannot_pass_current_identity_read(self):
        with patch.object(runtime, '_rpc', return_value=self.current):
            handles.inspect_current(self.envelope, self.owner, step=handles.DISPOSE_STEP)
        for injury in ('owner', 'root', 'plan', 'package', 'provenance', 'coordinate'):
            current = copy.deepcopy(self.current)
            if injury == 'owner': current['runtime_owner']['generation'] += 1
            elif injury == 'root': current['root_run_id'] = '0' * 32
            elif injury == 'plan': current['native_plan_identity'] = '0' * 64
            elif injury == 'package': current['package']['digest'] = '0' * 64
            elif injury == 'provenance': current['provenance']['capture'] = 'foreign'
            else: current['original_action']['step_id'] = handles.STEP
            with self.subTest(injury=injury), patch.object(runtime, '_rpc', return_value=current), self.assertRaises(runtime.RuntimeUnavailable):
                handles.inspect_current(self.envelope, self.owner, step=handles.DISPOSE_STEP)

    def test_original_phase_payload_coordinate_and_deadline_carrier_are_exact(self):
        for phase in ('bindings', 'execute', 'reconcile', 'validate_checkpoint'):
            envelope, inputs, *_ = protocol_values(phase)
            prior.envelope(envelope, inputs)
        for injury in ('operation', 'payload', 'extra', 'coordinate', 'deadline', 'scope'):
            envelope = copy.deepcopy(self.envelope)
            if injury == 'operation': envelope['input']['operation'] = 'foreign'
            elif injury == 'payload': envelope['input']['payload']['terminal'] = 'foreign'
            elif injury == 'extra': envelope['input']['payload']['authority'] = 'dispose'
            elif injury == 'coordinate':
                envelope['context']['step_id'] = handles.STEP
                envelope['caller_deadline']['scope']['context']['step_id'] = handles.STEP
            elif injury == 'deadline': envelope['caller_deadline']['end_ns'] = 1
            else: envelope['caller_deadline']['scope']['runtime_owner']['generation'] += 1
            inputs = envelope['input']['payload'] if injury == 'extra' else self.inputs
            with self.subTest(injury=injury), self.assertRaises(runtime.RuntimeUnavailable): prior.envelope(envelope, inputs)

    def test_unfinalized_or_foreign_prior_proof_cannot_replace_fresh_authenticated_closure(self):
        value = prior.decode(self.proof, self.envelope, self.owner)
        self.assertTrue(value.native_handles.finalized)
        for injury in ('unfinalized', 'action', 'message', 'worker', 'source'):
            proof = copy.deepcopy(self.proof)
            if injury == 'unfinalized': proof['native_handles']['finalized'] = False
            elif injury == 'action': proof['finalizer_action']['attempt_id'] = self.envelope['context']['attempt_id']
            elif injury == 'message': proof['native_handles']['handles'][0]['messages'][0]['cleanup_confirmed'] = False
            elif injury == 'worker': proof['native_handles']['handles'][0]['closed'] = False
            else: proof['native_handles']['current_run']['native_plan_identity'] = '0' * 64
            with self.subTest(injury=injury), self.assertRaises(runtime.RuntimeUnavailable):
                prior.decode(proof, self.envelope, self.owner)
