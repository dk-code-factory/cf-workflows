"""Public CI policy schema, projection and exact-attempt evidence with memory ports."""
import copy
import unittest
from unittest.mock import Mock, patch

from tests import dk_pr_fix  # noqa: F401 (installed helper import path only)
from tests.test_ci_skill_rules import CIGitHub, HEAD, OTHER_HEAD, PR, WORKFLOW
from cf_workflows import admission, dk_ci, dk_pr_fix as preflight
from prfix import ci, ci_policy


def policy():
    return {'classifications': [{'check_id': '9', 'run_id': '3', 'job_id': '4', 'attempt': 1,
        'kind': 'exception', 'workflow': WORKFLOW, 'job': 'Test', 'rule': 'allowed',
        'test': 'TestFlaky', 'signature': 'intermittent gateway timeout'}],
        'exceptions': [{'id': 'allowed', 'kind': 'test', 'workflow': WORKFLOW, 'job': 'Test',
            'reason': 'Exact configured exception.', 'test': 'TestFlaky',
            'signature': 'intermittent gateway timeout'}]}


def configuration(options):
    return {'schema_version': 1, 'kind': 'configuration', 'suite': admission.SUITE, 'revision': 'rev-1',
        'scopes': [{'id': 'repo', 'selector': {'kind': 'repository', 'id': 'github.com/owner/repo'},
            'options': options, 'permissions': {}, 'prompts': [], 'skills': [], 'preferences': []}], 'resources': [],
        'admission': {'structural': 'pending', 'semantic': None, 'request_id': None, 'context_digest': None,
                     'resource_digest': None, 'capability_digest': None, 'evidence_refs': []}}


def snapshot():
    return {'request': {'pr': PR, 'original_instructions': 'Observe current CI.', 'logical_run': 'ci-literal',
                        'authorizations': {}},
        'options': {key: {'value': value} for key, value in {
            'tasks': [{'stage': 'ci'}], 'finalizers': [], 'reviewers': [],
            'ci': {'timeout_seconds': 1800, 'poll_interval_seconds': 30, 'classification_timeout_seconds': 60,
                'no_checks_grace_seconds': 60, 'pending_extension_seconds': 1800, 'max_pending_extensions': 1},
            'merge_method': 'squash', 'accounts': [], 'settings': {}, 'turns': 8,
            'requirements': [], 'prohibitions': []}.items()},
        'plan': {'tasks': [], 'stages': [{'kind': 'ci', 'phase': 'tasks'}]}, 'prompts': [], 'preferences': [],
        'permissions': {action: {'effective': False} for action in admission.ACTIONS},
        'limits': {'review_cycles': 5, 'retries_per_task': 1, 'ci_repairs_per_cycle': 0,
                   'ci_reruns_per_head': 3, 'max_parallel_reviewers': 0}}


class PolicyRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('CI policy rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

    def test_direct_public_entry_preserves_configured_policy_and_own_timing_overrides(self):
        for wrapped in (False, True):
            selected = policy()
            if wrapped:
                selected['exceptions'] = {'entries': selected['exceptions']}
            original = configuration({'ci': {**selected, 'timeout_seconds': 600}, 'limits': {'ci_reruns_per_head': 1}})
            saved = copy.deepcopy(original)
            captured = []
            def admit(**arguments):
                captured.append(arguments)
                return {'preflight': 'admitted', 'inputs': copy.deepcopy(arguments['invocation']['options']),
                        'snapshot': {'plan': {'tasks': [], 'stages': [{'kind': 'ci', 'phase': 'tasks'}]}}}
            transport = Mock()
            # The downstream admission is a port here; configured scope resolution,
            # entry option validation and merge precedence are the production rules.
            with self.subTest(wrapped=wrapped), patch.object(preflight, 'preflight', side_effect=admit), \
                    patch.object(admission, '_ci_policy', return_value=ci_policy):
                result = dk_ci.preflight(request={'pr': 'https://github.com/owner/repo/pull/7',
                    'instructions': 'Observe CI.'}, configuration=original, options={'timeout_seconds': 900},
                    deployment={}, repository='/unit/repository', transport=transport)
                self.assertEqual(result['preflight'], 'admitted')
                self.assertEqual({key: result['inputs']['ci'][key] for key in selected}, selected)
                self.assertEqual(result['inputs']['ci']['timeout_seconds'], 900)
                self.assertEqual(result['inputs']['limits']['ci_repairs_per_cycle'], 0)
                self.assertEqual(captured[0]['invocation']['options']['tasks'], [{'stage': 'ci'}])
                self.assertEqual(original, saved)
                denied = dk_ci.preflight(request={'pr': 'https://github.com/owner/repo/pull/7',
                    'instructions': 'Observe CI.'}, options=selected, deployment={}, repository='/unit/repository',
                    transport=transport)
                self.assertEqual(denied['preflight'], 'rejected')
                self.assertEqual(len(captured), 1)
                self.assertEqual(transport.mock_calls, [])

    def test_projection_retains_independent_policy_copy_and_absent_default_bytes(self):
        baseline = snapshot()
        before = preflight.workflow_projection(baseline)
        self.assertEqual(before['inputs']['ci'], {'timeout_seconds': 1800, 'poll_interval_seconds': 30,
            'classification_timeout_seconds': 60, 'no_checks_grace_seconds': 60,
            'pending_extension_seconds': 1800, 'max_pending_extensions': 1})
        selected = policy()
        value = copy.deepcopy(baseline)
        value['options']['ci']['value'].update(copy.deepcopy(selected))
        original = copy.deepcopy(value)
        expected = copy.deepcopy(before)
        expected['inputs']['ci'].update(selected)
        actual = preflight.workflow_projection(value)
        self.assertEqual(actual, expected)
        actual['inputs']['ci']['classifications'][0]['attempt'] = 8
        actual['inputs']['ci']['exceptions'][0]['reason'] = 'changed'
        self.assertEqual(value, original)
        value['options']['ci']['value'] = {**baseline['options']['ci']['value'],
                                         'classifications': [], 'exceptions': {'entries': []}}
        empty = preflight.workflow_projection(value)['inputs']['ci']
        self.assertEqual(empty['classifications'], [])
        self.assertEqual(empty['exceptions'], {'entries': []})
        self.assertEqual(preflight.workflow_projection(baseline), before)

    def test_malformed_policies_reject_public_and_helper_before_any_effect(self):
        malformed = [('classifications', {}), ('exceptions', {'entries': [], 'other': []}), ('exceptions', None)]
        candidate = policy()['classifications'][0]
        for change in ({'attempt': True}, {'run_id': True}, {'job_id': '0'}, {'kind': 'unknown'},
                       {'extra': 'unknown'}, {'issue': 'https://github.com/owner/repo/issues/1'}):
            malformed.append(('classifications', [{**candidate, **change}]))
        for missing in ('check_id', 'workflow', 'job', 'run_id', 'job_id', 'attempt', 'rule'):
            malformed.append(('classifications', [{k: v for k, v in candidate.items() if k != missing}]))
        flake = {k: v for k, v in candidate.items() if k != 'rule'}
        flake.update(kind='flake', issue='https://github.com/owner/repo/issues/1')
        for change in ({'issue': 'http://github.com/owner/repo/issues/1'}, {'rule': 'forbidden'},
                       {'signature': ''}, {'test': None}):
            malformed.append(('classifications', [{**flake, **change}]))
        for missing in ('test', 'signature', 'issue'):
            malformed.append(('classifications', [{k: v for k, v in flake.items() if k != missing}]))
        rule = policy()['exceptions'][0]
        malformed.extend([('exceptions', [rule, rule]), ('exceptions', [{**rule, 'extra': True}]),
            ('exceptions', [{k: v for k, v in rule.items() if k != 'test'}]),
            ('exceptions', [{**rule, 'kind': 'pipeline'}])])
        # Canonical source loading is covered separately by SourceContracts. This
        # reader port supplies the real production schema module, never a verdict.
        with patch.object(admission, '_ci_policy', return_value=ci_policy):
            admission.check_option('ci', policy(), 'options.ci', {})
            ci.configuration({'ci': policy()})
            for key, value in malformed:
                with self.subTest(key=key, value=value):
                    with self.assertRaises(admission.AdmissionError) as raised:
                        admission.check_option('ci', {key: value}, 'options.ci', {})
                    self.assertEqual(raised.exception.path, 'options.ci.' + key)
                    with self.assertRaises(ValueError):
                        ci.configuration({'ci': {key: value}})

    def test_projected_policy_reaches_existing_exact_attempt_evidence_validator(self):
        value = snapshot()
        value['options']['ci']['value'].update(policy())
        projected = preflight.workflow_projection(value)
        github = CIGitHub(); github.failed(9, 3, 4)
        observation = github.observe_ci(PR, HEAD)
        plan = {'pr': PR, 'options': {'ci': projected['inputs']['ci']}}
        success = ci.classify_current(github, plan, observation)
        self.assertEqual((success['status'], success['outcome']), ('success', 'accepted_exceptions'))
        self.assertEqual(success['classifications'][0]['attempt'], 1)
        for variant in ('head', 'attempt', 'test', 'logs'):
            with self.subTest(variant=variant):
                changed = copy.deepcopy(observation); changed_plan = copy.deepcopy(plan)
                github.unavailable.clear()
                if variant == 'head': changed['head'] = OTHER_HEAD
                elif variant == 'attempt': changed['checks'][0]['attempt'] = 2
                elif variant == 'test': changed_plan['options']['ci']['classifications'][0]['test'] = 'OtherTest'
                else: github.unavailable.add('logs')
                refused = ci.classify_current(github, changed_plan, changed)
                self.assertEqual(refused['status'], 'failed')
                self.assertTrue(refused['rejected'])
        self.assertEqual(set(github.calls) - {'observe_ci', 'request', 'actions/runs', 'actions/jobs', 'logs'}, set())
