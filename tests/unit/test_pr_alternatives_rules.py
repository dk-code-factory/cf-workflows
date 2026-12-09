"""Installed alternatives settings and delivered-result rules without a workflow.

Inputs are plain records. Persistence, stage dispatch and gate recovery are
covered by test_dk_pr_fix_alternatives; these checks never prepare a real plan.
"""
import dk_pr_fix as _policy_helpers
from prfix import alternatives as alternatives_policy
import copy
from contextlib import ExitStack
import json
from pathlib import Path
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import tests.dk_pr_fix  # Make the installed production helpers importable.
from prfix import alternatives, capture, prepare as prepare_module
from cf_workflows import alternatives as library, entries

ISSUE = [{'source': 'issue:27', 'text': 'Values must be bounded.'}]
REQUEST = {'pr': 'https://github.com/owner/repo/pull/7', 'instructions': 'Compare the value design.'}


class SettingsRules(unittest.TestCase):
    def settings(self, raw=None, *, entry='dk-pr-alternatives', mode='review', adapter='pr-alternatives'):
        return alternatives.settings(raw, entry=entry, mode=mode, adapter=adapter, request=REQUEST)

    def test_default_settings_are_detached_and_read_only(self):
        first = self.settings()
        self.assertEqual((first['scope'], first['through'], first['caller'], first['direct']),
                         ('branch', 'analysis', None, None))
        self.assertEqual(first['values'], entries.ALTERNATIVES_OPTIONS)
        first['values']['selection']['mode'] = 'manual'
        self.assertEqual(self.settings()['values'], entries.ALTERNATIVES_OPTIONS)

    def test_whole_problem_needs_requirements_and_its_own_adapter(self):
        self.assertEqual(self.settings({'requirements': ISSUE}, entry='dk-issue-alternatives',
            adapter='issue-alternatives')['requirements'], ISSUE)
        with self.assertRaisesRegex(alternatives.StageError, 'issue requirements'):
            self.settings(entry='dk-issue-alternatives', adapter='issue-alternatives')
        with self.assertRaisesRegex(alternatives.StageError, 'runs the issue-alternatives adapter'):
            self.settings({'requirements': ISSUE}, entry='dk-issue-alternatives')

    def test_custom_prompts_and_invalid_options_are_settings_rejections(self):
        self.assertEqual(self.settings()['values'], entries.ALTERNATIVES_OPTIONS)
        for raw, path in (
                ({'options': {'evaluation_prompt': 'Be strict.'}}, 'settings.alternatives.options.evaluation_prompt'),
                ({'options': {'selection': {'mode': 'often'}}}, 'settings.alternatives.options.selection.mode'),
                ({'route': 'branch'}, 'settings.alternatives.route'),
                ({'options': {'selection': {'enabled': 'yes'}}}, 'settings.alternatives.options.selection.enabled'),
                ({'options': {'selection': {'min_score_gap': True}}}, 'settings.alternatives.options.selection.min_score_gap'),
                ({'options': {'selection': {'min_score_gap': 101}}}, 'settings.alternatives.options.selection.min_score_gap')):
            with self.subTest(raw=raw), self.assertRaises(alternatives.StageError) as caught:
                self.settings(raw)
            self.assertEqual(caught.exception.path, path)

    def test_coordinators_compose_only_their_scope(self):
        fixed = self.settings({'requirements': ISSUE}, entry='', mode='fix', adapter='issue-alternatives')
        reviewed = self.settings(entry='', mode='review')
        self.assertEqual((fixed['scope'], fixed['through'], fixed['caller']),
                         ('whole-problem', 'alignment', 'cf-workflows:dk-pr-fix'))
        self.assertEqual((reviewed['scope'], reviewed['through'], reviewed['caller']),
                         ('branch', 'verification', 'cf-workflows:dk-pr-review'))
        with self.assertRaisesRegex(alternatives.StageError, 'composes only issue-alternatives'):
            self.settings(entry='', mode='fix')
        with self.assertRaisesRegex(alternatives.StageError, 'composes only pr-alternatives'):
            self.settings({'requirements': ISSUE}, entry='', mode='review', adapter='issue-alternatives')

    def test_compatibility_requires_explicit_route_and_matching_adapter(self):
        valid = self.settings({'route': 'branch'}, entry='dk-alternatives-review')
        self.assertEqual((valid['delegate'], valid['scope']), ('dk-pr-alternatives', 'branch'))
        for raw, message in ((None, 'explicit route'),
                ({'route': 'whole-problem', 'requirements': ISSUE}, 'runs the issue-alternatives adapter'),
                ({'route': 'branch', 'legacy': {'id': 'old-1'}}, 'not imported')):
            with self.subTest(raw=raw), self.assertRaisesRegex(alternatives.StageError, message):
                self.settings(raw, entry='dk-alternatives-review')

    def test_manual_entry_binds_the_original_request_without_granting_authority(self):
        result = self.settings(entry='dk-pr-review-alternatives')
        self.assertEqual(result['through'], 'verification')
        direct = result['direct']
        self.assertEqual((direct['instruction'], direct['skill'], direct['origin']),
                         (REQUEST['instructions'], 'cf-workflows:dk-pr-review-alternatives', 'user'))
        self.assertEqual(self.settings(entry='dk-pr-review-alternatives')['direct'], direct)
        changed = copy.deepcopy(REQUEST)
        changed['instructions'] = 'Compare the design again.'
        newer = alternatives.settings(None, entry='dk-pr-review-alternatives', mode='review',
                                      adapter='pr-alternatives', request=changed)
        self.assertNotEqual(newer['direct']['id'], direct['id'])

    def test_occurrence_identifies_exactly_one_alternatives_task(self):
        task = {'id': 'comparison', 'kind': alternatives.KIND}
        plan = {'tasks': [{'id': 'inspect', 'kind': 'inspection'}, task]}
        self.assertIs(alternatives.occurrence(plan), task)
        self.assertIsNone(alternatives.occurrence({'tasks': []}))
        with self.assertRaisesRegex(ValueError, 'exactly one occurrence'):
            alternatives.occurrence({'tasks': [task, {**task, 'id': 'another'}]})
        self.assertIs(alternatives._task(plan, {'task': 'comparison'}), task)
        with self.assertRaisesRegex(ValueError, 'one alternatives occurrence'):
            alternatives._task(plan, {'task': 'inspect'})


class PlanRules(unittest.TestCase):
    def compile(self, tasks, *, entry='dk-pr-alternatives', mode='review', settings=None, permissions=None):
        # The production compiler stays real. Only root resolution, retained
        # storage, asset reads and source capture/publication are replaced.
        adapters = {
            'pr-alternatives': {'kind': 'alternatives', 'assignment': 'Compare the branch.'},
            'issue-alternatives': {'kind': 'alternatives', 'assignment': 'Compare the issue.'},
            'read-feedback': {'kind': 'inspection', 'assignment': 'Read feedback.'},
            'address-feedback': {'kind': 'fix', 'assignment': 'Address feedback.', 'writes': True},
            'review': {'kind': 'review', 'assignment': 'Review independently.'}}
        controls = {'tasks': tasks, 'finalizers': [], 'reviewers': ['review'], 'adapters': adapters,
                    'entry': entry, 'mode': mode, 'settings': settings or {}, 'permissions': permissions or {},
                    'limits': {'review_cycles': 1}}
        captured = []
        def publish(root, plan):
            captured.append(copy.deepcopy(plan))
            return 'unit-plan'
        with ExitStack() as ports:
            ports.enter_context(patch.object(Path, 'resolve', lambda value, **kw: value))
            ports.enter_context(patch.object(prepare_module, 'state_directory', return_value=Path('/unit/state')))
            ports.enter_context(patch.object(prepare_module, 'Ledger', return_value=SimpleNamespace(close=lambda: None)))
            ports.enter_context(patch.object(prepare_module, '_definition', return_value=b'name: unit-role'))
            ports.enter_context(patch.object(prepare_module, '_helper_manifest', return_value={'helper.py': 'a' * 64}))
            ports.enter_context(patch.object(capture, 'capture', return_value={'head': 'b' * 40}))
            ports.enter_context(patch.object(prepare_module, 'artifact', side_effect=publish))
            ports.enter_context(patch.object(prepare_module, '_validate_commit_identity'))
            result = prepare_module.prepare(Path('/unit/repository'), copy.deepcopy(REQUEST), controls,
                'unit-execution', provider=object(), definitions={
                    name: ('name: ' + name).encode() for name in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')})
        self.assertEqual(result['plan'], 'unit-plan')
        return captured[0]

    def test_valid_direct_entry_compiles_without_an_engine_or_retained_state(self):
        plan = self.compile(['pr-alternatives'])
        self.assertEqual([(stage['kind'], stage['phase']) for stage in plan['stages']], [('alternatives', 'tasks')])
        self.assertEqual([task['skill'] for task in plan['tasks']], ['pr-alternatives'])
        self.assertEqual(plan['tasks'][0]['alternatives']['scope'], 'branch')

    def test_entries_reject_authority_custom_prompts_and_other_tasks_before_any_session(self):
        self.assertEqual(self.compile(['pr-alternatives'])['authorizations'], {})
        cases = (
            ({'tasks': ['pr-alternatives', 'read-feedback']}, 'no other task'),
            ({'tasks': ['pr-alternatives'], 'permissions': {'post_findings': True}}, 'no other task'),
            ({'tasks': ['pr-alternatives'], 'mode': 'fix'}, 'review mode only'),
            ({'tasks': ['pr-alternatives'], 'settings': {'alternatives': {'options': {'evaluation_prompt': 'Be strict.'}}}},
             'semantic validator'),
            ({'tasks': ['pr-alternatives'], 'settings': {'alternatives': {'options': {'selection': {'mode': 'often'}}}}},
             'selection.mode'),
            ({'tasks': ['pr-alternatives'], 'settings': {'alternatives': {'route': 'branch'}}}, 'compatibility entry'),
        )
        for kwargs, message in cases:
            with self.subTest(kwargs=kwargs), self.assertRaisesRegex(ValueError, message):
                self.compile(**kwargs)
        with self.assertRaisesRegex(ValueError, 'one alternatives occurrence'):
            self.compile(['read-feedback'], entry='', mode='fix', settings={'alternatives': {}})

    def test_coordinators_compose_only_their_scope(self):
        review = self.compile(['pr-alternatives', {'stage': 'reviews'}], entry='', mode='review')
        self.assertEqual(review['tasks'][0]['alternatives']['scope'], 'branch')
        fixed = self.compile(['issue-alternatives', 'address-feedback'], entry='', mode='fix',
                             settings={'alternatives': {'requirements': ISSUE}})
        self.assertEqual(fixed['tasks'][0]['alternatives']['scope'], 'whole-problem')
        with self.assertRaisesRegex(ValueError, 'composes only issue-alternatives'):
            self.compile(['pr-alternatives', 'address-feedback'], entry='', mode='fix')
        with self.assertRaisesRegex(ValueError, 'composes only pr-alternatives'):
            self.compile(['issue-alternatives', {'stage': 'reviews'}], entry='', mode='review',
                         settings={'alternatives': {'requirements': ISSUE}})
        with self.assertRaisesRegex(ValueError, 'alone in its stage'):
            self.compile([['pr-alternatives', 'read-feedback'], {'stage': 'reviews'}], entry='', mode='review')


class ReportRules(unittest.TestCase):
    def inputs(self, **changes):
        return {'claim': 'claim-1', 'status': 'succeeded', 'agent': 'agent-1',
                'report': {'stage': 'selection', 'result': json.dumps({'choice': 'smallest'})}, **changes}

    def test_successful_stage_report_decodes_without_changing_the_delivery(self):
        inputs = self.inputs()
        original = copy.deepcopy(inputs)
        self.assertEqual(alternatives._decode(inputs),
                         ('claim-1', 'agent-1', ('selection', {'choice': 'smallest'}), None))
        self.assertEqual(inputs, original)

    def test_failed_unobserved_and_missing_reports_keep_a_session_failure(self):
        self.assertIsNone(alternatives._decode(self.inputs())[-1])
        for changes in ({'status': 'failed'}, {'status': 'cancelled'}, {'agent': ''}, {'agent': None},
                        {'report': None}, {'report': []}):
            with self.subTest(changes=changes):
                claim, agent, output, failure = alternatives._decode(self.inputs(**changes))
                self.assertEqual(claim, 'claim-1')
                self.assertIsNone(output)
                self.assertEqual(failure['path'], 'session')
                expected_agent = changes.get('agent', 'agent-1') or 'unobserved:claim-1'
                self.assertEqual(agent, expected_agent)

    def test_stage_report_requires_one_bounded_json_object_and_exact_fields(self):
        self.assertIsNone(alternatives._decode(self.inputs())[-1])
        for report, path in (
                ({'stage': 'selection', 'result': '[]'}, 'report.result'),
                ({'stage': 'selection', 'result': 'null'}, 'report.result'),
                ({'stage': 'selection', 'result': '{'}, 'report.result'),
                ({'stage': 'selection', 'result': ' '}, 'report.result'),
                ({'stage': 'selection', 'result': 'x' * ((1 << 20) + 1)}, 'report.result'),
                ({'stage': 'selection', 'result': '{}', 'extra': True}, 'report'),
                ({'result': '{}'}, 'report')):
            with self.subTest(path=path, keys=list(report)):
                _, _, output, failure = alternatives._decode(self.inputs(report=report))
                self.assertIsNone(output)
                self.assertEqual(failure['path'], path)

    def test_installed_delivery_belongs_to_its_original_claim_and_stage(self):
        delivery = {'claim': 'claim-1', 'agent': 'agent-1', 'stage': 'selection',
                    'output': {'choice': 'smallest'}, 'failure': None}
        session = alternatives._Installed(ledger=None, delivered=delivery)
        task = {'claim': 'claim-1', 'mode': 'selection'}
        self.assertEqual(session.run(task), ('agent-1', 'agent-1', {'choice': 'smallest'}))
        self.assertTrue(session.consumed)
        foreign = alternatives._Installed(ledger=None, delivered=delivery)
        with self.assertRaises(alternatives.Dispatch):
            foreign.run({**task, 'claim': 'another-claim'})
        self.assertFalse(foreign.consumed)
        wrong_stage = alternatives._Installed(ledger=None, delivered={**delivery, 'stage': 'inventory'})
        with self.assertRaises(alternatives.Unavailable) as caught:
            wrong_stage.run(task)
        self.assertTrue(caught.exception.rejected)
        self.assertEqual(caught.exception.failure['path'], 'report.stage')
        failed = alternatives._Installed(ledger=None, delivered={**delivery, 'output': None,
                                                              'failure': {'path': 'session', 'message': 'failed'}})
        with self.assertRaises(alternatives.Unavailable) as caught:
            failed.run(task)
        self.assertTrue(caught.exception.rejected)
        self.assertEqual(caught.exception.failure, {'path': 'session', 'message': 'failed'})


class SharedProcedure(unittest.TestCase):
    def test_library_and_installed_helpers_share_one_procedure(self):
        helper = str(Path(alternatives.__file__))
        for name in ('check_assessment', 'check_inventory', 'check_comparison', 'check_selection', 'scores'):
            self.assertEqual(getattr(library, name).__code__.co_filename, helper, name)
        self.assertEqual(library._H.Walk.run.__code__.co_filename, helper)
        self.assertEqual(alternatives.OPTIONS, entries.ALTERNATIVES_OPTIONS)
        for name, prompt in alternatives.ROLE_PROMPTS.items():
            self.assertEqual(prompt, entries.ENTRIES[name]['role_prompt'])
