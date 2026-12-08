"""Public PR alternatives policy and retained preset checks over in-memory records."""
import copy
import hashlib
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cf_workflows import (admission, entries, installed_plans, installed_recovery,
    installed_workflow_state as state, scoped_admission)
from cf_workflows import installed_pr_alternatives as public

REQUEST = {'pr': 'https://github.com/owner/repo/pull/7',
           'instructions': 'Compare the whole original PR branch.', 'logical_run': 'original_public_pr',
           'authorizations': {}}
REQUIREMENTS = [{'source': 'issue:27', 'text': 'Values must be bounded.'}]


def routes():
    return [('dk-pr-alternatives', {}, 'pr-alternatives'),
        ('dk-pr-review-alternatives', {}, 'pr-alternatives'),
        ('dk-alternatives-review', {'route': 'branch'}, 'pr-alternatives'),
        ('dk-alternatives-review', {'route': 'whole-problem', 'requirements': REQUIREMENTS}, 'issue-alternatives'),
        ('dk-issue-alternatives', {'requirements': REQUIREMENTS}, 'issue-alternatives')]


def reservation(entry, entry_inputs, adapter):
    workflow = state.PR_ALTERNATIVES[entry]
    scope = {'version': 1, 'skill': entry, 'request_id': 'original-pr', 'workspace': '/unit/repository',
        'original_root': '/unit/install', 'original_digest': '1' * 64,
        'host_digest': '2' * 64, 'request_digest': '3' * 64}
    root = Path('/unit/state/installed-sessions') / installed_recovery.request_key(scope)
    key = admission.digest({'source': scope['original_digest'], 'host': scope['host_digest'],
                            'skill': entry, 'target': workflow})
    raw = {'requirements': copy.deepcopy(entry_inputs.get('requirements')),
           'options': copy.deepcopy(entries.ALTERNATIVES_OPTIONS)}
    if 'route' in entry_inputs: raw['route'] = entry_inputs['route']
    inputs = {'request': 'requests/' + 'a' * 64 + '.json', 'tasks': [adapter], 'finalizers': [], 'reviewers': [],
        'adapters': {adapter: {'writes': False, 'kind': 'alternatives', 'definition': 'leaf'}},
        'limits': {}, 'permissions': {}, 'ci': {}, 'merge_method': 'squash', 'accounts': [],
        'settings': {'alternatives': raw}, 'resources': [], 'turns': 8}
    identity = {'digest': '4' * 64, 'host_digest': scope['host_digest'], 'name': admission.SUITE,
        'version': '1.2.3', 'engine_version': '2.3.4', 'skill': entry, 'workflow': workflow}
    pure = {'version': 1, 'kind': 'dispatcher-plan-pure-v1', 'selection_binding': 'captured-config-only',
        'execution_authority': 'none', 'local_runtime': 'not_checked', 'live_conformance': 'not_checked',
        'policy_revision': scoped_admission.POLICY_REVISION, 'bound': True, 'pending': True, 'admitted': False,
        'selected_role': 'selected', 'selected_runtime': installed_plans.CODEX_RUNTIME,
        'original_package_digest': scope['original_digest'], 'derived_package_digest': identity['digest'],
        'host_digest': scope['host_digest'], 'request_digest': scope['request_digest'],
        'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
        'config_sha256': '5' * 64, 'inputs_digest': installed_plans.inputs_digest(inputs),
        'sources_digest': '6' * 64,
        'boundaries': [{'coordinate': workflow + '/alternatives/prepare', 'kind': 'container',
            'identity': '7' * 64, 'status': 'pending_execution_admission'}], 'occurrences': []}
    pure['identity'] = admission.digest(pure)
    saved_workflow = {'intent': {'scope': copy.deepcopy(scope), 'derived_root': str(root / 'packages' / key),
        'derived_digest': identity['digest'], 'inputs': inputs,
        'secret_refs': {'github_token': installed_plans.SECRET_REFERENCE}}, 'expected_pure_identity': pure['identity']}
    record = {'schema_version': 1, 'kind': 'installed_workflow_request', 'attempted': False,
        'workflow': saved_workflow, 'binding': {'scope': copy.deepcopy(scope), 'prepared_digest': '8' * 64,
            'request_inputs_digest': '9' * 64, 'identity': identity, 'pure': pure,
            'workflow': copy.deepcopy(saved_workflow)}}
    return record, root, scope


class PRAlternativesPublicRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('PR alternatives rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

    def test_write_permissions_native_controls_and_custom_prompts_refuse_before_engine(self):
        stop = BaseException('valid read-only PR preset reached installation verification read port')
        with patch.object(public.dk_pr_fix, 'verify_preflight_installation', side_effect=stop) as installation:
            cases = [(REQUEST, {'controls': {'model': 'caller-model'}}, 'entry_inputs.controls'),
                (REQUEST, {'options': {'assessment_prompt': 'Replacement prompt'}}, 'entry_inputs.options'),
                ({**REQUEST, 'authorizations': {'post_findings': {
                    'request_id': 'write', 'source': 'chat', 'instruction': 'Publish'}}}, {}, 'request.authorizations')]
            arguments = {'deployment': {}, 'configuration': None, 'invocation': None,
                'repository': Path('/unit/repository'), 'transport': SimpleNamespace(), 'install': Path('/unit/install')}
            for request, inputs, path in cases:
                result = public.preflight('dk-pr-alternatives', request=request, entry_inputs=inputs, **arguments)
                with self.subTest(path=path):
                    self.assertEqual(result['preflight'], 'rejected')
                    self.assertEqual(result['error']['path'], path)
            installation.assert_not_called()
            with self.assertRaises(BaseException) as reached:
                public.preflight('dk-pr-alternatives', request=REQUEST, entry_inputs={}, **arguments)
            self.assertIs(reached.exception, stop)
            installation.assert_called_once_with(arguments['install'], arguments['transport'])

    def test_each_public_entry_keeps_fixed_adapter_requirements_route_and_detached_options(self):
        for entry, inputs, adapter in routes():
            with self.subTest(entry=entry, inputs=inputs):
                selected, raw = public.settings(entry, REQUEST, inputs, None)
                self.assertEqual(selected, adapter)
                expected = {'requirements': inputs.get('requirements'), 'options': entries.ALTERNATIVES_OPTIONS}
                if 'route' in inputs: expected['route'] = inputs['route']
                self.assertEqual(raw, expected)
                raw['options']['selection']['mode'] = 'manual'
                self.assertEqual(public.settings(entry, REQUEST, inputs, None)[1], expected)
        for entry, inputs in [('unknown', {}), ('dk-issue-alternatives', {}),
                             ('dk-alternatives-review', {}), ('dk-pr-alternatives', {'route': 'branch'})]:
            with self.subTest(entry=entry, inputs=inputs), self.assertRaises((admission.AdmissionError, public.alternatives.StageError)):
                public.settings(entry, REQUEST, inputs, None)

    def test_retained_pr_settings_write_and_task_matrices_use_real_reservation_validator(self):
        for entry, inputs, adapter in routes():
            original, root, scope = reservation(entry, inputs, adapter)
            before = copy.deepcopy(original)
            self.assertEqual(state.validate(original, root, scope),
                (Path(original['workflow']['intent']['derived_root']).name, root))
            self.assertEqual(original, before)
            for injury in ('settings', 'writes', 'tasks'):
                damaged = copy.deepcopy(original)
                values = damaged['workflow']['intent']['inputs']
                if injury == 'settings':
                    values['settings'] = {}
                    message = 'original PR alternatives settings missing'
                elif injury == 'writes':
                    values['permissions']['push'] = True
                    message = 'fixed PR alternatives projection differs'
                else:
                    values['tasks'] = []
                    message = 'fixed PR alternatives projection differs'
                with self.subTest(entry=entry, route=inputs.get('route'), injury=injury), \
                     self.assertRaisesRegex(admission.AdmissionError, message):
                    state.validate(damaged, root, scope)
            self.assertEqual(original, before)
