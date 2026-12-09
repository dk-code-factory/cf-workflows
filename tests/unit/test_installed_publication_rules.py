"""Installed publication preset and output rules over literal admitted values."""
import copy
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission, dk_pr_publish, installed_publication, installed_workflow_state

PR = 'https://github.com/owner/repo/pull/7'
CASES = (('dk-pr-publish', ('edit_pr',)), ('dk-pr-publish', ('merge',)),
         ('dk-pr-publish', ('merge', 'approve_fork_ci')), ('dk-ci-approve', ('approve_fork_ci',)))


def grant(action):
    return {'request_id': 'original-' + action, 'instruction': 'Explicitly ' + action + '.', 'source': 'chat:1'}


def prepared(entry, actions):
    selected = 'changes' if 'edit_pr' in actions else 'merge' if 'merge' in actions else 'fork-ci'
    options = copy.deepcopy(admission.DEFAULTS)
    options.update(copy.deepcopy(dk_pr_publish.PRESETS[selected]['options']))
    names = ['prepare-publication'] if selected == 'changes' else ['read-feedback', 'review', 'simplify']
    stages = [{'kind': 'tasks', 'phase': 'tasks', 'groups': [[names[0]]]}]
    stages.append({'kind': 'publication', 'phase': 'tasks'} if selected == 'changes' else
                  {'kind': 'reviews', 'phase': 'tasks', 'groups': [['review', 'simplify']]})
    return {'original': {'pr': admission.pr_identity(PR, 'request.pr'), 'logical_run': 'publication-unit',
                         'original_instructions': 'Publish this exact request.',
                         'authorizations': {action: grant(action) for action in actions}},
            'semantic_required': False, 'custom': {'skills': [], 'prompts': [], 'preferences': []},
            'tasks': [{'id': name, 'adapter': name, 'kind': admission.BUNDLED_ADAPTERS[name]['kind'],
                       'writes': False, 'resources': [], 'path': 'tasks.' + name} for name in names],
            'stages': stages,
            'adapters': {name: admission.check_adapter(name, admission.BUNDLED_ADAPTERS[name], 'unit') for name in names},
            'prompts': [], 'preferences': [],
            'effective_permissions': {action: {'effective': action in actions} for action in admission.ACTIONS},
            'limits': copy.deepcopy(options['limits']),
            'options': {key: {'value': value, 'source': 'default'} for key, value in options.items()}}


def transport(entry, actions):
    port = object.__new__(installed_publication.PublicationTransport)
    port._entry = entry
    port.context = {'request': {'inputs': {'request': {'authorizations': {action: grant(action) for action in actions}}}}}
    port.contract = installed_workflow_state.contract(entry)
    return port


class StopAdmission(BaseException):
    pass


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('installed publication rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)


class EntryRules(IsolatedRules):
    def test_missing_mixed_foreign_authority_and_selection_overrides_refuse_before_admission(self):
        with patch.object(dk_pr_publish.dk_pr_fix, 'preflight', side_effect=StopAdmission('valid fix admission')) as fix, \
                patch.object(dk_pr_publish.dk_pr_review, 'preflight', side_effect=StopAdmission('valid review admission')) as review:
            for entry, actions in (('dk-pr-publish', ()), ('dk-pr-publish', ('merge', 'edit_pr')),
                    ('dk-pr-publish', ('approve_fork_ci',)), ('dk-ci-approve', ('merge',)),
                    ('dk-ci-approve', ('post_findings',))):
                with self.subTest(entry=entry, actions=actions):
                    result = dk_pr_publish.preflight(entry, request={'pr': PR,
                        'authorizations': {action: grant(action) for action in actions}},
                        deployment={}, repository=Path('/unit/repository'), transport=Mock(spec=[]))
                    self.assertEqual(result['preflight'], 'rejected')
            result = dk_pr_publish.preflight('dk-pr-publish', request={'pr': PR, 'authorizations': {'edit_pr': grant('edit_pr')}},
                deployment={}, repository=Path('/unit/repository'), transport=Mock(spec=[]),
                invocation={'permissions': {'edit_pr': True}, 'options': {'tasks': ['invented']}})
            self.assertEqual((result['preflight'], result['error']['path']), ('rejected', 'invocation'))
            fix.assert_not_called()
            review.assert_not_called()
            for entry, actions in CASES:
                with self.subTest(valid=(entry, actions)), self.assertRaises(StopAdmission):
                    dk_pr_publish.preflight(entry, request={'pr': PR,
                        'authorizations': {action: grant(action) for action in actions}}, deployment={},
                        repository=Path('/unit/repository'), transport=Mock(spec=[]))


class PresetRules(IsolatedRules):
    def test_original_preparation_needs_enabled_grants_and_no_custom_or_resource_inputs(self):
        for entry, actions in CASES:
            port, record = transport(entry, actions), prepared(entry, actions)
            self.assertIsNone(port._check_prepared(record))
            mutations = [lambda v: v.update(semantic_required=True),
                lambda v: v['custom'].update(skills=['foreign']), lambda v: v['custom'].update(prompts=['foreign']),
                lambda v: v['custom'].update(preferences=['foreign']),
                lambda v: v['tasks'][0].update(resources=['foreign']),
                lambda v: v['effective_permissions'][actions[0]].update(effective=False)]
            for mutate in mutations:
                changed = copy.deepcopy(record)
                mutate(changed)
                with self.subTest(entry=entry, actions=actions, record=changed), self.assertRaises(admission.AdmissionError):
                    port._check_prepared(changed)

    def test_original_presets_keep_layout_permissions_and_separate_merge_bridge(self):
        for entry, actions in CASES:
            port, record = transport(entry, actions), prepared(entry, actions)
            if 'merge' in actions:
                record['options']['merge_method']['value'] = 'merge'
            inputs = port._prepared_projection(record)['inputs']
            selected = installed_publication.check_inputs(entry, inputs)
            self.assertEqual(selected, 'changes' if 'edit_pr' in actions else 'merge' if 'merge' in actions else 'fork-ci')
            self.assertEqual({key for key, value in inputs['permissions'].items() if value},
                             {dk_pr_publish.CAPABILITIES[action]['permission'] for action in actions})
            self.assertEqual(inputs['finalizers'], [])
            if selected == 'merge':
                self.assertEqual(inputs['review_tasks'], dk_pr_publish.REVIEW['tasks'])
                self.assertEqual(inputs['review_reviewers'], dk_pr_publish.REVIEW['reviewers'])
                self.assertEqual(inputs['merge_method'], 'merge')
                self.assertNotIn('tasks', inputs)
            else:
                expected = dk_pr_publish.CHANGES if selected == 'changes' else dk_pr_publish.REVIEW
                self.assertEqual(inputs['tasks'], expected['tasks'])
                self.assertEqual(inputs['reviewers'], expected['reviewers'])
                self.assertNotIn('review_tasks', inputs)

    def test_retained_selection_controls_and_foreign_permissions_refuse_directly(self):
        for entry, actions in CASES:
            valid = transport(entry, actions)._prepared_projection(prepared(entry, actions))['inputs']
            selected = installed_publication.check_inputs(entry, valid)
            adapter_field = 'review_adapters' if selected == 'merge' else 'adapters'
            task_field = 'review_tasks' if selected == 'merge' else 'tasks'
            foreign_permission = 'edit_pr' if selected != 'changes' else 'merge'
            mutations = [lambda v: v[task_field].append('fix'),
                lambda v: v[adapter_field][next(iter(v[adapter_field]))].update(writes=True),
                lambda v: v['permissions'].update({foreign_permission: True}),
                lambda v: v['permissions'].update({next(iter(v['permissions'])): 1}),
                lambda v: v['finalizers'].append('review'), lambda v: v.update(settings={'foreign': True}),
                lambda v: v.update(resources=['foreign']), lambda v: v.update(accounts='foreign'),
                lambda v: v.update(turns=True), lambda v: v.update(limits=[]), lambda v: v.update(ci=[]),
                lambda v: v.update(merge_method='rebase'),
                lambda v: v.update({('tasks' if selected == 'merge' else 'review_tasks'): []})]
            for mutate in mutations:
                changed = copy.deepcopy(valid)
                mutate(changed)
                with self.subTest(entry=entry, selected=selected, inputs=changed), self.assertRaises(admission.AdmissionError):
                    installed_publication.check_inputs(entry, changed)


class ResultRules(IsolatedRules):
    def test_clean_review_nullability_and_typed_completion_belong_to_original_selection(self):
        for entry, actions in CASES:
            port = transport(entry, actions)
            clean = None if 'edit_pr' in actions else True
            valid = {'complete': True, 'ready': True, 'provisional': False, 'clean_review': clean}
            for value in (valid, {**valid, 'complete': False, 'ready': False},
                          {**valid, 'complete': False, 'ready': False, 'provisional': True}):
                self.assertEqual(port._outputs({'outputs': value}), value)
            if clean is True:
                self.assertFalse(port._outputs({'outputs': {**valid, 'clean_review': False}})['clean_review'])
            invalid = [{**valid, 'complete': 1}, {**valid, 'provisional': True},
                {**valid, 'complete': False}, {**valid, 'clean_review': False if clean is None else None},
                {**valid, 'clean_review': 1}, {**valid, 'foreign': True},
                {key: value for key, value in valid.items() if key != 'ready'}]
            for value in invalid:
                with self.subTest(entry=entry, actions=actions, outputs=value), self.assertRaises(admission.AdmissionError):
                    port._outputs({'outputs': value})
