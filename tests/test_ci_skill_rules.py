"""CI policy, evidence and report rules with in-memory remote/read ports."""
from collections import Counter
import copy
import hashlib
import json
from pathlib import Path
import re
import unittest
from unittest.mock import Mock, patch
from urllib.parse import unquote

from tests import dk_pr_fix  # noqa: F401 (only exposes the installed production helpers)
from prfix import capture, ci, ci_policy
from prfix.prepare import entry_preset
from prfix.registry import Registry
from cf_workflows import admission, ci_flakes, dk_ci, dk_pr_publish, entries

PR = capture.identity('https://github.com/owner/repo/pull/17')
HEAD = 'a' * 40
OTHER_PR = capture.identity('https://github.com/owner/repo/pull/18')
OTHER_HEAD = 'b' * 40
WORKFLOW = '.github/workflows/test.yml'
AUTHOR = 999
MAINTAINER = {'id': 5, 'login': 'maintainer'}
FLAKY = ['=== RUN   TestFlaky', '    client.go:17: intermittent gateway timeout', '--- FAIL: TestFlaky (0.10s)']
BROKEN = ['--- FAIL: TestBroken (0.20s)']


def grant(ident):
    return {'request_id': ident, 'instruction': 'Authorize the requested action.', 'source': 'user'}


def declaration(test='TestFlaky', signature='intermittent gateway timeout', job='Test', workflow=WORKFLOW):
    body = {'workflow': workflow, 'job': job, 'test': test, 'signature': signature, 'flaky': True}
    return 'Known flake.\n```dk-flaky\n' + json.dumps(body) + '\n```\n'



class CIGitHub:
    """Capture, CI, Actions runs, jobs, failed-step logs, issues and issue search; nothing else."""

    def __init__(self):
        self.head = HEAD
        self.calls = Counter()
        self.checks, self.runs, self.jobs, self.logs, self.issues = [], {}, {}, {}, {}
        self.attempts, self.full_logs = {}, {}
        self.unavailable = set()

    def _attempt(self, check_id, run_id, job_id, attempt, head, conclusion, completed):
        self.checks.append({'id': str(check_id), 'name': 'Test', 'status': 'completed', 'conclusion': conclusion,
                            'run_id': str(run_id), 'job_id': str(job_id), 'attempt': attempt})
        # GET actions/runs/{id} is the run's latest attempt; .../attempts/{n} is that exact attempt.
        self.runs[run_id] = self.attempts[(run_id, attempt)] = {
            'id': run_id, 'head_sha': head, 'run_attempt': attempt, 'path': WORKFLOW + '@refs/pull/17/merge',
            'created_at': '2026-11-26T12:00:00Z'}
        self.jobs[job_id] = {'id': job_id, 'head_sha': head, 'run_id': run_id, 'run_attempt': attempt, 'name': 'Test',
                             'status': 'completed', 'conclusion': conclusion, 'completed_at': completed,
                             'check_run_url': f'https://api.github.com/repos/owner/repo/check-runs/{check_id}',
                             'steps': [{'name': 'Tests', 'number': 2, 'status': 'completed', 'conclusion': conclusion}]}

    def failed(self, check_id, run_id, job_id, attempt=1, lines=None, head=None, completed='2026-11-26T12:05:00Z'):
        """A failed Actions check of the exact attempt with its run, job and failed-step logs."""
        self._attempt(check_id, run_id, job_id, attempt, head or self.head, 'failure', completed)
        lines = lines or ['=== RUN   TestFlaky', '    client.go:17: intermittent gateway timeout',
                          '--- FAIL: TestFlaky (0.10s)', 'FAIL', 'exit status 1']
        self.logs[(str(run_id), str(job_id), attempt)] = '\n'.join('Test\tTests\t' + line for line in lines)
        self.full_logs[(str(run_id), str(job_id), attempt)] = self.logs[(str(run_id), str(job_id), attempt)]

    def passed(self, check_id, run_id, job_id, attempt=2, lines=None, head=None, completed='2026-11-26T12:20:00Z'):
        """A successful Actions check of the exact attempt with its complete job logs."""
        self._attempt(check_id, run_id, job_id, attempt, head or self.head, 'success', completed)
        lines = lines or ['=== RUN   TestFlaky', '--- PASS: TestFlaky (0.08s)', 'PASS', 'ok  example 0.1s']
        self.full_logs[(str(run_id), str(job_id), attempt)] = '\n'.join('Test\tTests\t' + line for line in lines)

    def issue(self, number, body, state='open', repository='owner/repo', user=None, association='MEMBER',
              created='2026-01-01T00:00:00Z'):
        self.issues[number] = {'number': number, 'state': state, 'title': 'Flaky test', 'body': body,
                               'html_url': f'https://github.com/{repository}/issues/{number}',
                               'user': dict(user or MAINTAINER), 'author_association': association,
                               'created_at': created}

    def capture(self, pr):
        self.calls['capture'] += 1
        return {'metadata': {'head': {'sha': self.head}}}

    def observe_ci(self, pr, head):
        self.calls['observe_ci'] += 1
        if 'observe_ci' in self.unavailable:
            raise ConnectionError('observation interrupted')
        return {'head': head, 'checks': copy.deepcopy(self.checks), 'evidence': 'fixture-ci'}

    def request(self, method, path, payload=None):
        self.calls['request'] += 1
        exact = re.fullmatch(r'repos/owner/repo/actions/runs/(\d+)/attempts/(\d+)', path)
        if method == 'GET' and exact:
            self.calls['actions/attempts'] += 1
            return copy.deepcopy(self.attempts[(int(exact[1]), int(exact[2]))])
        match = re.fullmatch(r'repos/owner/repo/(actions/runs|actions/jobs|issues)/(\d+)', path)
        if method != 'GET' or not match:
            raise AssertionError(f'unconfigured fixture route: {method} {path}')
        table = {'actions/runs': self.runs, 'actions/jobs': self.jobs, 'issues': self.issues}[match[1]]
        self.calls[match[1]] += 1
        return copy.deepcopy(table[int(match[2])])

    def failure_logs(self, pr, run, job, attempt):
        self.calls['logs'] += 1
        if (run, job, attempt) not in self.logs or 'logs' in self.unavailable:
            raise OSError('failed-step logs expired')
        return self.logs[(run, job, attempt)]

    def job_logs(self, pr, run, job, attempt):
        self.calls['job_logs'] += 1
        if (run, job, attempt) not in self.full_logs or 'job_logs' in self.unavailable:
            raise OSError('job logs expired')
        return self.full_logs[(run, job, attempt)]

    def pages(self, path, key=None):
        self.calls['search'] += 1
        if 'search' in self.unavailable:
            raise RuntimeError('search unavailable')
        match = re.fullmatch(r'search/issues\?q=(.+)', path)
        if not match or key != 'items':
            raise AssertionError('unconfigured fixture route: pages ' + path)
        query = unquote(match[1])
        test = re.search(r'"([^"]+)"', query)[1]
        self.assertion = query
        return [copy.deepcopy(issue) for issue in self.issues.values() if test in issue['body']]



class FlakeGitHub:
    """Failed run listing, attempt jobs, failed-step logs and open issues; anything else fails and is counted."""

    def __init__(self):
        self.calls = Counter()
        self.runs, self.jobs, self.logs, self.issues = [], {}, {}, []
        self.broken = set()

    def run(self, ident, jobs, attempt=1):
        self.runs.append({'id': ident, 'run_attempt': attempt, 'head_sha': 'f' * 40, 'path': WORKFLOW + '@refs/heads/main'})
        self.jobs[(ident, attempt)] = [{'id': job, 'name': 'Test', 'conclusion': 'failure'} for job, _ in jobs]
        for job, lines in jobs:
            if lines is not None:
                self.logs[(str(ident), str(job), attempt)] = '\n'.join('Test\tTests\t' + line for line in lines)

    def request(self, method, path, payload=None):
        self.calls['request'] += 1
        # Every route must also pass the installed gh transport's route check (no percent-encoding).
        with patch('prfix.capture.run', return_value=b'{}'):
            capture.GitHub(Path('/unit/workspace'))._request(method, path)
        if 'listing' in self.broken:
            raise ConnectionError('listing failed')
        match = re.fullmatch(r'repos/owner/repo/actions/runs\?status=failure&created=>=\d{4}-\d\d-\d\d'
                             r'&per_page=100&page=(\d+)', path)
        if method == 'GET' and match:
            self.calls['runs'] += 1
            page = int(match[1])
            return {'total_count': len(self.runs), 'workflow_runs': copy.deepcopy(self.runs[(page - 1) * 100:page * 100])}
        match = re.fullmatch(r'repos/owner/repo/actions/runs/(\d+)/attempts/(\d+)/jobs\?per_page=100', path)
        if method == 'GET' and match:
            self.calls['jobs'] += 1
            jobs = self.jobs[(int(match[1]), int(match[2]))]
            return {'total_count': len(jobs), 'jobs': copy.deepcopy(jobs)}
        match = re.fullmatch(r'repos/owner/repo/issues\?state=open&per_page=100&page=(\d+)', path)
        if method == 'GET' and match:
            self.calls['issues'] += 1
            page = int(match[1])
            return copy.deepcopy(self.issues[(page - 1) * 100:page * 100])
        raise AssertionError(f'unconfigured fixture route: {method} {path}')

    def failure_logs(self, target, run, job, attempt):
        self.calls['logs'] += 1
        if target['repository'] != 'github.com/owner/repo' or (run, job, attempt) not in self.logs:
            raise OSError('failed-step logs expired')
        return self.logs[(run, job, attempt)]



class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_bytes', 'subprocess.Popen'):
            guard = patch(target, side_effect=AssertionError('unit rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)


class IssueBackedFlakes(IsolatedRules):
    def setUp(self):
        super().setUp()
        self.github = CIGitHub()

    @staticmethod
    def plan(ci_controls=None, run='pr_shared', pr=PR, **options):
        return {'pr': pr, 'logical_run': run, 'snapshot': {'author_id': AUTHOR},
                'options': {'ci': ci_controls or {}, **options}}

    def test_issue_backed_flake_accepts_only_its_exact_attempt(self):
        self.github.failed(9, 2, 3)
        self.github.issue(8, declaration())
        result = ci.classify_current(self.github, self.plan(),
                                     {'head': HEAD, 'checks': copy.deepcopy(self.github.checks), 'evidence': 'e'})
        self.assertEqual((result['status'], result['outcome'], result['rejected']), ('success', 'known_flakes', []))
        [proof] = result['classifications']
        self.assertEqual((proof['run_id'], proof['job_id'], proof['attempt'], proof['head']), ('2', '3', 1, HEAD))
        self.assertEqual(proof['classifications'][0]['issue'], 'https://github.com/owner/repo/issues/8')
        # Learning reads the attempt once; verification rereads it and the issue.
        self.assertEqual((self.github.calls['actions/runs'], self.github.calls['actions/jobs'],
                          self.github.calls['logs'], self.github.calls['search'], self.github.calls['issues']),
                         (2, 2, 2, 1, 1))
        # A rerun attempt of the same run is a different exact attempt: the earlier proof never covers it.
        self.github.checks[0]['attempt'] = 2
        self.assertEqual(ci.classify({'head': HEAD, 'checks': self.github.checks}, [proof])['status'], 'failed')


    def test_rerun_attempt_and_changed_head_need_their_own_evidence(self):
        self.github.failed(9, 2, 3, attempt=2)
        self.github.issue(8, declaration())
        observation = {'head': HEAD, 'checks': copy.deepcopy(self.github.checks)}
        self.assertEqual(ci.classify_current(self.github, self.plan(), observation)['status'], 'success')
        # The run reports another head than the observed one.
        self.github.runs[2]['head_sha'] = 'c' * 40
        result = ci.classify_current(self.github, self.plan(), observation)
        self.assertEqual(result['status'], 'failed')
        self.assertRegex(result['rejected'][0]['reason'], 'does not bind exact')


    def test_mismatched_issue_evidence_never_waives_the_failure(self):
        cases = {
            'closed issue': lambda g: g.issue(8, declaration(), state='closed'),
            'other job': lambda g: g.issue(8, declaration(job='Lint')),
            'other workflow': lambda g: g.issue(8, declaration(workflow='.github/workflows/other.yml')),
            'absent signature': lambda g: g.issue(8, declaration(signature='connection reset')),
            'other test': lambda g: g.issue(8, declaration(test='TestOther') + ' TestFlaky'),
            'prose only': lambda g: g.issue(8, 'TestFlaky might be flaky?'),
            'other repository': lambda g: g.issue(8, declaration(), repository='someone/fork'),
        }
        for label, arrange in cases.items():
            with self.subTest(label=label):
                self.github = CIGitHub()
                self.github.failed(9, 2, 3)
                arrange(self.github)
                observation = {'head': HEAD, 'checks': copy.deepcopy(self.github.checks)}
                result = ci.classify_current(self.github, self.plan(), observation)
                self.assertEqual((result['status'], result['outcome'], result['classifications']),
                                 ('failed', 'failure', []))
                if label == 'other repository':
                    self.assertRegex(result['rejected'][0]['reason'], 'canonical issue in the PR repository')


    def test_only_a_trusted_earlier_declaration_is_learned(self):
        # The PR adds TestNewFeature and it really fails; a declaration must not waive it.
        lines = ['=== RUN   TestNewFeature', '    feature_test.go:9: got 1 want 2', '--- FAIL: TestNewFeature (0.01s)',
                 'FAIL', 'exit status 1']
        body = declaration(test='TestNewFeature', signature='got 1 want 2')
        cases = {
            'PR author, even as a member': ({'user': {'id': AUTHOR, 'login': 'contributor'}}, None, 'failed'),
            'outsider': ({'user': {'id': 77, 'login': 'outsider'}, 'association': 'NONE'}, None, 'failed'),
            'contributor association': ({'user': {'id': 77, 'login': 'outsider'}, 'association': 'CONTRIBUTOR'},
                                        None, 'failed'),
            'opened after the run': ({'created': '2026-11-26T12:30:00Z'}, None, 'failed'),
            'no creation time': ({'created': None}, None, 'failed'),
            'maintainer before the run': ({}, None, 'success'),
            'configured personal account': ({'user': {'id': 77, 'login': 'personal'}, 'association': 'NONE'},
                                            [{'host': 'github.com', 'id': 77}], 'success'),
        }
        for label, (issue, accounts, status) in cases.items():
            with self.subTest(label=label):
                self.github = CIGitHub()
                self.github.failed(9, 2, 3, lines=lines)
                self.github.issue(77, body, **issue)
                plan = self.plan(**({'accounts': accounts} if accounts else {}))
                result = ci.classify_current(self.github, plan, {'head': HEAD, 'checks': copy.deepcopy(self.github.checks)})
                self.assertEqual(result['status'], status)
                self.assertEqual(self.github.calls['issues'], 1 if status == 'success' else 0,
                                 'an untrusted declaration is never even verified')
        # Without the PR author's identity nothing is learned, and the check stays failed.
        self.github = CIGitHub()
        self.github.failed(9, 2, 3, lines=lines)
        self.github.issue(77, body)
        plan = dict(self.plan(), snapshot={})
        result = ci.classify_current(self.github, plan, {'head': HEAD, 'checks': copy.deepcopy(self.github.checks)})
        self.assertEqual((result['status'], result['rejected'][0]['reason']),
                         ('failed', 'PR author identity unavailable for flake learning'))
        self.assertEqual(self.github.calls['search'], 0)


    def test_one_declared_flake_never_covers_another_failure_in_the_same_step(self):
        for label, extra in (('undeclared test', ['--- FAIL: TestBroken (0.20s)']),
                             ('unknown diagnostic', ['panic: nil pointer dereference'])):
            with self.subTest(label=label):
                self.github = CIGitHub()
                self.github.failed(9, 2, 3, lines=['=== RUN   TestFlaky', '    client.go:17: intermittent gateway timeout',
                                                   '--- FAIL: TestFlaky (0.10s)', *extra, 'FAIL', 'exit status 1'])
                self.github.issue(8, declaration())
                result = ci.classify_current(self.github, self.plan(), {'head': HEAD,
                                                                        'checks': copy.deepcopy(self.github.checks)})
                self.assertEqual(result['status'], 'failed')
                self.assertEqual([item['check_id'] for item in result['rejected']], ['9'])


    def test_unavailable_evidence_fails_only_its_own_check(self):
        for missing in ('logs', 'search'):
            with self.subTest(missing=missing):
                self.github = CIGitHub()
                self.github.failed(9, 2, 3)
                self.github.issue(8, declaration())
                self.github.unavailable.add(missing)
                result = ci.classify_current(self.github, self.plan(), {'head': HEAD,
                                                                        'checks': copy.deepcopy(self.github.checks)})
                self.assertEqual((result['status'], [r['check_id'] for r in result['rejected']]), ('failed', ['9']))
        # Two failed checks: one with verified evidence, one whose logs expired.
        self.github = CIGitHub()
        self.github.failed(9, 2, 3)
        self.github.failed(10, 4, 5)
        del self.github.logs[('4', '5', 1)]
        self.github.issue(8, declaration())
        result = ci.classify_current(self.github, self.plan(), {'head': HEAD, 'checks': copy.deepcopy(self.github.checks)})
        self.assertEqual(result['status'], 'failed')
        self.assertEqual([proof['check_id'] for proof in result['classifications']], ['9'])
        self.assertEqual([item['check_id'] for item in result['rejected']], ['10'])
        self.assertRegex(result['rejected'][0]['reason'], 'expired')


    def test_configured_candidates_for_other_checks_are_reported_not_trusted(self):
        self.github.failed(9, 2, 3)
        stale = {'check_id': '99', 'run_id': '7', 'job_id': '8', 'attempt': 1, 'kind': 'flake', 'workflow': WORKFLOW,
                 'job': 'Test', 'test': 'TestFlaky', 'signature': 'x', 'issue': 'https://github.com/owner/repo/issues/8'}
        result = ci.classify_current(self.github, self.plan({'classifications': [stale]}),
                                     {'head': HEAD, 'checks': copy.deepcopy(self.github.checks)})
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['rejected'][0], {'check_id': '99',
                                                 'reason': 'classification names no failed check of this observation'})


    def test_unconfigured_fixture_routes_fail_loudly(self):
        self.github.failed(9, 2, 3)
        def unconfigured(path, key=None):
            raise AssertionError('unconfigured fixture route: pages ' + path)
        self.github.pages = unconfigured  # Never swallowed as unavailable evidence, and no live fallback.
        with self.assertRaisesRegex(AssertionError, 'unconfigured fixture route'):
            ci.classify_current(self.github, self.plan(), {'head': HEAD, 'checks': copy.deepcopy(self.github.checks)})



class InstalledRouting(IsolatedRules):
    def test_the_merge_bridge_routes_inside_the_package(self):
        both = {'merge': grant('m'), 'approve_fork_ci': grant('f')}
        self.assertEqual(entry_preset('dk-pr-publish', both), 'merge')
        self.assertEqual(entry_preset('dk-ci-approve', {'approve_fork_ci': grant('f')}), 'fork-ci')
        for entry, authorizations, message in (
                ('dk-pr-publish', {'approve_fork_ci': grant('f')}, 'belongs to cf-workflows:dk-ci-approve'),
                ('dk-pr-publish', {**both, 'push': grant('p')}, 'separate invocations'),
                ('dk-pr-review-post', {'approve_fork_ci': grant('f'), 'post_findings': grant('p')},
                 'belongs to cf-workflows:dk-ci-approve')):
            with self.subTest(entry=entry, actions=sorted(authorizations)):
                with self.assertRaisesRegex(ValueError, re.escape(message)):
                    entry_preset(entry, authorizations)


class Entries(IsolatedRules):
    def setUp(self):
        super().setUp()
        self.request = {'pr': PR['url'], 'instructions': 'Observe CI.'}

    @staticmethod
    def configuration(options):
        return {'schema_version': 1, 'kind': 'configuration', 'suite': 'cf-workflows', 'revision': 'rev-1',
                'scopes': [{'id': 'repo', 'selector': {'kind': 'repository', 'id': 'github.com/owner/repo'},
                            'options': options, 'permissions': {}, 'prompts': [], 'skills': [], 'preferences': []}],
                'resources': [], 'admission': {'structural': 'pending', 'semantic': None, 'request_id': None,
                    'context_digest': None, 'resource_digest': None, 'capability_digest': None, 'evidence_refs': []}}

    def observe(self, **changes):
        def accepted(**arguments):
            # The downstream admission port returns its inputs. These tests
            # check dk-ci's own preset/precedence before delegation; actual
            # admission and installed projection remain integration checks.
            return {'preflight': 'admitted', 'inputs': copy.deepcopy(arguments['invocation']['options']),
                    'snapshot': {'plan': {'tasks': [], 'stages': [{'kind': 'ci', 'phase': 'tasks'}]}}}
        with patch.object(dk_ci.dk_pr_fix, 'preflight', side_effect=accepted), \
                patch.object(admission, '_ci_policy', return_value=ci_policy):
            return dk_ci.preflight(request=self.request, deployment={}, repository=Path('/unit/repo'),
                                   transport=Mock(spec=[]), **changes)

    def test_configured_controls_stay_and_invocation_sets_only_its_own(self):
        document = self.configuration({'ci': {'timeout_seconds': 600}, 'limits': {'ci_reruns_per_head': 1}})
        before = copy.deepcopy(document)
        result = self.observe(configuration=document, options={'max_pending_extensions': 0})
        self.assertEqual(result['inputs']['ci'], {'timeout_seconds': 600, 'poll_interval_seconds': 30,
            'classification_timeout_seconds': 60, 'no_checks_grace_seconds': 60,
            'pending_extension_seconds': 1800, 'max_pending_extensions': 0})
        self.assertEqual((result['inputs']['limits']['ci_reruns_per_head'],
                          result['inputs']['limits']['ci_repairs_per_cycle']), (1, 0))
        self.assertEqual(result['entry']['options']['max_pending_extensions'], {'value': 0, 'source': 'invocation'})
        self.assertEqual(self.observe(configuration=document, options={'timeout_seconds': 900})['inputs']['ci']
                         ['timeout_seconds'], 900)
        self.assertEqual(document, before)
        document = self.configuration({'ci': {'poll_interval_seconds': 5, 'no_checks_grace_seconds': 0}})
        result = self.observe(configuration=document, options={'classification_timeout_seconds': 120})
        self.assertEqual({key: result['inputs']['ci'][key] for key in admission.CI_WINDOWS},
                         {'poll_interval_seconds': 5, 'classification_timeout_seconds': 120,
                          'no_checks_grace_seconds': 0})
        self.assertEqual(result['entry']['options']['poll_interval_seconds'], {'value': 30, 'source': 'default'})
        for key, value in (('poll_interval_seconds', 0), ('classification_timeout_seconds', 3601),
                           ('no_checks_grace_seconds', -1), ('poll_interval_seconds', True)):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                ci.configuration({'ci': {key: value}})

    def test_dk_ci_rejects_authority_overrides_and_unsupported_options(self):
        cases = [({'request': {**self.request, 'authorizations': {'rerun_ci': grant('r')}}},
                  'request.authorizations', 'dk-pr-publish'),
                 ({'invocation': {'options': {'tasks': ['read-feedback']}}}, 'invocation', 'preset'),
                 ({'invocation': {'permissions': {'rerun_ci': True}}}, 'invocation', 'preset'),
                 ({'options': {'poll_interval_seconds': 0}}, 'options.poll_interval_seconds', '1..3600'),
                 ({'options': {'classification_timeout_seconds': 0}}, 'options.classification_timeout_seconds', '1..3600'),
                 ({'options': {'no_checks_grace_seconds': -1}}, 'options.no_checks_grace_seconds', '0..86400'),
                 ({'options': {'max_pending_extensions': 2}}, 'options.max_pending_extensions', '0..1'),
                 ({'options': {'timeout_seconds': 0}}, 'options.timeout_seconds', '1..86400'),
                 ({'options': {'lookback_days': 3}}, 'options.lookback_days', 'unsupported option')]
        self.assertEqual(dk_ci.check_options(None)['timeout_seconds'], {'value': 1800, 'source': 'default'})
        for changes, path, message in cases:
            with self.subTest(changes=changes), \
                    patch.object(dk_ci.dk_pr_fix, 'preflight', side_effect=AssertionError('unexpected admission')):
                result = dk_ci.preflight(**{'request': self.request, 'deployment': {},
                    'repository': Path('/unit/repo'), 'transport': Mock(spec=[]), **changes})
                self.assertEqual((result['preflight'], result['error']['path']), ('rejected', path))
                self.assertIn(message, result['error']['message'])

    def test_flake_entry_options_and_adapter_stay_in_their_entry(self):
        checked = entries.check_options('dk-ci-flakes', {'max_runs': 5})
        self.assertEqual((checked['max_runs'], checked['lookback_days']),
                         ({'value': 5, 'source': 'invocation'}, {'value': 30, 'source': 'default'}))
        for options in ({'max_runs': 0}, {'lookback_days': True}, {'max_issues': '5'}, {'days': 3}):
            with self.subTest(options=options), self.assertRaises(admission.AdmissionError):
                entries.check_options('dk-ci-flakes', options)
        adapter = admission.ENTRY_ADAPTERS['inspect-flakes']
        self.assertEqual((adapter['kind'], adapter['writes'], adapter['definition']), ('inspection', False, 'leaf'))

    def test_fork_and_merge_actions_require_their_own_entry(self):
        self.assertEqual(dk_pr_publish.select('dk-ci-approve', {'approve_fork_ci': grant('fork')}), 'fork-ci')
        both = {'merge': grant('merge'), 'approve_fork_ci': grant('fork')}
        self.assertEqual(dk_pr_publish.select('dk-pr-publish', both), 'merge')
        for name, actions, path in (
                ('dk-ci-approve', {}, 'request.authorizations'),
                ('dk-ci-approve', {'post_findings': grant('post')}, 'request.authorizations.post_findings'),
                ('dk-ci-approve', {'approve_pr': grant('approve')}, 'request.authorizations.approve_pr'),
                ('dk-ci-approve', {'merge': grant('merge')}, 'request.authorizations.merge'),
                ('dk-ci-approve', {**both, 'approve_pr': grant('approve')}, 'request.authorizations.approve_pr'),
                ('dk-pr-publish', {'approve_fork_ci': grant('fork')}, 'request.authorizations.approve_fork_ci'),
                ('dk-pr-publish', {**both, 'push': grant('push')}, 'request.authorizations')):
            with self.subTest(name=name, actions=actions), self.assertRaises(admission.AdmissionError) as caught:
                dk_pr_publish.select(name, actions)
            self.assertEqual(caught.exception.path, path)


def collection_values():
    github = FlakeGitHub()
    github.run(31, [(301, FLAKY), (302, BROKEN)])
    github.run(32, [(303, FLAKY)], attempt=2)
    github.issues = [{'number': 8, 'state': 'open', 'title': 'Flaky', 'body': declaration(),
                      'html_url': 'https://github.com/owner/repo/issues/8'},
                     {'number': 9, 'state': 'open', 'title': 'PR', 'body': declaration(test='TestBroken'),
                      'html_url': 'https://github.com/owner/repo/pull/9', 'pull_request': {}}]
    return github


def found_values():
    return {'tests': [{'workflow': WORKFLOW, 'job': 'Test', 'test': 'TestFlaky', 'status': 'linked',
        'observations': ['31:1:301:TestFlaky', '32:2:303:TestFlaky'],
        'links': [{'issue': 'https://github.com/owner/repo/issues/8'}]},
        {'workflow': WORKFLOW, 'job': 'Test', 'test': 'TestBroken', 'status': 'candidate',
         'observations': ['31:1:302:TestBroken'], 'links': []}]}


def report_values():
    return {'summary': 'Flaky-test evidence from the bounded scan.', 'gaps': [], 'tests': [
        {'workflow': WORKFLOW, 'job': 'Test', 'test': 'TestFlaky', 'status': 'linked',
         'observations': ['31:1:301:TestFlaky'], 'issue': 'https://github.com/owner/repo/issues/8'},
        {'workflow': WORKFLOW, 'job': 'Test', 'test': 'TestBroken', 'status': 'candidate',
         'observations': ['31:1:302:TestBroken']}]}


class FlakeDiscovery(IsolatedRules):
    def collect(self, github, options=None, targets=None):
        return ci_flakes.collect(github, {'owner': 'owner', 'name': 'repo', 'repository': PR['repository']},
            entries.check_options('dk-ci-flakes', options), 1_700_000_000.0, targets=targets)

    def test_the_session_cannot_link_drop_or_invent_evidence(self):
        from prfix import flakes as installed
        changes = {
            'links a candidate': lambda tests: [dict(t, status='linked', issue='https://github.com/owner/repo/issues/8') for t in tests],
            'unlinks a flake': lambda tests: [{**{k: v for k, v in t.items() if k != 'issue'}, 'status': 'candidate'} for t in tests],
            'drops a context': lambda tests: tests[:1],
            'invents a test': lambda tests: tests + [dict(tests[0], test='TestInvented')],
            'cites another observation': lambda tests: [dict(t, observations=['99:1:1:' + t['test']]) for t in tests],
            'test as an object': lambda tests: [dict(t, test={'name': t['test']}) for t in tests],
            'observation as an array': lambda tests: [dict(t, observations=[t['observations']]) for t in tests],
            'issue as an object': lambda tests: [dict(t, issue={'url': t['issue']}) if t.get('issue') else t for t in tests],
        }
        for module in (ci_flakes, installed):
            output, found = report_values(), found_values()
            self.assertEqual(len(module.check_report(output, found)[0]), 2)
            for label, mutate in changes.items():
                with self.subTest(module=module.__name__, mutation=label):
                    changed = copy.deepcopy(output)
                    changed['tests'] = mutate(changed['tests'])
                    with self.assertRaises(ValueError):
                        module.check_report(changed, found)

    def test_limits_targets_and_gaps_are_reported_never_coverage(self):
        github = collection_values()
        github.issues.append({'number': 10, 'state': 'open', 'title': 'Docs', 'body': 'Unrelated.',
                              'html_url': 'https://github.com/owner/repo/issues/10'})
        complete = self.collect(github)
        self.assertEqual((complete['limits_reached'], complete['gaps']), ([], []))
        limited = self.collect(github, {'max_runs': 1, 'max_issues': 1})
        self.assertEqual((limited['runs'], limited['limits_reached']), (1, ['max_runs', 'max_issues']))
        github.run(33, [(304, None), (305, ['Error: compiler failed'])])
        found = self.collect(github, targets=[{'workflow': WORKFLOW, 'job': 'Test', 'test': 'TestFlaky',
                                              'signature': 'intermittent gateway timeout'}])
        self.assertEqual([item['test'] for item in found['tests']], ['TestFlaky'])
        self.assertTrue(any('logs unavailable' in gap for gap in found['gaps']))
        self.assertTrue(any('no named failed test' in gap for gap in found['gaps']))

    def test_an_unobserved_signature_stays_reported_beside_a_linked_sibling(self):
        from prfix import flakes as installed
        github = collection_values()
        github.issues[0]['body'] += declaration(signature='never logged')
        target = {'owner': 'owner', 'name': 'repo', 'repository': PR['repository']}
        options = entries.check_options('dk-ci-flakes', None)
        for module in (ci_flakes, installed):
            with self.subTest(module=module.__name__):
                found = module.collect(github, target, options, 1_700_000_000.0)
                [flaky] = [item for item in found['tests'] if item['test'] == 'TestFlaky']
                self.assertEqual([link['signature'] for link in flaky['links']], ['intermittent gateway timeout'])
                self.assertIn(('TestFlaky', 'never logged'),
                              [(item['test'], item['signature']) for item in found['declared_unobserved']])

    def test_deeply_nested_declaration_is_ignored_as_malformed(self):
        from prfix import flakes as installed
        nested = '```dk-flaky\n' + '[' * 100000 + ']' * 100000 + '\n```\n'
        issue = {'number': 8, 'title': 'Flaky', 'body': nested + declaration()}
        for module in (ci_flakes, installed):
            with self.subTest(module=module.__name__):
                self.assertEqual([item['test'] for item in module.declarations(issue)], ['TestFlaky'])


class History(IsolatedRules):
    def test_history_needs_a_later_pass_at_the_same_commit(self):
        context = {'workflow': WORKFLOW, 'job': 'Test', 'test': 'TestFlaky'}
        failure = {**context, 'head': HEAD, 'outcome': 'fail', 'run_id': '2', 'job_id': '3', 'attempt': 1,
                   'completed': '2026-11-26T12:05:00Z', 'lines': json.dumps(['intermittent gateway timeout'])}
        passed = {**context, 'head': HEAD, 'outcome': 'pass', 'run_id': '2', 'job_id': '4', 'attempt': 2,
                  'completed': '2026-11-26T12:20:00Z', 'lines': '[]'}
        registry = object.__new__(Registry)
        registry._rows = Mock(return_value=[failure, passed])
        self.assertEqual(registry.history(PR['repository'], context, 'intermittent gateway timeout')['kind'],
                         'same_commit_fail_pass')
        registry._rows.assert_called_with(PR['repository'], ' AND workflow=? AND job=? AND test=?',
                                          tuple(context.values()))
        for changes in ({'head': OTHER_HEAD}, {'completed': '2026-11-26T11:00:00Z'},
                        {'job_id': '3', 'attempt': 1}, {'outcome': 'fail'}):
            registry._rows.return_value = [failure, {**passed, **changes}]
            with self.subTest(changes=changes):
                self.assertIsNone(registry.history(PR['repository'], context, 'intermittent gateway timeout'))
        registry._rows.return_value = [failure, passed]
        self.assertIsNone(registry.history(PR['repository'], context, 'another diagnostic'))

    def fixture(self):
        github = CIGitHub()
        github.failed(9, 2, 3)
        github.passed(19, 2, 4, attempt=2)
        context = {'workflow': WORKFLOW, 'job': 'Test', 'test': 'TestFlaky', 'head': HEAD}
        saved = {'kind': 'same_commit_fail_pass',
                 'failure': {**context, 'run_id': '2', 'job_id': '3', 'attempt': 1},
                 'pass': {**context, 'run_id': '2', 'job_id': '4', 'attempt': 2}}
        candidate = {**context, 'signature': 'intermittent gateway timeout', 'history': saved}
        registry = Mock(spec=['history', 'record'])
        registry.history.return_value = copy.deepcopy(saved)
        return github, candidate, registry

    def test_history_never_stands_in_for_missing_or_mismatched_evidence(self):
        github, candidate, registry = self.fixture()
        body = {key: candidate[key] for key in ('workflow', 'job', 'test', 'signature')}
        declared = 'Tracking TestFlaky.\n```dk-flaky\n' + json.dumps(body) + '\n```\n'
        github.issue(8, declared)
        self.assertEqual(len(ci.learn(github, PR, github.checks[0], {'author': AUTHOR, 'accounts': set()}, registry)), 1)
        for name, updates in (
                ('prose only', {'body': 'TestFlaky intermittent gateway timeout happens'}),
                ('denied', {'body': '```dk-flaky\n' + json.dumps({**body, 'flaky': False}) + '\n```\n'}),
                ('other signature', {'body': declared.replace('intermittent gateway timeout', 'connection reset')}),
                ('untrusted author', {'author_association': 'NONE', 'user': {'id': 77, 'login': 'outsider'}}),
                ('declared after run', {'created_at': '2026-11-27T00:00:00Z'})):
            github.issue(8, declared)
            github.issues[8].update(updates)
            with self.subTest(name=name):
                self.assertEqual(ci.learn(github, PR, github.checks[0],
                                         {'author': AUTHOR, 'accounts': set()}, registry), [])
        github.issues.clear()
        self.assertEqual(ci.learn(github, PR, github.checks[0], {'author': AUTHOR, 'accounts': set()}, registry), [])

    def test_unavailable_or_changed_history_leaves_the_failure(self):
        github, candidate, registry = self.fixture()
        self.assertEqual(ci._verify_history(github, PR, candidate, registry)['kind'], 'same-commit-fail-pass')
        for name, mutate in (
                ('pass logs expired', lambda g: g.unavailable.add('job_logs')),
                ('pass attempt changed', lambda g: g.attempts[(2, 2)].update(head_sha='c' * 40)),
                ('failure logs expired', lambda g: g.logs.pop(('2', '3', 1)))):
            github, candidate, registry = self.fixture()
            mutate(github)
            with self.subTest(name=name), self.assertRaises((OSError, KeyError, ValueError)):
                ci._verify_history(github, PR, candidate, registry)
        with self.assertRaisesRegex(ValueError, 'without the shared registry'):
            ci._verify_history(github, PR, candidate, None)
        registry.history.return_value = None
        with self.assertRaisesRegex(ValueError, 'differs or is unavailable'):
            ci._verify_history(github, PR, candidate, registry)
