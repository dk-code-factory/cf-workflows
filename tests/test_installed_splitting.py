"""Public splitting adapters with scripted engine ports and actual retained files.

No helper Git rewrite, real manual gate, native execution or publication is
qualified here; the original helper/Git tests cover those component procedures.
"""
import copy
import os
from pathlib import Path
import shutil
from unittest.mock import patch

import test_installed_decisions as decisions_fixture
import test_installed_workflows as public_fixture
from cf_workflows import admission, derived_package, installed_dispatch, installed_plans, installed_splitting, recovery, splitting

LOCAL = {'request_id': 'local-1', 'instruction': 'Organize my commits locally.', 'source': 'chat:1'}
COMMAND = ['python3', '-c', 'raise SystemExit(0)']


class Engine(decisions_fixture.Engine):
    def package_identity(self, *, root):
        value = super().package_identity(root=root)
        return {**value, 'skill': self.case.entry, 'workflow': splitting.ENTRY_WORKFLOWS[self.case.entry]}

    def inspect_workflow_pure_v1(self, *, workflow):
        value = super().inspect_workflow_pure_v1(workflow=workflow)
        for item in value['boundaries']:
            item['coordinate'] = splitting.ENTRY_WORKFLOWS[self.case.entry] + '/splitting/prepare'
        value['identity'] = admission.digest({key: content for key, content in value.items() if key != 'identity'})
        return value

    def projection(self, workflow):
        value = super().projection(workflow)
        value['provenance']['skill'] = self.case.entry
        return value


class SplittingFixture(decisions_fixture.DecisionsFixture):
    def setUp(self):
        super().setUp()
        self.original_request = copy.deepcopy(self.request)
        self.select('dk-commit-split')

    def select(self, entry):
        self.entry = entry
        self.state, self.retained = self.base / ('state-' + entry), self.base / ('retained-' + entry)
        os.environ['XDG_STATE_HOME'] = str(self.state)
        self.request = copy.deepcopy(self.original_request)
        self.engine = Engine(self)
        identity = self.engine.package_identity(root=self.install)
        self.context['skill'] = self.context['scope']['skill'] = entry
        self.context['scope']['original_digest'] = identity['digest']
        self.context['request']['inputs'] = {'schema_version': 1, 'kind': 'cf-workflows-admission',
            'request': self.request, 'deployment': self.deployment, 'configuration': None, 'phase': 'run'}

    def dispatch(self):
        original = installed_splitting.SplittingTransport.__init__

        def initialize(port, *args, **kwargs):
            kwargs['retained_root'] = self.retained
            original(port, *args, **kwargs)
        with patch.object(installed_splitting.SplittingTransport, '__init__', initialize):
            return installed_dispatch.dispatch(self.context, self.engine)

    def generated(self, entry):
        self.select(entry)
        for host in ('codex', 'claude'):
            with self.subTest(entry=entry, host=host):
                public_fixture.FeedbackRead.generated_host(self, host)
                self.engine = Engine(self)
                first = self.dispatch()
                self.assertEqual(first['status'], 'complete', first)
                self.assertEqual(self.dispatch(), first)
                [workflow] = self.engine.started
                inputs = workflow['intent']['inputs']
                self.assertEqual(inputs['tasks'], splitting.preset(entry)['tasks'])
                self.assertEqual(inputs['finalizers'], inputs['reviewers'])
                self.assertEqual(inputs['finalizers'], [])
                self.assertFalse(any(inputs['permissions'].values()))
                self.assertNotIn('splitting', inputs['settings'])
                [request] = list(self.state.rglob(Path(inputs['request']).name))
                self.assertEqual(admission.load_json(request.read_bytes())['pr'], self.request['pr'].lower())
                identity = self.engine.package_identity(root=workflow['intent']['derived_root'])
                self.assertEqual((identity['skill'], identity['workflow']), (entry, splitting.ENTRY_WORKFLOWS[entry]))
                self.assertEqual(self.engine.calls['start'], 1)


class PublicSplitting(SplittingFixture):
    def test_commit_split_generated_hosts_retain_original_assessment_only_preset(self):
        self.generated('dk-commit-split')

    def test_pr_split_generated_hosts_retain_original_assessment_only_preset(self):
        self.generated('dk-pr-split')

    def test_original_local_grant_owners_commands_and_baseline_options_reach_helpers(self):
        for entry in splitting.ENTRIES:
            self.select(entry)
            options = {'max_passes': 2} if entry == 'dk-commit-split' else {'evacuate_unrelated': 'manual'}
            self.context['request']['inputs']['entry_inputs'] = {'options': options, 'rewrite': LOCAL,
                'owners': ['another@example.invalid'], 'validation_commands': [COMMAND]}
            with self.subTest(entry=entry):
                result = self.dispatch()
                self.assertEqual(result['status'], 'complete', result)
                inputs = self.engine.started[0]['intent']['inputs']
                self.assertEqual(inputs['settings']['splitting'], {entry: {**options, 'rewrite': LOCAL,
                    'owners': ['another@example.invalid'], 'validation_commands': [COMMAND]}})
                self.assertFalse(any(inputs['permissions'].values()), 'local grant cannot invent remote authority')

    def test_remote_permissions_remain_own_actions_and_do_not_invent_local_grant(self):
        for entry, spec in splitting.ENTRIES.items():
            self.select(entry)
            inputs = self.context['request']['inputs']
            inputs['invocation'] = {'permissions': {action: True for action in spec['actions']}}
            self.request['authorizations'] = {action: {**LOCAL, 'request_id': action + '-1'} for action in spec['actions']}
            with self.subTest(entry=entry):
                result = self.dispatch()
                self.assertEqual(result['status'], 'complete', result)
                captured = self.engine.started[0]['intent']['inputs']
                self.assertEqual(captured['permissions'], {value: True for value in splitting.INSTALLED_PERMISSIONS[entry].values()})
                self.assertNotIn('splitting', captured['settings'])
                [request] = list(self.state.rglob(Path(captured['request']).name))
                self.assertEqual(admission.load_json(request.read_bytes())['authorizations'], self.request['authorizations'])

    def test_unknown_authority_invalid_local_parameters_and_unassessed_policy_refuse(self):
        for entry in splitting.ENTRIES:
            self.select(entry)
            inputs = self.context['request']['inputs']
            with self.subTest(entry=entry):
                self.request['authorizations'] = {'merge': LOCAL}
                self.assertEqual(self.dispatch()['status'], 'rejected')
                self.request['authorizations'] = {}
                for value in ({'rewrite': {'source': 'chat:1'}}, {'owners': ['unknown']},
                              {'validation_commands': [['python3', '']]},
                              {'options': {'policy': {'skill': 'invented'}}},
                              {'options': {'policy': {'prompt': 'Preserve all authors.'}}}):
                    inputs['entry_inputs'] = value
                    result = self.dispatch()
                    self.assertIn(result['status'], ('rejected', 'blocked'), result)
                inputs['entry_inputs'] = {'rewrite': LOCAL}
                inputs['phase'] = 'inspect'
                self.assertEqual(self.dispatch()['status'], 'rejected')
                self.assertEqual(self.engine.calls['start'], 0)

    def test_lost_start_and_restore_keep_each_original_while_manual_work_is_waiting(self):
        for entry in splitting.ENTRIES:
            self.select(entry)
            if entry == 'dk-pr-split':
                self.context['request']['inputs']['entry_inputs'] = {
                    'options': {'evacuate_unrelated': 'manual'}, 'rewrite': LOCAL}
            with self.subTest(entry=entry):
                self.engine.raise_start = True
                self.assertTrue(self.default_dispatch()['uncertain'])
                original = copy.deepcopy(self.engine.started[0])
                backup = self.base / ('backup-' + entry)
                recovery.backup(self.state, backup, install=self.install)
                shutil.rmtree(self.state)
                recovery.restore(backup, self.state, install=self.install)
                self.engine.found = False
                self.assertTrue(self.default_dispatch()['uncertain'])
                self.engine.found = True
                self.engine.status, self.engine.ready = 'waiting', False
                waiting = self.default_dispatch()
                self.assertEqual(waiting['status'], 'waiting')
                self.assertEqual(waiting['gates']['gates'], [])
                self.assertNotIn('complete', waiting)
                self.assertEqual(self.engine.started, [original])
                self.assertEqual(self.engine.calls['configured'], 1)

    def test_local_parameters_are_not_authority_for_other_public_entries(self):
        for entry in ('dk-pr-decisions', 'dk-plain-english', 'dk-pr-fix'):
            self.context['skill'] = self.context['scope']['skill'] = entry
            self.context['request']['inputs']['entry_inputs'] = {'rewrite': LOCAL}
            refused = self.dispatch()
            self.assertEqual((refused['status'], refused['error']['path']), ('rejected', 'entry_inputs'))
            self.assertEqual(self.engine.calls['start'], 0)

    def test_restored_foreign_preset_or_grant_refuses_before_lookup(self):
        self.assertEqual(self.default_dispatch()['status'], 'complete')
        [path] = list((self.retained / 'workflows').glob('*.json'))
        original = derived_package.read(path)
        before = self.engine.calls.copy()
        for mutate in (lambda value: value['permissions'].update(edit_pr=True),
                       lambda value: value['tasks'].append('fix'),
                       lambda value: value['settings'].update(splitting={'dk-commit-split': {'rewrite': {'source': 'chat:1'}}})):
            changed = copy.deepcopy(original)
            mutate(changed['workflow']['intent']['inputs'])
            mutate(changed['binding']['workflow']['intent']['inputs'])
            changed['binding']['pure']['inputs_digest'] = installed_plans.inputs_digest(changed['workflow']['intent']['inputs'])
            derived_package.write(path, changed)
            self.assertIn(self.default_dispatch()['status'], ('rejected', 'blocked'))
            with self.assertRaises(recovery.RecoveryError):
                recovery.audit(self.state / 'cf-workflows')
            self.assertEqual(self.engine.calls, before)
        derived_package.write(path, original)
        self.assertEqual(self.default_dispatch()['status'], 'complete')
        self.assertEqual(self.engine.calls['start'], 1)

    def test_original_reentry_precedes_mutable_preparation_and_rejects_changed_request(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        (self.install / 'workflows/agents/leaf.yaml').write_text('replacement definition\n')
        (self.repo / 'agents.yml').write_text('replacement configuration\n')
        with patch.object(self.engine, 'inspect_workflow_pure_v1', side_effect=AssertionError('fresh capture')):
            self.assertEqual(self.dispatch()['status'], 'complete')
        self.context['request']['inputs']['entry_inputs'] = {'rewrite': LOCAL}
        self.assertIn(self.dispatch()['status'], ('rejected', 'blocked'))
        self.assertEqual(self.engine.calls['start'], 1)
