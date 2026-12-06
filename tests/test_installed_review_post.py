"""Public original review-post boundaries; engine reports alone are scripted."""
import copy
from pathlib import Path
import shutil
from unittest.mock import patch

import test_installed_review as fixtures
import test_installed_workflows as public_fixture
from cf_workflows import admission, derived_package, installed_dispatch, installed_recovery, installed_review_post, recovery


class Engine(fixtures.Engine):
    def package_identity(self, *, root):
        # The original scripted package fixture has no review-post specialization.
        from test_installed_decisions import Engine as Original
        value = Original.package_identity(self, root=root)
        return {**value, 'skill': installed_review_post.ENTRY, 'workflow': installed_review_post.WORKFLOW}

    def inspect_workflow_pure_v1(self, *, workflow):
        from test_installed_decisions import Engine as Original
        value = Original.inspect_workflow_pure_v1(self, workflow=workflow)
        for item in value['boundaries']:
            item['coordinate'] = installed_review_post.WORKFLOW + '/review/prepare'
        value['identity'] = admission.digest({key: content for key, content in value.items() if key != 'identity'})
        return value


class ReviewPostFixture(fixtures.ReviewFixture):
    def setUp(self):
        super().setUp()
        self.entry = installed_review_post.ENTRY
        self.context['skill'] = self.context['scope']['skill'] = self.entry
        self.context['scope']['request_id'] = 'original-review-post'
        self.engine = Engine(self)
        self.context['scope']['original_digest'] = self.engine.package_identity(root=self.install)['digest']
        self.request['authorizations'] = {'post_findings': {
            'request_id': 'original-findings', 'instruction': 'Post verified findings.', 'source': 'chat:1'}}
        self.context['request']['inputs']['configuration'] = self.configuration([
            self.scope('mine', 'personal', 'me', permissions={'post_findings': True})])

    def dispatch(self):
        original = installed_review_post.ReviewPostTransport.__init__
        def initialize(port, *args, **kwargs):
            kwargs['retained_root'] = self.retained
            original(port, *args, **kwargs)
        with patch.object(installed_review_post.ReviewPostTransport, '__init__', initialize):
            return installed_dispatch.dispatch(self.context, self.engine)


class PublicReviewPost(ReviewPostFixture):
    def test_original_authorized_findings_preset_and_options_complete_once(self):
        self.context['request']['inputs']['entry_inputs'] = {'options': {
            'include_summary': True, 'blocking_event': 'COMMENT'}}
        result = self.dispatch()
        self.assertEqual(result['status'], 'complete', result)
        [workflow] = self.engine.started
        inputs = workflow['intent']['inputs']
        self.assertEqual(inputs['tasks'], ['read-feedback', {'stage': 'reviews'}])
        self.assertEqual(inputs['reviewers'], [['review', 'simplify']])
        self.assertEqual(inputs['settings'], {'include_summary': True, 'request_changes': False})
        self.assertEqual({key for key, value in inputs['permissions'].items() if value}, {'post_findings'})
        self.assertEqual(self.dispatch(), result)
        self.assertEqual(self.engine.calls['start'], 1)

    def test_missing_authorization_and_foreign_actions_or_custom_presets_refuse(self):
        original = copy.deepcopy(self.context['request']['inputs'])
        for mutation in ('missing', 'foreign', 'custom', 'option'):
            self.context['request']['inputs'] = copy.deepcopy(original)
            inputs = self.context['request']['inputs']
            if mutation == 'missing':
                inputs['request']['authorizations'] = {}
            elif mutation == 'foreign':
                inputs['request']['authorizations'] = {'merge': {
                    'request_id': 'foreign', 'instruction': 'Merge it.', 'source': 'chat:2'}}
            elif mutation == 'custom':
                inputs['invocation'] = {'options': {'tasks': ['fix']}}
            else:
                inputs['entry_inputs'] = {'options': {'nonblocking_event': 'APPROVE'}}
            with self.subTest(mutation=mutation):
                self.assertEqual(self.dispatch()['status'], 'rejected')
        self.assertEqual(self.engine.calls['start'], 0)

    def test_lost_ack_and_restored_original_never_reprepare_or_resend(self):
        self.engine.raise_start = True
        self.assertTrue(self.default_dispatch()['uncertain'])
        original = copy.deepcopy(self.engine.started[0])
        backup = self.base / 'review-post backup'
        recovery.backup(self.state, backup, install=self.install)
        shutil.rmtree(self.state)
        recovery.restore(backup, self.state, install=self.install)
        self.engine.found = False
        with patch.object(self.engine, 'inspect_workflow_pure_v1', side_effect=AssertionError('fresh admission')):
            self.assertTrue(self.default_dispatch()['uncertain'])
            self.engine.found = True
            self.assertEqual(self.default_dispatch()['status'], 'complete')
        self.assertEqual(self.engine.started, [original])

    def test_restored_foreign_authority_settings_and_application_results_refuse(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        path = self.retained / 'workflows' / (installed_recovery.request_key(self.context['scope']) + '.json')
        original = derived_package.read(path)
        for mutation in ('permission', 'preset', 'setting'):
            saved = copy.deepcopy(original)
            inputs = saved['workflow']['intent']['inputs']
            if mutation == 'permission':
                inputs['permissions']['merge'] = True
            elif mutation == 'preset':
                inputs['reviewers'] = ['review']
            else:
                inputs['settings']['include_summary'] = 1
            derived_package.write(path, saved)
            with self.subTest(mutation=mutation):
                self.assertEqual(self.dispatch()['status'], 'rejected')
        derived_package.write(path, original)
        self.engine.outputs['complete'] = 1
        self.assertEqual(self.dispatch()['status'], 'rejected')
        self.assertEqual(self.engine.calls['start'], 1)

    def test_both_generated_hosts_keep_authorized_original_review_post(self):
        for host in ('codex', 'claude'):
            with self.subTest(host=host):
                public_fixture.FeedbackRead.generated_host(self, host)
                self.engine = Engine(self)
                first = self.dispatch()
                self.assertEqual(first['status'], 'complete', first)
                self.assertEqual(self.dispatch(), first)
                [workflow] = self.engine.started
                self.assertEqual(workflow['intent']['scope']['skill'], installed_review_post.ENTRY)
                self.assertEqual(self.engine.calls['start'], 1)
