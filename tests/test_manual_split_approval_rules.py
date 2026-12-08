"""Manual split answers and replay decisions over literal claim/read ports."""
import copy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import tests.dk_pr_fix
from prfix import core, splitting

ROOT = Path('/unit/manual-split')


class ManualApprovalRules(unittest.TestCase):
    def setUp(self):
        self.plan = {'fingerprint': 'a' * 64, 'logical_run': 'manual'}
        self.task = {'id': 'assess-scope', 'adapter': 'assess-scope'}
        self.claim = {'id': 'f' * 64, 'agent': 'agent_' + 'b' * 32}
        self.assignment = {'splitting': {'evidence': {'pr': {'head': 'c' * 40}, 'branch': 'refs/heads/change'}}}
        self.value = {'outcome': 'split', 'splits': [{'id': 'notes', 'kind': 'unrelated', 'paths': ['notes file.md'],
            'branch': 'split/notes', 'message': 'Move notes'}], 'source_message': 'Keep related changes', 'summary': 'Move unrelated notes.'}
        self.values = {'evacuate_unrelated': 'manual'}; self.extra = {'rewrite': None, 'validation_commands': []}
        self.head = 'c' * 40; self.branch = 'refs/heads/change'; self.rows = []; self.artifacts = {}; self.writes = []
        def git(root, *args, **kwargs):
            self.assertEqual(root, ROOT)
            if args == ('rev-parse', '--verify', '--quiet', 'HEAD'):
                self.assertEqual(kwargs, {'env': None, 'check': False}); return (self.head + '\n').encode()
            self.assertEqual((args, kwargs), (('symbolic-ref', '-q', 'HEAD'), {})); return (self.branch + '\n').encode()
        port = patch.object(splitting, 'git', side_effect=git); port.start(); self.addCleanup(port.stop)
        def execute(sql):
            self.assertEqual(sql, "SELECT id,input,result FROM operations WHERE kind='split_build' AND state='complete' ORDER BY rowid DESC")
            return copy.deepcopy(self.rows)
        self.ledger = SimpleNamespace(db=SimpleNamespace(execute=execute))
        def read(root, reference): self.assertEqual(root, ROOT); return copy.deepcopy(self.artifacts[reference])
        port = patch.object(splitting, 'read_artifact', side_effect=read); port.start(); self.addCleanup(port.stop)
        def write(root, value):
            self.assertEqual(root, ROOT); self.writes.append(copy.deepcopy(value))
            reference = 'artifacts/' + core.digest(value) + '.json'; self.artifacts[reference] = copy.deepcopy(value); return reference
        port = patch.object(splitting, 'artifact', side_effect=write); port.start(); self.addCleanup(port.stop)
        self.first = self.call({})
        self.answer = {'proposal': self.first['proposal'], 'evidence_id': self.first['evidence_id'],
            'gate_id': 'original-gate', 'answer_id': 'original-answer',
            'answer': {'decision': 'approve', 'plan_digest': self.first['plan_digest']}}

    def call(self, inputs):
        return splitting._manual_approval(ROOT, self.ledger, self.plan, self.task, self.claim, self.assignment,
            self.value, self.values, self.extra, inputs)

    def retained(self, output):
        value = {'operation': 'd' * 64, 'input': 'e' * 64,
            'result': {'output': output, 'evidence': {'operation': 'd' * 64, 'input': 'e' * 64}}}
        reference = 'artifacts/' + core.digest(value) + '.json'; self.artifacts[reference] = copy.deepcopy(value)
        self.rows = [{'id': 'd' * 64, 'input': 'e' * 64, 'result': reference}]
        return reference

    def test_closed_answer_and_proposal_currentness_refuse_before_git_effects(self):
        self.assertEqual(self.call(self.answer), self.answer)
        for key, value in (('evidence_id', 'foreign'), ('gate_id', ''), ('answer_id', ''),
                ('proposal', 'artifacts/' + '0' * 64 + '.json'),
                ('answer', {'decision': 'approve', 'plan_digest': 'foreign'}),
                ('answer', {'decision': 'approve', 'plan_digest': self.first['plan_digest'], 'grant': True}),
                ('answer', {'decision': 'yes', 'plan_digest': self.first['plan_digest']}), ('extra', True),
                ('gate_id', 'x' * 257), ('answer_id', 'nul\0id')):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError): self.call({**self.answer, key: value})
        self.assertEqual(len(self.writes), 1)

    def test_exact_answer_and_decline_bind_the_original_gate_without_rewrite_authority(self):
        self.assertTrue(self.first['ask']); self.assertEqual(self.first['payload']['claim'], self.claim)
        self.assertEqual(self.call({**self.answer, 'plan': 'plan', '_operation': 'ignored-helper-key'}), self.answer)
        decline = {**self.answer, 'answer': {**self.answer['answer'], 'decision': 'decline'}}
        result = self.call(decline)
        self.assertEqual((result['status'], result['approval'], result['operation'], result['items']), ('proposed', 'declined', None, []))
        self.assertEqual(result['approval_evidence'], decline); self.assertNotIn('ask', result)
        self.assertIsNone(self.extra['rewrite']); self.assertEqual(len(self.writes), 1)

    def test_changed_checkout_or_retained_proposal_refuses_before_artifact_writes(self):
        self.assertEqual(self.call(self.answer), self.answer)
        for head, branch in (('d' * 40, self.branch), (self.head, 'refs/heads/foreign')):
            self.head, self.branch = head, branch
            with self.subTest(head=head, branch=branch), self.assertRaisesRegex(ValueError, 'checkout moved'): self.call(self.answer)
            self.head, self.branch = 'c' * 40, 'refs/heads/change'
        proposal = self.artifacts[self.first['proposal']]; proposal['plan_digest'] = 'foreign'
        with self.assertRaisesRegex(ValueError, 'proposal differs'): self.call(self.answer)
        self.assertEqual(len(self.writes), 1)

    def test_oversized_proposal_refuses_before_retention_or_question(self):
        self.assertTrue(self.first['ask']); self.writes.clear(); self.value['summary'] = 'x' * (1 << 20)
        with self.assertRaisesRegex(ValueError, 'bounded input-gate'): self.call({})
        self.assertEqual(self.writes, [])

    def test_exact_effect_free_answer_replays_without_reasking_but_changed_policy_asks(self):
        for decision in ('decline', 'approve'):
            answer = {**self.answer, 'answer': {**self.answer['answer'], 'decision': decision}}
            checked = self.call(answer)
            output = checked if decision == 'decline' else {'operation': None, 'items': [], 'status': 'assessed', 'approval': checked}
            self.retained(output); before = len(self.writes)
            self.assertEqual(self.call({}), checked); self.assertEqual(len(self.writes), before)
        self.values = {**self.values, 'split_related': 'manual'}
        fresh = self.call({}); self.assertTrue(fresh['ask']); self.assertNotEqual(fresh['proposal'], self.first['proposal'])

    def test_retained_answer_requires_the_original_journal_and_output_associations(self):
        checked = self.call(self.answer)
        reference = self.retained({'operation': None, 'items': [], 'status': 'assessed', 'approval': checked})
        self.assertEqual(self.call({}), checked); original = copy.deepcopy(self.artifacts[reference])
        for mutate in (lambda value: value.update(operation='foreign'), lambda value: value.update(input='foreign'),
                lambda value: value['result']['evidence'].update(operation='foreign'),
                lambda value: value['result']['output'].update(items=['invented-effect']),
                lambda value: value['result']['output'].update(approval={})):
            value = copy.deepcopy(original); mutate(value)
            reference = 'artifacts/' + core.digest(value) + '.json'; self.artifacts[reference] = value
            self.rows[0]['result'] = reference
            with self.subTest(value=value), self.assertRaises(ValueError): self.call({})
