"""Replay envelope and durable native-message rules without a workflow or ledger.

The context and retained native delivery are literal values. All parsing,
source-current, delivery, scope and replay identity validators execute directly.
"""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import tests.dk_pr_fix  # Import path only; no integration fixture modules.
from prfix import core
from prfix import native_accept_source as source
from prfix import ordinary_checklist_replay as replay
from prfix import runtime_controls as rc


ROOT = Path('/unit/checklist-replay')


def replay_values(phase='reconcile'):
    action = {'run_id': 'a' * 32, 'job_id': 'accept', 'step_id': 'accepted', 'iteration': 0,
        'attempt_id': 'accept-original', 'attempt': 1, 'generation': 1,
        'operation_key': 'accept-operation', 'execution_fingerprint': 'b' * 64}
    owner = {'run_id': 'c' * 32, 'generation': 2}
    report = {'complete': True}
    selected = {'agent': 'agent_' + 'd' * 32, 'report': report, 'status': 'succeeded',
        'error': '', 'failure_class': '', 'unsafe_failure_class': ''}
    wire = {'plan': 'artifacts/' + '1' * 64 + '.json', 'claim': 'claim-original', 'mode': 'checklist',
        'round': 1, 'publication': '', 'results': {'initial': {'status': 'skipped', 'output': {}},
            'retry': {'status': 'skipped', 'output': {}}, 'checklist': {'status': 'succeeded', 'output': selected}}}
    envelope = {'protocol': 'action-v1', 'phase': phase, 'context': action, 'runtime_owner': owner,
        'input': wire, 'task_state': {'socket': '/engine-task-state/rpc.sock', 'token': '2' * 64},
        'caller_deadline': {'version': 1, 'clock': 'linux-clock-monotonic-v1', 'end_ns': 2_000_000_000,
            'scope': {'phase': phase, 'context': {k: v for k, v in action.items()
                if k != 'execution_fingerprint'}, 'runtime_owner': copy.deepcopy(owner)}}}
    before = {'version': 1, 'phase': phase,
        'original_action': {'workflow': 'workflows/native.yml', **{k: v for k, v in action.items()
            if k not in ('execution_fingerprint', 'operation_key')}},
        'runtime_owner': owner, 'root_run_id': '3' * 32, 'native_plan_identity': '4' * 64,
        'package': {'name': 'cf-workflows', 'version': '1.0', 'engine_version': 'unit-version',
            'skill': 'dk-pr-fix', 'workflow': 'workflows/main.yml', 'digest': '5' * 64, 'host_digest': '6' * 64},
        'provenance': {'version': 1, 'purpose': 'workflow', 'request_id': 'request-original',
            'request_digest': '7' * 64, 'workspace_digest': '8' * 64, 'source_digest': '9' * 64,
            'host_digest': '6' * 64, 'skill': 'dk-pr-fix'}}
    port = source.NativeAcceptPort.from_original_replay_envelope(envelope)
    files = {'workflows/native.yml': (0o644, b'{"schemas":{"task-report":{"type":"object"}}}')}
    context = source.NativeAcceptContext(files, {}, {}, {}, before, port, ROOT, 2.0, _seal=source._VALIDATED)
    controls = {'agent': selected['agent'], 'session_fingerprint': 'a' * 64,
        'definition_sha256': 'b' * 64, 'definition_identity': 'c' * 64,
        'delivery': {'model': 'unit-model', 'effort': 'high', 'turns': 8}}
    # Digest inputs are literal protocol bytes, independent of delivery_digests().
    instruction = (b'Structured output contract:\n- Return only valid JSON.\n'
        b'- Do not wrap the JSON in markdown.\n- Do not include prose before or after the JSON.\n'
        b'- The JSON must match this schema:\n{\n  "type": "object"\n}\n')
    prompt_sha = hashlib.sha256(b'helper-native-dependency-prompt-v2\0review prompt\n\n' + instruction).hexdigest()
    input_sha = hashlib.sha256(b'helper-native-dependency-task-input-v2\0{"task":"review"}').hexdigest()
    output_sha = hashlib.sha256(b'helper-native-dependency-output-contract-v2\0{"format":"json","schema":{"type":"object"}}').hexdigest()
    prepared = {'native': {**copy.deepcopy(controls),
        'continuation': {'workflow': 'workflows/native.yml', 'run_id': action['run_id'],
            'job_id': 'checklist', 'step_id': 'task', 'iteration': 1},
        'latest': {'invocation_id': 'first-invocation', 'message_owner_attempt_id': 'first-message-owner', 'sequence': 1},
        'worker': {'task_turns': 8}, 'output_contract_sha256': output_sha},
        'output': {'prompt': 'review prompt', 'task_input': {'task': 'review'}}}
    native = {'version': 2, 'kind': 'helper-native-dependency-v2', 'execution_authority': 'none',
        'current_run': copy.deepcopy(before), 'coordinate': 'workflows/native.yml/jobs/checklist/steps/task',
        'attempt_id': 'selected-recovery', 'selected_attempt_id': 'selected-recovery',
        'task_attempt_id': 'second-message-owner', 'message_owner_attempt_id': 'second-message-owner',
        'invocation_id': 'second-invocation', 'operation_digest': 'd' * 64, 'dispatch_input_digest': 'e' * 64,
        'skill_identity': '', **copy.deepcopy(controls),
        'structured_sha256': hashlib.sha256(b'{"complete":true}').hexdigest(),
        'prompt_sha256': prompt_sha, 'input_sha256': input_sha, 'output_sha256': output_sha,
        'message': {'sequence': 2, 'generation': 1, 'status': 'succeeded'},
        'worker': {'task_turns': 8, 'remaining_turns': 5, 'status': 'idle'}}
    historical = copy.deepcopy(native)
    historical['current_run']['phase'] = 'execute'
    historical['current_run']['runtime_owner']['generation'] = 1
    historical['attempt_id'] = historical['selected_attempt_id'] = 'selected-original'
    historical['worker']['remaining_turns'] = 7
    _, inputs = replay.applied._wire(envelope)
    return envelope, context, prepared, native, {'native': historical}, inputs


class ChecklistReplayRules(unittest.TestCase):
    def setUp(self):
        clock = patch.object(rc.time, 'monotonic_ns', return_value=1_000_000_000)
        clock.start(); self.addCleanup(clock.stop)
        self.envelope, self.context, self.prepared, self.native, self.record, self.inputs = replay_values()

    def validate(self, native):
        replay._native(native, self.record, self.context, self.prepared, self.inputs)

    def test_recovery_alias_current_remaining_and_historical_generation_do_not_replace_message_identity(self):
        original = copy.deepcopy(self.native)
        self.validate(self.native)
        self.assertEqual(self.native, original)
        self.assertLess(self.native['message']['generation'], self.native['current_run']['runtime_owner']['generation'])
        self.native['worker']['remaining_turns'] = 0
        self.native['attempt_id'] = self.native['selected_attempt_id'] = 'another-engine-selected-alias'
        self.validate(self.native)
        self.assertEqual(self.native['message']['sequence'], 2)
        self.assertEqual(self.native['message_owner_attempt_id'], 'second-message-owner')

    def test_actual_message_identity_and_current_worker_injuries_never_replay_another_result(self):
        self.validate(copy.deepcopy(self.native))
        for path,value in ((('message_owner_attempt_id',),'foreign-owner'),(('task_attempt_id',),'foreign-owner'),
                (('invocation_id',),'foreign-message'),(('message','sequence'),3),(('message','generation'),99),
                (('dispatch_input_digest',),'0'*64),(('structured_sha256',),'0'*64),(('session_fingerprint',),'0'*64),
                (('definition_identity',),'0'*64),(('worker','status'),'closed'),(('worker','remaining_turns'),9),
                (('worker','remaining_turns'),True),(('prompt_sha256',),'0'*64)):
            injured=copy.deepcopy(self.native);target=injured
            for key in path[:-1]:target=target[key]
            target[path[-1]]=value
            with self.subTest(path=path),self.assertRaises(rc.RuntimeUnavailable):self.validate(injured)

    def test_original_phase_scope_and_expiry_refuse_before_any_endpoint_and_legacy_execute_parser_stays_strict(self):
        self.assertIsInstance(source.NativeAcceptPort.from_original_replay_envelope(self.envelope), source.NativeAcceptPort)
        for injury in ('phase','wrapped','job','scope','expiry'):
            changed=copy.deepcopy(self.envelope)
            if injury=='phase':changed['phase']='execute'
            elif injury=='wrapped':changed['input']={'operation':'native_accept','payload':changed['input']}
            elif injury=='job':changed['context']['job_id']='foreign'
            elif injury=='scope':changed['caller_deadline']['scope']['runtime_owner']['generation']+=1
            else:changed['caller_deadline']['end_ns']=999_999_999
            with self.subTest(injury=injury),self.assertRaises(rc.RuntimeUnavailable):
                source.NativeAcceptPort.from_original_replay_envelope(changed)
        with self.assertRaises(rc.RuntimeUnavailable):source.NativeAcceptPort.from_original_envelope(self.envelope)

    def test_phase_refusal_returns_unknown_without_source_or_rpc_reads(self):
        with patch.object(rc, '_rpc', side_effect=AssertionError('unexpected engine read')) as rpc, \
                patch.object(source, 'read_for_checklist_replay', side_effect=AssertionError('unexpected source read')) as read:
            for phase in ('execute', 'foreign', 'validate_checkpoint'):
                changed = copy.deepcopy(self.envelope); changed['phase'] = phase
                expected = {'valid': False} if phase == 'validate_checkpoint' else {
                    'outcome': 'unknown', 'proof': {'ordinary_checklist_applied': 'unresolved'}}
                self.assertEqual(replay.recover(changed, ROOT, None, {}), expected)
        rpc.assert_not_called(); read.assert_not_called()

    def test_operation_identity_binds_logical_run_wire_and_original_operation_key(self):
        plan = {'logical_run': 'logical-original', 'fingerprint': 'f' * 64}
        wire, inputs = replay.applied._wire(self.envelope)
        actual = replay._identity(self.context.port, plan, wire, inputs)
        self.assertEqual(actual, (core.digest(['logical-original', 'native_accept', 'accept-operation']),
            core.digest(['f' * 64, wire]), 'ordinary_checklist_applied_' + core.digest(['claim-original', 1])))
        changed = {**plan, 'logical_run': 'logical-other'}
        self.assertNotEqual(replay._identity(self.context.port, changed, wire, inputs)[0], actual[0])
        changed_wire = copy.deepcopy(wire); changed_wire['results']['checklist']['output']['report'] = {'complete': False}
        self.assertNotEqual(replay._identity(self.context.port, plan, changed_wire, inputs)[1], actual[1])
        changed_envelope = copy.deepcopy(self.envelope)
        changed_envelope['context']['operation_key'] = 'different-original-operation'
        changed_envelope['caller_deadline']['scope']['context']['operation_key'] = 'different-original-operation'
        changed_port = source.NativeAcceptPort.from_original_replay_envelope(changed_envelope)
        self.assertNotEqual(replay._identity(changed_port, plan, wire, inputs)[0], actual[0])
        changed_inputs = {**inputs, 'claim': 'claim-other'}
        self.assertNotEqual(replay._identity(self.context.port, plan, wire, changed_inputs)[2], actual[2])

    def test_checkpoint_parser_preserves_checkpoint_and_original_wire(self):
        envelope, context, prepared, native, record, inputs = replay_values('validate_checkpoint')
        envelope['checkpoint'] = {'output': {'complete': True}}
        original = copy.deepcopy(envelope)
        port = source.NativeAcceptPort.from_original_replay_envelope(envelope)
        self.assertEqual(port._phase, 'validate_checkpoint')
        replay._native(native, record, context, prepared, inputs)
        self.assertEqual(envelope, original)

    def test_writable_or_in_transaction_ledger_is_refused_before_any_query(self):
        admitted = object.__new__(core.Ledger)
        admitted.read_only = True
        admitted.db = Mock(spec=['execute', 'in_transaction'])
        admitted.db.in_transaction = False
        admitted.db.execute.side_effect = RuntimeError('retained row read boundary')
        with self.assertRaisesRegex(RuntimeError, 'retained row read boundary'):
            replay._stored(self.context, ROOT, admitted, {}, {}, {}, 'outer', 'fingerprint', 'inner')
        admitted.db.execute.assert_called_once_with(
            'SELECT id,kind,input,state,result FROM operations WHERE id=?', ('outer',))
        for read_only, in_transaction in ((False, False), (True, True)):
            ledger = object.__new__(core.Ledger)
            ledger.read_only = read_only
            ledger.db = Mock(spec=['execute', 'in_transaction'])
            ledger.db.in_transaction = in_transaction
            with self.subTest(read_only=read_only, in_transaction=in_transaction), self.assertRaises(rc.RuntimeUnavailable):
                replay._stored(self.context, ROOT, ledger, {}, {}, {}, 'outer', 'fingerprint', 'inner')
            ledger.db.execute.assert_not_called()
