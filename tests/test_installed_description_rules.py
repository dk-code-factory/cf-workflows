"""Installed description entry, restored preset and output rules without state or packages."""
import copy
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission, dk_pr_fix, drafting, installed_description, installed_workflow_state

ENTRY = 'dk-pr-description'
PR = 'https://github.com/owner/repo/pull/7'


def inputs():
    adapter = drafting.ENTRIES[ENTRY]['adapter']
    return {'request': 'requests/' + 'a' * 64 + '.json', **drafting.preset(ENTRY),
            'adapters': {adapter: admission.check_adapter(adapter, admission.BUNDLED_ADAPTERS[adapter], 'unit')},
            'permissions': {name: False for name in dk_pr_fix.PERMISSION_INPUTS}, 'accounts': [], 'resources': [],
            'settings': {}, 'turns': 8, 'limits': {}, 'ci': {}, 'merge_method': 'merge'}


def prepared():
    adapter = drafting.ENTRIES[ENTRY]['adapter']
    options = {**copy.deepcopy(admission.DEFAULTS), **drafting.preset(ENTRY)}
    return {'original': {'pr': admission.pr_identity(PR, 'request.pr'), 'logical_run': 'original',
                         'original_instructions': 'Draft this exact PR.', 'authorizations': {}},
            'semantic_required': False, 'custom': {'skills': [], 'prompts': [], 'preferences': []},
            'effective_permissions': {name: {'effective': False} for name in admission.ACTIONS},
            'tasks': [{'id': 'draft', 'adapter': adapter, 'kind': 'inspection', 'writes': False, 'resources': []}],
            'stages': [{'kind': 'tasks', 'phase': 'tasks', 'groups': [['draft']]},
                       {'kind': 'publication', 'phase': 'tasks'}],
            'adapters': inputs()['adapters'], 'prompts': [], 'preferences': [], 'limits': {},
            'options': {key: {'value': value, 'source': 'default'} for key, value in options.items()}}


def transport():
    value = object.__new__(installed_description.DescriptionTransport)
    value.context = {'request': {'inputs': {}}}
    value.contract = installed_workflow_state.contract(ENTRY)
    return value


class StopBeforeAdmission(BaseException):
    pass


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            boundary = patch(target, side_effect=AssertionError('installed description rule attempted I/O: ' + target))
            boundary.start()
            self.addCleanup(boundary.stop)


class EntryRules(IsolatedRules):
    def test_foreign_targets_authority_options_and_prompts_refuse_before_shared_admission(self):
        request = {'pr': PR, 'instructions': 'Draft this exact PR.'}
        invalid = ({'request': {'repository': 'github.com/owner/repo', 'instructions': 'Draft.'}},
            {'request': {**request, 'authorizations': {'merge': {
                'request_id': 'foreign', 'instruction': 'Merge it.', 'source': 'chat:2'}}}},
            {'invocation': {'tasks': ['fix']}}, {'invocation': {'prompts': []}}, {'options': {'metadata': {}}})
        arguments = {'request': request, 'configuration': None, 'deployment': {},
                     'repository': Path('/unit/repository'), 'transport': Mock(spec=[])}
        with patch.object(drafting.dk_pr_fix, 'preflight', side_effect=StopBeforeAdmission('valid admission boundary')) as source:
            for supplied in invalid:
                with self.subTest(supplied=supplied):
                    rejected = drafting.installed(ENTRY, **{**arguments, **supplied})
                    self.assertEqual(rejected['preflight'], 'rejected')
            source.assert_not_called()
            with self.assertRaisesRegex(StopBeforeAdmission, 'valid admission boundary'):
                drafting.installed(ENTRY, **arguments)


class PresetRules(IsolatedRules):
    def test_restored_preset_only_permits_description_settings_and_edit_permission(self):
        self.assertIsNone(installed_description.check_inputs(inputs()))
        permitted = inputs()
        permitted['permissions']['edit_pr'] = True
        permitted['settings'] = {'drafting': {ENTRY: {'update_title': False, 'fallback_sections': ['Problem', 'Result']}}}
        self.assertIsNone(installed_description.check_inputs(permitted))
        mutations = [lambda v: v.update(tasks=['fix', {'stage': 'publication'}]),
            lambda v: v['permissions'].update(push=True),
            lambda v: v.update(settings={'drafting': {'dk-issue': {}}}),
            lambda v: v.update(settings={'drafting': {ENTRY: {'update_title': 1}}}),
            lambda v: v['permissions'].update(push_commits=True),
            lambda v: v['permissions'].update(edit_pr=1), lambda v: v['finalizers'].append('fix'),
            lambda v: v['reviewers'].append('review'), lambda v: v.update(resources=['external']),
            lambda v: v.update(accounts='account'), lambda v: v.update(turns=True), lambda v: v.update(turns=0)]
        for mutate in mutations:
            changed = inputs()
            mutate(changed)
            with self.subTest(inputs=changed), self.assertRaises(admission.AdmissionError):
                installed_description.check_inputs(changed)

    def test_prepared_projection_keeps_only_requested_options_and_copies_values(self):
        port, record = transport(), prepared()
        default = port._prepared_projection(record)
        self.assertEqual(default['inputs']['settings'], {})
        options = {'update_title': False, 'fallback_sections': ['Problem', 'Result']}
        port.context['request']['inputs']['entry_inputs'] = {'options': options}
        projected = port._prepared_projection(record)
        self.assertEqual(projected['inputs']['settings'], {'drafting': {ENTRY: options}})
        self.assertEqual(projected['inputs']['tasks'], ['describe-pr', {'stage': 'publication'}])
        self.assertFalse(any(projected['inputs']['permissions'].values()))
        projected['inputs']['settings']['drafting'][ENTRY]['fallback_sections'].append('Changed')
        self.assertEqual(options['fallback_sections'], ['Problem', 'Result'])
        self.assertEqual(record, prepared())

    def test_prepared_description_requires_original_pr_and_no_custom_inputs(self):
        port, valid = transport(), prepared()
        self.assertIsNone(port._check_prepared(valid))
        mutations = [lambda v: v.update(semantic_required=True), lambda v: v['custom'].update(skills=['custom']),
            lambda v: v['custom'].update(prompts=['custom']), lambda v: v['custom'].update(preferences=['custom']),
            lambda v: v['original'].update(pr=None)]
        for mutate in mutations:
            changed = copy.deepcopy(valid)
            mutate(changed)
            with self.subTest(record=changed), self.assertRaises(admission.AdmissionError):
                port._check_prepared(changed)


class ResultRules(IsolatedRules):
    def test_application_outputs_are_exact_typed_declared_values(self):
        port = transport()
        for complete, ready, provisional in ((False, False, False), (False, False, True),
                                             (True, False, False), (True, True, False)):
            value = {'complete': complete, 'ready': ready, 'provisional': provisional}
            self.assertEqual(port._outputs({'outputs': value}), value)
        invalid = ({'complete': True, 'ready': True, 'provisional': True},
                   {'complete': 1, 'ready': False, 'provisional': False},
                   {'complete': True, 'ready': False, 'provisional': False, 'draft': 'unverified'},
                   {'complete': False, 'ready': True, 'provisional': False},
                   {'complete': True, 'ready': False},
                   {'complete': True, 'ready': 0, 'provisional': False})
        for value in invalid:
            with self.subTest(outputs=value), self.assertRaises(admission.AdmissionError):
                port._outputs({'outputs': value})
