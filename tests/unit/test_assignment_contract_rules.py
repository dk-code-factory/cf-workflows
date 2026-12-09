"""Assignment protocol negotiation and retained delivery rules with literal memory ports."""
import copy
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from tests import dk_pr_fix as helper_fixtures  # noqa: F401 (installed helper import path only)
from tests.test_initial_candidate_rules import candidate_values
from cf_workflows import admission, dk_pr_fix, installed_admission
from prfix import app, initial_candidate
from prfix.prepare import prepare
from prepared_fixture import DEFAULT_ADAPTERS

PR_URL = 'https://github.com/owner/repo/pull/7'
REQUEST = {'pr': PR_URL, 'instructions': 'Fix the selected issue.', 'logical_run': 'contract'}
AUTH = {'request_id': 'continue', 'instruction': 'Continue this occurrence.', 'source': 'chat:1'}


class AssignmentContractRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('assignment contract rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

    def test_invalid_versions_and_other_public_entries_reject(self):
        for value in (None, False, 0, [], {}, '', 'future', 'LEGACY'):
            with self.subTest(value=value):
                with self.assertRaises(admission.AdmissionError) as raised:
                    admission.resolve_request({**REQUEST, 'assignment_contract': value})
                self.assertEqual(raised.exception.path, 'request.assignment_contract')
                with self.assertRaisesRegex(ValueError, 'unsupported assignment contract'):
                    initial_candidate.version(value)
        self.assertEqual(initial_candidate.version(), 'legacy')
        for value in ('legacy', initial_candidate.CONTRACT):
            self.assertEqual(admission.resolve_request({**REQUEST, 'assignment_contract': value})['assignment_contract'], value)
            self.assertEqual(initial_candidate.version(value), value)
        with self.assertRaisesRegex(admission.AdmissionError, 'only by dk-pr-fix'):
            installed_admission.dispatch({'skill': 'dk-pr-feedback-read', 'scope': {'skill': 'dk-pr-feedback-read'},
                'request': {'inputs': {'schema_version': 1, 'kind': 'cf-workflows-admission',
                    'configuration': None, 'deployment': {},
                    'request': {**REQUEST, 'assignment_contract': initial_candidate.CONTRACT}}}}, None)

    def test_projection_negotiates_a_declared_input_without_altering_the_original_request(self):
        options = copy.deepcopy(admission.DEFAULTS)
        options.update(tasks=['assess-scope'], finalizers=[], reviewers=[])
        snapshot = {'request': admission.resolve_request(REQUEST),
            'options': {name: {'value': value} for name, value in options.items()},
            'plan': {'tasks': [{'adapter': 'assess-scope'}]},
            'adapters': {'assess-scope': admission.check_adapter('assess-scope',
                copy.deepcopy(admission.BASELINE_ADAPTERS['assess-scope']), 'literal.adapter')},
            'permissions': {name: {'effective': False} for name in admission.ACTIONS},
            'limits': copy.deepcopy(admission.DEFAULTS['limits']), 'prompts': [], 'preferences': []}
        absent = dk_pr_fix.workflow_projection(snapshot)
        self.assertNotIn('assignment_contract', absent['inputs'])
        for version in ('legacy', initial_candidate.CONTRACT):
            value = copy.deepcopy(snapshot)
            value['request']['assignment_contract'] = version
            projected = dk_pr_fix.workflow_projection(value)
            self.assertEqual(projected['inputs']['assignment_contract'], version)
            self.assertNotIn('assignment_contract', projected['request_document'])
            self.assertNotIn('assignment_contract', snapshot['request'])

    def compile(self, changes=None):
        controls = {'tasks': ['assess-scope'], 'finalizers': [], 'reviewers': [], 'adapters': DEFAULT_ADAPTERS,
                    'assignment_contract': initial_candidate.CONTRACT, 'limits': {'review_cycles': 1}, **(changes or {})}
        with patch.object(Path, 'resolve', lambda path, **kwargs: path), \
                patch('prfix.prepare.state_directory') as directory, patch('prfix.prepare.Ledger') as ledger, \
                patch('prfix.prepare._helper_manifest', return_value={}), \
                patch('prfix.capture.capture', return_value={'head': 'a' * 40}) as capture, \
                patch('prfix.capture.resource_digests', return_value={}), \
                patch('prfix.prepare.artifact', side_effect=lambda root, plan: plan) as store:
            try:
                return prepare(Path('/unit/repository'), {**REQUEST, 'continuations': [
                    {'name': 'more', 'amount': 1, 'authorization': AUTH}]}, controls, 'same-execution', Mock(),
                    {role: b'literal role' for role in admission.ADMITTED_ROLES})['plan']
            except ValueError:
                directory.assert_not_called(); ledger.assert_not_called()
                capture.assert_not_called(); store.assert_not_called()
                raise

    def test_unsupported_strict_plan_shapes_reject_before_state_or_captures(self):
        valid = self.compile()
        self.assertEqual(valid['assignment_contract'], initial_candidate.CONTRACT)
        self.assertEqual(valid['tasks'][0]['assignment_contract'], initial_candidate.CONTRACT)
        adapters = {**DEFAULT_ADAPTERS, 'plain-review': {'kind': 'review', 'writes': False,
                    'definition': 'reviewer', 'assignment': 'Review this source.'}}
        for tasks in (['read-feedback'], ['address-feedback'], ['plain-review'],
                      ['assess-scope', 'read-feedback'], [{'stage': 'ci'}], []):
            with self.subTest(tasks=tasks), self.assertRaisesRegex(ValueError, 'ordinary cacheable read-only'):
                self.compile({'tasks': tasks, 'adapters': adapters})
        for extra in ({'adapters': {'assess-scope': {'kind': 'scope', 'writes': False, 'cacheable': False,
                          'definition': 'leaf', 'assignment': 'Inspect without caching.'}}},
                      {'supplied_bindings': {valid['tasks'][0]['id']: {'binding': 'a' * 64, 'sha256': 'b' * 64,
                          'name': 'selected', 'definition_digest': 'c' * 64}}}):
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, 'ordinary cacheable read-only'):
                self.compile(extra)

    def check_original(self, plan, task, assignment):
        claim = {'assignment': 'assignment:original'}
        with patch.object(app, 'read_artifact', return_value=copy.deepcopy(assignment)) as reader:
            result = app._assignment_contract(Path('/unit/repository'), plan, task, claim)
        reader.assert_called_once_with(Path('/unit/repository'), claim['assignment'])
        return result

    def test_malformed_original_strict_contract_rejects_from_literal_artifact_values(self):
        plan, task, original, *_ = candidate_values()
        self.assertEqual(self.check_original(plan, task, original), original)
        for changed in ({**original, 'task': {**original['task'], 'assignment_contract': 'future'}},
                        {**original, 'initial_candidate': {**original['initial_candidate'], 'version': False}},
                        {**original, 'initial_candidate': {**original['initial_candidate'], 'digest': '0' * 64}}):
            with self.subTest(changed=changed), self.assertRaisesRegex(ValueError, 'assignment contract'):
                self.check_original(plan, task, changed)

    def test_original_plan_and_task_contracts_must_agree_in_both_directions(self):
        plan, task, original, *_ = candidate_values()
        legacy_task = {name: value for name, value in task.items() if name != 'assignment_contract'}
        legacy_plan = {**plan, 'assignment_contract': 'legacy', 'tasks': [legacy_task]}
        legacy_original = {'task': legacy_task}
        self.assertEqual(self.check_original(legacy_plan, legacy_task, legacy_original), legacy_original)
        for supplied_plan, supplied_task, retained in ((legacy_plan, legacy_task, original),
                                                      (plan, task, legacy_original)):
            with self.subTest(supplied=supplied_plan['assignment_contract']), self.assertRaisesRegex(
                    ValueError, 'assignment contract differs'):
                self.check_original(supplied_plan, supplied_task, retained)

    def test_only_known_routing_context_is_supported_for_a_strict_claim(self):
        plan, task, *_ = candidate_values()
        self.assertTrue(initial_candidate.supports(plan, task, {'task': task['id'], 'cycle': 1,
            'payload': {}, 'plan': 'plan:original', '_operation': 'operation', 'turns': 8}))
        for changes in ({'future_context': {'unknown': True}}, {'publication': 'intent:public'}):
            with self.subTest(changes=changes):
                self.assertFalse(initial_candidate.supports(plan, task, {'task': task['id'], **changes}))
