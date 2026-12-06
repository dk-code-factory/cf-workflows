"""Fixed public PR-description routing; only engine reports are scripted.

Real admission, request staging, retained packages and recovery are exercised.
Native drafting, GitHub edits and released-host qualification remain separate.
"""
import copy
from pathlib import Path
import shutil
from unittest.mock import patch

import test_installed_decisions as decisions_fixture
import test_installed_workflows as public_fixture
from cf_workflows import admission, derived_package, drafting, installed_description, installed_dispatch
from cf_workflows import installed_recovery, recovery


class Engine(decisions_fixture.Engine):
    def package_identity(self, *, root):
        value = super().package_identity(root=root)
        return {**value, 'skill': installed_description.ENTRY, 'workflow': installed_description.WORKFLOW}

    def inspect_workflow_pure_v1(self, *, workflow):
        value = super().inspect_workflow_pure_v1(workflow=workflow)
        for item in value['boundaries']:
            item['coordinate'] = installed_description.WORKFLOW + '/drafting/prepare'
        value['identity'] = admission.digest({key: content for key, content in value.items() if key != 'identity'})
        return value

    def projection(self, workflow):
        value = super().projection(workflow)
        value['provenance']['skill'] = installed_description.ENTRY
        return value


class DescriptionFixture(decisions_fixture.DecisionsFixture):
    def setUp(self):
        super().setUp()
        self.engine = Engine(self)
        identity = self.engine.package_identity(root=self.install)
        self.context['skill'] = self.context['scope']['skill'] = installed_description.ENTRY
        self.context['scope'].update(original_digest=identity['digest'], host_digest=identity['host_digest'])
        self.request['instructions'] = 'Draft the title and body for this exact PR; preserve the Decisions section.'

    def dispatch(self):
        original = installed_description.DescriptionTransport.__init__

        def initialize(port, *args, **kwargs):
            kwargs['retained_root'] = self.retained
            original(port, *args, **kwargs)
        with patch.object(installed_description.DescriptionTransport, '__init__', initialize):
            return installed_dispatch.dispatch(self.context, self.engine)

    def default_dispatch(self):
        self.retained = self.state / 'cf-workflows/installed-sessions' / installed_recovery.request_key(self.context['scope'])
        return installed_dispatch.dispatch(self.context, self.engine)


class PublicDescription(DescriptionFixture):
    def test_original_pr_and_fixed_private_draft_complete_once(self):
        result = self.dispatch()
        self.assertEqual((result['status'], result['complete'], result['ready'], result['provisional']),
                         ('complete', True, False, False), result)
        [workflow] = self.engine.started
        inputs = workflow['intent']['inputs']
        self.assertEqual(inputs['tasks'], ['describe-pr', {'stage': 'publication'}])
        self.assertEqual(inputs['finalizers'], inputs['reviewers'])
        self.assertEqual(inputs['finalizers'], [])
        self.assertEqual(set(inputs['adapters']), {'describe-pr'})
        self.assertFalse(any(inputs['permissions'].values()))
        [request] = list(self.state.rglob(Path(inputs['request']).name))
        staged = admission.load_json(request.read_bytes())
        self.assertEqual(staged['pr'], self.request['pr'].lower())
        self.assertEqual(staged['instructions'], self.request['instructions'])
        self.assertEqual(staged['authorizations'], {})
        self.assertNotIn('repository', staged)
        self.assertEqual(self.dispatch(), result)
        self.assertEqual((self.engine.calls['start'], self.engine.calls['configured']), (1, 1))

    def test_existing_options_and_only_authorized_edit_permission_reach_original_graph(self):
        self.context['request']['inputs']['configuration'] = self.configuration([
            self.scope('mine', 'personal', 'me', permissions={'edit_pr': True})])
        self.request['authorizations'] = {'edit_pr': {
            'request_id': 'description-edit', 'instruction': 'Publish the reviewed title and body.', 'source': 'chat:1'}}
        self.context['request']['inputs']['entry_inputs'] = {'options': {
            'update_title': False, 'fallback_sections': ['Problem', 'Result']}}
        self.assertEqual(self.dispatch()['status'], 'complete')
        [workflow] = self.engine.started
        inputs = workflow['intent']['inputs']
        self.assertEqual({key for key, value in inputs['permissions'].items() if value}, {'edit_pr'})
        self.assertEqual(inputs['settings'], {'drafting': {'dk-pr-description': {
            'update_title': False, 'fallback_sections': ['Problem', 'Result']}}})
        installed_description.check_inputs(inputs)

    def test_foreign_targets_authority_options_and_custom_prompts_refuse_before_start(self):
        original = copy.deepcopy(self.context['request']['inputs'])
        for mutation in ('repository', 'merge', 'task', 'prompt', 'option'):
            self.context['request']['inputs'] = copy.deepcopy(original)
            inputs = self.context['request']['inputs']
            if mutation == 'repository':
                inputs['request'].pop('pr')
                inputs['request']['repository'] = 'github.com/owner/repo'
            elif mutation == 'merge':
                inputs['request']['authorizations'] = {'merge': {
                    'request_id': 'foreign', 'instruction': 'Merge it.', 'source': 'chat:2'}}
            elif mutation == 'task':
                inputs['invocation'] = {'tasks': ['fix']}
            elif mutation == 'prompt':
                inputs['invocation'] = {'prompts': []}
            else:
                inputs['entry_inputs'] = {'options': {'metadata': {}}}
            with self.subTest(mutation=mutation):
                self.assertEqual(self.dispatch()['status'], 'rejected')
        self.assertEqual(self.engine.calls['start'], 0)
        self.assertFalse(list(self.retained.rglob('workflows/*.json')))

    def test_lost_ack_restored_original_is_lookup_only_without_current_sources(self):
        self.engine.raise_start = True
        self.assertTrue(self.default_dispatch()['uncertain'])
        original = copy.deepcopy(self.engine.started[0])
        backup = self.base / 'backup'
        recovery.backup(self.state, backup, install=self.install)
        shutil.rmtree(self.state)
        recovery.restore(backup, self.state, install=self.install)
        (self.repo / 'agents.yml').write_text('replacement configuration\n')
        (self.install / 'workflows/agents/leaf.yaml').write_text('replacement definition\n')
        self.engine.found = False
        with patch.object(self.engine, 'inspect_workflow_pure_v1', side_effect=AssertionError('fresh admission')):
            self.assertTrue(self.default_dispatch()['uncertain'])
            self.engine.found = True
            self.assertEqual(self.default_dispatch()['status'], 'complete')
        self.assertEqual(self.engine.started, [original])
        self.assertEqual(self.engine.calls['configured'], 1)

    def test_retained_preset_option_and_permission_injuries_refuse(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        path = self.retained / 'workflows' / (installed_recovery.request_key(self.context['scope']) + '.json')
        saved = derived_package.read(path)
        for mutation in ('tasks', 'permissions', 'settings', 'boolean'):
            record = copy.deepcopy(saved)
            inputs = record['workflow']['intent']['inputs']
            if mutation == 'tasks':
                inputs['tasks'] = ['fix', {'stage': 'publication'}]
            elif mutation == 'permissions':
                inputs['permissions']['push'] = True
            elif mutation == 'settings':
                inputs['settings'] = {'drafting': {'dk-issue': {}}}
            else:
                inputs['settings'] = {'drafting': {'dk-pr-description': {'update_title': 1}}}
            derived_package.write(path, record)
            with self.subTest(mutation=mutation):
                self.assertEqual(self.dispatch()['status'], 'rejected')
        derived_package.write(path, saved)
        self.assertEqual(self.engine.calls['start'], 1)

    def test_application_outputs_remain_exact_typed_declared_values(self):
        self.engine.outputs = {'complete': True, 'ready': True, 'provisional': False}
        self.assertTrue(self.dispatch()['ready'])
        for outputs in ({'complete': True, 'ready': True, 'provisional': True},
                        {'complete': 1, 'ready': False, 'provisional': False},
                        {'complete': True, 'ready': False, 'provisional': False, 'draft': 'unverified'},
                        {'complete': False, 'ready': True, 'provisional': False}):
            self.engine.outputs = outputs
            self.assertEqual(self.dispatch()['status'], 'rejected')
        self.assertEqual(self.engine.calls['start'], 1)


class GeneratedDescription(DescriptionFixture):
    def test_both_generated_hosts_retain_the_original_description_request_and_reentry(self):
        for host in ('codex', 'claude'):
            with self.subTest(host=host):
                public_fixture.FeedbackRead.generated_host(self, host)
                self.engine = Engine(self)
                first = self.dispatch()
                self.assertEqual(first['status'], 'complete', first)
                self.assertEqual(self.dispatch(), first)
                [workflow] = self.engine.started
                self.assertEqual(workflow['intent']['scope']['skill'], installed_description.ENTRY)
                self.assertEqual(workflow['intent']['inputs']['tasks'], drafting.preset(installed_description.ENTRY)['tasks'])
                self.assertEqual(self.engine.calls['start'], 1)
