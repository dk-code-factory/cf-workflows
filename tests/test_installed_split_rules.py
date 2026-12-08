"""Original public splitting projections and guards over literal captured values."""
import copy
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission, installed_admission, installed_splitting, installed_workflow_state, splitting

PR = 'https://github.com/owner/repo/pull/7'
LOCAL = {'request_id': 'local-1', 'instruction': 'Organize locally.', 'source': 'chat:1'}
COMMAND = ['python3', '-c', 'raise SystemExit(0)']


def prepared(entry):
    options = copy.deepcopy(admission.DEFAULTS)
    options.update(splitting.preset(entry))
    name = splitting.ENTRIES[entry]['adapter']
    adapter = admission.check_adapter(name, admission.BUNDLED_ADAPTERS[name], 'unit')
    return {'original': {'pr': admission.pr_identity(PR, 'request.pr'), 'logical_run': 'split-unit',
                         'original_instructions': 'Organize this PR.', 'authorizations': {}},
            'semantic_required': False, 'custom': {'skills': [], 'prompts': [], 'preferences': []},
            'tasks': [{'id': name, 'adapter': name, 'kind': adapter['kind'], 'writes': False,
                       'resources': [], 'path': 'tasks.' + name}],
            'stages': [{'kind': 'tasks', 'phase': 'tasks', 'groups': [[name]]},
                       {'kind': 'publication', 'phase': 'tasks'}],
            'adapters': {name: adapter}, 'prompts': [], 'preferences': [],
            'effective_permissions': {action: {'effective': False} for action in admission.ACTIONS},
            'limits': copy.deepcopy(options['limits']),
            'options': {key: {'value': value, 'source': 'default'} for key, value in options.items()}}


def transport(entry, entry_inputs=None):
    value = object.__new__(installed_splitting.SplittingTransport)
    value._entry = entry
    value.context = {'request': {'inputs': {'entry_inputs': entry_inputs or {}}}}
    value.contract = installed_workflow_state.contract(entry)
    return value


def context(entry, *, phase='run', entry_inputs=None):
    return {'version': 1, 'skill': entry, 'scope': {'skill': entry,
            'original_root': '/unit/install', 'workspace': '/unit/repository'},
            'request': {'inputs': {'schema_version': 1, 'kind': 'cf-workflows-admission',
                'request': {'pr': PR, 'instructions': 'Organize this PR.'},
                'deployment': {'execution': {'mode': 'container', 'image': 'fixture@sha256:' + '1' * 64},
                               'agents': {'selected': {'provider': admission.CODEX_PROVIDER}}},
                'configuration': None, 'phase': phase, 'entry_inputs': entry_inputs or {}}}}


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            boundary = patch(target, side_effect=AssertionError('installed split rule attempted I/O: ' + target))
            boundary.start()
            self.addCleanup(boundary.stop)


class EntryRules(IsolatedRules):
    def test_authority_local_grants_owners_commands_and_supplied_policy_refuse_before_admission(self):
        for entry in splitting.ENTRIES:
            cases = ({'request': {'pr': PR, 'instructions': 'Organize.', 'authorizations': {'merge': LOCAL}}},
                     {'rewrite': {'source': 'chat:1'}}, {'owners': ['unknown']},
                     {'validation_commands': [['python3', '']]}, {'options': {'policy': {'skill': 'invented'}}})
            port = Mock(return_value={'preflight': 'rejected', 'error': {'path': 'unit-source'}})
            with patch.object(splitting.dk_pr_fix, 'preflight', port):
                for changes in cases:
                    with self.subTest(entry=entry, changes=changes):
                        value = splitting.installed(entry, **{'request': {'pr': PR, 'instructions': 'Organize.'},
                            'configuration': None, 'deployment': {}, 'repository': Path('/unit/repository'),
                            'transport': Mock(spec=[]), **changes})
                        self.assertEqual(value['preflight'], 'rejected')
                port.assert_not_called()
                result = splitting.installed(entry, request={'pr': PR, 'instructions': 'Organize.'},
                    configuration=None, deployment={}, repository=Path('/unit/repository'), transport=Mock(spec=[]),
                    rewrite=LOCAL, owners=['other@example.invalid'], validation_commands=[COMMAND])
                self.assertEqual(result['error']['path'], 'unit-source')
                port.assert_called_once()
        with patch.object(splitting.dk_pr_fix, 'preflight', return_value={'preflight': 'blocked'}) as port:
            self.assertEqual(splitting.installed('dk-commit-split', request={'pr': PR}, configuration=None,
                deployment={}, repository=Path('/unit/repository'), transport=Mock(spec=[]),
                options={'policy': {'prompt': 'Preserve all authors.'}})['preflight'], 'blocked')
        self.assertEqual(port.call_args.kwargs['invocation']['prompts'], [{
            'id': splitting.POLICY_PROMPT, 'slot': 'cleanup', 'target': 'inspect-commits',
            'text': 'Preserve all authors.'}])

    def test_local_parameters_belong_only_to_the_run_phase_of_splitting_entries(self):
        for entry in ('dk-pr-decisions', 'dk-plain-english', 'dk-pr-fix'):
            with self.subTest(entry=entry), self.assertRaises(admission.AdmissionError) as error:
                installed_admission.dispatch(context(entry, entry_inputs={'rewrite': LOCAL}), Mock(spec=[]),
                                             retained_root=Path('/unit/retained'))
            self.assertEqual(error.exception.path, 'entry_inputs')
        for entry in splitting.ENTRIES:
            for phase in ('inspect', 'admit'):
                with self.subTest(entry=entry, phase=phase), self.assertRaises(admission.AdmissionError) as error:
                    installed_admission.dispatch(context(entry, phase=phase, entry_inputs={'rewrite': LOCAL}),
                                                 Mock(spec=[]), retained_root=Path('/unit/retained'))
                self.assertEqual(error.exception.path, 'entry_inputs')
            with patch.object(installed_splitting, 'dispatch', return_value={'status': 'unit-captured'}) as captured:
                self.assertEqual(installed_admission.dispatch(context(entry, entry_inputs={'rewrite': LOCAL}),
                    Mock(spec=[]), retained_root=Path('/unit/retained')), {'status': 'unit-captured'})
                captured.assert_called_once()


class ProjectionRules(IsolatedRules):
    def test_local_settings_project_copy_and_never_enable_remote_authority(self):
        for entry in splitting.ENTRIES:
            options = {'max_passes': 2} if entry == 'dk-commit-split' else {'evacuate_unrelated': 'manual'}
            controls = {'options': options, 'rewrite': copy.deepcopy(LOCAL),
                        'owners': ['other@example.invalid'], 'validation_commands': [copy.deepcopy(COMMAND)]}
            original = copy.deepcopy(controls)
            port = transport(entry, controls)
            self.assertIsNone(port._check_prepared(prepared(entry)))
            inputs = port._prepared_projection(prepared(entry))['inputs']
            self.assertEqual(inputs['settings'], {'splitting': {entry: {**options,
                'rewrite': LOCAL, 'owners': ['other@example.invalid'], 'validation_commands': [COMMAND]}}})
            self.assertEqual(inputs['tasks'], splitting.preset(entry)['tasks'])
            self.assertEqual(inputs['finalizers'], [])
            self.assertEqual(inputs['reviewers'], [])
            self.assertFalse(any(inputs['permissions'].values()))
            inputs['settings']['splitting'][entry]['owners'].append('new@example.invalid')
            inputs['settings']['splitting'][entry]['validation_commands'][0].append('new')
            self.assertEqual(controls, original)

    def test_only_original_remote_actions_project_without_inventing_local_grants(self):
        for entry, declared in splitting.ENTRIES.items():
            record = prepared(entry)
            for action in declared['actions']:
                record['original']['authorizations'][action] = LOCAL
                record['effective_permissions'][action]['effective'] = True
            port = transport(entry)
            self.assertIsNone(port._check_prepared(record))
            inputs = port._prepared_projection(record)['inputs']
            self.assertEqual(inputs['permissions'], {setting: True
                for setting in splitting.INSTALLED_PERMISSIONS[entry].values()})
            self.assertNotIn('splitting', inputs['settings'])

    def test_unassessed_policy_custom_and_resource_preparations_refuse(self):
        for entry in splitting.ENTRIES:
            record, port = prepared(entry), transport(entry)
            self.assertIsNone(port._check_prepared(record))
            for mutate in (lambda v: v.update(semantic_required=True),
                           lambda v: v['custom'].update(skills=['invented']),
                           lambda v: v['custom'].update(prompts=['invented']),
                           lambda v: v['custom'].update(preferences=['invented']),
                           lambda v: v['tasks'][0].update(resources=['external'])):
                changed = copy.deepcopy(record)
                mutate(changed)
                with self.subTest(entry=entry, record=changed), self.assertRaises(admission.AdmissionError):
                    port._check_prepared(changed)


class RetainedRules(IsolatedRules):
    def test_original_preset_permission_controls_and_local_settings_validate_in_memory(self):
        for entry in splitting.ENTRIES:
            valid = transport(entry)._prepared_projection(prepared(entry))['inputs']
            self.assertIsNone(installed_splitting.check_inputs(entry, valid))
            mutations = [lambda v: v['permissions'].update(edit_pr=True), lambda v: v['tasks'].append('fix'),
                lambda v: v['finalizers'].append('review'),
                lambda v: v['adapters'][splitting.ENTRIES[entry]['adapter']].update(writes=True),
                lambda v: v.update(resources=['external']), lambda v: v.update(turns=True),
                lambda v: v.update(accounts='external'), lambda v: v.update(limits=[]),
                lambda v: v.update(ci=[]), lambda v: v.update(merge_method=None),
                lambda v: v['settings'].update(splitting={entry: {'rewrite': {'source': 'chat:1'}}}),
                lambda v: v['settings'].update(splitting={entry: {'owners': ['unknown']}}),
                lambda v: v['settings'].update(splitting={entry: {'validation_commands': [['python3', '']]}}),
                lambda v: v['settings'].update(splitting={entry: {'policy': None}}),
                lambda v: v['settings'].update(splitting={'foreign-entry': {}})]
            for mutate in mutations:
                changed = copy.deepcopy(valid)
                mutate(changed)
                with self.subTest(entry=entry, inputs=changed), self.assertRaises(admission.AdmissionError):
                    installed_splitting.check_inputs(entry, changed)


class ResultRules(IsolatedRules):
    def test_exact_completion_booleans_do_not_allow_provisional_success_or_unready_readiness(self):
        valid = {'complete': True, 'ready': False, 'provisional': False}
        for entry in splitting.ENTRIES:
            port = transport(entry)
            for value in (valid, {**valid, 'ready': True}, {**valid, 'complete': False},
                          {**valid, 'complete': False, 'provisional': True}):
                self.assertEqual(port._outputs({'outputs': value}), value)
            for value in ({**valid, 'complete': 1}, {**valid, 'ready': True, 'complete': False},
                          {**valid, 'provisional': True}, {**valid, 'invented': True}):
                with self.subTest(entry=entry, outputs=value), self.assertRaises(admission.AdmissionError):
                    port._outputs({'outputs': value})
