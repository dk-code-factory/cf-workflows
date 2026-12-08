"""Claim permits and component observations with literal values and read ports."""
import copy
import hashlib
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import tests.dk_pr_fix  # Import path only, no integration fixture ancestry.
from prfix import core, ordinary_claim as claim, ordinary_inputs, retained_source, runtime_controls as rc

ROOT = Path('/unit/ordinary-claim')
DEFINITION = (b'name: "reviewer"\ndescription: "Review the assignment."\n'
    b'instructions: "Read and report."\nmodel: "unit-model"\nreasoning-effort: "low"\n')


def values():
    action = {'run_id': 'a' * 32, 'job_id': 'action', 'step_id': 'action', 'iteration': 0,
        'attempt_id': 'original-attempt', 'attempt': 1, 'generation': 1,
        'operation_key': 'original-claim', 'execution_fingerprint': 'b' * 64}
    owner = {'run_id': 'c' * 32, 'generation': 2}
    envelope = {'protocol': 'action-v1', 'phase': 'execute', 'context': action, 'runtime_owner': owner,
        'input': {'operation': 'claim', 'payload': {}},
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
    context = ordinary_inputs.OrdinaryInputContext(source, {}, before, {}, port, ROOT, 102,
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


class OrdinaryClaimRules(unittest.TestCase):
    def setUp(self):
        clock = patch.object(rc, 'time', SimpleNamespace(monotonic=lambda: 100, monotonic_ns=lambda: 100_000_000_000))
        clock.start(); self.addCleanup(clock.stop)
        self.envelope, self.context, self.projection, self.contract, self.evidence = values()
        self.current = rc.strict_json(self.context.before_json)
        self.count = 0
        self.assignment = {'claim': 'claim-original', 'invocation': 0, 'task': {'id': 'review'}}
        self.plan = {'logical_run': 'run-original'}
        self.task = {'id': 'review'};self.inputs = {'task': 'review'}
        self.row = {'id': 'claim-original', 'state': 'claimed',
            'assignment': 'artifacts/' + core.digest(self.assignment) + '.json'}
        self.saved = None
        db = Mock(spec=['execute', 'in_transaction']);db.in_transaction = False
        def execute(sql, parameters=()):
            if sql == 'SELECT count(*) FROM claims WHERE task=?':
                self.assertEqual(parameters, ('review',));result = (self.count,)
            elif sql == 'SELECT * FROM claims WHERE id=?':
                self.assertEqual(parameters, ('claim-original',));result = copy.deepcopy(self.row)
            elif sql == 'SELECT 1 FROM operations WHERE id=?':
                self.assertEqual(parameters, ('ordinary-operation',));result = self.saved
            elif sql == 'INSERT INTO operations(id,kind,input,state,result) VALUES(?,?,?,?,?)':
                return None
            else:raise AssertionError('unexpected SQL: ' + sql)
            return SimpleNamespace(fetchone=lambda: result)
        db.execute.side_effect = execute
        self.ledger = SimpleNamespace(db=db)
        self.intent = claim._Intent(self.context, ROOT, self.ledger, self.plan, self.task, self.inputs,
            self.assignment, {'head': 'original-head'}, self.projection, 'ordinary-operation',
            'a' * 64, 'artifacts/' + 'b' * 64 + '.json', _seal=claim._VALIDATED)
        self.response = copy.deepcopy(self.evidence)
        def rpc(descriptor, query, end):
            self.assertEqual((descriptor, end), (self.context.port._descriptor, 102))
            if query == {'operation': 'get_current_run'}:return copy.deepcopy(self.current)
            self.assertEqual(query, {'operation': 'inspect_component_controls_v1', 'component': {
                'workflow': 'workflows/native.yml', 'job': 'initial', 'step': 1,
                'inputs_classification': 'nonsecret', 'inputs': self.projection['delivery_call']}})
            return copy.deepcopy(self.response)
        transport = patch.object(rc, '_rpc', side_effect=rpc)
        self.rpc = transport.start();self.addCleanup(transport.stop)
        mounted = patch.object(ordinary_inputs.native_controls, '_files', return_value={})
        self.mounted = mounted.start();self.addCleanup(mounted.stop)
        def read_artifact(root, reference):
            self.assertEqual((root, reference), (ROOT, self.row['assignment']))
            return copy.deepcopy(self.assignment)
        artifact = patch.object(core, 'read_artifact', side_effect=read_artifact)
        self.artifact = artifact.start();self.addCleanup(artifact.stop)

    def component(self):
        return claim.runtime._component(self.context.port, self.projection, self.contract,
            DEFINITION, rc.strict_json(self.context.before_json), 102)

    def test_component_controls_bind_model_effort_definition_query_and_current_owner(self):
        self.assertEqual(self.component(), self.evidence)
        for path, value in ((('controls','effective_controls','model'),'foreign'),
                (('controls','effective_controls','effort'),'high'),
                (('controls','definition_sha256'),'0'*64), (('inputs_digest',),'0'*64),
                (('current_run','runtime_owner','generation'),3)):
            self.response = copy.deepcopy(self.evidence);target = self.response
            for key in path[:-1]:target = target[key]
            target[path[-1]] = value
            with self.subTest(path=path), self.assertRaises(rc.RuntimeUnavailable):self.component()
        self.ledger.db.execute.assert_not_called()

    def test_wrong_operation_and_expiry_refuse_before_source_or_inspection_reads(self):
        for injury in ('operation', 'expired'):
            envelope = copy.deepcopy(self.envelope)
            if injury == 'operation':envelope['input']['operation'] = 'prepare'
            port = rc.RuntimeComponentPort.from_engine_envelope(envelope)
            if injury == 'expired':port._caller_end_ns = 1
            with self.subTest(injury=injury), self.assertRaises(rc.RuntimeUnavailable):
                ordinary_inputs.claim(port, {}, {}, _actions_root=ROOT)
        self.rpc.assert_not_called();self.mounted.assert_not_called();self.ledger.db.execute.assert_not_called()

    def test_claim_result_and_permit_require_private_seals_and_freeze_memory_values(self):
        with self.assertRaises(ValueError):claim.OrdinaryClaim({}, False)
        with self.assertRaises(ValueError):
            claim._Intent(self.context, ROOT, self.ledger, self.plan, self.task, self.inputs,
                self.assignment, {}, self.projection, 'operation', 'a'*64, 'artifacts/'+'b'*64+'.json')
        result = claim.OrdinaryClaim({'result': {'claim': 'original'}}, True, _seal=claim._VALIDATED)
        self.assertTrue(result.reentry);self.assertEqual(rc.strict_json(result.record_json), {'result': {'claim': 'original'}})
        self.assertFalse(hasattr(result, 'claim_allowed'))
        snapshot = self.intent.snapshot();snapshot['head'] = 'foreign'
        self.assertEqual(self.intent.snapshot(), {'head': 'original-head'})

    def test_reserve_and_insert_fences_bind_exact_assignment_key_and_invocation(self):
        for check in (self.intent.before_reserve, self.intent.before_insert):
            check(self.assignment, 'claim-original', 0)
            for assignment, key, invocation in (({**self.assignment, 'foreign': True}, 'claim-original', 0),
                    (self.assignment, 'foreign', 0), (self.assignment, 'claim-original', 1)):
                with self.subTest(check=check.__name__, key=key, invocation=invocation), self.assertRaises(rc.RuntimeUnavailable):
                    check(assignment, key, invocation)
        self.assertFalse(self.ledger.db.in_transaction)

    def test_competing_invocation_refuses_before_owner_or_source_read(self):
        self.intent.before_reserve(self.assignment, 'claim-original', 0)
        self.rpc.reset_mock();self.count = 1
        with self.assertRaises(rc.RuntimeUnavailable):self.intent.before_reserve(self.assignment, 'claim-original', 0)
        self.rpc.assert_not_called()

    def test_permit_binding_requires_same_root_ledger_inputs_and_unopened_transaction(self):
        self.assertIs(claim._validate(self.intent, ROOT, self.ledger, self.plan, self.task, self.inputs), self.intent)
        variants = ((Path('/unit/foreign'), self.ledger, self.plan, self.task, self.inputs),
            (ROOT, SimpleNamespace(db=self.ledger.db), self.plan, self.task, self.inputs),
            (ROOT, self.ledger, {**self.plan, 'foreign': True}, self.task, self.inputs),
            (ROOT, self.ledger, self.plan, self.task, {'task': 'foreign'}))
        for args in variants:
            with self.subTest(args=args), self.assertRaises(rc.RuntimeUnavailable):claim._validate(self.intent, *args)
        self.ledger.db.in_transaction = True
        with self.assertRaises(rc.RuntimeUnavailable):claim._validate(self.intent, ROOT, self.ledger, self.plan, self.task, self.inputs)

    def test_insert_receipt_requires_owned_transaction_and_exact_assignment_artifact(self):
        with self.assertRaises(rc.RuntimeUnavailable):self.intent.after_insert(self.assignment, 'claim-original', 0)
        self.ledger.db.in_transaction = True
        self.intent.after_insert(self.assignment, 'claim-original', 0)
        self.assertIn(('ordinary-operation', 'ordinary-claim-source-v1', 'a'*64, 'complete', 'artifacts/'+'b'*64+'.json'),
            [call.args[1] for call in self.ledger.db.execute.call_args_list if call.args[0].startswith('INSERT')])
        self.ledger.db.execute.reset_mock();self.row['state'] = 'complete'
        with self.assertRaises(rc.RuntimeUnavailable):self.intent.after_insert(self.assignment, 'claim-original', 0)
        self.assertFalse(any(call.args[0].startswith('INSERT') for call in self.ledger.db.execute.call_args_list))

    def test_existing_receipt_refuses_duplicate_insert(self):
        self.ledger.db.in_transaction = True;self.saved = (1,)
        with self.assertRaises(rc.RuntimeUnavailable):self.intent.after_insert(self.assignment, 'claim-original', 0)
        self.assertFalse(any(call.args[0].startswith('INSERT') for call in self.ledger.db.execute.call_args_list))

    def test_current_owner_or_mount_drift_refuses_at_real_freshness_fence(self):
        self.intent.before_insert(self.assignment, 'claim-original', 0)
        self.current['runtime_owner']['generation'] += 1
        with self.assertRaises(rc.RuntimeUnavailable):self.intent.before_insert(self.assignment, 'claim-original', 0)
        self.current = rc.strict_json(self.context.before_json)
        self.mounted.return_value = {'foreign': (0o644, b'foreign')}
        with self.assertRaises(rc.RuntimeUnavailable):self.intent.before_insert(self.assignment, 'claim-original', 0)
