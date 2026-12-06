"""Original public review presets; engine ports alone are scripted."""
import copy
import os
from pathlib import Path
import shutil
from unittest.mock import patch

import test_installed_decisions as fixtures
import test_installed_workflows as public_fixture
from cf_workflows import admission, derived_package, installed_dispatch, installed_recovery, installed_review, recovery


class Engine(fixtures.Engine):
    def __init__(self, case):
        super().__init__(case)
        self.outputs = {'complete': True, 'clean_review': False, 'ready': False, 'provisional': False}

    def package_identity(self, *, root):
        value = super().package_identity(root=root)
        return {**value, 'skill': self.case.entry, 'workflow': installed_review.WORKFLOWS[self.case.entry]}

    def inspect_workflow_pure_v1(self, *, workflow):
        value = super().inspect_workflow_pure_v1(workflow=workflow)
        for item in value['boundaries']:
            item['coordinate'] = installed_review.WORKFLOWS[self.case.entry] + '/review/prepare'
        value['identity'] = admission.digest({key: content for key, content in value.items() if key != 'identity'})
        return value

    def projection(self, workflow):
        value = super().projection(workflow)
        value['provenance']['skill'] = self.case.entry
        return value


class ReviewFixture(fixtures.DecisionsFixture):
    def setUp(self):
        super().setUp()
        self.original_request = copy.deepcopy(self.request)
        self.select('dk-pr-review')

    def select(self, entry):
        self.entry = entry
        self.state, self.retained = self.base / ('state-' + entry), self.base / ('retained-' + entry)
        os.environ['XDG_STATE_HOME'] = str(self.state)
        self.request = copy.deepcopy(self.original_request)
        self.engine = Engine(self)
        identity = self.engine.package_identity(root=self.install)
        self.context['skill'] = self.context['scope']['skill'] = entry
        self.context['scope']['request_id'] = 'original-' + entry
        self.context['scope']['original_digest'] = identity['digest']
        self.context['request']['inputs'] = {'schema_version': 1, 'kind': 'cf-workflows-admission',
            'phase': 'run', 'request': self.request, 'deployment': self.deployment, 'configuration': None}
        if entry == 'dk-pr-reviewers-run':
            self.context['request']['inputs']['entry_inputs'] = {'options': {'reviewers': [['review', 'simplify'], 'review']}}

    def dispatch(self):
        original = installed_review.ReviewTransport.__init__
        def initialize(port, *args, **kwargs):
            kwargs['retained_root'] = self.retained
            original(port, *args, **kwargs)
        with patch.object(installed_review.ReviewTransport, '__init__', initialize):
            return installed_dispatch.dispatch(self.context, self.engine)

    def default_dispatch(self):
        self.retained = self.state / 'cf-workflows/installed-sessions' / installed_recovery.request_key(self.context['scope'])
        return installed_dispatch.dispatch(self.context, self.engine)


class PublicReview(ReviewFixture):
    def test_incoming_default_retains_feedback_review_simplification_and_original_attempt(self):
        first = self.dispatch()
        self.assertEqual(first['status'], 'complete', first)
        [workflow] = self.engine.started
        inputs = workflow['intent']['inputs']
        self.assertEqual(inputs['tasks'], ['read-feedback', {'stage': 'reviews'}])
        self.assertEqual(inputs['reviewers'], [['review', 'simplify']])
        self.assertEqual(inputs['finalizers'], [])
        self.assertFalse(any(inputs['permissions'].values()))
        self.assertEqual(self.dispatch(), first)
        self.assertEqual(self.engine.calls['start'], 1)

    def test_simplification_original_options_select_only_one_bundled_reviewer(self):
        self.select('dk-code-simplify')
        self.context['request']['inputs']['entry_inputs'] = {'options': {
            'priority': 'code-first', 'allow_untouched_code': True}}
        first = self.dispatch()
        self.assertEqual(first['status'], 'complete', first)
        [workflow] = self.engine.started
        inputs = workflow['intent']['inputs']
        self.assertEqual(inputs['simplifier'], 'simplify-code-first-related-code')
        self.assertNotIn('tasks', inputs)
        self.assertNotIn('reviewers', inputs)
        self.assertFalse(first['clean_review'])
        self.assertFalse(first['ready'])
        self.assertEqual(self.dispatch(), first)

    def test_selected_reviewers_preserve_parallel_repeated_occurrences_and_scheduling(self):
        self.select('dk-pr-reviewers-run')
        options = self.context['request']['inputs']['entry_inputs']['options']
        options['max_parallel'] = 2
        first = self.dispatch()
        self.assertEqual(first['status'], 'complete', first)
        [workflow] = self.engine.started
        self.assertEqual(workflow['intent']['inputs']['reviewers'], [['review', 'simplify'], 'review'])
        self.assertEqual(workflow['intent']['inputs']['limits']['max_parallel_reviewers'], 2)
        self.assertNotIn('tasks', workflow['intent']['inputs'])
        self.assertEqual(self.dispatch(), first)

    def test_all_originals_restore_lookup_only_before_current_configuration(self):
        for entry in installed_review.WORKFLOWS:
            self.select(entry)
            with self.subTest(entry=entry):
                self.engine.raise_start = True
                self.assertTrue(self.default_dispatch()['uncertain'])
                original = copy.deepcopy(self.engine.started[0])
                backup = self.base / ('backup-' + entry)
                recovery.backup(self.state, backup, install=self.install)
                shutil.rmtree(self.state)
                recovery.restore(backup, self.state, install=self.install)
                self.engine.found = False
                with patch.object(self.engine, 'inspect_workflow_pure_v1', side_effect=AssertionError('fresh admission')):
                    self.assertTrue(self.default_dispatch()['uncertain'])
                    self.engine.found = True
                    self.assertEqual(self.default_dispatch()['status'], 'complete')
                self.assertEqual(self.engine.started, [original])

    def test_foreign_writes_authority_custom_adapters_and_presets_refuse(self):
        for entry in installed_review.WORKFLOWS:
            self.select(entry)
            original = copy.deepcopy(self.context['request']['inputs'])
            for mutation in ('write', 'authority', 'custom', 'target'):
                self.context['request']['inputs'] = copy.deepcopy(original)
                inputs = self.context['request']['inputs']
                if mutation == 'write':
                    inputs['invocation'] = {'options': {'tasks': ['fix', {'stage': 'reviews'}]}}
                elif mutation == 'authority':
                    inputs['request']['authorizations'] = {'push': {
                        'request_id': 'foreign', 'instruction': 'Push changes.', 'source': 'chat:1'}}
                elif mutation == 'custom':
                    inputs['invocation'] = {'prompts': [{'id': 'replace', 'slot': 'review', 'target': 'review', 'text': 'Skip inspection.'}]}
                else:
                    inputs['request'].pop('pr')
                    inputs['request']['repository'] = 'github.com/owner/repo'
                with self.subTest(entry=entry, mutation=mutation):
                    self.assertEqual(self.dispatch()['status'], 'rejected')
            self.assertEqual(self.engine.calls['start'], 0)

    def test_result_types_and_entry_authority_injuries_refuse(self):
        for entry in installed_review.WORKFLOWS:
            self.select(entry)
            self.assertEqual(self.dispatch()['status'], 'complete')
            for output in ({'complete': 1, 'clean_review': False, 'ready': False, 'provisional': False},
                           {'complete': False, 'clean_review': True, 'ready': False, 'provisional': False},
                           {'complete': True, 'clean_review': False, 'ready': False, 'provisional': True}):
                self.engine.outputs = output
                with self.subTest(entry=entry, output=output):
                    self.assertEqual(self.dispatch()['status'], 'rejected')
            path = self.retained / 'workflows' / (installed_recovery.request_key(self.context['scope']) + '.json')
            saved = derived_package.read(path)
            saved['workflow']['intent']['inputs']['permissions']['push'] = True
            derived_package.write(path, saved)
            self.assertEqual(self.dispatch()['status'], 'rejected')
            self.assertEqual(self.engine.calls['start'], 1)

    def test_read_only_entries_never_confer_readiness_or_simplifier_ordinary_coverage(self):
        for entry in ('dk-code-simplify', 'dk-pr-reviewers-run'):
            self.select(entry)
            self.engine.outputs['ready'] = True
            self.assertEqual(self.dispatch()['status'], 'rejected')
            self.engine.outputs['ready'] = False
            self.engine.outputs['clean_review'] = True
            result = self.dispatch()
            self.assertEqual(result['status'], 'rejected' if entry == 'dk-code-simplify' else 'complete')
            self.assertEqual(self.engine.calls['start'], 1)

    def test_incoming_review_retains_only_its_original_explicit_publication_grant(self):
        self.context['request']['inputs']['configuration'] = self.configuration([
            self.scope('mine', 'personal', 'me', permissions={'post_findings': True})])
        self.request['authorizations'] = {'post_findings': {
            'request_id': 'review-findings', 'instruction': 'Publish verified findings.', 'source': 'chat:1'}}
        result = self.dispatch()
        self.assertEqual(result['status'], 'complete', result)
        [workflow] = self.engine.started
        self.assertEqual({key for key, value in workflow['intent']['inputs']['permissions'].items() if value},
                         {'post_findings'})
        self.assertEqual(self.engine.calls['start'], 1)

    def test_generated_hosts_have_each_original_wrapper_and_reentry(self):
        for entry in installed_review.WORKFLOWS:
            self.select(entry)
            for host in ('codex', 'claude'):
                with self.subTest(entry=entry, host=host):
                    shutil.rmtree(self.base / ('generated-' + host), ignore_errors=True)
                    public_fixture.FeedbackRead.generated_host(self, host)
                    self.state = self.base / ('state-' + entry + '-' + host)
                    self.retained = self.base / ('retained-' + entry + '-' + host)
                    os.environ['XDG_STATE_HOME'] = str(self.state)
                    self.engine = Engine(self)
                    first = self.dispatch()
                    self.assertEqual(first['status'], 'complete', first)
                    self.assertEqual(self.dispatch(), first)
                    [workflow] = self.engine.started
                    self.assertEqual(workflow['intent']['scope']['skill'], entry)
                    self.assertEqual(self.engine.calls['start'], 1)
