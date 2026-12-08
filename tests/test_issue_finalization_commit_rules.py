"""Captured receipt guards before the authenticated original-source read."""
import copy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import tests.dk_pr_fix
from prfix import capture, core, issue_finalization as final, issue_finalization_commit as commit, runtime_controls as runtime

ROOT = Path('/unit/finalization-commit')
AGENT = 'agent_' + '1' * 32


class SourceReadBoundary(BaseException):
    pass


def values():
    plan = {'fingerprint': '1' * 64, 'repository': {'owner': 'owner', 'name': 'repo'},
        'issue_request': {'instructions': 'Preserve the issue.'}, 'logical_run': 'issue',
        'execution_fingerprint': '2' * 64, 'tasks': [{'id': 'assessment', 'kind': 'alternatives'}]}
    owner = {'version': 1, 'kind': 'issue-alternatives-original-owner', 'plan': plan['fingerprint'],
        'repository': plan['repository'], 'request': core.digest(plan['issue_request']), 'logical_run': plan['logical_run'],
        'occurrence': 'assessment', 'execution_fingerprint': plan['execution_fingerprint'],
        'root_run_id': '3' * 32, 'native_plan_identity': '4' * 64,
        'package': {'workflow': final.handles.ROOT}, 'provenance': {'skill': 'dk-issue-alternatives'}}
    snapshot = {key: owner[key] for key in ('root_run_id', 'native_plan_identity')}
    snapshot.update(scope_digest='5' * 64, capture_identity='6' * 64, finalized=True,
        handles=[{'run_id': '7' * 32, 'workflow': final.handles.STAGE, 'job': 'native', 'step': 'stage',
            'iteration': 1, 'attempt_id': '8' * 32, 'attempt_status': 'succeeded', 'message_owner_attempt_id': '8' * 32,
            'attempt': 1, 'agent': AGENT, 'worker_present': True, 'closed': True,
            'messages': [{'message_id': '9' * 32, 'sequence': 1, 'generation': 1, 'status': 'succeeded',
                'session_fingerprint': 'a' * 64, 'result_sha256': 'b' * 64, 'terminal': True, 'cleanup_confirmed': True}]}])
    closure = {'finalized': True, 'terminal': 'terminal', 'native_handles': snapshot, 'disposal': 'held',
        'receipt': {'operation': 'c' * 64, 'input': 'd' * 64, 'intent': 'artifacts/intent.json'}}
    inputs = {'plan': 'plan', 'task': 'assessment', 'terminal': 'terminal', 'closure': closure}
    context = {'run_id': owner['root_run_id'], 'job_id': final.handles.JOB, 'step_id': final.handles.COMMIT_STEP,
        'iteration': 1, 'attempt_id': 'e' * 32, 'attempt': 1, 'generation': 1,
        'operation_key': 'commit-finalization', 'execution_fingerprint': plan['execution_fingerprint']}
    envelope = {'protocol': 'action-v1', 'phase': 'execute', 'context': context,
        'runtime_owner': {'run_id': 'f' * 32, 'generation': 2},
        'input': {'operation': commit.OPERATION, 'payload': inputs},
        'task_state': {'socket': '/engine-task-state/rpc.sock', 'token': '0' * 64},
        'caller_deadline': {'version': 1, 'clock': 'linux-clock-monotonic-v1', 'end_ns': 12_000_000_000,
            'scope': {'phase': 'execute', 'context': {key: value for key, value in context.items()
                if key != 'execution_fingerprint'}, 'runtime_owner': {'run_id': 'f' * 32, 'generation': 2}}}}
    current = {'version': 1, 'phase': 'execute',
        'original_action': {'workflow': final.handles.ROOT, **{key: context[key] for key in
            ('run_id', 'job_id', 'step_id', 'iteration', 'attempt_id', 'attempt', 'generation')}},
        'runtime_owner': envelope['runtime_owner'], **{key: owner[key] for key in
            ('root_run_id', 'native_plan_identity', 'package', 'provenance')}}
    return plan, owner, inputs, envelope, current


class FinalizationCommitRules(unittest.TestCase):
    def setUp(self):
        self.plan, self.owner, self.inputs, self.envelope, self.current = values()
        self.owner_ref = 'artifacts/owner.json'; self.calls = []
        clock = patch.object(runtime, 'time', SimpleNamespace(monotonic=lambda: 10., monotonic_ns=lambda: 10_000_000_000))
        clock.start(); self.addCleanup(clock.stop)
        def read(root, reference):
            self.assertEqual((root, reference), (ROOT, self.owner_ref)); return copy.deepcopy(self.owner)
        reader = patch.object(commit.issue, 'read_artifact', side_effect=read)
        reader.start(); self.addCleanup(reader.stop)
        def execute(sql, parameters):
            self.assertEqual((sql, parameters), ('SELECT * FROM operations WHERE id=?',
                (core.digest(['issue_original_owner', self.plan['fingerprint']]),)))
            return SimpleNamespace(fetchone=lambda: {'kind': 'issue_original_owner', 'state': 'complete',
                'input': core.digest(self.owner), 'result': self.owner_ref})
        self.ledger = SimpleNamespace(db=SimpleNamespace(execute=execute))
        def rpc(descriptor, query, deadline):
            self.assertEqual(descriptor, self.envelope['task_state'])
            self.assertEqual(query, {'operation': 'get_current_original_root_source_v1'})
            self.assertLessEqual(deadline, 12.); self.calls.append(query); raise SourceReadBoundary
        reader = patch.object(runtime, '_rpc', side_effect=rpc); reader.start(); self.addCleanup(reader.stop)

    def join(self): return commit._join(ROOT, self.ledger, self.plan, self.inputs, self.envelope)

    def admitted_before_source(self):
        with self.assertRaises(SourceReadBoundary): self.join()
        self.assertEqual(self.calls, [{'operation': 'get_current_original_root_source_v1'}]); self.calls.clear()

    def test_only_closed_finalized_terminal_output_with_held_disposal_reaches_source_read(self):
        self.admitted_before_source(); baseline = copy.deepcopy(self.inputs['closure'])
        for field, value in (('finalized', False), ('terminal', 'foreign'), ('disposal', 'allowed'), ('extra', True)):
            self.inputs['closure'] = {**baseline, field: value}
            with self.subTest(field=field), self.assertRaises(runtime.RuntimeUnavailable): self.join()
            self.assertEqual(self.calls, [])

    def test_receipt_requires_exact_operation_input_and_intent_fields_before_source_read(self):
        self.admitted_before_source(); receipt = copy.deepcopy(self.inputs['closure']['receipt'])
        for field, value in (('operation', 'foreign'), ('input', True), ('intent', ''), ('extra', True)):
            self.inputs['closure']['receipt'] = {**receipt, field: value}
            with self.subTest(field=field), self.assertRaises(runtime.RuntimeUnavailable): self.join()
            self.assertEqual(self.calls, [])

    def test_nonterminal_or_unclosed_native_handles_cannot_support_a_commit_receipt(self):
        baseline = copy.deepcopy(self.inputs['closure']['native_handles'])
        def require(snapshot):
            evidence = final.handles.decode_observation(snapshot, self.owner, 2)
            final.handles.require_finalized(evidence, [AGENT])
        require(baseline)
        for mutate in (lambda value: value.update(finalized=False),
                lambda value: value['handles'][0].update(closed=False),
                lambda value: value['handles'][0]['messages'][0].update(cleanup_confirmed=False)):
            snapshot = copy.deepcopy(baseline); mutate(snapshot)
            with self.subTest(snapshot=snapshot), self.assertRaises(runtime.RuntimeUnavailable): require(snapshot)

    def test_captured_original_owner_and_fixed_commit_coordinate_must_match(self):
        def current(value): return final.handles._current(value, self.envelope, self.owner, step=final.handles.COMMIT_STEP)
        self.assertEqual(current(self.current), self.current)
        baseline = copy.deepcopy(self.current)
        for coordinate, value in (('native_plan_identity', '0' * 64), ('root_run_id', '0' * 32),
                ('package.workflow', 'workflows/foreign.yml'), ('original_action.generation', 2),
                ('runtime_owner.generation', 3), ('original_action.workflow', 'workflows/helper.yml')):
            changed = copy.deepcopy(baseline); target = changed; names = coordinate.split('.')
            for name in names[:-1]: target = target[name]
            target[names[-1]] = value
            with self.subTest(coordinate=coordinate), self.assertRaises(runtime.RuntimeUnavailable): current(changed)
