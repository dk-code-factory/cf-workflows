"""Ordinary capsule value/context rules, without package staging or a ledger."""
import copy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import tests.dk_pr_fix  # Import path only; no external integration ancestry.
from prfix import capture, ordinary_inputs as inputs, retained_source, runtime_controls as rc

ROOT=Path('/unit/ordinary-capsule')


def capsule_values():
    action = {'run_id': 'a' * 32, 'job_id': 'action', 'step_id': 'action', 'iteration': 0,
        'attempt_id': 'original-attempt', 'attempt': 1, 'generation': 1,
        'operation_key': 'original-claim', 'execution_fingerprint': 'b' * 64}
    owner = {'run_id': 'c' * 32, 'generation': 2}
    envelope = {'protocol': 'action-v1', 'phase': 'execute', 'context': action, 'runtime_owner': owner,
        'input': {'operation': 'prepare', 'payload': {}},
        'task_state': {'socket': '/engine-task-state/rpc.sock', 'token': 'd' * 64},
        'caller_deadline': {'version': 1, 'clock': 'linux-clock-monotonic-v1', 'end_ns': 102_000_000_000,
            'scope': {'phase': 'execute', 'context': {k: v for k, v in action.items()
                if k != 'execution_fingerprint'}, 'runtime_owner': copy.deepcopy(owner)}}}
    port = rc.RuntimeComponentPort.from_engine_envelope(envelope)
    before = {'version': 1, 'phase': 'execute',
        'original_action': {'workflow': 'workflows/helper.yml', **{k: v for k, v in action.items()
            if k not in ('execution_fingerprint', 'operation_key')}},
        'runtime_owner': owner, 'root_run_id': 'e' * 32, 'native_plan_identity': 'f' * 64,
        'package': {'name': 'cf-workflows', 'version': '1.0', 'engine_version': 'unit-version',
            'skill': 'dk-pr-fix', 'workflow': 'workflows/main.yml', 'digest': '1' * 64, 'host_digest': '2' * 64},
        'provenance': {'version': 1, 'purpose': 'workflow', 'request_id': 'original-request',
            'request_digest': '3' * 64, 'workspace_digest': '4' * 64, 'source_digest': '5' * 64,
            'host_digest': '2' * 64, 'skill': 'dk-pr-fix', 'native_role': 'coder'}}
    source = retained_source.ControlledSourceContext({}, {}, 102, _seal=retained_source._VALIDATED)
    context = inputs.OrdinaryInputContext(source, {'occurrences': [
        {'occurrence': 'review-selected', 'adapter': 'review-adapter', 'native_control': {'requested': {'model': 'unit-model'}}}],
        'request': {'instructions': 'original instructions'}, 'controls': {'reviewers': [], 'turns': 8},
        'key': '1'*64, 'input_identity': '2'*64, 'base_manifest': '3'*64, 'prepared_digest': '4'*64,
        'request_reference': 'requests/'+'5'*64+'.json', 'provenance': {'version': 1, 'purpose': 'workflow',
            'skill': 'dk-pr-fix', 'request_id': 'original-request', 'request_digest': '3'*64,
            'source_digest': '5'*64, 'host_digest': '2'*64, 'workspace_digest': '4'*64}},
        before, {}, port, ROOT, 102,
        _seal=inputs._VALIDATED)
    return envelope, context


class OrdinaryCapsuleRules(unittest.TestCase):
    def setUp(self):
        self.clock=SimpleNamespace(monotonic=Mock(return_value=100),monotonic_ns=Mock(return_value=100_000_000_000))
        clock=patch.object(rc,'time',self.clock);clock.start();self.addCleanup(clock.stop)
        self.envelope,self.context=capsule_values()
        self.capsule=rc.strict_json(self.context.capsule_json)

    def test_bound_inputs_occurrence_and_receipt_detach_original_captured_values(self):
        self.assertEqual(self.context.bound_inputs(),(self.capsule['request'],self.capsule['controls']))
        detached=self.context.bound_inputs();detached[0]['instructions']='foreign';detached[1]['turns']=99
        self.assertEqual(self.context.bound_inputs(),(self.capsule['request'],self.capsule['controls']))
        row=self.context.occurrence('review-selected');row['native_control']['requested']['model']='foreign'
        self.assertEqual(self.context.occurrence('review-selected'),self.capsule['occurrences'][0])
        receipt=self.context.receipt()
        expected={key:self.capsule[key] for key in ('key','input_identity','base_manifest','prepared_digest','request_reference','provenance')}
        self.assertEqual(receipt,expected);receipt['provenance']['request_id']='foreign'
        self.assertEqual(self.context.receipt(),expected)
        with self.assertRaises(rc.RuntimeUnavailable):self.context.occurrence('foreign')

    def test_capsule_context_requires_both_private_seal_and_exact_source_carrier(self):
        with self.assertRaises(ValueError):inputs.OrdinaryInputContext(None,{}, {},{},None,ROOT,102)
        with self.assertRaises(ValueError):
            inputs.OrdinaryInputContext(None,{}, {},{},None,ROOT,102,_seal=inputs._VALIDATED)
        self.assertIs(type(self.context.source),retained_source.ControlledSourceContext)
        self.assertFalse(hasattr(self.context,'claim_allowed'));self.assertFalse(hasattr(self.context,'continuation_allowed'))

    def test_original_provenance_requires_closed_workflow_identity_and_sha_domains(self):
        value=copy.deepcopy(self.capsule['provenance']);inputs.provenance(value)
        for key,replacement in (('version',True),('skill','dk-config'),('purpose','configuration'),
                ('request_id','bad\nrequest'),('request_digest','arbitrary'),('source_digest','arbitrary'),
                ('host_digest','arbitrary'),('workspace_digest','arbitrary')):
            changed=copy.deepcopy(value);changed[key]=replacement
            with self.subTest(key=key),self.assertRaises(rc.RuntimeUnavailable):inputs.provenance(changed)
        for injury in ('extra','missing'):
            changed=copy.deepcopy(value)
            if injury=='extra':changed['extra']=True
            else:del changed['request_digest']
            with self.subTest(injury=injury),self.assertRaises(rc.RuntimeUnavailable):inputs.provenance(changed)

    def test_missing_deadline_expiry_and_wrong_prepare_operation_refuse_before_source_read(self):
        with patch.object(rc,'_rpc',side_effect=AssertionError('invalid port queried source')) as rpc, \
                patch.object(inputs.native_controls,'_files',side_effect=AssertionError('invalid port read mount')) as mounted:
            for injury in ('missing','expired','wrong-operation'):
                envelope=copy.deepcopy(self.envelope)
                if injury=='missing':del envelope['caller_deadline']
                elif injury=='wrong-operation':envelope['input']['operation']='claim'
                port=rc.RuntimeComponentPort.from_engine_envelope(envelope)
                if injury=='expired':port._caller_end_ns=1
                with self.subTest(injury=injury),self.assertRaises(rc.RuntimeUnavailable):
                    inputs.preparation(port,self.capsule['request'],self.capsule['controls'],_actions_root=ROOT)
            rpc.assert_not_called();mounted.assert_not_called()

    def test_all_context_value_reads_expire_at_the_same_original_end(self):
        self.context.bound_inputs();self.context.occurrence('review-selected');self.context.receipt()
        self.clock.monotonic.return_value=102
        for method,args in ((self.context.bound_inputs,()),(self.context.occurrence,('review-selected',)),(self.context.receipt,())):
            with self.subTest(method=method.__name__),self.assertRaises(rc.RuntimeUnavailable):method(*args)

    def test_finish_requires_exact_current_owner_source_and_original_end(self):
        before=rc.strict_json(self.context.before_json)
        with patch.object(rc,'_rpc',return_value=copy.deepcopy(before)) as rpc, \
                patch.object(inputs.native_controls,'_files',return_value={}) as mounted:
            self.context.finish()
            rpc.assert_called_once_with(self.context.port._descriptor,{'operation':'get_current_run'},102)
            for key,value in (('runtime_owner',{**before['runtime_owner'],'generation':99}),('native_plan_identity','0'*64)):
                changed=copy.deepcopy(before);changed[key]=value;rpc.return_value=changed
                with self.subTest(key=key),self.assertRaises(rc.RuntimeUnavailable):self.context.finish()
            rpc.return_value=copy.deepcopy(before);mounted.return_value={'foreign':(0o644,b'changed')}
            with self.assertRaises(rc.RuntimeUnavailable):self.context.finish()
            self.clock.monotonic.return_value=103;rpc.reset_mock()
            with self.assertRaises(rc.RuntimeUnavailable):self.context.finish()
            rpc.assert_not_called()
