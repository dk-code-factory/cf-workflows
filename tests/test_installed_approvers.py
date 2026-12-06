"""Original public approver selection; engine selection ports are scripted."""
from collections import Counter
import copy
import os
from pathlib import Path
import shutil
from unittest.mock import patch

import test_installed_decisions as fixtures
import test_installed_workflows as public_fixture
from cf_workflows import admission, derived_package, installed_approvers, installed_dispatch, installed_recovery, recovery

HEAD = 'a' * 40


class Engine(fixtures.Engine):
    def __init__(self, case):
        super().__init__(case)
        self.outputs = {'complete': True, 'selection': {'status': 'complete', 'complete': True,
            'pr': case.request['pr'].lower(), 'head': HEAD, 'authority': 'none', 'requested': False,
            'source': 'override', 'reviewers': ['OriginalUser'], 'team_reviewers': ['original-team'],
            'reasons': [], 'evidence': {}, 'blockers': [], 'evidence_refs': []}}

    def package_identity(self, *, root):
        value = super().package_identity(root=root)
        return {**value, 'skill': installed_approvers.ENTRY, 'workflow': installed_approvers.WORKFLOW}

    def inspect_workflow_pure_v1(self, *, workflow):
        value = super().inspect_workflow_pure_v1(workflow=workflow)
        for item in value['boundaries']:
            item['coordinate'] = installed_approvers.WORKFLOW + '/selection/collect'
        value['identity'] = admission.digest({key: content for key, content in value.items() if key != 'identity'})
        return value

    def projection(self, workflow):
        value = super().projection(workflow)
        value['provenance']['skill'] = installed_approvers.ENTRY
        return value


class ApproversFixture(fixtures.DecisionsFixture):
    def setUp(self):
        super().setUp()
        self.engine = Engine(self)
        self.context['skill'] = self.context['scope']['skill'] = installed_approvers.ENTRY
        self.context['scope']['original_digest'] = self.engine.package_identity(root=self.install)['digest']
        self.context['request']['inputs']['entry_inputs'] = {'head': HEAD, 'override': {
            'reviewers': ['OriginalUser'], 'team_reviewers': ['original-team']}}

    def dispatch(self):
        original = installed_approvers.ApproversTransport.__init__
        def initialize(port, *args, **kwargs):
            kwargs['retained_root'] = self.retained
            original(port, *args, **kwargs)
        with patch.object(installed_approvers.ApproversTransport, '__init__', initialize):
            return installed_dispatch.dispatch(self.context, self.engine)


class PublicApprovers(ApproversFixture):
    def test_original_exact_override_and_head_are_the_only_workflow_inputs(self):
        result = self.dispatch()
        self.assertEqual(result['status'], 'complete', result)
        [workflow] = self.engine.started
        inputs = workflow['intent']['inputs']
        self.assertEqual(set(inputs), {'request', 'head', 'override', 'turns'})
        self.assertEqual(inputs['head'], HEAD)
        self.assertEqual(inputs['override'], self.context['request']['inputs']['entry_inputs']['override'])
        self.assertFalse(result['selection']['requested'])
        self.assertEqual(result['selection']['authority'], 'none')
        [path] = list(self.state.rglob(Path(inputs['request']).name))
        document = admission.load_json(path.read_bytes())
        self.assertEqual(set(document), {'pr', 'instructions', 'logical_run'})
        self.assertEqual(document['pr'], self.request['pr'].lower())
        self.assertEqual(self.dispatch(), result)
        self.assertEqual(self.engine.calls['start'], 1)

    def test_explicit_empty_override_stays_empty_and_discovery_is_distinct(self):
        self.context['request']['inputs']['entry_inputs']['override'] = {'reviewers': [], 'team_reviewers': []}
        self.engine.outputs['selection'].update(reviewers=[], team_reviewers=[])
        self.assertEqual(self.dispatch()['status'], 'complete')
        [workflow] = self.engine.started
        self.assertEqual(workflow['intent']['inputs']['override'], {'reviewers': [], 'team_reviewers': []})

    def test_discovery_does_not_fabricate_an_override_or_request_reviews(self):
        self.context['request']['inputs']['entry_inputs'].pop('override')
        self.engine.outputs['selection'].update(source='automatic', evidence={'digest': 'b' * 64})
        result = self.dispatch()
        self.assertEqual(result['status'], 'complete', result)
        [workflow] = self.engine.started
        self.assertEqual(workflow['intent']['inputs']['override'], {})
        self.assertFalse(result['selection']['requested'])

    def test_default_missing_head_foreign_options_controls_or_authority_refuse(self):
        original = copy.deepcopy(self.context['request']['inputs'])
        for mutation in ('head', 'override', 'controls', 'options', 'authorization'):
            self.context['request']['inputs'] = copy.deepcopy(original)
            inputs = self.context['request']['inputs']
            if mutation == 'head':
                inputs['entry_inputs'].pop('head')
            elif mutation == 'override':
                inputs['entry_inputs']['override'] = {'reviewers': ['@not-a-login'], 'team_reviewers': []}
            elif mutation in ('controls', 'options'):
                inputs['entry_inputs'][mutation] = {'model': 'ignored'}
            else:
                inputs['request']['authorizations'] = {'request_review': {
                    'request_id': 'foreign', 'instruction': 'Request reviews.', 'source': 'chat:2'}}
            with self.subTest(mutation=mutation):
                self.assertEqual(self.dispatch()['status'], 'rejected')
        self.assertEqual(self.engine.calls['start'], 0)

    def test_lost_start_and_restore_use_original_before_current_definition(self):
        self.engine.raise_start = True
        self.assertTrue(self.default_dispatch()['uncertain'])
        original = copy.deepcopy(self.engine.started[0])
        backup = self.base / 'approvers backup'
        recovery.backup(self.state, backup, install=self.install)
        shutil.rmtree(self.state)
        recovery.restore(backup, self.state, install=self.install)
        (self.install / 'workflows/agents/leaf.yaml').write_text('replacement definition\n')
        self.engine.found = False
        with patch.object(self.engine, 'inspect_workflow_pure_v1', side_effect=AssertionError('fresh admission')):
            self.assertTrue(self.default_dispatch()['uncertain'])
            self.engine.found = True
            self.assertEqual(self.default_dispatch()['status'], 'complete')
        self.assertEqual(self.engine.started, [original])

    def test_foreign_selection_identity_or_authority_never_becomes_result(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        original = copy.deepcopy(self.engine.outputs)
        for key, value in (('head', 'b' * 40), ('pr', 'https://github.com/foreign/repo/pull/8'),
                           ('requested', True), ('authority', 'request_review'),
                           ('reviewers', ['ReplacementUser']), ('complete', 1), ('source', 'automatic')):
            self.engine.outputs = copy.deepcopy(original)
            self.engine.outputs['selection'][key] = value
            with self.subTest(key=key):
                self.assertEqual(self.dispatch()['status'], 'rejected')
        self.assertEqual(self.engine.calls['start'], 1)

    def test_public_explicit_override_runs_actual_helper_procedure_without_identity_reads_or_native(self):
        import dk_pr_fix  # noqa: F401 (loads the installed helper entrypoint)
        import action
        for override in ({'reviewers': ['OriginalUser'], 'team_reviewers': ['original-team']},
                         {'reviewers': [], 'team_reviewers': []}):
            # Each explicit request is its own public original; no prior result
            # is reused to cover the second override.
            self.context['scope']['request_id'] = 'override-' + admission.digest(override)[:12]
            self.retained = self.base / self.context['scope']['request_id']
            self.context['request']['inputs']['entry_inputs']['override'] = override
            self.engine = Engine(self)
            self.engine.outputs['selection'].update(**override)
            result = self.dispatch()
            self.assertEqual(result['status'], 'complete', result)
            [workflow] = self.engine.started
            inputs = workflow['intent']['inputs']
            requests = list(self.state.rglob(Path(inputs['request']).name))
            namespace = next(path.parent.parent for path in requests
                             if 'plugin-state' in path.parts)
            reads = Counter()
            class NoGitHub:
                def __getattr__(self, name):
                    reads[name] += 1
                    raise AssertionError('explicit override may not read GitHub or start a native session')
            def run(operation, payload, phase='execute', checkpoint=None):
                envelope = {'protocol': 'action-v1', 'phase': phase,
                    'context': {'operation_key': operation + '-' + admission.digest(override),
                                'execution_fingerprint': 'original-override'},
                    'input': {'operation': operation, 'payload': payload}}
                if checkpoint is not None:
                    envelope['checkpoint'] = {'result': checkpoint}
                return action.handle('invoke', envelope, self.repo, NoGitHub())
            with patch.dict(os.environ, {'CF_WORKFLOWS_STATE': str(namespace)}):
                original = run('snapshot_request', {'request': inputs['request']})['result']['output']
                collected = run('approvers_collect', {'snapshot': original['snapshot'],
                    'head': inputs['head'], 'override': inputs['override']})['result']['output']
                self.assertIs(collected['session'], False)
                self.assertIsNone(collected['evidence'])
                payload = {'collected': collected, 'session': {'status': 'skipped', 'agent': None, 'output': None}}
                checked = run('approvers_check', payload)['result']
                self.assertEqual(checked['output'], result['selection'])
                self.assertEqual(run('approvers_check', payload, 'reconcile')['result'], checked)
                self.assertTrue(run('approvers_check', payload, 'validate_checkpoint', checked)['valid'])
            self.assertEqual(reads, Counter())
            self.assertEqual(self.dispatch(), result)
            self.assertEqual(self.engine.calls['start'], 1)

    def test_generated_hosts_use_original_read_only_approvers_wrapper(self):
        for host in ('codex', 'claude'):
            with self.subTest(host=host):
                public_fixture.FeedbackRead.generated_host(self, host)
                self.engine = Engine(self)
                first = self.dispatch()
                self.assertEqual(first['status'], 'complete', first)
                self.assertEqual(self.dispatch(), first)
                self.assertEqual(self.engine.calls['start'], 1)
