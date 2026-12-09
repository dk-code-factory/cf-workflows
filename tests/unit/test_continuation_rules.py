"""Current continuation validation against literal retained facts and evidence.

No admitted workflow, installed package or ledger is built. Only the retained
claim-artifact read is substituted; source, message, usage and receipt rules run.
"""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import patch

import tests.dk_pr_fix  # Helper import path only, without integration fixtures.
from prfix import ordinary_checklist as checklist
from prfix import ordinary_checklist_source as source
from prfix import ordinary_continuation as continuation
from prfix import runtime_controls as rc


ROOT = Path('/unit/current-continuation')
REFERENCE = 'artifacts/' + '1' * 64 + '.json'


def continuation_values():
    """Minimal valid projections at the continuation validator's read boundary."""
    action = {'run_id': 'a' * 32, 'job_id': 'prepare', 'step_id': 'check',
        'iteration': 0, 'attempt_id': 'check-attempt', 'attempt': 1, 'generation': 1,
        'operation_key': 'prepare-check', 'execution_fingerprint': 'b' * 64}
    owner = {'run_id': 'c' * 32, 'generation': 1}
    envelope = {'protocol': 'action-v1', 'phase': 'execute', 'context': action,
        'runtime_owner': owner, 'input': {'plan': 'artifacts/' + '2' * 64 + '.json',
            'claim': 'original-claim', 'agent': 'agent_' + '3' * 32, 'round': 1, 'publication': ''},
        'task_state': {'socket': '/engine-task-state/rpc.sock', 'token': '4' * 64},
        'caller_deadline': {'version': 1, 'clock': 'linux-clock-monotonic-v1', 'end_ns': 2_000_000_000,
            'scope': {'phase': 'execute', 'context': {k: v for k, v in action.items()
                if k != 'execution_fingerprint'}, 'runtime_owner': copy.deepcopy(owner)}}}
    before = {'version': 1, 'phase': 'execute',
        'original_action': {'workflow': 'workflows/native.yml', **{k: v for k, v in action.items()
            if k not in ('execution_fingerprint', 'operation_key')}},
        'runtime_owner': owner, 'root_run_id': '5' * 32, 'native_plan_identity': '6' * 64,
        'package': {'name': 'cf-workflows', 'version': '1.0', 'engine_version': 'unit-version',
            'skill': 'dk-pr-fix', 'workflow': 'workflows/main.yml', 'digest': '7' * 64, 'host_digest': '8' * 64},
        'provenance': {'version': 1, 'purpose': 'workflow', 'request_id': 'request-original',
            'request_digest': '9' * 64, 'workspace_digest': 'a' * 64, 'source_digest': 'b' * 64,
            'host_digest': '8' * 64, 'skill': 'dk-pr-fix'}}
    port = source.CheckPreparePort.from_original_envelope(envelope)
    context = source.CheckPrepareContext({}, {}, {}, {'capture_identity': 'c' * 64, 'package_prefix': ''},
        before, port, ROOT, 2.0, _seal=source._VALIDATED)
    message = {'selected_attempt_id': 'selected-original', 'message_owner_attempt_id': 'message-owner',
        'invocation_id': 'invocation-original', 'sequence': 1, 'generation': 1, 'status': 'succeeded',
        'operation_digest': '1' * 64, 'dispatch_input_digest': '2' * 64, 'structured_sha256': '3' * 64,
        'prompt_sha256': '4' * 64, 'input_sha256': '5' * 64, 'output_sha256': '6' * 64}
    controls = {'agent': envelope['input']['agent'], 'session_fingerprint': '7' * 64,
        'definition_sha256': '8' * 64, 'definition_identity': '9' * 64,
        'delivery': {'model': 'unit-model', 'effort': 'high', 'turns': 8}}
    old = {**copy.deepcopy(controls), **copy.deepcopy(message),
        'message': {'sequence': 1, 'generation': 1, 'status': 'succeeded'},
        'coordinate': 'workflows/native.yml/jobs/checklist/steps/task',
        'current_run': {'original_action': {'run_id': 'd' * 32}}}
    facts = {'initial_native': old, 'claim_operation': {'result': REFERENCE}, 'inputs': {'round': 1}}
    # These immutable carriers contain retained projections, not synthetic workflow execution.
    prior = checklist.InitialPredecessor(context, ROOT, None, facts, _seal=checklist._VALIDATED)
    evidence = {'version': 1, 'kind': 'helper-native-continuation-v1', 'execution_authority': 'none',
        'current_run': copy.deepcopy(before), 'capture_identity': 'c' * 64,
        'parent': {'workflow': 'workflows/task.yml', 'run_id': 'parent-original', 'job_id': 'checklist', 'iteration': 1},
        'producer': {'workflow': 'workflows/native.yml', 'run_id': 'd' * 32,
            'job_id': 'checklist', 'step_id': 'task', 'iteration': 1},
        'continuation': {'workflow': 'workflows/native.yml', 'run_id': action['run_id'],
            'job_id': 'checklist', 'step_id': 'task', 'iteration': 1},
        'original': copy.deepcopy(message), 'latest': copy.deepcopy(message), 'messages': [copy.deepcopy(message)],
        **copy.deepcopy(controls), 'role': 'reader', 'output_contract_sha256': message['output_sha256'],
        'native_effort_profile': '', 'native_policy_identity': '',
        'worker': {'task_turns': 8, 'remaining_turns': 7, 'status': 'idle'},
        'usage': {'input_tokens': None, 'cached_input_tokens': None, 'output_tokens': None,
            'cost_usd': None, 'known_cost_usd': None, 'cost_complete': False, 'complete': False,
            'invocations': 1, 'incomplete_invocations': 1},
        'uncertainty': {'active': False, 'uncertain': False, 'failure_class': ''}}
    artifact = {'inspection': {'controls': {'selected_role': 'reader', 'effective_controls': {'native_tools': ['Read']}}}}
    return prior, evidence, artifact


class ContinuationRules(unittest.TestCase):
    def setUp(self):
        clock = patch.object(rc.time, 'monotonic_ns', return_value=1_000_000_000)
        clock.start(); self.addCleanup(clock.stop)
        self.prior, self.evidence, self.artifact = continuation_values()
        def read(root, reference):
            self.assertEqual((root, reference), (ROOT, REFERENCE))
            return copy.deepcopy(self.artifact)
        reader = patch.object(continuation.core, 'read_artifact', side_effect=read)
        self.reader = reader.start(); self.addCleanup(reader.stop)

    def test_valid_current_continuation_reads_only_the_retained_claim_record(self):
        self.assertEqual(continuation._validate(copy.deepcopy(self.evidence), self.prior), self.evidence)
        self.reader.assert_called_once_with(ROOT, REFERENCE)

    def test_authenticated_recovery_alias_preserves_original_message_and_actual_remaining(self):
        for message in (self.evidence['original'], self.evidence['latest'], self.evidence['messages'][0]):
            message['selected_attempt_id'] = 'new-physical-recovery-alias'
        self.evidence['worker']['remaining_turns'] = 3
        observed = continuation._validate(self.evidence, self.prior)
        self.assertEqual(observed['worker']['remaining_turns'], 3)
        self.assertIsNone(observed['usage']['cost_usd'])
        self.assertEqual(observed['latest']['message_owner_attempt_id'], 'message-owner')

    def test_exact_current_source_coordinates_message_controls_and_uncertainty_injuries_refuse(self):
        module=continuation;prior=self.prior;evidence=copy.deepcopy(self.evidence)
        self.assertEqual(module._validate(copy.deepcopy(evidence),prior),evidence)
        injuries=[(('current_run','runtime_owner','generation'),2),(('capture_identity',),'0'*64),
            (('parent','workflow'),'workflows/foreign.yml'),(('parent','job_id'),'retry'),(('parent','iteration'),2),
            (('producer','run_id'),'foreign'),(('producer','job_id'),'retry'),(('continuation','run_id'),'foreign'),
            (('continuation','job_id'),'initial'),(('continuation','iteration'),True),
            (('agent',),'agent_'+'0'*32),(('role',),'foreign'),(('definition_identity',),'0'*64),
            (('session_fingerprint',),'0'*64),(('delivery','effort'),'foreign'),(('delivery','turns'),True),
            (('output_contract_sha256',),'0'*64),(('native_effort_profile',),'foreign'),
            (('native_policy_identity',),'1'*64),(('worker','status'),'closed'),(('worker','remaining_turns'),0),
            (('worker','remaining_turns'),9),(('worker','task_turns'),True),
            (('uncertainty','active'),True),(('uncertainty','uncertain'),True),(('uncertainty','failure_class'),'unknown')]
        for path,replacement in injuries:
            changed=copy.deepcopy(evidence);target=changed
            for key in path[:-1]:target=target[key]
            target[path[-1]]=replacement
            with self.subTest(path=path),self.assertRaises(rc.RuntimeUnavailable):module._validate(changed,prior)
        for field in ('message_owner_attempt_id','invocation_id','sequence','generation','operation_digest',
                      'dispatch_input_digest','structured_sha256','prompt_sha256','input_sha256','output_sha256'):
            changed=copy.deepcopy(evidence)
            for row in (changed['original'],changed['latest'],changed['messages'][0]):
                row[field]=2 if field in ('sequence','generation') else 'foreign' if field.endswith('_id') else '0'*64
            with self.subTest(message=field),self.assertRaises(rc.RuntimeUnavailable):module._validate(changed,prior)
        for injury in ('extra','missing','duplicate-history','latest','bool-status'):
            changed=copy.deepcopy(evidence)
            if injury=='extra':changed['selector']='foreign'
            elif injury=='missing':del changed['usage']['cost_usd']
            elif injury=='duplicate-history':changed['messages'].append(copy.deepcopy(changed['original']))
            elif injury=='latest':changed['latest']['invocation_id']='foreign'
            else:changed['uncertainty']['active']=0
            with self.subTest(shape=injury),self.assertRaises(rc.RuntimeUnavailable):module._validate(changed,prior)

    def test_usage_unknown_is_preserved_but_corrupt_accounting_refuses(self):
        module=continuation;prior=self.prior;evidence=copy.deepcopy(self.evidence)
        evidence['usage'].update(input_tokens=2,cached_input_tokens=0,output_tokens=3,cost_usd=rc._Number('0.0125'),
            known_cost_usd=rc._Number('0.0125'),complete=True,cost_complete=True,incomplete_invocations=0)
        self.assertEqual(module._validate(evidence,prior)['usage']['cost_usd'],rc._Number('0.0125'))
        for key,value in (('input_tokens',True),('input_tokens',-1),('cost_usd','0.1'),('cost_usd',float('inf')),
                          ('cost_usd',-1),('complete',1),('invocations',0),('incomplete_invocations',2),
                          ('overflow',1)):
            changed=copy.deepcopy(evidence);changed['usage'][key]=value
            with self.subTest(key=key,value=value),self.assertRaises(rc.RuntimeUnavailable):module._validate(changed,prior)

    def test_optional_typed_applied_receipts_bind_latest_message_and_exact_grant(self):
        module=continuation;prior=self.prior;evidence=copy.deepcopy(self.evidence)
        evidence['delivery'].update(model='claude-sonnet-4-6',effort='high')
        profile='claude-sdk@0.3.332/cli-2.1.332/sonnet46-native-high-v1'
        evidence['native_effort_profile']=profile
        inspection={'effective_controls':{'effort_profile':profile,'native_tools':['Read','Glob']}}
        latest=evidence['latest']
        owner={'agent':evidence['agent'],'invocation_id':latest['invocation_id'],
            'task_attempt_id':latest['message_owner_attempt_id'],'session_fingerprint':evidence['session_fingerprint']}
        evidence['applied_effort']={**owner,'profile':profile,'model':'claude-sonnet-4-6','requested':'high',
            'applied':'high','definition_identity':evidence['definition_identity']}
        grant={'mode':'read-only','provider':'claude-sdk','profile':'fixture-closed-grant','native_tools':['Read','Glob']}
        raw=b'{'+b','.join(rc.go_json(k)+b':'+rc.go_json(grant[k]) for k in ('mode','provider','profile','native_tools'))+b'}'
        evidence['native_policy_identity']=hashlib.sha256(raw).hexdigest()
        evidence['applied_policy']={**owner,'native_role':evidence['role'],'grant':grant,'formatting_tool':True}
        module._receipts(evidence,inspection)
        for path,replacement in ((('applied_effort','task_attempt_id'),'foreign'),(('applied_effort','applied'),'low'),
                (('applied_effort','definition_identity'),'0'*64),(('applied_policy','invocation_id'),'foreign'),
                (('applied_policy','formatting_tool'),False),(('applied_policy','native_role'),'foreign'),
                (('applied_policy','grant','native_tools'),['Read','Write']),(('applied_policy','grant','mode'),'write'),
                (('native_policy_identity',),'0'*64),(('native_effort_profile',),'')):
            changed=copy.deepcopy(evidence);target=changed
            for k in path[:-1]:target=target[k]
            target[path[-1]]=replacement
            with self.subTest(path=path),self.assertRaises(rc.RuntimeUnavailable):module._receipts(changed,inspection)

    def test_message_schema_requires_nonempty_ids_integers_success_and_sha_digests(self):
        continuation._message(self.evidence['latest'])
        for key, replacement in (('selected_attempt_id', ''), ('sequence', True),
                ('generation', 0), ('status', 'failed'), ('output_sha256', 'foreign')):
            message = copy.deepcopy(self.evidence['latest']); message[key] = replacement
            with self.subTest(key=key), self.assertRaises(rc.RuntimeUnavailable):
                continuation._message(message)
        for injury in ('extra', 'missing'):
            message = copy.deepcopy(self.evidence['latest'])
            if injury == 'extra': message['selector'] = 'foreign'
            else: del message['input_sha256']
            with self.subTest(injury=injury), self.assertRaises(rc.RuntimeUnavailable):
                continuation._message(message)

    def test_usage_completeness_and_exact_numeric_tokens_remain_independent(self):
        usage = copy.deepcopy(self.evidence['usage'])
        usage.update(known_cost_usd=rc._Number('0.000000001'), overflow=False)
        continuation._usage(usage, 1)
        self.assertIsNone(usage['cost_usd'])
        self.assertEqual(usage['known_cost_usd'], rc._Number('0.000000001'))
        for changes in ({'complete': True}, {'cost_complete': True},
                {'known_cost_usd': float('nan')}, {'known_cost_usd': True},
                {'cached_input_tokens': -1}, {'output_tokens': True}):
            injured = {**usage, **changes}
            with self.subTest(changes=changes), self.assertRaises(rc.RuntimeUnavailable):
                continuation._usage(injured, 1)

    def test_current_continuation_is_sealed_and_freezes_validated_evidence(self):
        with self.assertRaises(rc.RuntimeUnavailable):
            continuation.CurrentContinuation(self.prior, self.evidence)
        continuation._validate(self.evidence, self.prior)
        value = continuation.CurrentContinuation(self.prior, self.evidence, _seal=continuation._SEAL)
        expected = value.evidence_json
        self.evidence['worker']['remaining_turns'] = 1
        self.assertEqual(value.evidence_json, expected)
        self.assertFalse(hasattr(value, 'prompt'))
        self.assertFalse(hasattr(value, 'continuation_allowed'))
