"""Installed prose presets, restored controls and output rules over literal records."""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from cf_workflows import (admission, dk_pr_fix, installed_dispatch, installed_prose,
                         installed_workflow_state, prose)

PR = 'https://github.com/owner/repo/pull/7'


def context(entry):
    return {'version': 1, 'skill': entry, 'scope': {'version': 1, 'skill': entry, 'request_id': 'original',
        'workspace': '/unit/repository', 'original_root': '/unit/install', 'original_digest': '1' * 64,
        'host_digest': '2' * 64, 'request_digest': '3' * 64}, 'request': {'inputs': {
            'schema_version': 1, 'kind': 'cf-workflows-admission', 'phase': 'run',
            'request': {'pr': PR, 'instructions': 'Clean changed prose.'},
            'deployment': {'execution': {'mode': 'container', 'image': 'fixture/helper@sha256:' + 'a' * 64},
                           'agents': {'selected': {'provider': admission.CODEX_PROVIDER, 'sandbox': 'read-only'}}},
            'configuration': None}}}


def prepared(entry):
    adapter = prose.ENTRIES[entry]['adapter']
    options = {**copy.deepcopy(admission.DEFAULTS), **prose.preset(entry)}
    return {'original': {'pr': admission.pr_identity(PR, 'request.pr'), 'original_instructions': 'Clean changed prose.',
                         'logical_run': 'original', 'authorizations': {}},
            'semantic_required': False, 'custom': {'skills': [], 'prompts': [], 'preferences': []},
            'tasks': [{'id': 'cleanup', 'adapter': adapter, 'kind': 'cleanup', 'writes': True,
                       'phase': 'finalizers', 'resources': []}],
            'stages': [{'kind': 'tasks', 'phase': 'finalizers', 'groups': [['cleanup']]}],
            'adapters': {adapter: admission.check_adapter(adapter, admission.BUNDLED_ADAPTERS[adapter], 'unit')},
            'prompts': [], 'preferences': [], 'limits': copy.deepcopy(admission.DEFAULTS['limits']),
            'effective_permissions': {action: {'effective': False} for action in admission.ACTIONS},
            'options': {key: {'value': value, 'source': 'default'} for key, value in options.items()}}


def inputs(entry):
    adapter = prose.ENTRIES[entry]['adapter']
    return {'request': 'requests/' + 'a' * 64 + '.json', 'tasks': [], 'reviewers': [], 'finalizers': [adapter],
            'adapters': {adapter: admission.check_adapter(adapter, admission.BUNDLED_ADAPTERS[adapter], 'unit')},
            'permissions': {action: False for action in dk_pr_fix.PERMISSION_INPUTS}, 'accounts': [], 'resources': [],
            'settings': {}, 'turns': 8, 'limits': {}, 'ci': {}, 'merge_method': 'merge'}


def transport(entry):
    value = object.__new__(installed_prose.ProseTransport)
    value._entry = entry
    value.context = context(entry)
    value.contract = installed_workflow_state.contract(entry)
    value.identity = {'digest': '4' * 64, 'host_digest': '2' * 64, 'name': admission.SUITE,
                      'version': '1.0.0', 'engine_version': '0.5.0', 'skill': entry, 'workflow': prose.WORKFLOWS[entry]}
    value._caller_deadline = None
    value.engine = Mock(spec=['read_workflow_result'])
    return value


def projection(port):
    scope = port.context['scope']
    return {'version': 1, 'run_id': 'b' * 32, 'status': 'succeeded', 'package': copy.deepcopy(port.identity),
            'provenance': {'version': 1, 'request_id': scope['request_id'], 'request_digest': scope['request_digest'],
                'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
                'source_digest': scope['original_digest'], 'host_digest': scope['host_digest'],
                'skill': scope['skill'], 'purpose': 'workflow'}}


class StopBeforeTransport(BaseException):
    pass


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            boundary = patch(target, side_effect=AssertionError('installed prose rule attempted I/O: ' + target))
            boundary.start()
            self.addCleanup(boundary.stop)


class EntryRules(IsolatedRules):
    def test_remote_authority_and_reference_inputs_refuse_without_installation(self):
        for entry in prose.ENTRIES:
            request = context(entry)['request']['inputs']['request']
            with self.subTest(entry=entry):
                rejected = prose.installed_preflight(entry, request={**request, 'authorizations': {'push': {
                    'request_id': 'forged', 'instruction': 'Publish edits.', 'source': 'chat:2'}}},
                    configuration=None, deployment={}, repository=Path('/unit/repository'), transport=Mock(spec=[]))
                self.assertEqual(rejected['preflight'], 'rejected')
                self.assertEqual(rejected['error']['path'], 'request.authorizations')
                with patch.object(installed_prose, 'ProseTransport', side_effect=StopBeforeTransport('valid source boundary')) as source:
                    supplied = context(entry)
                    supplied['request']['inputs']['entry_inputs'] = {'options': {'references': []}}
                    result = installed_dispatch.dispatch(supplied, Mock(spec=['read_workflow_result']))
                    self.assertEqual(result['status'], 'rejected')
                    source.assert_not_called()
                    with self.assertRaisesRegex(StopBeforeTransport, 'valid source boundary'):
                        installed_dispatch.dispatch(context(entry), Mock(spec=['read_workflow_result']))


class InputRules(IsolatedRules):
    def test_restored_finalizer_permissions_and_controls_remain_exact(self):
        mutations = [lambda v: v['finalizers'].append('fix'),
            lambda v: v['permissions'].update(push_commits=True),
            lambda v: v['settings'].update(references=['invented']),
            lambda v: v.update(tasks=['fix']), lambda v: v.update(reviewers=['review']),
            lambda v: v['permissions'].pop('push_commits'), lambda v: v.update(accounts='an-account'),
            lambda v: v.update(resources=['external']), lambda v: v.update(turns=True),
            lambda v: v.update(turns=0), lambda v: v.update(limits=[]),
            lambda v: v.update(ci=[]), lambda v: v.update(merge_method=1)]
        for entry in prose.ENTRIES:
            self.assertIsNone(installed_prose.check_inputs(entry, inputs(entry)))
            for mutate in mutations:
                changed = inputs(entry)
                mutate(changed)
                with self.subTest(entry=entry, inputs=changed), self.assertRaises(admission.AdmissionError):
                    installed_prose.check_inputs(entry, changed)
        with self.assertRaisesRegex(admission.AdmissionError, 'unknown prose workflow'):
            installed_prose.check_inputs('dk-pr-fix', inputs('dk-plain-english'))

    def test_prepared_prose_rejects_custom_authority_and_repository_only_targets(self):
        mutations = [lambda v: v.update(semantic_required=True),
            lambda v: v['custom'].update(skills=['custom']), lambda v: v['custom'].update(prompts=['custom']),
            lambda v: v['custom'].update(preferences=['custom']), lambda v: v['original'].update(pr=None),
            lambda v: (v['effective_permissions']['push'].update(effective=True),
                       v['original']['authorizations'].update(push={'request_id': 'r', 'instruction': 'Push.', 'source': 'chat:1'}))]
        for entry in prose.ENTRIES:
            port, valid = transport(entry), prepared(entry)
            self.assertIsNone(port._check_prepared(valid))
            for mutate in mutations:
                changed = copy.deepcopy(valid)
                mutate(changed)
                with self.subTest(entry=entry, record=changed), self.assertRaises(admission.AdmissionError):
                    port._check_prepared(changed)


class ResultRules(IsolatedRules):
    def test_boolean_completion_and_readiness_do_not_contradict_provisional_results(self):
        for entry in prose.ENTRIES:
            port = transport(entry)
            for complete, ready, provisional in ((False, False, False), (False, False, True),
                                                  (True, False, False), (True, True, False)):
                value = {'complete': complete, 'ready': ready, 'provisional': provisional}
                self.assertEqual(port._outputs({'outputs': value}), value)
            for invalid in ({'complete': True, 'ready': False, 'provisional': True},
                            {'complete': False, 'ready': True, 'provisional': False},
                            {'complete': 1, 'ready': False, 'provisional': False},
                            {'complete': True, 'ready': 0, 'provisional': False},
                            {'complete': True, 'ready': False, 'provisional': 'false'},
                            {'complete': True, 'ready': False},
                            {'complete': True, 'ready': False, 'provisional': False, 'clean_review': True}):
                with self.subTest(entry=entry, outputs=invalid), self.assertRaises(admission.AdmissionError):
                    port._outputs({'outputs': invalid})

    def test_foreign_result_scope_and_unreadable_original_do_not_become_completion(self):
        for entry in prose.ENTRIES:
            port = transport(entry)
            original = projection(port)
            self.assertEqual(port._projection(original), original)
            changed = copy.deepcopy(original)
            changed['provenance']['skill'] = 'dk-pr-fix'
            with self.subTest(entry=entry), self.assertRaises(admission.AdmissionError):
                port._projection(changed)
            port.engine.read_workflow_result.return_value = {'version': 1, 'workflow': original,
                'plan_identity': 'c' * 64, 'terminal': True, 'succeeded': True, 'ready': False}
            result = port.observe({'expected_identity': 'c' * 64}, original)
            self.assertEqual(result['status'], 'blocked')
            self.assertNotIn('complete', result)
