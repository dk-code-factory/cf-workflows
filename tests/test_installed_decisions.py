"""Public decisions adapter with scripted engine ports and real retained state.

The existing helper tests own reconciliation and publication semantics. These
tests establish no native judgment, provider run or released-host qualification.
"""
import copy
import hashlib
import os
from pathlib import Path
import shutil
from unittest.mock import patch

import test_admission
import test_installed_workflows as public_fixture
from test_installed_plans import report
from cf_workflows import admission, decisions, derived_package, installed_decisions
from cf_workflows import installed_dispatch, installed_plans, installed_recovery, recovery, runtime_package


class Engine(public_fixture.Engine):
    def __init__(self, case):
        super().__init__(case)
        self.outputs = {'complete': True, 'ready': False, 'provisional': False}

    def package_identity(self, *, root):
        value = super().package_identity(root=root)
        return {**value, 'skill': installed_decisions.ENTRY, 'workflow': installed_decisions.WORKFLOW}

    def inspect_workflow_pure_v1(self, *, workflow):
        self.calls['pure'] += 1
        scope = workflow['intent']['scope']
        value = report(original_package_digest=scope['original_digest'],
            derived_package_digest=workflow['intent']['derived_digest'], host_digest=scope['host_digest'],
            request_digest=scope['request_digest'],
            workspace_digest=hashlib.sha256(scope['workspace'].encode()).hexdigest(),
            config_sha256=hashlib.sha256((self.case.repo / 'agents.yml').read_bytes()).hexdigest(),
            inputs_digest=installed_plans.inputs_digest(workflow['intent']['inputs']),
            boundaries=[{'coordinate': installed_decisions.WORKFLOW + '/decisions/prepare',
                'kind': 'container', 'identity': '3' * 64, 'status': 'pending_execution_admission'}],
            occurrences=[])
        value['identity'] = admission.digest(value)
        return value

    def projection(self, workflow):
        value = super().projection(workflow)
        value['provenance']['skill'] = installed_decisions.ENTRY
        return value


class DecisionsFixture(test_admission.Fixture):
    def setUp(self):
        super().setUp()
        self.install = runtime_package.stage(self.base / 'installed')
        self.state, self.retained = self.base / 'state', self.base / 'retained'
        environment = patch.dict(os.environ, {'XDG_STATE_HOME': str(self.state)})
        environment.start()
        self.addCleanup(environment.stop)
        (self.repo / 'agents.yml').write_text('agent-runtime: selected\n')
        self.deployment['agents'] = {'selected': {'provider': admission.CODEX_PROVIDER, 'sandbox': 'read-only'}}
        self.engine = Engine(self)
        identity = self.engine.package_identity(root=self.install)
        self.context = {'version': 1, 'skill': installed_decisions.ENTRY, 'scope': {
            'version': 1, 'skill': installed_decisions.ENTRY, 'request_id': 'original',
            'workspace': str(self.repo), 'original_root': str(self.install),
            'original_digest': identity['digest'], 'host_digest': identity['host_digest'], 'request_digest': '6' * 64},
            'request': {'inputs': {'schema_version': 1, 'kind': 'cf-workflows-admission',
                'request': self.request, 'deployment': self.deployment, 'configuration': None, 'phase': 'run'}}}

    def dispatch(self):
        original = installed_decisions.DecisionsTransport.__init__

        def initialize(port, *args, **kwargs):
            kwargs['retained_root'] = self.retained
            original(port, *args, **kwargs)
        with patch.object(installed_decisions.DecisionsTransport, '__init__', initialize):
            return installed_dispatch.dispatch(self.context, self.engine)

    def default_dispatch(self):
        self.retained = self.state / 'cf-workflows/installed-sessions' / installed_recovery.request_key(self.context['scope'])
        return installed_dispatch.dispatch(self.context, self.engine)


class PublicDecisions(DecisionsFixture):
    def test_default_original_request_and_fixed_public_graph_complete_once(self):
        first = self.dispatch()
        self.assertEqual((first['status'], first['complete'], first['ready'], first['provisional']),
                         ('complete', True, False, False))
        [workflow] = self.engine.started
        inputs = workflow['intent']['inputs']
        self.assertEqual(inputs['tasks'], decisions.PRESET['tasks'])
        self.assertEqual(inputs['finalizers'], inputs['reviewers'])
        self.assertEqual(inputs['finalizers'], [])
        self.assertEqual(set(inputs['adapters']), {decisions.ADAPTER})
        self.assertFalse(any(inputs['permissions'].values()))
        [request] = list(self.state.rglob(Path(inputs['request']).name))
        staged = admission.load_json(request.read_bytes())
        self.assertRegex(staged['logical_run'], '^pr_[0-9a-f]{32}$')
        self.assertEqual(staged, {**self.request, 'pr': test_admission.PR.lower(),
                                  'logical_run': staged['logical_run'], 'authorizations': {}})
        self.assertEqual(self.dispatch(), first)
        self.assertEqual((self.engine.calls['start'], self.engine.calls['configured'], self.engine.calls['pure']), (1, 1, 2))

    def test_existing_edit_permission_and_declared_heading_reach_original_inputs(self):
        self.context['request']['inputs']['configuration'] = self.configuration([
            self.scope('mine', 'personal', 'me', permissions={'edit_pr': True})])
        self.request['authorizations'] = {'edit_pr': {
            'request_id': 'edit-1', 'instruction': 'Publish the sourced Decisions section.', 'source': 'chat:1'}}
        self.context['request']['inputs']['entry_inputs'] = {'options': {
            'section_heading': 'Agreed decisions', 'language_review_passes': 2}}
        self.assertEqual(self.dispatch()['status'], 'complete')
        inputs = self.engine.started[0]['intent']['inputs']
        self.assertEqual(inputs['settings']['decisions'], {'section_heading': 'Agreed decisions', 'language_review_passes': 2})
        self.assertEqual([key for key, value in inputs['permissions'].items() if value], ['edit_pr'])
        [request] = list(self.state.rglob(Path(inputs['request']).name))
        self.assertEqual(admission.load_json(request.read_bytes())['authorizations'], self.request['authorizations'])

    def test_lost_start_and_restore_keep_original_before_mutable_preparation(self):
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

    def test_authority_custom_inputs_and_foreign_attempts_refuse_without_restart(self):
        for authorization in ('push', 'reply', 'merge'):
            self.request['authorizations'] = {authorization: {
                'request_id': 'foreign', 'instruction': 'Do the action.', 'source': 'chat:2'}}
            self.assertEqual(self.dispatch()['status'], 'rejected')
        self.request['authorizations'] = {}
        self.context['request']['inputs']['entry_inputs'] = {'options': {'reconciliation_prompt': 'Different behavior.'}}
        self.assertEqual(self.dispatch()['status'], 'rejected')
        self.context['request']['inputs'].pop('entry_inputs')
        self.context['request']['inputs']['invocation'] = {'prompts': []}
        self.assertEqual(self.dispatch()['status'], 'rejected')
        self.context['request']['inputs'].pop('invocation')
        self.assertEqual(self.engine.calls['start'], 0)
        self.assertEqual(self.dispatch()['status'], 'complete')
        self.request['instructions'] += 'Changed request.'
        self.assertIn(self.dispatch()['status'], ('rejected', 'blocked'))
        self.assertEqual(self.engine.calls['start'], 1)

    def test_wrong_original_result_and_unreadable_terminal_never_complete(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        for mutate in (lambda value: value['workflow']['provenance'].update(skill='dk-pr-fix'),
                       lambda value: value.update(plan_identity='7' * 64),
                       lambda value: value['outputs'].update(ready=True, complete=False),
                       lambda value: value['outputs'].update(provisional=True),
                       lambda value: value['outputs'].update(invented=True)):
            self.engine.mutate = mutate
            self.assertIn(self.dispatch()['status'], ('rejected', 'blocked'))
        self.engine.mutate = None
        self.engine.ready = False
        self.assertEqual(self.dispatch()['status'], 'blocked')
        self.assertEqual(self.engine.calls['start'], 1)

    def test_generated_codex_and_claude_bind_same_original_entry_and_reentry(self):
        for host in ('codex', 'claude'):
            with self.subTest(host=host):
                public_fixture.FeedbackRead.generated_host(self, host)
                self.engine = Engine(self)
                self.assertEqual(self.dispatch()['status'], 'complete')
                self.assertEqual(self.dispatch()['status'], 'complete')
                self.assertEqual(self.engine.calls['start'], 1)
                [workflow] = self.engine.started
                identity = self.engine.package_identity(root=workflow['intent']['derived_root'])
                self.assertEqual((identity['skill'], identity['workflow']), (installed_decisions.ENTRY, installed_decisions.WORKFLOW))

    def test_foreign_restored_preset_or_permission_refuses_before_original_lookup(self):
        self.assertEqual(self.default_dispatch()['status'], 'complete')
        [path] = list((self.retained / 'workflows').glob('*.json'))
        original = derived_package.read(path)
        before = self.engine.calls.copy()
        for mutate in (lambda inputs: inputs['tasks'].append('fix'),
                       lambda inputs: inputs['adapters'][decisions.ADAPTER].update(writes=True),
                       lambda inputs: inputs['permissions'].update(push_commits=True),
                       lambda inputs: inputs['settings'].update(invented=True),
                       lambda inputs: inputs['settings'].update(decisions={'language_review_passes': True})):
            changed = copy.deepcopy(original)
            mutate(changed['workflow']['intent']['inputs'])
            mutate(changed['binding']['workflow']['intent']['inputs'])
            changed['binding']['pure']['inputs_digest'] = installed_plans.inputs_digest(
                changed['workflow']['intent']['inputs'])
            derived_package.write(path, changed)
            with self.subTest(mutate=mutate):
                self.assertIn(self.default_dispatch()['status'], ('rejected', 'blocked'))
                with self.assertRaises(recovery.RecoveryError):
                    recovery.audit(self.state / 'cf-workflows')
                self.assertEqual(self.engine.calls, before)
        derived_package.write(path, original)
        self.assertEqual(self.default_dispatch()['status'], 'complete')
        self.assertEqual(self.engine.calls['start'], 1)

    def test_missing_result_api_and_unbound_configured_selection_never_start(self):
        self.engine.read_workflow_result = None
        refused = self.dispatch()
        self.assertEqual((refused['status'], refused['error']['path']), ('rejected', 'workflow_result_api'))
        del self.engine.read_workflow_result
        self.engine.configured = {'bound': False}
        self.assertIn(self.dispatch()['status'], ('rejected', 'blocked'))
        self.assertEqual(self.engine.calls['start'], 0)
