"""Ordinary preparation controls and occurrence rules with literal observations."""
import copy
import hashlib
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import tests.dk_pr_fix  # Helper import path only; no external fixture ancestry.
from prfix import capture, ordinary_prepare as preparation, ordinary_inputs, retained_source, runtime_controls as rc

ROOT=Path('/unit/ordinary-preparation')
DEFINITION=(b'name: "reviewer"\ndescription: "Review the assignment."\n'
    b'instructions: "Read and report."\nmodel: "unit-model"\nreasoning-effort: "low"\n')


def preparation_values():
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
    context = ordinary_inputs.OrdinaryInputContext(source, {'occurrences': [
        {'occurrence': 'review-selected', 'adapter': 'review-adapter', 'native_control': {'requested': {'model': 'unit-model'}}}],
        'request': {'instructions': 'original instructions'}, 'controls': {'reviewers': []}},
        before, {}, port, ROOT, 102,
        _seal=ordinary_inputs._VALIDATED)
    projection = {'delivery_call': {'definition': 'reviewer', 'turns': 8, 'task_input': {'task': 'review'}},
        'prospective_component': {'workflow': 'workflows/native.yml', 'job': 'initial', 'step': 1},
        'requested_model': 'unit-model'}
    contract = {'native_sha256': '6' * 64, 'output_contract': {'type': 'object'}}
    evidence = {'version': 1, 'kind': 'helper-component-controls-v1', 'execution_authority': 'none',
        'task_payload': 'not_validated', 'current_run': copy.deepcopy(before),
        'coordinate': 'workflows/native.yml/jobs/initial/steps/1', 'component_file_sha256': '6' * 64,
        'inputs_digest': rc._digest(rc._QUERY_DOMAIN, rc.go_json(projection['delivery_call'])),
        'controls': {'status': 'controls_admitted', 'definition_sha256': hashlib.sha256(DEFINITION).hexdigest(),
            'definition_digest': rc.definition_digest(DEFINITION),
            'output_digest': rc.output_digest({'format': 'json', 'schema': contract['output_contract']}),
            'selected_role': 'coder', 'selected_runtime': 'unit-runtime@1',
            'effective_controls': {'model': 'unit-model', 'effort': 'low', 'native_tools': ['read'],
                'broker_grants': [], 'turns': 8, 'turn_ceiling': 16, 'formatting_tool': True},
            'scoped': {'version': 1, 'status': 'admitted', 'skill_status': 'none',
                'identity': '7' * 64, 'runtime_identity': '8' * 64, 'workspace_identity': '9' * 64}}}
    return envelope, context, projection, contract, evidence

class OrdinaryPreparationRules(unittest.TestCase):
    def setUp(self):
        self.clock=SimpleNamespace(monotonic=Mock(return_value=100),monotonic_ns=Mock(return_value=100_000_000_000))
        clock=patch.object(rc,'time',self.clock);clock.start();self.addCleanup(clock.stop)
        self.envelope,self.context,self.projection,self.contract,self.evidence=preparation_values()
        self.response=copy.deepcopy(self.evidence)
        def rpc(descriptor,query,end):
            self.assertEqual((descriptor,end),(self.context.port._descriptor,102))
            self.assertEqual(query,{'operation':'inspect_component_controls_v1','component':{
                'workflow':'workflows/native.yml','job':'initial','step':1,'inputs_classification':'nonsecret',
                'inputs':self.projection['delivery_call']}})
            return copy.deepcopy(self.response)
        reader=patch.object(rc,'_rpc',side_effect=rpc);self.rpc=reader.start();self.addCleanup(reader.stop)

    def component(self):
        return preparation.runtime._component(self.context.port,self.projection,self.contract,DEFINITION,
            rc.strict_json(self.context.before_json),102)

    def test_configured_control_and_family_currentness_injuries_refuse_without_claims(self):
        self.assertEqual(self.component(),self.evidence)
        for injury in ('model','effort','definition','input-hash','family','owner','skill','authority','coordinate','role'):
            result=copy.deepcopy(self.evidence)
            if injury=='model':result['controls']['effective_controls']['model']='foreign'
            elif injury=='effort':result['controls']['effective_controls']['effort']='high'
            elif injury=='definition':result['controls']['definition_sha256']='0'*64
            elif injury=='input-hash':result['inputs_digest']='0'*64
            elif injury=='family':result['current_run']['native_plan_identity']='0'*64
            elif injury=='owner':result['current_run']['runtime_owner']['generation']+=1
            elif injury=='skill':result['controls']['scoped']['skill_status']='admitted'
            elif injury=='authority':result['execution_authority']='execute'
            elif injury=='coordinate':result['coordinate']+='foreign'
            else:result['controls']['selected_role']='foreign'
            self.response=result
            with self.subTest(injury=injury),self.assertRaises(rc.RuntimeUnavailable):self.component()

    def test_occurrence_selection_is_exact_detached_and_expires_with_original_end(self):
        selected=self.context.occurrence('review-selected')
        self.assertEqual(selected['native_control']['requested'],{'model':'unit-model'})
        selected['native_control']['requested']['model']='foreign'
        self.assertEqual(self.context.occurrence('review-selected')['native_control']['requested'],{'model':'unit-model'})
        for task in ('foreign','task_'+'0'*24,None,True):
            with self.subTest(task=task),self.assertRaises(rc.RuntimeUnavailable):self.context.occurrence(task)
        self.clock.monotonic.return_value=103
        with self.assertRaises(rc.RuntimeUnavailable):self.context.occurrence('review-selected')
        self.rpc.assert_not_called()

    def test_wrong_operation_missing_deadline_and_unbounded_provider_refuse_before_source_or_compiler(self):
        provider=object.__new__(capture.GitHub)
        for injury in ('operation','missing-deadline','provider'):
            envelope=copy.deepcopy(self.envelope)
            if injury=='operation':envelope['input']['operation']='claim'
            elif injury=='missing-deadline':del envelope['caller_deadline']
            port=rc.RuntimeComponentPort.from_engine_envelope(envelope)
            with self.subTest(injury=injury),self.assertRaises(rc.RuntimeUnavailable):
                preparation.prepare_initial(port,ROOT,{}, {},task='review-selected',
                    provider=object() if injury=='provider' else provider)
        self.rpc.assert_not_called()

    def test_prepared_result_requires_typed_evidence_and_freezes_candidate_values(self):
        with self.assertRaises(ValueError):preparation.OrdinaryPreparedInitial({},object())
        with self.assertRaises(ValueError):
            preparation.OrdinaryPreparedInitial({},object(),_seal=preparation._VALIDATED)
        evidence=preparation.runtime.ControlledInitialEvidence(b'{}',b'{}',b'{}',_seal=preparation.runtime._VALIDATED)
        candidate={'kind':'observed-original','task':{'id':'review-selected'}}
        value=preparation.OrdinaryPreparedInitial(candidate,evidence,_seal=preparation._VALIDATED)
        candidate['task']['id']='foreign'
        self.assertEqual(rc.strict_json(value.candidate_json)['task']['id'],'review-selected')
        self.assertIs(value.initial_evidence,evidence)
        self.assertFalse(hasattr(value,'claim_allowed'));self.assertFalse(hasattr(value,'reuse_allowed'))

    def test_expired_component_refuses_before_query(self):
        self.clock.monotonic.return_value=103
        with self.assertRaises(rc.RuntimeUnavailable):self.component()
        self.rpc.assert_not_called()
