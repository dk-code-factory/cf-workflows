"""CI entries: cf-workflows:dk-ci, dk-ci-flakes and dk-ci-approve (#35).

Integration cases connect entry presets, persisted observation windows,
cross-PR registry state and fork approval/reconciliation. Policy, classification,
issue trust, history validation and report permutations live in
test_ci_skill_rules without a checkout, ledger, or workflow/session simulation.
"""
import ast
from collections import Counter
import copy
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dk_pr_fix  # noqa: F401  (puts the installed helpers and ported fixtures on sys.path)
import git_fixture
from prfix import capture, ci, publishing
from prfix.capture import identity
from prfix.core import Ledger
from prfix.prepare import entry_preset, prepare
from prfix.publication import SUPPORTED, Drift, PublicationError
from prfix.registry import Registry
from test_publication_skills import AUDIENCE, GitHub as PublicationGitHub, Helpers, grant

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from cf_workflows import admission, ci_flakes, dk_ci, dk_pr_publish, dk_pr_review, entries  # noqa: E402
from cf_workflows import dk_pr_fix as fix_preflight  # noqa: E402
from test_dk_pr_fix import CAPABILITIES, FakeTransport, PreflightFixture  # noqa: E402
from test_configuration_skills import Engine, Transport as EngineTransport, session  # noqa: E402
from test_ci_skill_rules import CIGitHub, FlakeGitHub, declaration  # Preserve shared fixture APIs.

INVENTORY = {row['name']: row for row in json.loads((ROOT / 'baselines/inventory.json').read_text())['skills']}
PR = identity('https://github.com/owner/repo/pull/17')
HEAD = 'a' * 40
OTHER_PR = identity('https://github.com/owner/repo/pull/18')
OTHER_HEAD = 'b' * 40
WORKFLOW = '.github/workflows/test.yml'
AUTHOR = 999  # The PR author: a fork contributor whose CI logs a flake declaration must not be able to waive.
MAINTAINER = {'id': 5, 'login': 'maintainer'}


# -- Entries -------------------------------------------------------------------------------------

class Entries(PreflightFixture):
    """Presets, options and rejections before any effect."""

    def configuration(self, options, permissions=None):
        scope = {'id': 'repo', 'selector': {'kind': 'repository', 'id': 'github.com/owner/repo'},
                 'options': options, 'permissions': permissions or {}, 'prompts': [], 'skills': [], 'preferences': []}
        return {'schema_version': 1, 'kind': 'configuration', 'suite': 'cf-workflows', 'revision': 'rev-1',
                'scopes': [scope], 'resources': [],
                'admission': {'structural': 'pending', 'semantic': None, 'request_id': None, 'context_digest': None,
                              'resource_digest': None, 'capability_digest': None, 'evidence_refs': []}}

    def observe(self, **changes):
        self.transport = changes.pop('transport', None) or FakeTransport()
        arguments = {'request': self.request, 'deployment': self.deployment, 'repository': self.repo,
                     'home': self.home, **changes}
        result = dk_ci.preflight(transport=self.transport, install=self.clean, **copy.deepcopy(arguments))
        self.assertLessEqual(set(self.transport.calls), {'capabilities'})
        self.assertFalse(self.home.exists(), 'preflight writes nothing')
        return result

    def approve(self, authorizations, invocation=None):
        self.transport = FakeTransport()
        result = dk_pr_publish.preflight('dk-ci-approve', request={**self.request, 'authorizations': authorizations},
                                         deployment=self.deployment, repository=self.repo, home=self.home,
                                         invocation=invocation, transport=self.transport, install=self.clean)
        self.assertLessEqual(set(self.transport.calls), {'capabilities'})
        self.assertFalse(self.home.exists(), 'preflight writes nothing')
        return result

    def test_role_prompts_are_the_pinned_baseline_bytes(self):
        prompts = {'dk-ci': (dk_ci.ENTRY['role_prompt'], dk_ci.ENTRY['baseline_prompt'], dk_ci.ENTRY['skill']),
                   'dk-ci-flakes': tuple(entries.ENTRIES['dk-ci-flakes'][key]
                                         for key in ('role_prompt', 'baseline_prompt', 'skill')),
                   'dk-ci-approve': tuple(dk_pr_publish.ENTRIES['dk-ci-approve'][key]
                                          for key in ('role_prompt', 'baseline_prompt', 'skill'))}
        for name, (prompt, path, skill) in prompts.items():
            with self.subTest(name=name):
                resources = {item['path']: item['sha256'] for item in INVENTORY[name]['baseline_resources']}
                self.assertEqual(hashlib.sha256(prompt.encode()).hexdigest(), resources[path])
                self.assertEqual(INVENTORY[name]['entrypoint'], skill)
                self.assertEqual(INVENTORY[name]['parity_status'], 'not_implemented')

    def test_dk_ci_observes_only_in_the_shared_fix_run(self):
        result = self.observe()
        self.assertEqual(result['preflight'], 'admitted', result.get('error'))
        self.assertEqual((result['semantic'], self.transport.calls), (None, Counter(capabilities=1)))
        inputs = result['inputs']
        self.assertEqual((inputs['tasks'], inputs['finalizers'], inputs['reviewers'], inputs['adapters']),
                         ([{'stage': 'ci'}], [], [], {}))
        self.assertEqual(inputs['limits']['ci_repairs_per_cycle'], 0)
        self.assertEqual(inputs['ci'], {'timeout_seconds': 1800, 'poll_interval_seconds': 30,
                                        'classification_timeout_seconds': 60, 'no_checks_grace_seconds': 60,
                                        'pending_extension_seconds': 1800, 'max_pending_extensions': 1})
        self.assertFalse(any(inputs['permissions'].values()))
        self.assertEqual((result['workflow'], result['installation']['entry']), ('cf-workflows:dk-ci',
                                                                                 'workflows/ci.yml'))
        # The PR's default run: a composed dk-pr-fix observation shares its deadline and allowances.
        composed = fix_preflight.preflight(request=self.request, configuration=None, invocation=None,
                                           deployment=self.deployment, repository=self.repo, home=self.home,
                                           transport=FakeTransport(), install=self.clean)
        self.assertEqual(result['state']['request_document']['logical_run'],
                         composed['state']['request_document']['logical_run'])
        self.assertEqual(composed['inputs']['ci'], {'timeout_seconds': 1800}, 'composed default has no extension')


    def test_fork_approval_has_its_own_entry_grant_and_permission(self):
        self.assertEqual(dk_pr_publish.CAPABILITIES['approve_fork_ci'],
                         {'entry': 'dk-ci-approve', 'preset': 'fork-ci', 'kinds': ('approve_fork_ci',),
                          'permission': 'approve_fork_ci'})
        self.assertEqual(SUPPORTED['approve_fork_ci'], ('approve_fork_ci', 'approve_fork_ci'))
        result = self.approve({'approve_fork_ci': grant('fork')}, {'permissions': {'approve_fork_ci': True}})
        self.assertEqual(result['preflight'], 'admitted', result.get('error'))
        self.assertEqual((result['installation']['entry'], result['entry']['mode'], result['entry']['preset']),
                         ('workflows/ci-approve.yml', 'review', 'fork-ci'))
        self.assertEqual({k for k, v in result['inputs']['permissions'].items() if v}, {'approve_fork_ci'})
        self.assertEqual(result['state']['request_document']['logical_run'], dk_pr_review.logical_run(self.request['pr']))
        cases = [
            ({}, None, 'request.authorizations', 'explicit authorization'),
            ({'approve_fork_ci': grant('fork')}, None, 'request.authorizations.approve_fork_ci', 'not enabled'),
        ]
        for authorizations, invocation, path, message in cases:
            with self.subTest(authorizations=sorted(authorizations)):
                result = self.approve(authorizations, invocation)
                self.assertEqual((result['preflight'], result['error']['path']), ('rejected', path))
                self.assertIn(message, result['error']['message'])

    def test_merge_preset_bridges_a_separately_authorized_fork_approval(self):
        offered = copy.deepcopy(CAPABILITIES)
        offered['providers']['fixture-provider'].append('merge_guard')

        def publish(authorizations, permissions):
            self.transport = FakeTransport(offered)
            return dk_pr_publish.preflight('dk-pr-publish', request={**self.request, 'authorizations': authorizations},
                                           deployment=self.deployment, repository=self.repo, home=self.home,
                                           invocation={'permissions': permissions}, transport=self.transport,
                                           install=self.clean)
        both = {'merge': grant('merge'), 'approve_fork_ci': grant('fork')}
        result = publish(both, {'merge': True, 'approve_fork_ci': True})
        self.assertEqual(result['preflight'], 'admitted', result.get('error'))
        self.assertEqual((result['installation']['entry'], result['entry']['preset']), ('workflows/publish.yml', 'merge'))
        self.assertEqual({k for k, v in result['inputs']['permissions'].items() if v}, {'merge', 'approve_fork_ci'})
        self.assertEqual(result['entry']['capabilities']['approve_fork_ci']['entry'], 'dk-ci-approve')
        # The bridge needs both grants and both permissions; merge never implies the approval.
        cases = [
            (both, {'merge': True}, 'request.authorizations.approve_fork_ci', 'not enabled'),
        ]
        for authorizations, permissions, path, message in cases:
            with self.subTest(authorizations=sorted(authorizations), permissions=sorted(permissions)):
                result = publish(authorizations, permissions)
                self.assertEqual((result['preflight'], result['error']['path']), ('rejected', path))
                self.assertIn(message, result['error']['message'])
        # dk-ci-approve itself still takes no other action.
        result = self.approve(both, {'permissions': {'merge': True, 'approve_fork_ci': True}})
        self.assertEqual((result['preflight'], result['error']['path']), ('rejected', 'request.authorizations.merge'))

    def test_installed_entries_declare_and_route_every_preflight_input(self):
        descriptor = (fix_preflight.INSTALL / 'plugin.yaml').read_text()
        cases = (('dk-ci', self.observe(), 'observe', 'fix', dk_ci.PRESET),
                 ('dk-ci-approve', self.approve({'approve_fork_ci': grant('fork')},
                                                {'permissions': {'approve_fork_ci': True}}),
                  'approve', 'review', dk_pr_publish.PRESETS['fork-ci']['options']))
        for name, result, job, mode, preset in cases:
            with self.subTest(name=name):
                self.assertEqual(result['preflight'], 'admitted', result.get('error'))
                entry = result['installation']['entry']
                self.assertIn(f'  - name: {name}\n    path: skills/{name}/SKILL.md\n    workflow: {entry}\n',
                              descriptor)
                self.assertIn('This plugin version is not runnable.',
                              (fix_preflight.INSTALL / 'skills' / name / 'SKILL.md').read_text())
                body = (fix_preflight.INSTALL / entry).read_text()
                self.assertIn(f'name: cf-workflows:{name}\n', body)
                section = re.search(rf'\n  {job}:\n    uses: workflows/main.yml\n(.*?)(?=\n  [a-z_]+:\n|\Z)',
                                    body, re.S).group(1)
                self.assertIn(f'      mode: {mode}\n      entry: {name}\n', section)
                for key in result['inputs']:
                    self.assertRegex(body, rf'\n      {key}:\n')
                    self.assertIn(f'{key}: ${{{{ inputs.{key} }}}}', section)
                tasks = '\n'.join(f'        - {t}' if isinstance(t, str) else f'        - stage: {t["stage"]}'
                                   for t in preset['tasks'])
                self.assertRegex(body, rf'\n      tasks:\n        type: array\n        default:\n{re.escape(tasks)}\n')
        self.assertIn('          ci_repairs_per_cycle: 0\n', (fix_preflight.INSTALL / 'workflows/ci.yml').read_text())

    def test_main_graph_runs_fork_approval_then_waits_for_ci_before_merge(self):
        body = (fix_preflight.INSTALL / 'workflows/main.yml').read_text()
        jobs = dict(re.findall(r'(?m)^  ([a-z_]+):\n((?:    .*\n|\s*\n)*)', body.split('\njobs:\n', 1)[1]))

        def needs(name):
            return re.findall(r'(?m)^    - (\w+)$', jobs[name])
        self.assertIn('uses: workflows/ci-poll.yml', jobs['merge_ci'])
        self.assertEqual(needs('merge_ci'), ['prepare', 'completion', 'fork_ci'])
        self.assertIn('until: ${{ iteration.outputs.settled }}', jobs['merge_ci'])
        condition = ' '.join(re.search(r'if: \$\{\{(.*?)\}\}', jobs['merge_ci'], re.S)[1].split())
        self.assertEqual(condition, "needs.prepare.outputs.result.merge_authorized and "
                         "needs.completion.outputs.result.complete and needs.completion.outputs.result.clean_review and "
                         "needs.completion.outputs.result.verified and needs.fork_ci.status != 'failed' and "
                         "needs.fork_ci.status != 'needs_attention' and needs.fork_ci.status != 'canceled'")
        self.assertIn('operation: completion', jobs['merge_readiness'])
        self.assertEqual(needs('merge_readiness'), ['prepare', 'merge_ci'])
        self.assertIn("needs.merge_ci.status == 'succeeded'", jobs['merge_readiness'])
        # Merge readiness comes only from the fresh check after the bridge.
        self.assertEqual(needs('merge_proposal'), ['prepare', 'merge_readiness'])
        self.assertIn('needs.merge_readiness.outputs.result.ready', jobs['merge_proposal'])
        self.assertEqual(needs('merge'), ['prepare', 'merge_proposal'])

    def test_dk_pr_fix_never_approves_fork_workflows(self):
        result = self.preflight(request={**self.request, 'authorizations': {'approve_fork_ci': grant('fork')}},
                                invocation={'permissions': {'approve_fork_ci': True}})
        self.assertEqual((result['preflight'], result['error']['path']),
                         ('rejected', 'request.authorizations.approve_fork_ci'))
        self.assertIn('incoming review', result['error']['message'])
        # Composed incoming review may carry the separate grant.
        review = dk_pr_review.preflight(request={**self.request, 'authorizations': {'approve_fork_ci': grant('fork')}},
                                        configuration=None, invocation={'permissions': {'approve_fork_ci': True}},
                                        deployment=self.deployment, repository=self.repo, home=self.home,
                                        transport=FakeTransport(), install=self.clean)
        self.assertEqual(review['preflight'], 'admitted', review.get('error'))
        self.assertTrue(review['inputs']['permissions']['approve_fork_ci'])


# -- Exact-head observation, deadlines and issue-backed flakes ---------------------------------------


class Observation(unittest.TestCase):
    def setUp(self):
        git_fixture.state(self)
        temp = tempfile.TemporaryDirectory(prefix='cfw ci ')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.github = CIGitHub()
        self.ledgers = []
        self.addCleanup(lambda: [ledger.close() for ledger in self.ledgers])

    def ledger(self, run='pr_shared'):
        ledger = Ledger(self.root, run, PR['url'])
        self.ledgers.append(ledger)
        return ledger

    @staticmethod
    def plan(ci_controls=None, run='pr_shared', pr=PR, **options):
        return {'pr': pr, 'logical_run': run, 'snapshot': {'author_id': AUTHOR},
                'options': {'ci': ci_controls or {}, **options}}

    @staticmethod
    def direct():
        # dk-ci's admitted controls (Entries.test_dk_ci_observes_only_in_the_shared_fix_run), shortened.
        return {'timeout_seconds': 120, 'pending_extension_seconds': 600, 'max_pending_extensions': 1}

    def pending(self):
        self.github.checks = [{'id': '9', 'name': 'Test', 'status': 'in_progress', 'conclusion': None,
                               'run_id': '', 'job_id': '', 'attempt': 0}]

    def at(self, moment):
        return [patch('prfix.ci.time.time', return_value=moment), patch('prfix.core.time.time', return_value=moment)]

    def observe(self, plan, operation, moment=None, ledger=None):
        ledger = ledger or self.ledger(plan['logical_run'])
        if moment is None:
            return ci.observe(self.github, plan, ledger, operation)
        first, second = self.at(moment)
        with first, second:
            return ci.observe(self.github, plan, ledger, operation)

    def grants(self, run='pr_shared'):
        return self.ledger(run).db.execute("SELECT count(*) FROM reservations WHERE name=?",
                                           ('ci-pending-extension:' + run,)).fetchone()[0]

    # -- deadlines -----------------------------------------------------------------------------

    def test_direct_and_composed_observation_share_one_window_and_never_renew_it(self):
        self.pending()
        first = self.observe(self.plan(self.direct()), 'direct-1', 1000.0)
        self.assertEqual((first['status'], first['deadline'], first['extended']), ('pending', 1120.0, False))
        # A composed dk-pr-fix observation of the same run, resumed later on a new head with a larger timeout.
        self.github.head = 'b' * 40
        composed = self.observe(self.plan({'timeout_seconds': 3600}), 'composed-1', 1100.0)
        self.assertEqual((composed['deadline'], composed['head']), (1120.0, 'b' * 40))
        # Without a configured extension the composed run stops at the original end, without observing.
        before = self.github.calls['observe_ci']
        with self.assertRaisesRegex(TimeoutError, 'deadline exhausted'):
            self.observe(self.plan({'timeout_seconds': 3600}), 'composed-2', 1121.0)
        self.assertEqual(self.github.calls['observe_ci'], before)
        self.assertEqual(self.ledger().db.execute('SELECT count(*) FROM deadlines').fetchone()[0], 1)

    def test_pending_only_extension_is_granted_once_and_survives_resume(self):
        self.pending()
        self.observe(self.plan(self.direct()), 'poll-1', 1000.0)
        extended = self.observe(self.plan(self.direct()), 'poll-2', 1121.0)
        self.assertEqual((extended['status'], extended['extended'], extended['deadline'], extended['original_deadline']),
                         ('pending', True, 1720.0, 1120.0))
        self.assertEqual(self.grants(), 1)
        # A resumed (fresh ledger connection) or composed observation reuses the same grant.
        resumed = self.observe(self.plan({'timeout_seconds': 3600, 'pending_extension_seconds': 3600,
                                          'max_pending_extensions': 1}), 'poll-3', 1500.0)
        self.assertEqual((resumed['deadline'], self.grants()), (1720.0, 1))
        # Configuration can shorten or disable it, never renew it.
        shorter = self.observe(self.plan({**self.direct(), 'pending_extension_seconds': 400}), 'poll-4', 1500.0)
        self.assertEqual(shorter['deadline'], 1520.0)
        with self.assertRaisesRegex(TimeoutError, 'exhausted'):
            self.observe(self.plan({**self.direct(), 'max_pending_extensions': 0}), 'poll-5', 1500.0)
        before = self.github.calls['observe_ci']
        with self.assertRaisesRegex(TimeoutError, 'exhausted'):
            self.observe(self.plan(self.direct()), 'poll-6', 1720.0)
        self.assertEqual((self.github.calls['observe_ci'], self.grants()), (before, 1), 'no second grant or poll')

    def test_a_settled_post_window_capture_is_reported_and_grants_no_extension(self):
        self.pending()
        self.observe(self.plan(self.direct()), 'poll-1', 1000.0)
        for conclusion, status in (('failure', 'failed'), ('success', 'success')):
            with self.subTest(conclusion=conclusion):
                self.github.checks = [{'id': '9', 'name': 'Test', 'status': 'completed', 'conclusion': conclusion,
                                       'run_id': '', 'job_id': '', 'attempt': 0}]
                result = self.observe(self.plan(self.direct()), 'late-' + conclusion, 1121.0)
                self.assertEqual((result['status'], result['extended'], result['deadline']), (status, False, 1120.0))
                self.assertEqual(self.grants(), 0)
        # Without an available extension the same late capture is a timeout.
        with self.assertRaisesRegex(TimeoutError, 'exhausted'):
            self.observe(self.plan({**self.direct(), 'max_pending_extensions': 0}), 'late-off', 1121.0)
        # A still-pending capture takes the one extension; a later settled one inside it is reported.
        self.pending()
        self.assertTrue(self.observe(self.plan(self.direct()), 'late-pending', 1122.0)['extended'])
        self.github.checks[0].update(status='completed', conclusion='success')
        result = self.observe(self.plan(self.direct()), 'in-extension', 1200.0)
        self.assertEqual((result['status'], result['extended'], self.grants()), ('success', True, 1))

    def test_interrupted_wait_resumes_the_original_window(self):
        self.pending()
        self.github.unavailable.add('observe_ci')
        with self.assertRaises(ConnectionError):
            self.observe(self.plan(self.direct()), 'poll-1', 1000.0)
        self.github.unavailable.clear()
        resumed = self.observe(self.plan(self.direct()), 'poll-2', 1100.0)
        self.assertEqual(resumed['deadline'], 1120.0, 'the interrupted poll already fixed the window')
        self.assertEqual(self.github.calls['observe_ci'], 2)

    def test_exhausted_extension_allowance_is_not_replenished_in_a_new_run_ledger_connection(self):
        self.pending()
        ledger = self.ledger()
        self.observe(self.plan(self.direct()), 'poll-1', 1000.0, ledger)
        self.observe(self.plan(self.direct()), 'poll-2', 1121.0, ledger)
        ledger.close()
        # Even with the window rows lost, the reservation alone forbids a second grant.
        fresh = self.ledger()
        fresh.db.execute("DELETE FROM deadlines WHERE name='ci-pending-extension:pr_shared'")
        with self.assertRaises(ValueError):
            fresh.reserve('ci-pending-extension:pr_shared', 'another-extension', 1)
        self.assertEqual(self.grants(), 1)

    # -- poll interval, absent-check grace and classification window -----------------------------

    def test_poll_interval_comes_from_the_validated_plan(self):
        self.pending()
        self.assertEqual(self.observe(self.plan(self.direct()), 'poll-1', 1000.0)['poll_interval'], '10',
                         'the composed default keeps the original delay')
        result = self.observe(self.plan({**self.direct(), 'poll_interval_seconds': 45}), 'poll-2', 1001.0)
        self.assertEqual(result['poll_interval'], '45')
        # ci-poll.yml sleeps for exactly this output; an invalid plan value never reaches it.
        poll = (fix_preflight.INSTALL / 'workflows/ci-poll.yml').read_text()
        self.assertIn('- sleep\n      - ${{ steps.ci.outputs.poll_interval }}\n', poll)
        for value in (0, 3601, '30', True):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'poll_interval_seconds'):
                self.observe(self.plan({**self.direct(), 'poll_interval_seconds': value}), 'bad', 1002.0)

    def test_absent_checks_become_no_checks_after_a_retained_grace(self):
        controls = {**self.direct(), 'no_checks_grace_seconds': 60}
        first = self.observe(self.plan(controls), 'poll-1', 1000.0)
        self.assertEqual((first['status'], first['pending'], first['ready']), ('pending', True, False))
        # A resumed observation (new ledger connection) with a larger grace keeps the original end.
        resumed = self.observe(self.plan({**controls, 'no_checks_grace_seconds': 600}), 'poll-2', 1061.0)
        self.assertEqual((resumed['status'], resumed['outcome'], resumed['pending'], resumed['failed'],
                          resumed['ready']), ('no_checks', 'no_checks', False, False, False))
        # A settled blocker: never a repairable failure and never CI success.
        self.assertEqual(ci.classify({'head': HEAD, 'checks': []})['status'], 'pending')
        # Checks that appear later are observed as usual.
        self.github.checks = [{'id': '9', 'name': 'Test', 'status': 'completed', 'conclusion': 'success',
                               'run_id': '', 'job_id': '', 'attempt': 0}]
        self.assertEqual(self.observe(self.plan(controls), 'poll-3', 1062.0)['status'], 'success')
        # A zero grace reports no_checks at once; without a grace absent checks stay pending until the deadline.
        self.github.checks = []
        self.assertEqual(self.observe(self.plan({**controls, 'no_checks_grace_seconds': 0}), 'poll-4', 1063.0,
                                      self.ledger('zero'))['status'], 'no_checks')
        self.assertEqual(self.observe(self.plan(self.direct(), run='none'), 'poll-5', 1000.0)['status'], 'pending')
        late = self.observe(self.plan(self.direct(), run='none'), 'poll-6', 1119.0)
        self.assertEqual(late['status'], 'pending')
        # no_checks is settled, so a post-window capture takes no pending-only extension.
        self.observe(self.plan(controls, run='late'), 'poll-7', 1000.0)
        result = self.observe(self.plan(controls, run='late'), 'poll-8', 1121.0)
        self.assertEqual((result['status'], result['extended']), ('no_checks', False))
        self.assertEqual(self.grants('late'), 0)

    def test_no_checks_never_satisfies_readiness_or_starts_a_repair(self):
        controls = {**self.direct(), 'no_checks_grace_seconds': 0}
        result = self.observe(self.plan(controls), 'poll-1', 1000.0)
        self.assertEqual((result['status'], result['ready'], result['failed'], result['repair']),
                         ('no_checks', False, False, False))

    def test_classification_window_is_retained_per_failed_attempt(self):
        self.github.failed(9, 2, 3)
        self.github.issue(8, declaration())
        controls = {**self.direct(), 'classification_timeout_seconds': 30}
        # The first observation opens the window and classifies inside it.
        self.assertEqual(self.observe(self.plan(controls), 'poll-1', 1000.0)['outcome'], 'known_flakes')
        reads = self.github.calls['request']
        # A resumed observation after the window ends neither renews it nor reads any evidence.
        late = self.observe(self.plan({**controls, 'classification_timeout_seconds': 3600}), 'poll-2', 1031.0)
        self.assertEqual((late['status'], late['rejected']),
                         ('failed', [{'check_id': '9', 'reason': 'classification window exhausted'}]))
        self.assertEqual(self.github.calls['request'], reads)
        # A rerun attempt is another exact attempt with its own window.
        self.github = CIGitHub()
        self.github.failed(9, 2, 3, attempt=2)
        self.github.issue(8, declaration())
        self.assertEqual(self.observe(self.plan(controls), 'poll-3', 1032.0)['status'], 'success')
        # Without a configured timeout classification is unbounded, as before.
        self.assertEqual(self.observe(self.plan(self.direct(), run='unbounded'), 'poll-4', 5000.0)['status'],
                         'success')

    def test_merge_bridge_window_belongs_to_the_exact_head_of_each_merge_request(self):
        """Review mode (main.yml merge_ci) keys the window by head: a later merge request is never stuck."""
        plan = {**self.plan(self.direct(), run='review_bridge'), 'mode': 'review'}
        self.pending()
        first = self.observe(plan, 'merge-1', 1000.0)
        self.assertEqual((first['status'], first['deadline']), ('pending', 1120.0))
        # The first request's wait ends: still pending after the window and its extension is a timeout.
        self.observe(plan, 'merge-2', 1121.0)
        with self.assertRaisesRegex(TimeoutError, 'deadline exhausted during observation'):
            self.observe(plan, 'merge-3', 1800.0)
        # A request the next day at the same head reports CI that has settled since; it waits no longer.
        self.github.checks = []
        self.github.passed(19, 2, 4, attempt=1)
        late = self.observe(plan, 'merge-4', 90000.0)
        self.assertEqual((late['status'], late['ready'], late['deadline']), ('success', True, 1720.0))
        self.github.checks[0]['conclusion'] = 'failure'
        self.assertTrue(self.observe(plan, 'merge-5', 90001.0)['failed'])
        self.pending()
        with self.assertRaisesRegex(TimeoutError, 'deadline exhausted during observation'):
            self.observe(plan, 'merge-6', 90002.0)
        # The author pushes a fix: a merge request of the new head gets that head's own window.
        self.github.head = 'b' * 40
        fresh = self.observe(plan, 'merge-7', 90003.0)
        self.assertEqual((fresh['status'], fresh['head'], fresh['deadline']), ('pending', 'b' * 40, 90123.0))
        names = [row[0] for row in self.ledger('review_bridge').db.execute('SELECT name FROM deadlines ORDER BY name')]
        self.assertEqual(names, ['ci-pending-extension:review_bridge:' + HEAD, 'ci:review_bridge:' + HEAD,
                                 'ci:review_bridge:' + 'b' * 40])

    def test_readiness_keeps_an_exhausted_classification_window(self):
        self.github.failed(9, 2, 3)
        controls = {**self.direct(), 'classification_timeout_seconds': 30}
        plan = self.plan(controls)
        observation = {'head': HEAD, 'checks': copy.deepcopy(self.github.checks), 'evidence': 'e'}
        # The bridge's wait opens the window and rejects the attempt once it ends, before its issue exists.
        self.observe(plan, 'poll-1', 1000.0)
        self.github.issue(8, declaration())
        late = self.observe(plan, 'poll-2', 1031.0)
        self.assertEqual((late['status'], late['rejected'][0]['reason']), ('failed', 'classification window exhausted'))
        reads = self.github.calls['request']
        # Readiness applies the same retained end, reads no evidence and opens nothing.
        window = ci.retained_classification_window(self.ledger(), plan)
        with patch('prfix.ci.time.time', return_value=1032.0):
            ready = ci.classify_current(self.github, plan, observation, window)
        self.assertEqual((ready['status'], ready['rejected']),
                         ('failed', [{'check_id': '9', 'reason': 'classification window exhausted'}]))
        self.assertEqual(self.github.calls['request'], reads)
        # An attempt whose window observation never opened is classified as a first observation would be.
        other = self.plan(controls, run='never_observed')
        fresh = ci.classify_current(self.github, other, observation,
                                    ci.retained_classification_window(self.ledger('never_observed'), other))
        self.assertEqual(fresh['status'], 'success')
        self.assertEqual(self.ledger('never_observed').db.execute('SELECT count(*) FROM deadlines').fetchone()[0], 0)

    def test_a_window_that_ends_during_verification_discards_the_proof(self):
        self.github.failed(9, 2, 3)
        self.github.failed(10, 4, 5)
        self.github.issue(8, declaration())
        controls = {**self.direct(), 'classification_timeout_seconds': 30}
        now = [1000.0]
        read = self.github.request

        def slow(method, path, payload=None):
            # Check 9's issue reread ends its window; check 10's window opens only when it is classified.
            if path.endswith('/issues/8') and now[0] == 1000.0:
                now[0] = 1040.0
            return read(method, path, payload)
        with patch.object(self.github, 'request', side_effect=slow), \
                patch('prfix.ci.time.time', side_effect=lambda: now[0]):
            result = ci.observe(self.github, self.plan(controls), self.ledger(), 'poll-1')
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['rejected'], [{'check_id': '9',
                                               'reason': 'classification window ended during verification'}])
        # Check 10's own window opened when it was classified, so only its own proof applies.
        self.assertEqual([proof['check_id'] for proof in result['classifications']], ['10'])
        # A later observation never applies check 9's evidence late.
        with patch('prfix.ci.time.time', return_value=1041.0):
            again = ci.observe(self.github, self.plan(controls), self.ledger(), 'poll-2')
        self.assertEqual([item['check_id'] for item in again['rejected']], ['9'])
        self.assertEqual(again['rejected'][0]['reason'], 'classification window exhausted')

    # -- issue-backed flakes ---------------------------------------------------------------------


    def test_observation_records_the_outcome_for_readiness(self):
        self.github.failed(9, 2, 3)
        self.github.issue(8, declaration())
        result = self.observe(self.plan(self.direct()), 'poll-1', 1000.0)
        self.assertEqual((result['status'], result['outcome'], result['ready']), ('success', 'known_flakes', True))
        self.github.issue(8, declaration(), state='closed')
        result = self.observe(self.plan(self.direct()), 'poll-2', 1001.0)
        self.assertEqual((result['status'], result['ready'], result['failed']), ('failed', False, True))


    # -- shared registry, fail-then-pass history and saved inspection ----------------------------

    def unaffirmed(self, number=8, signature='intermittent gateway timeout'):
        """A trusted issue that declares the exact context without affirming it as flaky."""
        body = {'workflow': WORKFLOW, 'job': 'Test', 'test': 'TestFlaky', 'signature': signature}
        self.github.issue(number, 'Tracking TestFlaky.\n```dk-flaky\n' + json.dumps(body) + '\n```\n')

    def registry(self, read_only=False):
        registry = Registry(self.root, read_only=read_only)
        self.addCleanup(registry.close)
        return registry

    def history(self):
        """PR 17 fails TestFlaky at HEAD, then a rerun attempt of the same run passes it."""
        self.github.failed(9, 2, 3)
        first = self.observe(self.plan(self.direct()), 'poll-1', 1000.0)
        self.assertEqual(first['status'], 'failed', 'no history yet: the declaration alone never waives')
        self.github.checks = []
        self.github.passed(19, 2, 4, attempt=2)
        second = self.observe(self.plan(self.direct()), 'poll-2', 1001.0)
        self.assertEqual((second['status'], second['registry']), ('success', {'recorded': 1, 'gaps': []}))
        # Another PR of the base repository fails the same test with the same signature at its own head.
        self.github.head = OTHER_HEAD
        self.github.checks = []
        self.github.failed(29, 5, 6, head=OTHER_HEAD)

    def test_fail_then_pass_at_one_commit_nominates_a_flake_for_another_pr(self):
        self.unaffirmed()
        self.history()
        calls = Counter(self.github.calls)
        result = self.observe(self.plan(self.direct(), run='pr_other', pr=OTHER_PR), 'poll-3', 1002.0,
                              self.ledger_for(OTHER_PR, 'pr_other'))
        self.assertEqual((result['status'], result['outcome'], result['rejected']), ('success', 'known_flakes', []))
        [proof] = result['classifications']
        self.assertEqual((proof['check_id'], proof['run_id'], proof['attempt']), ('29', '5', 1))
        [history] = [item for item in proof['evidence'] if item['kind'] == 'same-commit-fail-pass']
        self.assertEqual((history['failure']['head'], history['failure']['run_id'], history['failure']['attempt'],
                          history['pass']['head'], history['pass']['run_id'], history['pass']['attempt']),
                         (HEAD, '2', 1, HEAD, '2', 2))
        # Verification reread both saved exact attempts and their logs.
        delta = self.github.calls - calls
        self.assertEqual((delta['actions/attempts'], delta['job_logs']), (2, 1))
        # Readiness uses the same saved history through a read-only registry and saves nothing.
        before = self.registry().page(PR['repository'])['total']
        readiness = ci.classify_current(self.github, {**self.plan(), 'pr': OTHER_PR},
                                        {'head': OTHER_HEAD, 'checks': copy.deepcopy(self.github.checks)},
                                        registry=self.registry(read_only=True))
        self.assertEqual(readiness['status'], 'success')
        self.assertEqual(self.registry().page(PR['repository'])['total'], before)



    def test_a_successful_attempt_that_names_no_saved_failure_is_read_once(self):
        self.github.failed(9, 2, 3)
        self.observe(self.plan(self.direct()), 'poll-1', 1000.0)
        self.github.checks = []
        self.github.passed(19, 2, 4, attempt=2, lines=['--- PASS: TestOther (0.01s)'])
        first = self.observe(self.plan(self.direct()), 'poll-2', 1001.0)
        self.assertEqual(first['registry'], {'recorded': 0, 'gaps': []})
        reads = Counter(self.github.calls)
        self.observe(self.plan(self.direct()), 'poll-3', 1002.0)
        delta = self.github.calls - reads
        self.assertEqual((delta['job_logs'], delta['actions/attempts'], delta['actions/jobs']), (0, 0, 0))
        # A new saved failure of that job at the head is worth reading the same attempt again.
        self.github.failed(10, 5, 6, lines=['=== RUN   TestOther', '    other.go:3: boom', '--- FAIL: TestOther (0.1s)',
                                             'FAIL', 'exit status 1'])
        self.observe(self.plan(self.direct()), 'poll-4', 1003.0)
        self.assertEqual(self.github.calls['job_logs'] - reads['job_logs'], 0, 'the failure is saved after passes')
        again = self.observe(self.plan(self.direct()), 'poll-5', 1004.0)
        self.assertEqual((self.github.calls['job_logs'] - reads['job_logs'], again['registry']['recorded']), (1, 1))

    def test_saved_observations_are_inspected_without_github_reads(self):
        self.unaffirmed()
        self.history()
        calls = Counter(self.github.calls)
        context = {'workflow': WORKFLOW, 'job': 'Test', 'test': 'TestFlaky'}
        page = ci_flakes.saved(self.registry(read_only=True), 'GitHub.com/Owner/Repo', context=context, limit=1)
        self.assertEqual((page['saved'], page['verified'], page['waives'], page['authority'], page['total'],
                          page['next_offset']), (True, False, False, 'none', 2, 1))
        self.assertEqual((page['items'][0]['outcome'], page['items'][0]['run_id'], page['items'][0]['attempt']),
                         ('fail', '2', 1))
        self.assertIn('intermittent gateway timeout', page['items'][0]['lines'])
        rest = ci_flakes.saved(self.registry(read_only=True), PR['repository'], context=context, offset=1)
        self.assertEqual(([item['outcome'] for item in rest['items']], rest['next_offset']), (['pass'], None))
        other = ci_flakes.saved(self.registry(read_only=True), 'github.com/owner/other')
        self.assertEqual((other['items'], other['total']), ([], 0))
        self.assertEqual(self.github.calls, calls, 'saved inspection reads nothing from GitHub')
        for arguments, path in (({'repository': 'owner/repo'}, 'repository'),
                                ({'context': {'workflow': WORKFLOW}}, 'context'),
                                ({'limit': 101}, 'limit')):
            with self.subTest(path=path), self.assertRaises(admission.AdmissionError) as raised:
                ci_flakes.saved(self.registry(read_only=True), **{'repository': PR['repository'], **arguments})
            self.assertTrue(raised.exception.path.startswith(path))
        # Without a state namespace there is nothing saved, and nothing is created.
        empty = tempfile.TemporaryDirectory(prefix='cfw registry ')
        self.addCleanup(empty.cleanup)
        with patch.dict('os.environ', {'CF_WORKFLOWS_STATE': empty.name}):
            self.assertEqual(ci_flakes.saved(Registry(self.root, read_only=True), PR['repository'])['total'], 0)
        self.assertEqual(list(Path(empty.name).iterdir()), [])

    def ledger_for(self, pr, run):
        ledger = Ledger(self.root, run, pr['url'])
        self.ledgers.append(ledger)
        return ledger

# -- Fork workflow approval ---------------------------------------------------------------------------

class ForkGitHub(PublicationGitHub):
    """Adds the head's pull_request run listing, run reads, attempt jobs, pending deployments and approval."""

    def __init__(self, head, target, **kwargs):
        super().__init__(head, target, **kwargs)
        self.runs, self.jobs = {}, Counter()
        self.head = head

    def gate(self, ident, **changes):
        self.runs[ident] = {'id': ident, 'run_attempt': 1, 'event': 'pull_request', 'head_sha': self.head,
                            'status': 'action_required', 'conclusion': 'action_required',
                            'repository': {'full_name': 'owner/repo'}, 'head_repository': {'full_name': 'contributor/repo'},
                            'head_branch': 'change', 'pull_requests': [], 'path': WORKFLOW + '@refs/pull/7/merge',
                            **changes}

    def pages(self, path, key=None):
        self.calls['pages'] += 1
        if path != f'repos/owner/repo/actions/runs?event=pull_request&head_sha={self.head}' or key != 'workflow_runs':
            raise AssertionError('unconfigured fixture route: pages ' + path)
        return [copy.deepcopy(run) for run in self.runs.values() if run['head_sha'] == self.head]

    def request(self, method, path, payload=None):
        match = re.fullmatch(r'repos/owner/repo/actions/runs/(\d+)(/approve|/attempts/(\d+)/jobs\?per_page=100|'
                             r'/pending_deployments)?', path)
        if not match:
            return super().request(method, path, payload)
        self.calls['actions'] += 1
        run = self.runs[int(match[1])]
        if match[2] == '/approve' and method == 'POST':
            self.calls['write'] += 1
            self.calls['approve'] += 1
            if self.fault == 'before':
                raise OSError('fixture response lost before effect')
            run.update(status='queued', conclusion=None)
            self.jobs[(run['id'], run['run_attempt'])] = 2
            self._lose()
            return {}
        if method != 'GET':
            raise AssertionError(f'unconfigured fixture route: {method} {path}')
        if match[2] is None:
            return copy.deepcopy(run)
        if match[2] == '/pending_deployments':
            return []
        return {'total_count': self.jobs[(run['id'], int(match[3]))], 'jobs': []}


class ForkApproval(Helpers):
    RUN = 'review_fixture'

    def setUp(self):
        super().setUp()
        self.github = ForkGitHub(self.commit, self.target)
        self.github.git_head = self.commit

    def review(self, authorizations=None, permissions=None, findings=()):
        authorizations = {'approve_fork_ci': grant('fork')} if authorizations is None else authorizations
        permissions = {'approve_fork_ci': True} if permissions is None else permissions
        result, plan = self.plan([{'stage': 'reviews'}], ['review'], authorizations, permissions, 'review', self.RUN)
        ledger = self.ledger(plan)
        self.reviewed(plan, ledger, list(findings))
        return result, plan, ledger

    def fork_barrier(self, plan, ledger):
        """main.yml fork_ci: publication-barrier.yml with selector fork_ci, then publication.yml per item."""
        listing = publishing.publication_list(self.root, self.github, ledger, plan, {'kind': 'fork_ci'})
        return listing, [self.publish(plan, ledger, item) for item in listing['items']]

    def test_complete_review_approves_each_eligible_run_attempt_once(self):
        self.github.gate(41)
        self.github.gate(42, run_attempt=2)
        self.github.gate(43, status='completed', conclusion='success')  # Already ran.
        self.github.gate(44, head_repository={'full_name': 'owner/repo'})  # Not from the fork.
        self.github.gate(45, head_sha='e' * 40)  # An earlier head.
        result, plan, ledger = self.review()
        self.assertTrue(result['fork_ci_authorized'])
        self.assertFalse(result['approval_authorized'] or result['findings_authorized'] or result['merge_authorized'])
        listing, receipts = self.fork_barrier(plan, ledger)
        self.assertEqual([item['payload'] for item in listing['items']],
                         [{'run_id': 41, 'attempt': 1}, {'run_id': 42, 'attempt': 2}])
        self.assertEqual((self.github.calls['approve'], self.writes()), (2, 2))
        for receipt in receipts:
            self.assertEqual(receipt['receipt']['kind'], 'approve_fork_ci')
            self.assertTrue(receipt['receipt']['result']['executing'])
        # Nothing is gated any more: a rerun of the barrier is the verified no-op and writes nothing.
        again, _ = self.fork_barrier(plan, ledger)
        self.assertEqual((again['items'], again['noop']), ([], True))
        self.assertEqual((self.writes(), self.native['audience']), (2, 2))
        # Fork approval establishes neither PR approval nor merge readiness.
        self.assertEqual(publishing.approval_proposal(self.root, self.github, ledger, plan, {}),
                         {'invoke': False, 'proposal': {}})
        self.assertEqual(publishing.merge_proposal(self.root, self.github, ledger, plan, {}),
                         {'invoke': False, 'proposal': {}})

    def test_merge_bridge_approves_fork_runs_then_merges_only_after_ci_succeeds(self):
        self.github.gate(41)
        result, plan, ledger = self.review({'merge': grant('merge'), 'approve_fork_ci': grant('fork')},
                                           {'merge': True, 'approve_fork_ci': True})
        self.assertTrue(result['merge_authorized'] and result['fork_ci_authorized'])
        # main.yml fork_ci, then merge_ci: the approved run is executing, so CI is pending.
        listing, receipts = self.fork_barrier(plan, ledger)
        self.assertEqual(([item['payload'] for item in listing['items']], self.github.calls['approve']),
                         ([{'run_id': 41, 'attempt': 1}], 1))
        self.github.ci = {'status': 'in_progress', 'conclusion': None}
        waiting = ci.observe(self.github, plan, ledger, 'merge-ci-1')
        self.assertEqual((waiting['pending'], waiting['ready']), (True, False))
        self.assertFalse(publishing.merge_proposal(self.root, self.github, ledger, plan, {})['invoke'])
        # A failed run settles the wait without readiness: nothing merges.
        self.github.ci = {'status': 'completed', 'conclusion': 'failure'}
        self.assertEqual(ci.observe(self.github, plan, ledger, 'merge-ci-2')['failed'], True)
        self.assertFalse(publishing.merge_proposal(self.root, self.github, ledger, plan, {})['invoke'])
        self.github.ci = {'status': 'completed', 'conclusion': 'success'}
        self.assertTrue(ci.observe(self.github, plan, ledger, 'merge-ci-3')['ready'])
        final = publishing.merge_proposal(self.root, self.github, ledger, plan, {})
        self.assertTrue(final['invoke'], final)
        self.assertEqual(self.publish(plan, ledger, final['proposal'])['receipt']['kind'], 'merge')
        self.assertEqual((self.github.calls['approve'], self.writes()), (1, 2))
        # A wait still pending when its head's retained window ends fails merge_ci, so nothing merges.
        self.github.ci = {'status': 'in_progress', 'conclusion': None}
        with patch('prfix.ci.time.time', return_value=time.time() + 86400 * 2):
            with self.assertRaises(TimeoutError):
                ci.observe(self.github, plan, ledger, 'merge-ci-4')

    def test_no_gated_run_is_the_verified_noop(self):
        _, plan, ledger = self.review()
        listing, receipts = self.fork_barrier(plan, ledger)
        self.assertEqual((listing['items'], listing['noop'], listing['blockers'], receipts), ([], True, [], []))
        self.assertEqual((self.github.calls['pages'], self.writes()), (1, 0))

    def test_other_publication_or_merge_authority_never_implies_fork_approval(self):
        self.github.gate(41)
        others = {'post_findings': grant('post'), 'approve_pr': grant('approve'), 'merge': grant('merge')}
        _, plan, ledger = self.review(others, {key: True for key in others})
        listing = publishing.publication_list(self.root, self.github, ledger, plan, {'kind': 'fork_ci'})
        self.assertEqual((listing['items'], listing['blockers']),
                         ([], ['fork approval needs its own explicit authorization']))
        manual = {'id': 'manual', 'kind': 'approve_fork_ci', 'head': self.commit, 'target': self.target,
                  'payload': {'run_id': 41, 'attempt': 1}, 'sources': ['x']}
        with self.assertRaisesRegex(PublicationError, 'not a current eligible fork approval'):
            publishing.publication_prepare(self.root, self.github, ledger, plan, {'proposal': manual})
        with self.assertRaisesRegex(PublicationError, 'explicit user authorization required for approve_fork_ci'):
            publishing._publication(self.root, self.github, ledger, plan).prepare(manual)
        # The grant without the permission is denied too.
        _, plan, ledger = self.review(permissions={})
        self.assertEqual(publishing.fork_ci_proposals(self.root, self.github, ledger, plan)['blockers'],
                         ['configured permission forbids approve_fork_ci'])
        self.assertEqual((self.github.calls['pages'], self.writes()), (0, 0))

    def test_incomplete_unclean_draft_or_own_review_blocks_before_any_intent(self):
        self.github.gate(41)
        _, plan, ledger = self.review(findings=[self.finding('inline', 'Not covered by a test.', 'diff',
                                                             path='code.py', line=1, side='RIGHT')])
        self.assertIn('approval needs complete clean independent review',
                      publishing.fork_ci_proposals(self.root, self.github, ledger, plan)['blockers'])
        result, plan = self.plan([{'stage': 'reviews'}], ['review'], {'approve_fork_ci': grant('fork')},
                                 {'approve_fork_ci': True}, 'review', 'review_unverified')
        ledger = self.ledger(plan)
        self.execute(plan, ledger, 'review', 'agent_' + '7' * 32, self.report())
        self.assertFalse(publishing.fork_ci(self.root, self.github, ledger, plan)['ready'], 'no verifier yet')
        self.github.evidence['metadata']['draft'] = True
        _, plan, ledger = self.review()
        self.assertIn('fork approval needs a non-draft PR',
                      publishing.fork_ci_proposals(self.root, self.github, ledger, plan)['blockers'])
        self.github.evidence['metadata']['draft'] = False
        self.github.evidence['metadata']['user'] = {'id': 1, 'login': 'maintainer'}
        _, plan, ledger = self.review()
        self.assertIn('the authenticated account never approves its own PR',
                      publishing.fork_ci_proposals(self.root, self.github, ledger, plan)['blockers'])
        self.assertEqual((self.github.calls['pages'], self.writes()), (0, 0))
        self.assertEqual(ledger.db.execute('SELECT count(*) FROM publication_intents').fetchone()[0], 0)

    def test_ambiguous_association_blocks_every_approval(self):
        self.github.gate(41)
        self.github.gate(42, pull_requests=[{'number': 8}])
        _, plan, ledger = self.review()
        listing, receipts = self.fork_barrier(plan, ledger)
        self.assertEqual((listing['items'], receipts), ([], []))
        self.assertEqual(listing['blockers'], ['workflow run 42: ambiguous pull request association'])
        self.assertEqual(self.writes(), 0)

    def test_a_moved_attempt_blocks_the_intent_without_a_write(self):
        self.github.gate(41)
        _, plan, ledger = self.review()
        [item] = publishing.publication_list(self.root, self.github, ledger, plan, {'kind': 'fork_ci'})['items']
        prepared = publishing.publication_prepare(self.root, self.github, ledger, plan, {'proposal': item})
        self.github.jobs[(41, 1)] = 3  # Someone else approved it after preparation.
        verdict = self.report(audience={'fingerprint': prepared['fingerprint'], 'suitable': True,
                                        'audience': 'Repository maintainers', 'evidence': ['code']})
        with self.assertRaises(Drift):
            publishing.publication_execute(self.root, self.github, ledger, plan,
                                           {'id': prepared['id'], 'agent': AUDIENCE[0], 'report': verdict})
        state = ledger.db.execute('SELECT state FROM publication_intents WHERE id=?', (prepared['id'],)).fetchone()[0]
        self.assertEqual((state, self.writes()), ('blocked', 0))

    def test_lost_responses_are_reconciled_and_an_uncertain_approval_is_never_resent(self):
        for fault in ('before', 'after'):
            with self.subTest(fault=fault):
                self.github.calls.clear()
                self.github.runs.clear()
                self.github.gate(41)
                self.RUN = 'review_' + fault
                _, plan, ledger = self.review()
                self.github.fault = fault
                with self.assertRaises(OSError):
                    self.fork_barrier(plan, ledger)
                self.github.fault = None
                if fault == 'before':
                    for _ in range(2):
                        # Only the retained original is listed, for read-only reconciliation.
                        listing = publishing.publication_list(self.root, self.github, ledger, plan, {'kind': 'fork_ci'})
                        self.assertEqual(len(listing['items']), 1)
                        with self.assertRaisesRegex(PublicationError, 'unresolved'):
                            self.fork_barrier(plan, ledger)
                    self.assertFalse(publishing.fork_ci(self.root, self.github, ledger, plan)['ready'])
                else:
                    _, [receipt] = self.fork_barrier(plan, ledger)
                    self.assertTrue(receipt['receipt']['result']['executing'])
                    self.assertEqual(self.fork_barrier(plan, ledger)[0]['items'], [])
                self.assertEqual(self.github.calls['approve'], 1)

    def test_dk_pr_fix_plans_never_list_or_prepare_fork_approval(self):
        with self.assertRaisesRegex(ValueError, 'fork workflow approval belongs to incoming review'):
            prepare(self.root, {'pr': 'https://github.com/owner/repo/pull/7', 'instructions': 'Fix it.',
                                'logical_run': 'fix_fixture', 'authorizations': {}},
                    {'tasks': [], 'finalizers': [], 'reviewers': [], 'mode': 'fix',
                     'permissions': {'approve_fork_ci': True}}, 'exec-1', self.github, self.definitions)
        self.github.evidence['metadata']['user'] = {'id': 1, 'login': 'maintainer'}
        _, plan = self.plan(['describe-pr'], [], {'approve_fork_ci': grant('fork')}, {}, 'fix', 'fix_fixture')
        ledger = self.ledger(plan)
        with self.assertRaisesRegex(PublicationError, 'belongs to incoming review'):
            publishing.publication_list(self.root, self.github, ledger, plan, {'kind': 'fork_ci'})
        self.assertEqual(self.github.calls['pages'], 0)


class InstalledRouting(Helpers):
    """The installed prepare repeats dk-ci's and dk-ci-approve's routing before any session or effect."""

    def setUp(self):
        super().setUp()
        self.github = ForkGitHub(self.commit, self.target)
        self.github.git_head = self.commit

    def entry(self, entry, tasks, reviewers, authorizations, permissions, mode, repairs=0):
        table = {name: dict(admission.BUNDLED_ADAPTERS[name]) for name in ('read-feedback', 'review', 'describe-pr')}
        controls = {'tasks': tasks, 'finalizers': [], 'reviewers': reviewers, 'adapters': table, 'accounts': [],
                    'settings': {}, 'resources': [], 'turns': 8, 'mode': mode, 'permissions': permissions,
                    'limits': {**admission.DEFAULTS['limits'], 'ci_repairs_per_cycle': repairs}, 'entry': entry}
        request = {'pr': 'https://github.com/owner/repo/pull/7', 'instructions': 'Run the entry.',
                   'logical_run': 'pr_' + entry.replace('-', '_') + '_' + mode, 'authorizations': authorizations}
        return prepare(self.root, request, controls, 'exec-1', self.github, self.definitions)

    def test_dk_ci_runs_exactly_its_observation_preset(self):
        self.github.evidence['metadata']['user'] = {'id': 1, 'login': 'maintainer'}
        result = self.entry('dk-ci', [{'stage': 'ci'}], [], {}, {}, 'fix')
        self.assertEqual([stage['kind'] for stage in result['stages']], ['ci'])
        self.assertFalse(result['recovery_authorized'])
        cases = [
            (([{'stage': 'ci'}], [], {'rerun_ci': grant('rerun')}, {'rerun_ci': True}, 'fix'), {}, 'observes only'),
            (([{'stage': 'ci'}], [], {}, {}, 'fix'), {'repairs': 5}, 'exactly one CI stage'),
            ((['describe-pr', {'stage': 'ci'}], [], {}, {}, 'fix'), {}, 'exactly one CI stage'),
            (([{'stage': 'ci'}], [], {}, {'push_commits': True}, 'fix'), {}, 'exactly one CI stage'),
            ((['read-feedback', {'stage': 'reviews'}], ['review'], {}, {}, 'review'), {}, 'fix mode only'),
        ]
        for arguments, changes, message in cases:
            with self.subTest(message=message, arguments=arguments):
                with self.assertRaisesRegex(ValueError, re.escape(message)):
                    self.entry('dk-ci', *arguments, **changes)
        self.assertEqual((self.writes(), self.native), (0, Counter()))

    def test_dk_ci_approve_runs_exactly_its_fork_ci_preset(self):
        review = (['read-feedback', {'stage': 'reviews'}], ['review'])
        result = self.entry('dk-ci-approve', *review, {'approve_fork_ci': grant('fork')},
                            {'approve_fork_ci': True}, 'review')
        self.assertTrue(result['fork_ci_authorized'])
        self.assertFalse(result['merge_authorized'] or result['approval_authorized'] or result['findings_authorized'])
        cases = [
            ((*review, {}, {}, 'review'), 'explicit authorization'),
            ((*review, {'post_findings': grant('p')}, {'post_findings': True}, 'review'),
             'belongs to cf-workflows:dk-pr-review-post'),
            ((*review, {'merge': grant('m')}, {'merge': True}, 'review'), 'belongs to cf-workflows:dk-pr-publish'),
            ((*review, {'approve_fork_ci': grant('f'), 'merge': grant('m')}, {'approve_fork_ci': True}, 'review'),
             'belongs to cf-workflows:dk-pr-publish'),
            ((*review, {'approve_fork_ci': grant('f')}, {}, 'fix'), 'review mode only'),
            (([{'stage': 'reviews'}], ['review'], {'approve_fork_ci': grant('f')}, {}, 'review'),
             'exactly its fork-ci preset'),
        ]
        for arguments, message in cases:
            with self.subTest(message=message):
                with self.assertRaisesRegex(ValueError, re.escape(message)):
                    self.entry('dk-ci-approve', *arguments)
        self.assertEqual((self.writes(), self.native), (0, Counter()))


# -- Flaky-test discovery -------------------------------------------------------------------------------

def git(repo, *args):
    return subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True, text=True).stdout


FLAKY = ['=== RUN   TestFlaky', '    client.go:17: intermittent gateway timeout', '--- FAIL: TestFlaky (0.10s)']
BROKEN = ['--- FAIL: TestBroken (0.20s)']


def report(**overrides):
    def write(task):
        tests = []
        for item in task['context']['tests']:
            entry = {key: item[key] for key in ('workflow', 'job', 'test', 'status')}
            entry['observations'] = item['observations'][:1]
            if item['links']:
                entry['issue'] = item['links'][0]['issue']
            tests.append(entry)
        body = {'summary': 'Flaky-test evidence from the bounded scan.', 'tests': tests, 'gaps': []}
        for key, change in overrides.items():
            body[key] = change(body[key]) if callable(change) else change
        return body
    return session(write)


class FlakeFixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='cfw ci flakes ')
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name) / 'target repo'
        self.repo.mkdir()
        git(self.repo, 'init', '-q')
        (self.repo / 'AGENTS.md').write_text('Keep CI evidence exact.\n')
        self.engine = Engine()
        self.deployment = {'controller': {'run-timeout': '2h'},
                           'execution': {'mode': 'container', 'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
                           'agents': {'codex': {'provider': 'fixture-provider', 'sandbox': 'workspace-write'}}}
        self.github = FlakeGitHub()
        self.github.run(31, [(301, FLAKY), (302, BROKEN)])
        self.github.run(32, [(303, FLAKY)], attempt=2)
        self.github.issues = [{'number': 8, 'state': 'open', 'title': 'Flaky', 'body': declaration(),
                               'html_url': 'https://github.com/owner/repo/issues/8'},
                              {'number': 9, 'state': 'open', 'title': 'PR', 'body': declaration(test='TestBroken'),
                               'html_url': 'https://github.com/owner/repo/pull/9', 'pull_request': {}}]

    def inspect(self, *sessions, **changes):
        self.transport = EngineTransport(self.engine, sessions=sessions)
        arguments = {'request': {'repository': 'github.com/owner/repo', 'instructions': 'Scan CI for flaky tests.'},
                     'deployment': self.deployment, 'repository': self.repo, 'now': 1_700_000_000.0, **changes}
        result = ci_flakes.inspect(transport=self.transport, github=self.github, **arguments)
        self.assertLessEqual(set(self.transport.calls), {'capabilities', 'native_session'})
        self.assertEqual(git(self.repo, 'status', '--porcelain'), '?? AGENTS.md\n', 'nothing written')
        return result


class FlakeDiscovery(FlakeFixture):
    def test_linked_and_candidate_contexts_come_only_from_verified_evidence(self):
        result = self.inspect(report())
        self.assertEqual((result['status'], result['covered'], result['waives'], result['authority']),
                         ('complete', True, False, 'none'), result.get('blockers'))
        tests = {item['test']: item for item in result['tests']}
        self.assertEqual((tests['TestFlaky']['status'], tests['TestFlaky']['issue']),
                         ('linked', 'https://github.com/owner/repo/issues/8'))
        self.assertEqual((tests['TestBroken']['status'], tests['TestBroken']['issue']), ('candidate', None))
        self.assertEqual(result['evidence']['runs'], 2)
        self.assertEqual(self.github.calls, Counter(request=4, runs=1, jobs=2, logs=3, issues=1))
        [task] = self.transport.tasks
        self.assertEqual((task['role'], task['skills'], task['writes'], task['publication'], task['adapter']),
                         ('leaf', [], False, False, 'inspect-flakes'))
        observed = {item['test']: item['observations'] for item in task['context']['tests']}
        self.assertEqual(observed['TestFlaky'], ['31:1:301:TestFlaky', '32:2:303:TestFlaky'])
        self.assertEqual(self.engine.sessions['inspect'], 1)


    def test_failed_reads_block_and_quiet_history_needs_no_session(self):
        self.github.broken.add('listing')
        result = self.inspect()
        self.assertEqual((result['status'], result['blockers']), ('incomplete', ['evidence read failed: ConnectionError']))
        self.assertEqual(self.transport.calls['native_session'], 0)
        self.github = FlakeGitHub()
        result = self.inspect()
        self.assertEqual((result['status'], result['tests'], result['covered']), ('complete', [], True))
        self.assertEqual(self.transport.calls['native_session'], 0)


    def test_the_entry_has_no_authority(self):
        result = self.inspect(request={'repository': 'github.com/owner/repo', 'instructions': 'Scan.',
                                       'authorizations': {'create_issue': grant('issue')}})
        self.assertEqual((result['status'], result['admission']['error']['path']), ('rejected', 'request.authorizations'))
        result = self.inspect(targets=[{'workflow': WORKFLOW, 'job': 'Test', 'test': 'TestFlaky'}])
        self.assertEqual(result['status'], 'rejected')
        self.assertEqual((self.github.calls, self.transport.calls), (Counter(), Counter()))


class InstalledFlakes(FlakeFixture):
    """helpers/prfix/flakes.py through the action-v1 entry point, the way workflows/flakes.yml calls it."""

    NAMES = ('PAGE', 'MAX_PAGES', 'NAMED_FAILURE', 'TIMESTAMP', 'DECLARATION', 'CONTEXT', 'MAX_CONTEXTS', 'Incomplete',
             'check_targets', '_page', '_failed_tests', 'declarations', 'collect', 'check_report', 'saved', 'check_selection')
    PR = 'https://github.com/owner/repo/pull/17'

    def setUp(self):
        super().setUp()
        git_fixture.isolate(self)
        self.reference = git_fixture.stage_request(self, {'pr': self.PR, 'instructions': 'Scan CI for flaky tests.'})
        self.keys = Counter()

    @staticmethod
    def definitions(path):
        source = Path(path).read_text()
        result = {}
        for node in ast.parse(source).body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                result[node.name] = ast.get_source_segment(source, node)
            elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
                result[node.targets[0].id] = ast.get_source_segment(source, node)
        return result

    def call(self, operation, payload, key=None, phase='execute'):
        import action
        if key is None:
            self.keys[operation] += 1
            key = f'{operation}:{self.keys[operation]}'
        request = {'protocol': 'action-v1', 'phase': phase, 'input': {'operation': operation, 'payload': payload},
                   'context': {'operation_key': key, 'execution_fingerprint': 'exec-1'}}
        return action.handle('invoke', request, self.repo, self.github)

    def run_workflow(self, session=None, options=None, targets=()):
        """The flakes.yml jobs in order; session(task_input) stands in for the agent/run step."""
        snapshot = self.call('snapshot_request', {'request': self.reference})['result']['output']
        collected = self.call('flakes_collect', {'snapshot': snapshot['snapshot'], 'options': options or {},
                                                 'targets': list(targets)})['result']['output']
        ran = {'status': 'skipped', 'agent': None, 'output': None}
        if collected['session']:
            self.assertIsNotNone(session, 'a session was expected')
            self.native = getattr(self, 'native', 0) + 1
            ran = {'status': 'succeeded', 'agent': 'agent_' + '1' * 32, 'output': session(collected['task_input'])}
        result = self.call('flakes_check', {'collected': collected, 'session': ran})['result']['output']
        return collected, result

    @staticmethod
    def written(**overrides):
        def write(task_input):
            tests = [{**{key: item[key] for key in ('workflow', 'job', 'test', 'status')},
                      'observations': item['observations'][:1],
                      'issue': item['links'][0]['issue'] if item['links'] else None, 'note': None}
                     for item in task_input['tests']]
            body = {'summary': 'Flaky-test evidence from the bounded scan.', 'tests': tests, 'gaps': []}
            for key, change in overrides.items():
                body[key] = change(body[key])
            return body
        return write

    def test_installed_checks_are_the_library_checks_verbatim(self):
        from prfix import flakes as installed
        copied, original = self.definitions(installed.__file__), self.definitions(ci_flakes.__file__)
        for name in self.NAMES:
            with self.subTest(name=name):
                self.assertEqual(copied[name], original[name])
        entry, adapter = entries.ENTRIES['dk-ci-flakes'], admission.ENTRY_ADAPTERS['inspect-flakes']
        self.assertEqual((installed.ROLE_PROMPT, installed.ASSIGNMENT, installed.CHECKLIST, installed.OPTIONS),
                         (entry['role_prompt'], adapter['assignment'], adapter['checklist'], entry['options']))
        self.assertEqual(installed.RULES, entry['rules'])

    def test_installed_workflow_links_only_verified_contexts_and_checks_the_report(self):
        collected, result = self.run_workflow(self.written())
        self.assertEqual((result['status'], result['covered'], result['waives'], result['authority']),
                         ('complete', True, False, 'none'), result.get('blockers'))
        tests = {item['test']: item for item in result['tests']}
        self.assertEqual((tests['TestFlaky']['status'], tests['TestFlaky']['issue']),
                         ('linked', 'https://github.com/owner/repo/issues/8'))
        self.assertEqual((tests['TestBroken']['status'], tests['TestBroken']['issue']), ('candidate', None))
        self.assertTrue(collected['prompt'].startswith(entries.ENTRIES['dk-ci-flakes']['role_prompt']))
        self.assertEqual(self.github.calls, Counter(request=4, runs=1, jobs=2, logs=3, issues=1))
        # A lost response is answered from the retained result, never read again.
        snapshot = self.call('snapshot_request', {'request': self.reference})['result']['output']
        again = self.call('flakes_collect', {'snapshot': snapshot['snapshot'], 'options': {}, 'targets': []},
                          key='flakes_collect:1', phase='reconcile')['result']['output']
        self.assertEqual((again, self.github.calls['request']), (collected, 4))
        self.assertEqual(self.native, 1)

    def test_installed_report_cannot_link_drop_or_invent_evidence(self):
        # One actual action-boundary failure proves rule errors propagate. The
        # library and installed rule share all field permutations in unit tests.
        _, result = self.run_workflow(self.written(tests=lambda tests: tests[:1]))
        self.assertEqual((result['status'], result['tests']), ('incomplete', []))
        self.assertTrue(result['blockers'])

    def test_installed_failed_reads_block_and_quiet_history_runs_no_session(self):
        self.github.broken.add('listing')
        collected, result = self.run_workflow()
        self.assertEqual((collected['session'], collected['evidence']), (False, None))
        self.assertEqual((result['status'], result['blockers']), ('incomplete', ['evidence read failed: ConnectionError']))
        self.github = FlakeGitHub()
        collected, result = self.run_workflow()
        self.assertFalse(collected['session'])
        self.assertEqual((result['status'], result['tests'], result['covered']), ('complete', [], True))
        # The check refuses a session that ran without an observed context.
        with self.assertRaisesRegex(ValueError, 'no session runs'):
            self.call('flakes_check', {'collected': collected, 'session': {'status': 'succeeded', 'agent': 'x',
                                                                           'output': {}}})
        for options, message in (({'window': 3}, 'unsupported option'), ({'max_runs': 0}, 'unsupported value')):
            with self.subTest(options=options):
                with self.assertRaisesRegex(ValueError, message):
                    self.run_workflow(options=options)

    def test_installed_preflight_declares_its_inputs_and_needs_a_pull_request(self):
        home = Path(self.repo).parent / 'home'
        self.transport = EngineTransport(self.engine, sessions=())
        arguments = {'deployment': self.deployment, 'repository': self.repo, 'transport': self.transport,
                     'home': home}
        result = ci_flakes.installed_preflight(request={'pr': self.PR, 'instructions': 'Scan CI.'},
                                               options={'max_runs': 7}, **arguments)
        self.assertEqual(result['preflight'], 'admitted', result.get('error'))
        self.assertEqual(result['installation']['entry'], 'workflows/flakes.yml')
        self.assertEqual(result['inputs']['options'], {'lookback_days': 30, 'max_runs': 7, 'max_issues': 500})
        self.assertEqual((result['inputs']['targets'], set(result['inputs'])),
                         ([], {'request', 'options', 'targets', 'turns'}))
        descriptor = (fix_preflight.INSTALL / 'plugin.yaml').read_text()
        self.assertIn('  - name: dk-ci-flakes\n    path: skills/dk-ci-flakes/SKILL.md\n    workflow: workflows/flakes.yml\n',
                      descriptor)
        body = (fix_preflight.INSTALL / 'workflows/flakes.yml').read_text()
        for key in result['inputs']:
            self.assertRegex(body, rf'\n      {key}:\n')
        for operation in ('flakes_snapshot_request', 'flakes_collect', 'flakes_check'):
            self.assertIn(f'operation: {operation}\n', body)
        self.assertIn('select: leaf\n', body)
        self.assertFalse(home.exists(), 'preflight writes nothing')
        # Historical selector ID retained; repository admission now has dedicated target tests.
        for request, path in (({'pr': self.PR, 'instructions': 'Scan.',
                               'authorizations': {'create_issue': grant('i')}}, 'request.authorizations'),):
            with self.subTest(path=path):
                rejected = ci_flakes.installed_preflight(request=request, **arguments)
                self.assertEqual((rejected['preflight'], rejected['error']['path']), ('rejected', path))
        self.assertEqual(self.github.calls, Counter())


if __name__ == '__main__':
    unittest.main()
