"""CI diagnosis contracts, current evidence and rerun proposals with memory ports."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from tests import dk_pr_fix  # noqa: F401 (installed helpers only)
from prfix import app, ci_retry
from prfix.core import canonical, identity
from prfix.prepare import prepare

HEAD, BASE = 'a' * 40, 'b' * 40
PR = identity('https://github.com/owner/repo/pull/7')
AUTH = {'request_id': 'rerun', 'instruction': 'Retry unrelated failed CI.', 'source': 'chat:rerun'}
MIRROR = 'Temporary failure resolving archive.ubuntu.com'
NETWORK = ('2026-11-26T12:00:00.0000000Z ##[group]Run apt-get update\n'
           f'2026-11-26T12:00:01.0000000Z E: {MIRROR}\n'
           '2026-11-26T12:00:01.0000000Z ##[error]Process completed with exit code 100.\n')
RUNNER = ('2026-11-26T12:00:00.0000000Z The runner has received a shutdown signal.\n'
          '2026-11-26T12:00:01.0000000Z ##[error]The operation was canceled.\n')


def verdicts(handoff, overrides=None):
    overrides = overrides or {}
    runs = []
    for run in handoff['runs']:
        jobs = []
        for job in run['jobs']:
            excerpt = next((line for line in (MIRROR, 'The runner has received a shutdown signal.')
                            if job['logs'] and line in job['logs']), None)
            entry = {'job_id': job['job_id'], 'verdict': 'unrelated', 'retryable': True,
                     'reason': 'The failure happened before project code ran.',
                     'change_comparison': 'The PR changes only code.py; it changes no workflow, host or package source.',
                     'log_evidence': [excerpt] if excerpt else []}
            entry.update(overrides.get(job['job_id'], {}))
            jobs.append(entry)
        runs.append({'run_id': run['run_id'], 'attempt': run['attempt'], 'jobs': jobs})
    return {'capture': handoff['capture'], 'runs': runs}


def handoff_value():
    return {'head': HEAD, 'target': BASE, 'capture': 'capture-original', 'blocked': [], 'unsupported': [],
            'runs': [{'run_id': 31, 'attempt': 1, 'jobs': [{'job_id': 311, 'logs': NETWORK},
                                                        {'job_id': 312, 'logs': RUNNER}]},
                     {'run_id': 33, 'attempt': 1, 'jobs': [{'job_id': 331, 'logs': None}]}]}


def plan_value():
    return {'pr': PR, 'logical_run': 'ci-recovery', 'mode': 'fix', 'authorizations': {'rerun_ci': AUTH},
            'options': {'permissions': {'rerun_ci': True}}, 'tasks': [ci_retry.occurrence('c' * 64)]}


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('CI recovery rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)


class DiagnosisRules(IsolatedRules):
    def test_the_session_is_held_to_the_handed_off_evidence(self):
        handoff = handoff_value()
        good = verdicts(handoff, {331: {'verdict': 'ambiguous', 'retryable': False}})
        cases = {
            'verbatim': verdicts(handoff, {311: {'log_evidence': ['DNS was flaky']},
                                          331: {'verdict': 'ambiguous', 'retryable': False}}),
            'unavailable': verdicts(handoff, {331: {'log_evidence': []}}),
            'only an unrelated': verdicts(handoff, {311: {'verdict': 'caused_by_pr'},
                                                   331: {'verdict': 'ambiguous', 'retryable': False}}),
            'needs its own log excerpts': verdicts(handoff, {311: {'log_evidence': []},
                                                            331: {'verdict': 'ambiguous', 'retryable': False}}),
            'omits a failed job': {**good, 'runs': [{**good['runs'][0], 'jobs': good['runs'][0]['jobs'][:1]}, good['runs'][1]]},
            'omits a handed-off failed run': {**good, 'runs': good['runs'][:1]},
            'not one handed-off failed attempt': {**good, 'runs': [*good['runs'], {**good['runs'][0], 'attempt': 2}]},
            'capture differs': {**good, 'capture': 'sha256:' + '0' * 64},
            'verdict is unrelated': verdicts(handoff, {311: {'verdict': 'flaky'},
                                                      331: {'verdict': 'ambiguous', 'retryable': False}}),
            'run_id and attempt': {**good, 'runs': [{**good['runs'][0], 'run_id': [31]}, good['runs'][1]]},
            'must be the handed-off integers': {**good, 'runs': [{**good['runs'][0], 'attempt': 1.0}, good['runs'][1]]},
            'job_id must be': {**good, 'runs': [{**good['runs'][0], 'jobs': [
                {**good['runs'][0]['jobs'][0], 'job_id': [311]}, *good['runs'][0]['jobs'][1:]]}, good['runs'][1]]}}
        for message, diagnosis in cases.items():
            with self.subTest(message=message), self.assertRaisesRegex(ci_retry.Blocked, message):
                ci_retry.check({'deliverables': {'diagnosis': diagnosis}}, {'ci_diagnosis': handoff})
        with self.assertRaisesRegex(ci_retry.Blocked, 'proposes no operations'):
            ci_retry.check({'deliverables': {'diagnosis': good}, 'operations': [{'kind': 'ci_rerun'}]}, {'ci_diagnosis': handoff})
        self.assertEqual(ci_retry.check({'deliverables': {'diagnosis': good}}, {'ci_diagnosis': handoff}), good)

    def test_a_successful_observation_needs_no_diagnosis(self):
        ledger = Mock(); provider = Mock(spec=['request', 'failure_logs'])
        for row in (None, {'head': HEAD, 'status': 'success'}, {'head': BASE, 'status': 'failed'}):
            with self.subTest(row=row), self.assertRaisesRegex(ci_retry.Blocked, 'current exact-head failed observation'):
                ledger.db.execute.return_value.fetchone.return_value = row
                ci_retry.context(Path('/unit/repository'), provider, ledger, plan_value(), {'head': HEAD})
        self.assertEqual(provider.mock_calls, [])

    def test_undiagnosable_attempts_and_inventory_bounds_are_explicit(self):
        provider = Mock(spec=['request', 'failure_logs']); ledger = Mock()
        status = {'id': 'status:7', 'name': 'external/ci', 'status': 'completed', 'conclusion': 'failure',
                  'run_id': '', 'attempt': 0}
        checks = [status]
        def observe():
            ledger.db.execute.return_value.fetchone.return_value = {
                'head': HEAD, 'status': 'failed', 'result': canonical({'checks': checks}).decode()}
            return ci_retry.context(Path('/unit/repository'), provider, ledger, plan_value(), {'head': HEAD, 'target': BASE})
        with self.assertRaisesRegex(ci_retry.Undiagnosable, 'not an Actions job'):
            observe()
        provider.request.assert_not_called()
        checks = [{**status, 'run_id': str(ident), 'attempt': 1} for ident in range(ci_retry.MAX_RUNS + 1)]
        # Include only positive Actions IDs: MAX_RUNS + 1 distinct attempts.
        checks = [{**check, 'run_id': str(index + 1)} for index, check in enumerate(checks)]
        with self.assertRaisesRegex(ci_retry.Undiagnosable, 'too many failed workflow runs'):
            observe()
        provider.request.assert_not_called()
        checks = [{**status, 'run_id': '31', 'attempt': 1}]
        provider.request.return_value = {'id': 31, 'head_sha': HEAD, 'run_attempt': 2,
                                        'status': 'completed', 'conclusion': 'failure'}
        with self.assertRaisesRegex(ci_retry.Undiagnosable, 'no longer this failed exact attempt'):
            observe()
        provider.failure_logs.assert_not_called()
        run = {'id': 31, 'head_sha': HEAD, 'run_attempt': 1, 'status': 'completed', 'conclusion': 'failure'}
        job = {'id': 311, 'run_id': 31, 'run_attempt': 1, 'head_sha': HEAD,
               'status': 'completed', 'conclusion': 'failure', 'name': 'Test'}
        provider.request.side_effect = [run, {'total_count': 1, 'jobs': [job]}]
        provider.failure_logs.return_value = NETWORK
        self.assertEqual(observe()['runs'][0]['jobs'][0]['logs'], NETWORK.rstrip('\n'))


class ProposalRules(IsolatedRules):
    def proposals(self, *, plan=None, limit=3, handoff=None, diagnosis=None):
        plan = copy.deepcopy(plan if plan is not None else plan_value())
        plan['options'].setdefault('limits', {})['ci_reruns_per_head'] = limit
        handoff = handoff or handoff_value()
        diagnosis = diagnosis or verdicts(handoff, {331: {'verdict': 'ambiguous', 'retryable': False}})
        ledger = Mock(); ledger.granted.return_value = 0
        def rows(sql, args):
            if 'accepted_reports' in sql:
                return Mock(fetchone=lambda: {'report': json.dumps({'deliverables': {'diagnosis': diagnosis}})})
            if 'limit_value' in sql:
                return Mock(fetchone=lambda: None)
            if 'reservations' in sql:
                return []
            raise AssertionError('unexpected SQL port: ' + sql)
        ledger.db.execute.side_effect = rows
        with patch.object(app, '_current', return_value={'report': 'report:diagnosis', 'assignment': 'assignment:ci'}), \
                patch.object(ci_retry, 'read_artifact', return_value={'ci_diagnosis': handoff}):
            return ci_retry.proposals(Path('/unit/repository'), None, ledger, plan, {'head': HEAD, 'target': BASE})

    def test_an_invalid_rerun_allowance_is_listed_as_a_blocker(self):
        self.assertTrue(self.proposals()['rerun'])
        for value in (True, -1, 4, '3'):
            with self.subTest(value=value):
                listing = self.proposals(limit=value)
                self.assertEqual((listing['items'], listing['rerun'], listing['blockers']),
                                 ([], False, ['invalid retained per-head CI rerun allowance']))

    def test_proposals_require_their_own_grant_permission_and_fixed_diagnosis(self):
        for authorizations, permissions, reason in (({}, {'rerun_ci': True}, 'own explicit rerun_ci'),
             ({'rerun_ci': AUTH}, {}, 'permission forbids'), ({'push': AUTH}, {'rerun_ci': True}, 'own explicit rerun_ci')):
            plan = plan_value(); plan['authorizations'] = authorizations; plan['options']['permissions'] = permissions
            with self.subTest(authorizations=authorizations):
                self.assertIn(reason, self.proposals(plan=plan)['blockers'][0])
        plan = plan_value(); plan['tasks'] = []
        self.assertEqual(self.proposals(plan=plan)['blockers'], ['the plan has no CI failure diagnosis'])
        with self.assertRaisesRegex(ValueError, 'incoming review never reruns CI'):
            ci_retry.listing(None, None, None, {'mode': 'review'}, {}, None)

    def test_only_runs_whose_every_failed_job_is_unrelated_and_retryable_are_proposed(self):
        listing = self.proposals()
        self.assertEqual([item['payload']['run_id'] for item in listing['items']], [31])
        self.assertEqual(listing['blockers'], ['workflow run 33 attempt 1: an ambiguous or non-retryable failure stays failed'])
        self.assertEqual(listing['items'][0]['sources'], ['report:diagnosis'])
        handoff = handoff_value()
        diagnosis = verdicts(handoff, {312: {'verdict': 'caused_by_pr', 'retryable': False},
                                      331: {'verdict': 'ambiguous', 'retryable': False}})
        listing = self.proposals(diagnosis=diagnosis)
        self.assertEqual(listing['items'], [])
        self.assertIn('a PR-caused failure needs repair', listing['blockers'][0])


class AuthorityRules(IsolatedRules):
    def test_only_fix_plans_with_both_grant_and_permission_compile_a_diagnosis(self):
        for grants, permissions, expected in (({'rerun_ci': AUTH}, {'rerun_ci': True}, True),
                ({}, {'rerun_ci': True}, False), ({'rerun_ci': AUTH}, {}, False),
                ({'push': AUTH}, {'rerun_ci': True, 'push_commits': True}, False)):
            with self.subTest(grants=grants, permissions=permissions):
                with patch.object(Path, 'resolve', lambda path, **kwargs: path), \
                        patch('prfix.prepare.state_directory'), patch('prfix.prepare.Ledger'), \
                        patch('prfix.prepare._helper_manifest', return_value={}), \
                        patch('prfix.capture.capture', return_value={'head': HEAD}), \
                        patch('prfix.capture.resource_digests', return_value={}), \
                        patch('prfix.prepare.artifact', side_effect=lambda root, plan: plan):
                    result = prepare(Path('/unit/repository'), {'pr': PR['url'], 'instructions': 'Observe CI.',
                        'authorizations': grants}, {'mode': 'fix', 'tasks': [{'stage': 'ci'}], 'finalizers': [],
                        'reviewers': [], 'permissions': permissions,
                        'limits': {'review_cycles': 1, 'ci_repairs_per_cycle': 0}},
                        'execution', Mock(), {role: b'literal role' for role in ('leaf', 'reviewer', 'fixer', 'verifier', 'audience')})
                self.assertEqual(result['recovery_authorized'], expected)
                self.assertEqual(any(task['id'] == ci_retry.TASK for task in result['plan']['tasks']), expected)
                self.assertEqual(result['stages'][0].get('recovery', False), expected)
