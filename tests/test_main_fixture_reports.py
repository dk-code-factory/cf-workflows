"""Fast validation of synthetic full-main reports through actual helper acceptance."""
from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dk_pr_fix  # noqa: F401 (installed helper imports, as in the ported helper tests)
from prfix import app
from prfix.core import read_artifact
from prfix.prepare import prepare
import test_dk_pr_fix_continuation as continuation

from cf_workflows import admission
from tests.fixtures.main_workflow.reports import report
from tests.fixtures.main_workflow.github import GitHub, MERGE_REQUIREMENTS_QUERY
from tests import test_installed_main_engine as main_harness


class NativeReports(unittest.TestCase):
    setUp = continuation.Continuation.setUp
    ledger = continuation.Continuation.ledger
    handle = continuation.Continuation.handle
    plan_ref = continuation.Continuation.plan_ref

    def test_full_default_reports_finish_and_invalidate_only_on_real_findings(self):
        evidence = self.transport.evidence
        evidence['metadata'].update(mergeable=True, mergeable_state='clean')
        self.transport = GitHub({'pr': continuation.PR_URL, 'head': evidence['metadata']['head']['sha'],
                                 'evidence': evidence})
        request = {'pr': continuation.PR_URL, 'instructions': 'Inspect the full default fixture plan.',
                   'logical_run': 'full-default-report-contract', 'authorizations': {}}
        controls = {**{key: value for key, value in admission.DEFAULTS.items()
                      if key not in ('requirements', 'prohibitions')}, 'adapters': admission.BUNDLED_ADAPTERS,
                    'mode': 'fix', 'resources': []}
        prepared = prepare(self.root, request, controls, 'fixture-execution', self.transport, self.definitions)
        plan = read_artifact(self.root, prepared['plan'])
        ledger = self.ledger(plan)
        tasks = [task for task in plan['tasks'] if task['id'] != 'ci_repair']
        self.assertEqual(len(tasks), 11)
        address = next(task for task in tasks if task['skill'] == 'address-feedback')
        original_address = None
        for number, task in enumerate(tasks, 1):
            with self.subTest(skill=task['skill'], kind=task['kind']):
                claim = app.prepare_claim(self.root, self.transport, ledger, plan, {'task': task['id']})
                self.assertTrue(claim['invoke'])
                value = report(claim['task_input'], self.root)
                accepted = app.accept(self.root, self.transport, ledger, plan, {'claim': claim['claim'],
                    'agent': 'agent_' + format(number, '032x'), 'report': value, 'round': 0})
                self.assertTrue(accepted['complete'], accepted)
                if task == address:
                    original_address = app._current(ledger, app._snapshot(self.root, self.transport, plan), address)
                if task['id'] == 'finding_verification':
                    current = app._current(ledger, app._snapshot(self.root, self.transport, plan), address)
                    self.assertEqual(current['id'], original_address['id'])
        self.assertEqual(ledger.db.execute('SELECT count(*) FROM report_rejections').fetchone()[0], 0)
        settled = self.handle('responses_settle', plan, {}, 'fixture-responses')
        self.assertTrue(settled['settled'], settled)
        self.handle('ci', plan, {}, 'fixture-ci')
        covered = self.handle('coverage', plan, {}, 'fixture-coverage')
        self.assertTrue(covered['complete'], covered)
        complete = self.handle('completion', plan, {}, 'fixture-completion')
        self.assertTrue(complete['complete'], complete)
        self.assertTrue(complete['ready'], complete)
        # A later actual finding must still invalidate the earlier fix and
        # verifier; only the empty verification above is semantically inert.
        later = {**next(task for task in tasks if task['kind'] == 'review'), 'id': 'later-review'}
        plan['tasks'].append(later)
        claim = app.prepare_claim(self.root, self.transport, ledger, plan, {'task': later['id']})
        value = report(claim['task_input'], self.root)
        value['findings'] = [{'id': 'later-defect', 'text': 'A later source defect.', 'sources': ['source']}]
        app.accept(self.root, self.transport, ledger, plan, {'claim': claim['claim'],
            'agent': 'agent_' + 'f' * 32, 'report': value, 'round': 0})
        snapshot = app._snapshot(self.root, self.transport, plan)
        for task in [address] + [task for task in tasks if task['id'] in ('finding_verification', 'finding_fix')]:
            self.assertIsNone(app._current(ledger, snapshot, task), task['id'])


class ControllerConfiguration(unittest.TestCase):
    workspace = main_harness.InstalledMainEngine.workspace

    def test_generated_workspace_retains_declared_controller_timeout(self):
        with tempfile.TemporaryDirectory(prefix='cf main controller config ') as directory:
            self.base = Path(directory)
            self.environment = {**os.environ, 'XDG_STATE_HOME': str(self.base / 'state')}
            workspace, _ = self.workspace('codex', self.base / 'installed')
            configured = yaml.safe_load((workspace / 'agents.yml').read_text())
            self.assertEqual(configured['controller']['run-timeout'], '2h')


class GitHubBoundary(unittest.TestCase):
    def test_unconfigured_queries_variables_and_effects_reject(self):
        port = GitHub({'head': 'a' * 40, 'pr': continuation.PR_URL, 'evidence': {'metadata': {
            'base': {'repo': {'full_name': 'owner/repo'}}, 'number': 7}}})
        for method, path, body in [('POST', 'graphql', {'query': 'mutation{mergePullRequest}', 'variables': {}}),
                                   ('POST', 'graphql', {'query': 'query{viewer{login}}', 'variables': {}}),
                                   ('POST', 'graphql', {'query': MERGE_REQUIREMENTS_QUERY, 'variables': {
                                       'owner': 'owner', 'name': 'repo', 'number': 8, 'cursor': None}}),
                                   ('PUT', 'repos/owner/repo/pulls/7/merge', {})]:
            with self.subTest(method=method, path=path, body=body), self.assertRaises(AssertionError):
                port.request(method, path, body)
        with self.assertRaisesRegex(AssertionError, 'unconfigured GitHub effect'):
            port.publish()


class RootObservation(unittest.TestCase):
    observe_root = main_harness.InstalledMainEngine.observe_root

    def test_first_dispatch_may_already_be_complete_without_another_poll(self):
        value = {'status': 'engine_complete', 'run_id': 'c' * 32,
                 'engine_terminal': True, 'engine_status': 'succeeded'}
        self.dispatch = Mock(return_value=value)
        with patch('tests.test_installed_main_engine.time.monotonic', return_value=10), \
             patch('tests.test_installed_main_engine.time.sleep') as sleep:
            self.assertEqual(self.observe_root(Path('/install'), Path('/workspace'), 'original', 20), value)
        self.dispatch.assert_called_once_with(Path('/install'), Path('/workspace'), 'original', deadline=20)
        sleep.assert_not_called()

    def test_first_terminal_observation_after_deadline_still_fails(self):
        self.dispatch = Mock(return_value={'status': 'engine_complete', 'run_id': 'c' * 32,
            'engine_terminal': True, 'engine_status': 'succeeded'})
        with patch('tests.test_installed_main_engine.time.monotonic', return_value=21):
            with self.assertRaisesRegex(AssertionError, '3600 seconds'):
                self.observe_root(Path('/install'), Path('/workspace'), 'original', 20)
