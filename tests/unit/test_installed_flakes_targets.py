"""Flake helper evidence capture, actual Registry paging and snapshot replay.

Target/selection/report-session policies are in test_installed_flake_target_rules.
"""
import dk_pr_fix as _policy_helpers
from prfix import flakes as ci_flakes_policy
from collections import Counter
from pathlib import Path
import unittest
from unittest.mock import patch

import test_ci_skills as ci_fixture
from test_ci_skills import EngineTransport, FlakeGitHub, Registry, WORKFLOW, ci_flakes, git_fixture

REPOSITORY = 'github.com/owner/repo'
SAVED = {'kind': 'saved', 'context': None, 'offset': 0, 'limit': 20}


class TargetFixture(unittest.TestCase):
    def setUp(self):
        ci_fixture.FlakeFixture.setUp(self)
        git_fixture.isolate(self)
        self.state = Path(self.state_dir)
        self.keys = Counter()

    def call(self, *args, **kwargs):
        return ci_fixture.InstalledFlakes.call(self, *args, **kwargs)

    def preflight(self, request=None, **kwargs):
        return ci_flakes.installed_preflight(
            request=request or {'repository': REPOSITORY, 'instructions': 'Scan exact repository.'},
            deployment=self.deployment, repository=self.repo,
            transport=EngineTransport(self.engine, sessions=()), home=self.repo.parent / 'home', **kwargs)

    def collect(self, request, **changes):
        reference = git_fixture.stage_request(self, request)
        snap = self.call('flakes_snapshot_request', {'request': reference})['result']['output']
        payload = {'snapshot': snap['snapshot'], 'options': {}, 'targets': [], **changes}
        result = self.call('flakes_collect', payload)['result']['output']
        return result, payload, reference

    def check(self, collected, session=None):
        return self.call('flakes_check', {'collected': collected,
            'session': session or {'status': 'skipped', 'agent': None, 'output': None}})['result']['output']


class RepositoryTargets(TargetFixture):
    def test_repository_scan_uses_actual_evidence_checks_and_legacy_pr_still_works(self):
        for target in ({'repository': REPOSITORY}, {'pr': ci_fixture.InstalledFlakes.PR}):
            with self.subTest(target=target):
                collected, _, _ = self.collect({**target, 'instructions': 'Scan.',
                                                'logical_run': 'same-entry'})
                self.assertTrue(collected['session'])
                result = self.check(collected, {'status': 'succeeded', 'agent': 'scripted-report-port',
                    'output': ci_fixture.InstalledFlakes.written()(collected['task_input'])})
                self.assertEqual((result['authority'], result['waives']), ('none', False))
                self.assertEqual({x['test']: x['status'] for x in result['tests']},
                                 {'TestFlaky': 'linked', 'TestBroken': 'candidate'})

    def test_quiet_repository_never_opens_a_ledger_or_report_session(self):
        self.github = FlakeGitHub()
        with patch('action.Ledger', side_effect=AssertionError('PR Ledger forbidden')):
            collected, _, _ = self.collect({'repository': REPOSITORY, 'instructions': 'Quiet.'})
            self.assertFalse(collected['session'])
            result = self.check(collected)
        self.assertEqual((result['status'], result['tests'], result['covered']), ('complete', [], True))


class SavedTargets(TargetFixture):
    def test_saved_missing_registry_is_empty_without_github_native_or_database_creation(self):
        self.github.broken.add('listing')
        with patch('action.Ledger', side_effect=AssertionError('PR Ledger forbidden')):
            collected, _, _ = self.collect({'repository': REPOSITORY, 'instructions': 'Saved.', 'flakes': SAVED})
            self.assertFalse(collected['session'])
            result = self.check(collected)
        self.assertEqual((result['saved'], result['verified'], result['waives'], result['authority']),
                         (True, False, False, 'none'))
        self.assertEqual((result['items'], result['total'], result['next_offset']), ([], 0, None))
        self.assertEqual(self.github.calls, Counter())
        self.assertFalse((self.state / 'registry').exists())

    def test_saved_real_registry_exact_context_and_pages_preserve_original_database(self):
        registry = Registry(self.repo)
        try:
            for number, test in enumerate(('TestFlaky', 'TestFlaky', 'TestOther'), 1):
                registry.record(REPOSITORY, 'original-ci-observe', [{
                    'head': 'a' * 40, 'workflow': WORKFLOW, 'job': 'Test', 'test': test,
                    'outcome': 'fail', 'run_id': number, 'job_id': 100 + number, 'attempt': 1,
                    'completed': '2026-12-01T00:00:00Z', 'lines': ['original diagnostic'],
                    'logs_sha256': 'b' * 64}])
            expected = ci_flakes_policy.saved(registry, REPOSITORY,
                context={'workflow': WORKFLOW, 'job': 'Test', 'test': 'TestFlaky'}, limit=1)
        finally:
            registry.close()
        database = self.state / 'registry/ci-tests.sqlite'
        before = database.read_bytes()
        selection = {**SAVED, 'context': {'workflow': WORKFLOW, 'job': 'Test', 'test': 'TestFlaky'}, 'limit': 1}
        collected, payload, _ = self.collect({'repository': REPOSITORY, 'instructions': 'Saved only.',
                                            'flakes': selection})
        result = self.check(collected)
        self.assertEqual(result, expected)
        self.assertEqual((result['total'], result['next_offset']), (2, 1))
        again = self.call('flakes_collect', payload, key='flakes_collect:1', phase='reconcile')['result']['output']
        self.assertEqual(again, collected)
        collected2, _, _ = self.collect({'repository': REPOSITORY, 'instructions': 'Next page.',
                                        'flakes': {**selection, 'offset': 1}})
        self.assertEqual(self.check(collected2)['items'][0]['run_id'], '2')
        self.assertEqual(database.read_bytes(), before)
        self.assertEqual(self.github.calls, Counter())


class TargetRefusals(TargetFixture):
    def test_generic_snapshot_and_prepare_request_validator_stay_pr_only(self):
        request = {'repository': REPOSITORY, 'instructions': 'Repository.'}
        reference = git_fixture.stage_request(self, request)
        with self.assertRaises(ValueError):
            self.call('snapshot_request', {'request': reference})
        with self.assertRaises(ValueError):
            self.call('flakes_snapshot_request', {'request': reference, 'validator': 'anything'})

    def test_saved_snapshot_replay_ignores_replaced_original_request(self):
        request = {'repository': REPOSITORY, 'instructions': 'Saved.', 'flakes': SAVED}
        collected, payload, reference = self.collect(request)
        (self.state / reference).write_text('{}')
        snap = self.call('flakes_snapshot_request', {'request': reference}, key='flakes_snapshot_request:1',
                         phase='reconcile')['result']['output']
        self.assertEqual(snap['snapshot'], payload['snapshot'])
        self.assertEqual(self.call('flakes_collect', payload, key='flakes_collect:1',
                                  phase='reconcile')['result']['output'], collected)
