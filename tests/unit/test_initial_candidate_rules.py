"""Initial candidate rules with literal assignments and retained-read ports."""
import copy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import tests.dk_pr_fix
from prfix import app, initial_candidate
from prfix.core import canonical, digest
from prfix.prepare import custom_policy, custom_prompts, customize


def candidate_values():
    task = dict(id='inspect', kind='inspection', writes=False, cacheable=True, definition='leaf',
                assignment='Inspect this change.', checklist=[], runtime_fingerprint='b' * 64,
                assignment_contract=initial_candidate.CONTRACT)
    plan = dict(mode='fix', assignment_contract=initial_candidate.CONTRACT, tasks=[task],
                stages=[{'kind': 'tasks'}], turns=8)
    assignment = dict(format='cf-task-assignment-v1', claim='claim_original', task=copy.deepcopy(task),
        snapshot={'source': 'original'}, instructions='Review only.', settings={}, findings=[],
        verified_existing_fixes=[], payload={'value': True}, invocation=0, authorization={}, report_contract={})
    candidate = initial_candidate.render(assignment, turns=8)
    assignment['initial_candidate'] = {'version': initial_candidate.CONTRACT, 'digest': digest(candidate), 'turns': 8}
    report = {'complete': True, 'findings': [], 'checklist': []}
    wrapper = {'claim': 'claim_original', 'agent': 'reviewer', 'round': 0, 'report': report}
    current = dict(id='claim_original', assignment='artifacts/' + 'a' * 64 + '.json',
                   report='artifacts/' + 'b' * 64 + '.json', agent='reviewer', coverage='coverage')
    accepted = dict(reference=current['report'], task=task['id'], kind=task['kind'], agent=current['agent'],
                    fingerprint=current['coverage'], report=canonical(report).decode())
    submission = dict(agent=current['agent'], report=accepted['report'])
    return plan, task, assignment, candidate, current, wrapper, accepted, submission


class EvidenceRows:
    def __init__(self, accepted, submission):
        self.accepted, self.submission = accepted, submission
        self.calls = []

    def execute(self, query, parameters):
        self.calls.append((query, parameters))
        if query == 'SELECT * FROM accepted_reports WHERE reference=?': row = self.accepted
        elif query == 'SELECT agent,report FROM submissions WHERE claim_id=? AND round=?': row = self.submission
        else: raise AssertionError('unexpected candidate query: ' + query)
        return SimpleNamespace(fetchone=lambda: copy.deepcopy(row))


class InitialCandidateRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('candidate unit crossed I/O boundary: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        (self.plan, self.task, self.assignment, self.candidate, self.current,
         self.wrapper, accepted, submission) = candidate_values()
        self.rows = EvidenceRows(accepted, submission)
        self.ledger = SimpleNamespace(db=self.rows)
        self.root = Path('/unit/workspace')
        def read(root, reference):
            self.assertEqual(root, self.root)
            if reference == self.current['assignment']: return copy.deepcopy(self.assignment)
            if reference == self.current['report']: return copy.deepcopy(self.wrapper)
            raise AssertionError('unexpected candidate artifact: ' + reference)
        guard = patch.object(app, 'read_artifact', side_effect=read)
        self.reader = guard.start(); self.addCleanup(guard.stop)

    def match(self, candidate=None):
        return app._candidate_matches(self.root, self.ledger, self.task, self.current,
                                      self.candidate if candidate is None else candidate)

    def base(self):
        return {key: copy.deepcopy(value) for key, value in self.assignment.items() if key != 'initial_candidate'}

    def test_exact_candidate_matches_only_with_original_wrapper_accepted_and_submission(self):
        self.assertTrue(self.match())
        self.assertEqual(self.reader.call_args_list, [unittest.mock.call(self.root, self.current['assignment']),
                                                     unittest.mock.call(self.root, self.current['report'])])
        self.assertEqual(self.rows.calls, [
            ('SELECT * FROM accepted_reports WHERE reference=?', (self.current['report'],)),
            ('SELECT agent,report FROM submissions WHERE claim_id=? AND round=?', (self.current['id'], 0))])
        self.assertIn('initial_candidate', self.assignment, 'reads do not mutate the retained assignment')

    def test_every_rendered_semantic_value_remains_in_comparison(self):
        assignment = self.base()
        cases = [('settings', {'custom': {'future': [None, 'different']}}),
                 ('snapshot', {**assignment['snapshot'], 'future': 'different'}),
                 ('authorization', {'custom': {'source': 'different'}}),
                 ('instructions', 'Different exact instructions'), ('report_contract', 'Different contract'),
                 ('findings', [{'id': 'future', 'exact': 'different'}]),
                 ('verified_existing_fixes', {'future': 'different'}),
                 ('task', {**assignment['task'], 'unknown': {'exact': 'different'}}),
                 ('task', {**assignment['task'], 'assignment': 'Different targeted prompt'}),
                 ('task', {**assignment['task'], 'policy': {'requirements': ['Different policy']}}),
                 ('task', {**assignment['task'], 'required': False})]
        for key, value in cases:
            with self.subTest(key=key, value=value):
                changed = initial_candidate.render({**assignment, key: value}, turns=8)
                self.assertFalse(self.match(changed))
        self.assertFalse(self.match(initial_candidate.render(assignment, turns=9)))
        self.assertEqual(self.rows.calls, [], 'different candidates decline before accepted-evidence reads')

    def test_payload_json_types_cannot_compare_equal_by_python_coercion(self):
        self.assertEqual(True, 1)
        assignment = self.base()
        assignment['payload'] = {'value': 1}
        changed = initial_candidate.render(assignment, turns=8)
        self.assertFalse(self.match(changed))
        self.assertIs(type(changed['task_input']['payload']['value']), int)
        self.assertEqual(self.rows.calls, [])

    def test_unversioned_foreign_or_malformed_candidate_markers_do_not_migrate(self):
        valid = self.assignment['initial_candidate']
        for marker in (None, 'foreign', {}, {**valid, 'version': 'future-contract'}, {**valid, 'unknown': True}):
            self.assignment['initial_candidate'] = marker
            with self.subTest(marker=marker): self.assertFalse(self.match())
        del self.assignment['initial_candidate']
        self.assertFalse(self.match())
        self.assertEqual(self.rows.calls, [])

    def test_wrong_retained_candidate_digest_does_not_match(self):
        self.assignment['initial_candidate']['digest'] = '0' * 64
        self.assertFalse(self.match())
        self.assertEqual(self.rows.calls, [])

    def test_missing_accepted_or_submission_rows_fail_original_evidence_guard(self):
        accepted, submission = self.rows.accepted, self.rows.submission
        for absent in ('accepted', 'submission'):
            self.rows.accepted, self.rows.submission = accepted, submission
            setattr(self.rows, absent, None)
            with self.subTest(absent=absent), self.assertRaisesRegex(ValueError, 'lost its original native evidence'):
                self.match()

    def test_wrapper_claim_agent_report_are_required_and_round_is_forwarded(self):
        original = copy.deepcopy(self.wrapper)
        for key, value in (('claim', 'other'), ('agent', 'other'), ('report', {'complete': False})):
            self.wrapper = {**original, key: value}
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'lost its original native evidence'):
                self.match()
        self.wrapper = original
        self.wrapper['round'] = 3
        self.assertTrue(self.match())
        self.assertEqual(self.rows.calls[-1][1], (self.current['id'], 3))

    def test_retained_assignment_claim_is_checked_even_when_candidate_is_identical(self):
        self.assignment['claim'] = 'other'
        with self.assertRaisesRegex(ValueError, 'lost its original native evidence'): self.match()

    def test_accepted_task_kind_agent_fingerprint_and_submission_associations_are_required(self):
        accepted, submission = copy.deepcopy(self.rows.accepted), copy.deepcopy(self.rows.submission)
        for key in ('task', 'kind', 'agent', 'fingerprint'):
            self.rows.accepted = {**accepted, key: 'other'}
            with self.subTest(accepted=key), self.assertRaisesRegex(ValueError, 'lost its original native evidence'):
                self.match()
        self.rows.accepted = accepted
        for key in ('agent', 'report'):
            self.rows.submission = {**submission, key: 'other'}
            with self.subTest(submission=key), self.assertRaisesRegex(ValueError, 'lost its original native evidence'):
                self.match()

    def test_special_and_unknown_context_are_not_supported(self):
        self.assertTrue(initial_candidate.supports(self.plan, self.task, {'task': self.task['id']}))
        for changed in ({'writes': True}, {'cacheable': False}, {'kind': 'decisions'},
                        {'supplied_skill': {}}, {'alternatives_handoff': 'other'}, {'splitting': 'unknown'},
                        {'kind': 'reply'}, {'kind': 'description', 'skill': 'describe-pr'}):
            with self.subTest(task=changed):
                self.assertFalse(initial_candidate.supports(self.plan, {**self.task, **changed}, {'task': self.task['id']}))
        for inputs in ({'publication': 'audience'}, {'future_context': {'unknown': True}}):
            with self.subTest(inputs=inputs): self.assertFalse(initial_candidate.supports(self.plan, self.task, inputs))

    def test_known_routing_stays_supported_without_becoming_model_semantics(self):
        inputs = dict(task=self.task['id'], plan='original-plan', _operation='journal-operation', turns=8,
                      cycle=2, publication='', payload={'ordinary': True})
        self.assertTrue(initial_candidate.supports(self.plan, self.task, inputs))
        rendered = initial_candidate.render(self.base(), turns=8)
        self.assertFalse({'plan', '_operation', 'claim', 'invocation'} & set(rendered['task_input']))
        self.assertNotIn('runtime_fingerprint', rendered['task_input']['task'])
        self.assertNotIn('assignment_contract', rendered['task_input']['task'])

    def test_customized_prompt_settings_policy_and_unknown_fields_are_preserved_with_deep_copy(self):
        assignment = self.base()
        task = assignment['task']
        task.update(required=False, future_task_field={'keep': True}, base_assignment=task['assignment'])
        customize(task, 'local:review', 'tasks', custom_prompts([
            {'id': 'replace', 'slot': 'behavior_replacement', 'target': 'local:review', 'text': 'Exact replacement prompt'},
            {'id': 'custom', 'slot': 'task', 'target': 'local:review', 'text': 'Exact supplementary prompt'}]),
            custom_policy({'requirements': ['Exact policy']}))
        assignment['settings'] = {'include_summary': True, 'request_changes': False,
                                  'custom': {'unknown': [None, {'exact': '  value\n'}]}}
        assignment['payload'] = {'all': ['payload', None], 'claim': 'user-visible-value'}
        original = copy.deepcopy(assignment)
        rendered = initial_candidate.render(assignment, turns=8)
        self.assertTrue(rendered['prompt'].startswith('Exact replacement prompt\n'))
        self.assertEqual(rendered['task_input']['task']['policy'], task['policy'])
        self.assertEqual(rendered['task_input']['settings'], assignment['settings'])
        self.assertEqual(rendered['task_input']['payload'], assignment['payload'])
        rendered['task_input']['task']['future_task_field']['keep'] = False
        rendered['task_input']['settings']['custom']['unknown'].append('mutated')
        self.assertEqual(assignment, original)

    def test_strict_plan_validates_version_task_agreement_mode_and_stage(self):
        self.assertEqual(initial_candidate.validate_plan(self.plan), initial_candidate.CONTRACT)
        for key, value in (('assignment_contract', 'future'), ('assignment_contract', True),
                           ('mode', 'review'), ('tasks', []), ('stages', [{'kind': 'procedure'}])):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                initial_candidate.validate_plan({**self.plan, key: value})
        plan = copy.deepcopy(self.plan)
        del plan['tasks'][0]['assignment_contract']
        with self.assertRaisesRegex(ValueError, 'differs from its plan'): initial_candidate.validate_plan(plan)
