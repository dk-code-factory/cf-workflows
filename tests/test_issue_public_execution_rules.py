"""Issue-only admission and output policies over literal captured values."""
import copy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cf_workflows import admission, installed_issue_alternatives as public
import tests.dk_pr_fix
from prfix import capture, issue_deadline, runtime_controls as runtime


class InstallationReadBoundary(BaseException):
    pass


class CapturedTransport:
    def prepare_admission(self): raise AssertionError('admission was not requested')
    def verify_installation(self): raise InstallationReadBoundary


def request():
    return {'repository': 'github.com/owner/repo', 'instructions': 'Compare the complete issue.',
        'logical_run': 'public_original_issue', 'authorizations': {}}


def entry_inputs():
    return {'requirements': [{'source': 'issue:27', 'text': 'Solve the entire issue.'}]}


class PublicIssueRules(unittest.TestCase):
    def test_missing_requirements_custom_prompts_pr_and_write_requests_refuse_before_start(self):
        original = request(); inputs = entry_inputs()
        selected = public.settings('dk-issue-alternatives', original, inputs, None)
        self.assertEqual(selected['requirements'], inputs['requirements'])
        cases = [(original, {}, 'requirements'),
            ({'pr': 'https://github.com/owner/repo/pull/7', 'instructions': original['instructions']}, inputs, 'request.pr'),
            ({**original, 'authorizations': {'reply': {'request_id': 'reply', 'instruction': 'Reply', 'source': 'user'}}},
                inputs, 'request.authorizations'),
            (original, {**inputs, 'options': {'assessment_prompt': 'Replace the assessment.'}}, 'entry_inputs.options')]
        for target, values, path in cases:
            with self.subTest(path=path), self.assertRaises((admission.AdmissionError, public.alternatives.StageError)) as caught:
                public.settings('dk-issue-alternatives', target, values, None)
            self.assertEqual(caught.exception.path, path)
        arguments = dict(name='dk-issue-alternatives', request=original, deployment={}, configuration=None,
            invocation=None, entry_inputs=inputs, repository='/unit/repository', transport=CapturedTransport(), install='/unit/install')
        with self.assertRaises(InstallationReadBoundary): public.preflight(**arguments)
        rejected = public.preflight(**{**arguments, 'invocation': {'prompts': [{'id': 'custom'}]}})
        self.assertEqual((rejected['preflight'], rejected['error']['path']), ('rejected', 'invocation'))

    def test_branch_or_missing_route_is_not_inferred_as_whole_problem(self):
        inputs = {**entry_inputs(), 'route': 'whole-problem'}
        self.assertEqual(public.settings('dk-alternatives-review', request(), inputs, None)['route'], 'whole-problem')
        for route in ('branch', None):
            with self.subTest(route=route), self.assertRaises(public.alternatives.StageError):
                public.settings('dk-alternatives-review', request(), {**inputs, 'route': route}, None)

    def test_foreign_terminal_projection_cannot_complete_the_public_result(self):
        transport = SimpleNamespace(contract=SimpleNamespace(outputs=('complete', 'ready', 'provisional', 'analysis')))
        output = {'complete': True, 'ready': False, 'provisional': False, 'analysis': 'artifacts/' + 'a' * 64 + '.json'}
        def outputs(value): return public.IssueAlternativesTransport._outputs(transport, {'outputs': value})
        self.assertEqual(outputs(output), output)
        for field, value in (('analysis', 'invented-analysis'), ('complete', False), ('complete', 1),
                ('ready', True), ('provisional', True), ('extra', True)):
            with self.subTest(field=field, value=value), self.assertRaises(admission.AdmissionError): outputs({**output, field: value})

    def test_prepared_plan_accepts_one_baseline_readonly_issue_occurrence(self):
        transport = object.__new__(public.IssueAlternativesTransport)
        original = {'semantic_required': False, 'custom': {'prompts': False}, 'original': {'pr': None},
            'effective_permissions': {'reply': {'effective': False}}, 'tasks': [{'adapter': 'issue-alternatives'}],
            'stages': [{'kind': 'tasks', 'phase': 'tasks'}], 'adapters': {}, 'prompts': [], 'preferences': [],
            'limits': {}, 'options': {'finalizers': {'value': []}, 'reviewers': {'value': []}}}
        transport._check_prepared(original)
        changes = (('semantic_required', True), ('custom', {'prompts': True}), ('original', {'pr': {'number': 7}}),
            ('effective_permissions', {'reply': {'effective': True}}), ('tasks', [{'adapter': 'pr-alternatives'}]),
            ('stages', [{'kind': 'finalizers', 'phase': 'finalizers'}]),
            ('options', {'finalizers': {'value': ['publish']}, 'reviewers': {'value': []}}))
        for field, value in changes:
            with self.subTest(field=field), self.assertRaises(admission.AdmissionError):
                transport._check_prepared({**original, field: value})


class PublicCallerRules(unittest.TestCase):
    def setUp(self):
        context = {'run_id': 'a' * 32, 'job_id': 'action', 'step_id': 'action', 'iteration': 0,
            'attempt_id': 'original-helper', 'attempt': 1, 'generation': 1,
            'operation_key': 'next-original', 'execution_fingerprint': 'b' * 64}
        owner = {'run_id': 'c' * 32, 'generation': 2}
        self.envelope = {'protocol': 'action-v1', 'phase': 'execute', 'context': context, 'runtime_owner': owner,
            'input': {'operation': 'alternatives_next', 'payload': {'plan': 'artifacts/plan.json'}},
            'caller_deadline': {'version': 1, 'clock': 'linux-clock-monotonic-v1', 'end_ns': 11_000_000_000,
                'scope': {'phase': 'execute', 'context': {key: value for key, value in context.items()
                    if key != 'execution_fingerprint'}, 'runtime_owner': copy.deepcopy(owner)}}}
        self.now = 10.
        clock = SimpleNamespace(monotonic=lambda: self.now, monotonic_ns=lambda: int(self.now * 1e9))
        for module in (runtime, issue_deadline):
            replacement = patch.object(module, 'time', clock); replacement.start(); self.addCleanup(replacement.stop)

    def test_expired_or_foreign_carrier_rejects_before_issue_scratch_or_rpc(self):
        with issue_deadline.scope(self.envelope):
            self.assertGreater(issue_deadline.remaining(5), 0)
            self.assertLessEqual(issue_deadline.end(), 11.)
        self.assertIsNone(issue_deadline.end())
        baseline = copy.deepcopy(self.envelope)
        for mode in ('expired', 'foreign', 'bool-version', 'payload-only'):
            envelope = copy.deepcopy(baseline)
            if mode == 'expired': envelope['caller_deadline']['end_ns'] = 9_000_000_000
            elif mode == 'foreign': envelope['caller_deadline']['scope']['runtime_owner']['generation'] += 1
            elif mode == 'bool-version': envelope['caller_deadline']['version'] = True
            else: envelope['input']['payload']['caller_deadline'] = envelope.pop('caller_deadline')
            with self.subTest(mode=mode), self.assertRaises(runtime.RuntimeUnavailable): runtime.caller_deadline(envelope)
            self.assertIsNone(issue_deadline.end())

    def test_expiry_at_scope_exit_restores_the_prior_end_without_renewal(self):
        with self.assertRaises(TimeoutError):
            with issue_deadline.scope(self.envelope):
                original = issue_deadline.end(); self.now = 11.1
                self.assertEqual(issue_deadline.end(), original)
        self.assertIsNone(issue_deadline.end())
