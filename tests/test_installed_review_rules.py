"""Installed review preset and result rules use literal resolved records only."""
import copy
import unittest
from unittest.mock import patch

from cf_workflows import admission, dk_pr_fix, dk_pr_review, installed_review, installed_workflow_state, reviewers

PR = 'https://github.com/owner/repo/pull/7'
SELECTED = [['review', 'simplify'], 'review']
SIMPLIFIER = 'simplify-code-first-related-code'


def prepared(entry):
    options = copy.deepcopy(admission.DEFAULTS)
    if entry == 'dk-pr-review':
        options.update(copy.deepcopy(dk_pr_review.DEFAULTS))
        adapters = ['read-feedback', 'review', 'simplify']
    elif entry == 'dk-pr-reviewers-run':
        options.update(tasks=[{'stage': 'reviews'}], reviewers=copy.deepcopy(SELECTED), finalizers=[])
        adapters = ['review', 'simplify']
    else:
        options.update(tasks=[{'stage': 'reviews', 'reviewers': [SIMPLIFIER]}], reviewers=[], finalizers=[])
        adapters = [SIMPLIFIER]
    options['limits']['max_parallel_reviewers'] = 2
    return {'original': {'pr': admission.pr_identity(PR, 'request.pr'), 'logical_run': 'original',
                         'original_instructions': 'Review the exact PR.', 'authorizations': {}},
            'semantic_required': False,
            'tasks': [{'id': name, 'adapter': name, 'kind': admission.BUNDLED_ADAPTERS[name]['kind'],
                       'writes': False, 'resources': [], 'path': 'tasks.' + name} for name in adapters],
            'stages': ([{'kind': 'tasks', 'phase': 'tasks', 'groups': [['read-feedback']]}]
                       if entry == 'dk-pr-review' else []) +
                      [{'kind': 'reviews', 'phase': 'tasks', 'groups': [[name for name in adapters if name != 'read-feedback']]}],
            'adapters': {name: admission.check_adapter(name, admission.BUNDLED_ADAPTERS[name], 'unit') for name in adapters},
            'prompts': [], 'preferences': [], 'effective_permissions': {name: {'effective': False} for name in admission.ACTIONS},
            'limits': copy.deepcopy(options['limits']),
            'options': {key: {'value': value, 'source': 'default'} for key, value in options.items()}}


def transport(entry):
    value = object.__new__(installed_review.ReviewTransport)
    value._entry = entry
    value.contract = installed_workflow_state.contract(entry)
    return value


def outputs(**changes):
    return {'complete': True, 'clean_review': False, 'ready': False, 'provisional': False, **changes}


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            boundary = patch(target, side_effect=AssertionError('installed review rule attempted I/O: ' + target))
            boundary.start()
            self.addCleanup(boundary.stop)


class PresetRules(IsolatedRules):
    def test_each_original_projection_keeps_declared_inputs_order_and_scheduling(self):
        for entry in installed_review.WORKFLOWS:
            port, record = transport(entry), prepared(entry)
            self.assertIsNone(port._check_prepared(record))
            projected = port._prepared_projection(record)['inputs']
            self.assertEqual(projected['limits']['max_parallel_reviewers'], 2)
            self.assertFalse(any(projected['permissions'].values()))
            if entry == 'dk-pr-review':
                self.assertEqual(set(projected), set(installed_review.SHARED))
                self.assertEqual(projected['tasks'], ['read-feedback', {'stage': 'reviews'}])
                self.assertEqual(projected['reviewers'], [['review', 'simplify']])
            elif entry == 'dk-pr-reviewers-run':
                self.assertEqual(set(projected), set(reviewers.INPUTS[entry]))
                self.assertEqual(projected['reviewers'], SELECTED)
                self.assertNotIn('tasks', projected)
            else:
                self.assertEqual(set(projected), set(reviewers.INPUTS[entry]))
                self.assertEqual(projected['simplifier'], SIMPLIFIER)
                self.assertNotIn('tasks', projected)
                self.assertNotIn('reviewers', projected)

    def test_prepared_writes_foreign_authority_custom_and_repository_targets_refuse(self):
        mutations = [lambda v: v['tasks'][0].update(writes=True),
            lambda v: v['original']['authorizations'].update(push={
                'request_id': 'foreign', 'instruction': 'Push changes.', 'source': 'chat:1'}),
            lambda v: v.update(semantic_required=True), lambda v: v['original'].update(pr=None)]
        for entry in installed_review.WORKFLOWS:
            port, valid = transport(entry), prepared(entry)
            self.assertIsNone(port._check_prepared(valid))
            for mutate in mutations:
                changed = copy.deepcopy(valid)
                mutate(changed)
                with self.subTest(entry=entry, record=changed), self.assertRaises(admission.AdmissionError):
                    port._check_prepared(changed)


class InputRules(IsolatedRules):
    def test_retained_authority_controls_and_adapters_remain_original_and_read_only(self):
        for entry in installed_review.WORKFLOWS:
            valid = transport(entry)._prepared_projection(prepared(entry))['inputs']
            self.assertIsNone(installed_review.check_inputs(entry, valid))
            mutations = [lambda v: v['permissions'].update(push=True),
                lambda v: v['permissions'].update(push_commits=True),
                lambda v: v['permissions'].update(post_findings=1),
                lambda v: v.update(settings={'foreign': True}), lambda v: v.update(resources=['external']),
                lambda v: v.update(accounts='an-account'), lambda v: v.update(turns=True), lambda v: v.update(turns=0),
                lambda v: v['adapters'][next(iter(v['adapters']))].update(writes=True)]
            if entry == 'dk-pr-review':
                mutations += [lambda v: v.update(tasks=['fix', {'stage': 'reviews'}]),
                              lambda v: v['finalizers'].append('fix')]
            elif entry == 'dk-pr-reviewers-run':
                mutations += [lambda v: v.update(reviewers=['fix']),
                              lambda v: v['permissions'].update(post_findings=True)]
            else:
                mutations += [lambda v: v.update(simplifier='review'),
                              lambda v: v['permissions'].update(post_findings=True)]
            for mutate in mutations:
                changed = copy.deepcopy(valid)
                mutate(changed)
                with self.subTest(entry=entry, inputs=changed), self.assertRaises(admission.AdmissionError):
                    installed_review.check_inputs(entry, changed)
            if entry == 'dk-pr-review':
                permitted = copy.deepcopy(valid)
                permitted['permissions']['post_findings'] = True
                self.assertIsNone(installed_review.check_inputs(entry, permitted))


class ResultRules(IsolatedRules):
    def test_typed_completion_and_read_only_entry_authority_are_independent(self):
        for entry in installed_review.WORKFLOWS:
            port = transport(entry)
            self.assertEqual(port._outputs({'outputs': outputs()}), outputs())
            self.assertEqual(port._outputs({'outputs': outputs(complete=False)}), outputs(complete=False))
            self.assertEqual(port._outputs({'outputs': outputs(complete=False, provisional=True)}),
                             outputs(complete=False, provisional=True))
            invalid = [outputs(complete=1), outputs(complete=False, clean_review=True), outputs(provisional=True),
                       {**outputs(), 'draft': 'unverified'}, {key: value for key, value in outputs().items() if key != 'ready'}]
            if entry != 'dk-pr-review':
                invalid.append(outputs(ready=True))
            else:
                self.assertEqual(port._outputs({'outputs': outputs(clean_review=True, ready=True)}),
                                 outputs(clean_review=True, ready=True))
            if entry == 'dk-code-simplify':
                invalid.append(outputs(clean_review=True))
            else:
                self.assertTrue(port._outputs({'outputs': outputs(clean_review=True)})['clean_review'])
            for value in invalid:
                with self.subTest(entry=entry, outputs=value), self.assertRaises(admission.AdmissionError):
                    port._outputs({'outputs': value})
