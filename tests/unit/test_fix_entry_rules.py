"""Installed fix-entry policy and projection over explicit in-memory snapshots."""
import copy
import hashlib
import sys
import unittest
from unittest.mock import patch

from cf_workflows import admission, dk_pr_fix

sys.path.insert(0, str(dk_pr_fix.INSTALL / 'workflows/helpers'))
from prfix.prepare import agent_definition

PR = {'url': 'https://github.com/owner/repo/pull/7', 'repository': 'github.com/owner/repo'}
GRANT = {'request_id': 'r1', 'instruction': 'Publish exactly this action.', 'source': 'chat:1'}


def task(adapter='address-feedback', kind='fix', **extra):
    return {'adapter': adapter, 'kind': kind, 'writes': kind == 'fix', 'resources': [],
            'path': 'options.tasks[0]', **extra}


def prompt(**extra):
    return {'id': 'tone', 'slot': 'additional', 'target': None, 'text': 'Keep the diff small.',
            'applicable': True, 'resources': [], 'resource': None, 'scope': None,
            'path': 'invocation.prompts[0]', **extra}


def snapshot():
    values = {'tasks': ['address-feedback'], 'finalizers': [], 'reviewers': [], 'ci': {},
              'merge_method': 'squash', 'accounts': [], 'settings': {}, 'turns': {},
              'requirements': [], 'prohibitions': []}
    return {'request': {'pr': copy.deepcopy(PR), 'repository': PR['repository'],
                        'logical_run': 'unit-run', 'original_instructions': '  Fix this.\n',
                        'authorizations': {}},
            'plan': {'tasks': [task()], 'stages': []},
            'prompts': [], 'preferences': [],
            'permissions': {action: {'effective': False} for action in admission.ACTIONS},
            'options': {key: {'value': value} for key, value in values.items()},
            'adapters': {'address-feedback': {'kind': 'fix', 'writes': True, 'assignment': 'Fix it.',
                         'definition': 'leaf', 'checklist': [], 'resources': [], 'history': False,
                         'head_sensitive': True, 'cacheable': False}},
            'limits': {'max_tasks': 8}}


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('fix-entry rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

    def check(self, value, *, mode='fix', workflow=dk_pr_fix.WORKFLOW):
        return dk_pr_fix._constraints({'snapshot': value}, mode, workflow)


class InstalledConstraints(RuleCase):
    def test_default_plan_and_targeted_replacement_are_supported(self):
        value = snapshot()
        self.assertIsNone(self.check(value))
        value['prompts'] = [prompt(slot='behavior_replacement', target='address-feedback')]
        self.assertIsNone(self.check(value))

    def test_repository_targets_and_entry_only_tasks_are_rejected(self):
        value = snapshot()
        value['request']['pr'] = None
        self.assertEqual(self.check(value)[0], 'request.pr')
        for adapter, kind in (('configure', admission.CONFIGURATION_KIND),
                              ('draft-commit-message', 'inspection'), ('discover-approvers', 'inspection'),
                              ('inspect-flakes', 'inspection')):
            with self.subTest(adapter=adapter):
                value = snapshot()
                value['plan']['tasks'] = [task(adapter, kind)]
                self.assertEqual(self.check(value)[0], 'options.tasks')
        value['plan']['tasks'] = [task('draft-commit-message', 'inspection')]
        self.assertIsNone(self.check(value, workflow='cf-workflows:dk-commit-message'))

    def test_alternatives_scope_and_cardinality_follow_the_entry(self):
        for mode, adapter in (('fix', 'issue-alternatives'), ('review', 'pr-alternatives')):
            value = snapshot()
            value['plan'] = {'tasks': [task(adapter, admission.ALTERNATIVES_KIND)],
                             'stages': [{'kind': 'reviews'}]}
            self.assertIsNone(self.check(value, mode=mode))
            value['plan']['tasks'] *= 2
            self.assertEqual(self.check(value, mode=mode)[0], 'options.tasks')
            value['plan']['tasks'] = [task('pr-alternatives' if mode == 'fix' else 'issue-alternatives',
                                         admission.ALTERNATIVES_KIND)]
            self.assertEqual(self.check(value, mode=mode)[0], 'options.tasks')

    def test_adapter_resources_cannot_reach_an_installed_occurrence(self):
        value = snapshot()
        value['plan']['tasks'][0]['resources'] = ['configuration:guide.md']
        self.assertEqual(self.check(value)[0], 'options.adapters.address-feedback.resources')
        value['plan']['tasks'][0]['resources'] = []
        self.assertIsNone(self.check(value))

    def test_prompt_and_preference_resources_only_block_applicable_entries(self):
        for collection, resource in (('prompts', False), ('prompts', True), ('preferences', False)):
            with self.subTest(collection=collection, resource=resource):
                value = snapshot()
                entry = prompt(path='invocation.' + collection + '[0]', resources=['configuration:guide.md'],
                               resource='configuration:guide.md' if resource else None)
                value[collection] = [entry]
                suffix = '.resource' if resource else '.resources'
                self.assertEqual(self.check(value)[0], entry['path'] + suffix)
                entry['applicable'] = False
                self.assertIsNone(self.check(value))

    def test_behavior_replacements_need_a_unique_adapter_target(self):
        value = snapshot()
        value['prompts'] = [prompt(slot='behavior_replacement')]
        self.assertEqual(self.check(value)[0], 'prompts')
        value['prompts'] = [prompt(slot='behavior_replacement', target='address-feedback')] * 2
        self.assertEqual(self.check(value)[0], 'prompts')
        value['prompts'][1] = prompt(slot='behavior_replacement', target='other')
        self.assertIsNone(self.check(value))
        value['prompts'][1] = prompt(slot='behavior_replacement', applicable=False)
        self.assertIsNone(self.check(value))

    def test_logical_run_uses_the_bounded_ledger_identifier(self):
        for name in ('', 'x' * 101, 'has space', '../run', 'run\n', 'é'):
            value = snapshot()
            value['request']['logical_run'] = name
            self.assertEqual(self.check(value)[0], 'request.logical_run', name)
        for name in ('a', 'A_1-run', 'x' * 100):
            value['request']['logical_run'] = name
            self.assertIsNone(self.check(value))

    def test_assignment_contracts_are_owned_by_the_fix_entry(self):
        value = snapshot()
        value['request']['assignment_contract'] = {'id': 'contract'}
        self.assertIsNone(self.check(value))
        self.assertEqual(self.check(value, workflow='cf-workflows:dk-ci')[0], 'request.assignment_contract')

    def test_authorized_publication_requires_accepted_permission(self):
        value = snapshot()
        value['request']['authorizations'] = {'push': GRANT}
        self.assertEqual(self.check(value)[0], 'request.authorizations.push')
        value['permissions']['push']['effective'] = True
        self.assertIsNone(self.check(value))

    def test_publication_actions_follow_the_owning_entry(self):
        for action, owner in (('approve_pr', 'incoming review'), ('create_issue', '#32'),
                              ('edit_issue', '#32'), ('approve_fork_ci', 'incoming review')):
            with self.subTest(action=action):
                value = snapshot()
                value['request']['authorizations'] = {action: GRANT}
                value['permissions'][action]['effective'] = True
                rejected = self.check(value)
                self.assertEqual(rejected[0], 'request.authorizations.' + action)
                self.assertIn(owner, rejected[1])
                if action in dk_pr_fix.OWNED_ACTIONS:
                    self.assertIsNone(self.check(value, workflow='cf-workflows:dk-issue'))
                else:
                    value['plan'] = {'tasks': [task(kind='review')], 'stages': [{'kind': 'reviews'}]}
                    self.assertIsNone(self.check(value, mode='review', workflow='cf-workflows:dk-pr-review'))


class InputProjection(RuleCase):
    def project(self, value, **kwargs):
        before = copy.deepcopy(value)
        result = dk_pr_fix.workflow_projection(value, **kwargs)
        self.assertEqual(value, before)
        return result

    def test_defaults_preserve_exact_request_and_only_selected_adapters(self):
        value = snapshot()
        value['adapters']['unused'] = {'not': 'selected'}
        result = self.project(value)
        self.assertEqual(result['request_document'], {'pr': PR['url'], 'instructions': '  Fix this.\n',
                                                     'logical_run': 'unit-run', 'authorizations': {}})
        self.assertEqual(result['inputs']['ci'], {'timeout_seconds': 1800})
        self.assertEqual(set(result['inputs']['adapters']), {'address-feedback'})
        self.assertEqual(result['inputs']['limits'], {'max_tasks': 8})
        self.assertFalse(any(result['inputs']['permissions'].values()))
        self.assertNotIn('prompts', result['inputs'])
        self.assertNotIn('policy', result['inputs'])
        expected = 'requests/' + hashlib.sha256(admission.canonical(result['request_document'])).hexdigest() + '.json'
        self.assertEqual((result['inputs']['request'], result['request_reference']), (expected, expected))

    def test_only_effective_grants_enable_their_mapped_inputs(self):
        value = snapshot()
        value['request']['authorizations'] = {'push': GRANT, 'merge': GRANT}
        value['permissions']['push']['effective'] = True
        result = self.project(value)
        self.assertEqual({key for key, enabled in result['inputs']['permissions'].items() if enabled}, {'push_commits'})
        self.assertEqual(result['request_document']['authorizations'], {'push': GRANT})
        value['permissions']['merge']['effective'] = True
        result = self.project(value)
        self.assertEqual({key for key, enabled in result['inputs']['permissions'].items() if enabled}, {'push_commits', 'merge'})
        self.assertEqual(set(result['inputs']['permissions']), set(dk_pr_fix.PERMISSION_INPUTS))

    def test_custom_prompts_preferences_and_policy_exclude_inapplicable_and_action_text(self):
        value = snapshot()
        value['prompts'] = [prompt(), prompt(id='ignored', applicable=False)]
        scope = {'applies_to': ['review'], 'include': [], 'exclude': [], 'condition': 'Always.'}
        value['preferences'] = [prompt(id='review', slot='preference', scope=scope)]
        value['options']['requirements']['value'] = [{'text': 'Add tests.'}]
        value['options']['prohibitions']['value'] = [{'text': 'merge'}, {'text': 'Never edit vendor/.'}]
        inputs = self.project(value)['inputs']
        self.assertEqual(inputs['prompts'], [
            {'id': 'tone', 'slot': 'additional', 'target': None, 'text': 'Keep the diff small.'},
            {'id': 'review', 'slot': 'preference', 'target': None, 'text': 'Keep the diff small.', 'scope': scope}])
        self.assertEqual(inputs['policy'], {'requirements': ['Add tests.'], 'prohibitions': ['Never edit vendor/.']})

    def test_ci_extensions_classifications_and_exceptions_are_projected_without_aliasing(self):
        value = snapshot()
        configured = {'timeout_seconds': 45, 'pending_extension_seconds': 20, 'max_pending_extensions': 2,
                      'classifications': [{'check': 'lint', 'kind': 'known'}], 'exceptions': [{'issue': 3}]}
        value['options']['ci']['value'] = copy.deepcopy(configured)
        result = self.project(value)
        self.assertEqual(result['inputs']['ci'], configured)
        result['inputs']['ci']['exceptions'][0]['issue'] = 4
        result['inputs']['ci']['classifications'][0]['kind'] = 'changed'
        self.assertEqual(value['options']['ci']['value'], configured)

    def test_repository_continuations_maintainer_request_and_contract_are_carried_explicitly(self):
        value = snapshot()
        value['request']['pr'] = None
        value['request']['continuations'] = [{'id': 'continue-1'}]
        value['request']['assignment_contract'] = {'id': 'contract'}
        result = self.project(value, repository_only=True, maintain_other=GRANT)
        self.assertEqual(result['request_document']['repository'], PR['repository'])
        self.assertNotIn('pr', result['request_document'])
        self.assertEqual(result['request_document']['continuations'], [{'id': 'continue-1'}])
        self.assertEqual(result['request_document']['maintain_other'], GRANT)
        self.assertEqual(result['inputs']['assignment_contract'], {'id': 'contract'})

    def test_local_preparation_projects_the_same_resolved_fields(self):
        value = snapshot()
        record = {'original': value['request'], 'options': value['options'], 'tasks': value['plan']['tasks'],
                  'stages': value['plan']['stages'], 'adapters': value['adapters'], 'prompts': value['prompts'],
                  'preferences': value['preferences'], 'effective_permissions': value['permissions'],
                  'limits': value['limits'], 'unrelated': 'not forwarded'}
        self.assertEqual(dk_pr_fix.prepared_snapshot(record), value)
        self.assertEqual(dk_pr_fix.prepared_projection(record), self.project(value))


class RoleBytes(RuleCase):
    def test_both_role_readers_accept_canonical_yaml(self):
        data = b'name: "a"\ndescription: "b"\ninstructions: "c"\n'
        admission.role_definition(data, 'role')
        self.assertEqual(agent_definition(data)['instructions'], 'c')

    def test_both_role_readers_reject_noncanonical_and_undeclared_fields(self):
        for invalid in (b'name = "toml"\n', b'name: "a"\ndescription: "b"\n', b'name: plain\n',
                        b'name: "a"\ndescription: "b"\ninstructions: "c"\nname: "d"\n',
                        b'name: "a"\ndescription: "b"\ninstructions: "c"\nhooks: "x"\n',
                        b'name: "a"\ndescription: "b"\ninstructions: "\\u0063"\n',
                        b'name: "a"\r\ndescription: "b"\r\ninstructions: "c"\r\n'):
            with self.subTest(invalid=invalid):
                with self.assertRaises(admission.AdmissionError):
                    admission.role_definition(invalid, 'role')
                with self.assertRaises(ValueError):
                    agent_definition(invalid)


if __name__ == '__main__':
    unittest.main()
