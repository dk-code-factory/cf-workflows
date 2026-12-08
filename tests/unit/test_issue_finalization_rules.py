"""Finalizer envelope, closure and receipt policies without workflow admission."""
import copy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import tests.dk_pr_fix
from prfix import capture, core, issue_alternatives as issue, issue_finalization as final, runtime_controls as runtime

ROOT = Path('/unit/issue-finalization')
AGENT = 'agent_' + '1' * 32


def values():
    context = {'run_id': '2' * 32, 'job_id': final.handles.JOB, 'step_id': final.handles.STEP,
        'iteration': 1, 'attempt_id': '3' * 32, 'attempt': 1, 'generation': 1,
        'operation_key': 'original-finalizer', 'execution_fingerprint': '4' * 64}
    inputs = {'plan': 'artifacts/plan.json', 'task': 'assessment', 'terminal': 'artifacts/terminal.json'}
    owner = {'root_run_id': context['run_id'], 'native_plan_identity': '5' * 64}
    envelope = {'protocol': 'action-v1', 'phase': 'execute', 'context': context,
        'runtime_owner': {'run_id': '6' * 32, 'generation': 2},
        'input': {'operation': final.OPERATION, 'payload': copy.deepcopy(inputs)},
        'task_state': {'socket': '/engine-task-state/rpc.sock', 'token': '7' * 64}}
    scope(envelope)
    snapshot = {**owner, 'scope_digest': '8' * 64, 'capture_identity': '9' * 64, 'finalized': True,
        'handles': [{'run_id': 'a' * 32, 'workflow': final.handles.STAGE, 'job': 'native', 'step': 'stage',
            'iteration': 1, 'attempt_id': 'b' * 32, 'attempt_status': 'succeeded',
            'message_owner_attempt_id': 'b' * 32, 'attempt': 1, 'agent': AGENT,
            'worker_present': True, 'closed': True, 'messages': [
                {'message_id': 'c' * 32, 'sequence': 1, 'generation': 1, 'status': 'succeeded',
                    'session_fingerprint': 'd' * 64, 'result_sha256': 'e' * 64,
                    'terminal': True, 'cleanup_confirmed': True},
                {'message_id': 'f' * 32, 'sequence': 2, 'generation': 0, 'status': 'canceled',
                    'session_fingerprint': '', 'result_sha256': '0' * 64,
                    'terminal': True, 'cleanup_confirmed': True}]}]}
    return envelope, inputs, owner, snapshot


def scope(envelope):
    envelope['caller_deadline'] = {'version': 1, 'clock': 'linux-clock-monotonic-v1', 'end_ns': 12_000_000_000,
        'scope': {'phase': envelope['phase'], 'context': {key: value for key, value in envelope['context'].items()
            if key != 'execution_fingerprint'}, 'runtime_owner': copy.deepcopy(envelope['runtime_owner'])}}


class IssueFinalizationRules(unittest.TestCase):
    def setUp(self):
        self.envelope, self.inputs, self.owner, self.snapshot = values()
        clock = patch.object(runtime, 'time', SimpleNamespace(monotonic=lambda: 10., monotonic_ns=lambda: 10_000_000_000))
        clock.start(); self.addCleanup(clock.stop)

    def evidence(self):
        return final.handles.decode_observation(self.snapshot, self.owner, 2)

    def test_generic_helper_context_and_caller_selected_handle_inputs_refuse_before_rpc(self):
        final._envelope(self.envelope, self.inputs)
        for mutate in (lambda e: e['input']['payload'].update(handles=[AGENT]),
                lambda e: e['input']['payload'].update(root_run_id=self.owner['root_run_id']),
                lambda e: e['context'].update(job_id='action', step_id='action')):
            envelope = copy.deepcopy(self.envelope); mutate(envelope); scope(envelope)
            with self.subTest(envelope=envelope), self.assertRaises(runtime.RuntimeUnavailable):
                final._envelope(envelope, envelope['input']['payload'])

    def test_only_positive_original_coordinates_and_fixed_commit_step_are_admitted(self):
        final._envelope(self.envelope, self.inputs)
        for field in ('iteration', 'attempt', 'generation'):
            envelope = copy.deepcopy(self.envelope); envelope['context'][field] = 0; scope(envelope)
            with self.subTest(field=field), self.assertRaises(runtime.RuntimeUnavailable):
                final._envelope(envelope, self.inputs)
        envelope = copy.deepcopy(self.envelope); inputs = {**self.inputs, 'closure': {}}
        envelope['context']['step_id'] = final.handles.COMMIT_STEP
        envelope['input'] = {'operation': 'issue_alternatives_commit_finalization', 'payload': inputs}; scope(envelope)
        final._envelope(envelope, inputs, commit=True)
        with self.assertRaises(runtime.RuntimeUnavailable): final._envelope(envelope, inputs)

    def test_success_label_cannot_replace_joined_cleanup_or_an_actual_accepted_session(self):
        evidence = self.evidence()
        final.handles.require_finalized(evidence, [AGENT])
        baseline = copy.deepcopy(self.snapshot)
        for field in ('terminal', 'cleanup_confirmed'):
            self.snapshot = copy.deepcopy(baseline); self.snapshot['handles'][0]['messages'][0][field] = False
            with self.subTest(field=field), self.assertRaises(runtime.RuntimeUnavailable): self.evidence()
        self.snapshot = baseline
        with self.assertRaises(runtime.RuntimeUnavailable):
            final.handles.require_finalized(self.evidence(), [AGENT, 'agent_' + '0' * 32])

    def test_observation_keeps_historical_partial_and_exact_receipt_without_disposal_authority(self):
        evidence = self.evidence()
        result = final.observation(evidence, [AGENT], self.inputs['terminal'], 'operation', 'fingerprint', 'intent')
        receipt = {'operation': 'operation', 'input': 'fingerprint', 'intent': 'intent'}
        self.assertEqual(result, {'output': {'finalized': True, 'terminal': self.inputs['terminal'],
            'native_handles': self.snapshot, 'disposal': 'held', 'receipt': receipt}, 'evidence': receipt})
        self.assertEqual(result['output']['native_handles']['handles'][0]['messages'][1]['status'], 'canceled')

    def test_intent_requires_matching_closed_schema_owner_inputs_and_captured_scope(self):
        evidence = self.evidence(); owner_ref = 'artifacts/owner.json'; intent_ref = 'artifacts/intent.json'
        ident = '1' * 64; fingerprint = '2' * 64
        expected = {'version': 1, 'kind': 'issue-assessment-finalization-intent-v1', 'owner': owner_ref,
            'operation': ident, 'input': fingerprint, 'inputs': self.inputs, 'scope': final._scope(evidence)}
        value = copy.deepcopy(expected)
        row = {'kind': final.KIND, 'input': core.digest(self.owner), 'state': 'uncertain', 'result': intent_ref}
        baseline = copy.deepcopy(row)
        def execute(sql, parameters):
            self.assertEqual((sql, parameters), ('SELECT * FROM operations WHERE id=?',
                (core.digest([final.KIND, core.digest(self.owner)]),)))
            return SimpleNamespace(fetchone=lambda: copy.deepcopy(row))
        def read(root, reference):
            self.assertEqual((root, reference), (ROOT, intent_ref)); return copy.deepcopy(value)
        ledger = SimpleNamespace(db=SimpleNamespace(execute=execute))
        def intent(): return final._intent(ROOT, ledger, self.owner, owner_ref, ident, fingerprint, self.inputs, evidence)
        with patch.object(final, 'read_artifact', side_effect=read):
            self.assertEqual(intent(), (row, value))
            row['state'] = 'complete'; self.assertEqual(intent(), (row, value))
            for field, injury in (('kind', 'foreign'), ('input', '0' * 64), ('state', 'reserved')):
                row = {**baseline, field: injury}
                with self.subTest(row=field), self.assertRaises(runtime.RuntimeUnavailable): intent()
            row = baseline
            for field, injury in (('version', True), ('kind', 'foreign'), ('owner', 'foreign'),
                    ('operation', 'foreign'), ('input', 'foreign'), ('inputs', {}), ('scope', {}), ('extra', True)):
                value = {**expected, field: injury}
                with self.subTest(artifact=field), self.assertRaises(runtime.RuntimeUnavailable): intent()


class TerminalPolicyRules(unittest.TestCase):
    def setUp(self):
        self.owner = {'root_run_id': '1' * 32}; self.owner_ref = 'owner'
        self.plan = {'fingerprint': '2' * 64, 'snapshot': 'snapshot'}; self.inputs = {'terminal': 'terminal'}
        self.artifacts = {'source': {'plan': self.plan, 'owner': self.owner, 'snapshot': 'snapshot'},
            'records': {key: [] for key in ('meta', 'requests', 'reservations', 'grants', 'answers')},
            'terminal': {'version': 1, 'kind': 'issue-alternatives-terminal-v1', 'complete': True,
                'plan': self.plan['fingerprint'], 'owner': self.owner_ref, 'key': core.digest(self.owner),
                'persisted': False, 'ready': False, 'clean_review': False, 'publication': False,
                'source': 'source', 'record': 'records', 'operations': ['accept'], 'attempts': []}}
        self.rows = {}; self.statuses = ['status']
        for name, inputs, output in (('accept', {'status': 'succeeded', 'agent': AGENT}, {'accepted': True}),
                ('status', {'scope': 'terminal'}, {'complete': True, 'terminal': 'terminal'})):
            request = {'plan': self.plan['fingerprint'], 'owner': self.owner_ref, 'inputs': inputs}
            fingerprint = core.digest([request['plan'], request['owner'], request['inputs']])
            self.artifacts[name + '-request'] = request
            self.artifacts[name] = {'operation': name, 'input': fingerprint, 'request': name + '-request',
                'result': {'output': output, 'evidence': {'operation': name, 'input': fingerprint}}}
            self.rows[name] = {'id': name, 'kind': 'alternatives_' + name, 'input': fingerprint,
                'state': 'complete', 'result': name}
        def read(root, reference): self.assertEqual(root, ROOT); return copy.deepcopy(self.artifacts[reference])
        reader = patch.object(issue, 'read_artifact', side_effect=read); reader.start(); self.addCleanup(reader.stop)
        reader = patch.object(final, 'read_artifact', side_effect=read); reader.start(); self.addCleanup(reader.stop)
        def execute(sql, parameters=()):
            if sql == "SELECT * FROM operations WHERE kind='alternatives_status' AND state='complete'":
                self.assertEqual(parameters, ()); return [copy.deepcopy(self.rows[key]) for key in self.statuses]
            self.assertEqual(sql, 'SELECT * FROM operations WHERE id=?'); self.assertEqual(len(parameters), 1)
            return SimpleNamespace(fetchone=lambda: copy.deepcopy(self.rows.get(parameters[0])))
        self.ledger = SimpleNamespace(db=SimpleNamespace(execute=execute))

    def terminal(self): return final._terminal(ROOT, self.ledger, self.plan, self.inputs, self.owner, self.owner_ref)

    def test_only_exact_committed_terminal_status_supplies_accepted_agents(self):
        self.assertEqual(self.terminal(), [AGENT])
        self.statuses = []
        with self.assertRaises(runtime.RuntimeUnavailable): self.terminal()
        self.statuses = ['status']; self.rows['status']['input'] = '0' * 64
        with self.assertRaises(ValueError): self.terminal()

    def test_uncommitted_acceptance_or_nonsuccess_result_cannot_supply_an_agent(self):
        self.assertEqual(self.terminal(), [AGENT]); row = copy.deepcopy(self.rows['accept'])
        for field, value in (('state', 'uncertain'), ('result', 'foreign')):
            self.rows['accept'] = {**row, field: value}
            with self.subTest(field=field), self.assertRaises(runtime.RuntimeUnavailable): self.terminal()
        self.rows['accept'] = row
        self.artifacts['accept']['result']['output']['accepted'] = False
        with self.assertRaises(runtime.RuntimeUnavailable): self.terminal()
        self.artifacts['accept']['result']['output']['accepted'] = True
        request = self.artifacts['accept-request']; request['inputs']['status'] = 'failed'
        fingerprint = core.digest([request['plan'], request['owner'], request['inputs']])
        self.rows['accept']['input'] = fingerprint; self.artifacts['accept']['input'] = fingerprint
        self.artifacts['accept']['result']['evidence']['input'] = fingerprint
        with self.assertRaises(runtime.RuntimeUnavailable): self.terminal()
