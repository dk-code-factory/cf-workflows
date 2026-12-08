"""Provisional identity, capture and reuse rules with literal snapshots and narrow readers."""
import copy
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from tests import dk_pr_fix  # noqa: F401 (installed helper import path only)
from prfix import app, capture
from prfix.core import identity

PR_URL = 'https://github.com/owner/repo/pull/7'
PR = identity(PR_URL)
HEAD, METADATA, BASE, LOCAL = 'a' * 40, 'b' * 40, 'c' * 40, 'd' * 40


def identities(current=False):
    return {'current': current, 'pin': HEAD, 'metadata_head': HEAD if current else METADATA,
            'git_head': None if current else HEAD, 'mismatched': [] if current else ['head'],
            **({} if current else {'reason': 'PR metadata has not reached its Git revision.'})}


def snapshot():
    return {'pr': PR, 'head': HEAD, 'target': BASE, 'local_head': HEAD, 'author_id': 1, 'actor_id': 1,
            'head_repository': 'github.com/owner/repo', 'head_branch': 'fix', 'target_branch': 'main',
            'target_tree': '1' * 40, 'base_tree': '2' * 40, 'local_tree': '3' * 40,
            'diff': 'diff', 'discussion': 'discussion', 'instructions': 'original instructions',
            'settings': 'settings', 'history': 'history', 'ci_settings': 'ci',
            'resource_digests': {'rules': 'r' * 64}, 'definition_digests': {'leaf': 'f' * 64},
            'identities': identities()}


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('provisional rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)


class IdentityRules(IsolatedRules):
    def test_pull_ref_requires_the_exact_pr_and_full_commit_object(self):
        provider = Mock(spec=['pull_ref'])
        valid = {'ref': 'refs/pull/7/head', 'object': {'type': 'commit', 'sha': HEAD}}
        provider.pull_ref.return_value = valid
        self.assertEqual(capture._pull_ref(provider, PR), HEAD)
        provider.pull_ref.assert_called_once_with(PR)
        for ref, message in (({'ref': 'refs/pull/8/head', 'object': {'type': 'commit', 'sha': HEAD}}, 'another PR'),
                             ({'ref': 'refs/pull/7/head', 'object': {'type': 'tag', 'sha': HEAD}}, 'corrupt'),
                             ({'ref': 'refs/pull/7/head', 'object': {'type': 'commit', 'sha': HEAD[:12]}}, 'corrupt'),
                             ({'ref': 'refs/pull/7/head'}, 'corrupt')):
            with self.subTest(ref=ref), self.assertRaisesRegex(ValueError, message):
                provider.pull_ref.return_value = ref
                capture._pull_ref(provider, PR)
        provider.pull_ref.side_effect = RuntimeError('gh exited with status 1')
        with self.assertRaisesRegex(RuntimeError, 'status 1'):
            capture._pull_ref(provider, PR)

    def test_pin_accepts_metadata_lag_only_when_the_checkout_covers_the_pr_git_ref(self):
        provider = Mock(spec=['pull_ref'])
        provider.pull_ref.return_value = {'ref': 'refs/pull/7/head', 'object': {'type': 'commit', 'sha': HEAD}}
        revision, actual = capture._pin(Path('/unit/repository'), provider, PR, {}, METADATA, HEAD)
        self.assertEqual((revision, actual['current'], actual['metadata_head'], actual['git_head']),
                         (HEAD, False, METADATA, HEAD))
        for git_head in (METADATA, BASE):
            with self.subTest(git_head=git_head), self.assertRaisesRegex(ValueError, 'retained local commit'):
                provider.pull_ref.return_value['object']['sha'] = git_head
                capture._pin(Path('/unit/repository'), provider, PR, {}, METADATA, HEAD)
        provider.pull_ref.reset_mock()
        revision, actual = capture._pin(Path('/unit/repository'), provider, PR, {}, HEAD, HEAD)
        self.assertTrue(actual['current'])
        provider.pull_ref.assert_not_called()

    def test_only_exact_retained_local_or_split_chains_cover_another_checkout_revision(self):
        provider = Mock(spec=['pull_ref'])
        provider.pull_ref.return_value = {'ref': 'refs/pull/7/head', 'object': {'type': 'commit', 'sha': HEAD}}
        with patch.object(capture, '_git', return_value='') as git:
            revision, actual = capture._pin(Path('/unit/repository'), provider, PR,
                {'allow_local_head': LOCAL, 'local_chain': [HEAD]}, METADATA, LOCAL)
            self.assertEqual(revision, HEAD)
            self.assertFalse(actual['current'])
            git.assert_called_once_with(Path('/unit/repository'), 'merge-base', '--is-ancestor', HEAD, LOCAL)
        with self.assertRaisesRegex(ValueError, 'retained local commit'):
            capture._pin(Path('/unit/repository'), provider, PR,
                         {'allow_local_head': BASE, 'local_chain': [HEAD]}, METADATA, LOCAL)
        revision, _ = capture._pin(Path('/unit/repository'), provider, PR,
            {'allow_split_head': LOCAL, 'split_origins': [HEAD]}, METADATA, LOCAL)
        self.assertEqual(revision, HEAD)

    def test_foreign_or_mutable_metadata_is_rejected_before_git_reads(self):
        evidence = {'metadata': {'html_url': PR_URL, 'number': 7, 'head': {'sha': HEAD}, 'base': {'sha': BASE}},
                    'viewer': {}}
        provider = Mock(spec=['capture'])
        provider.capture.side_effect = lambda pr: copy.deepcopy(evidence)
        plan = {'pr': PR}
        with patch.object(Path, 'resolve', lambda path, **kw: path), patch.object(capture, '_git') as git:
            evidence['metadata']['html_url'] = PR_URL.replace('/7', '/8')
            with self.assertRaisesRegex(ValueError, 'another PR'):
                capture.capture(Path('/unit/repository'), provider, plan)
            evidence['metadata']['html_url'] = PR_URL
            evidence['metadata']['head']['sha'] = 'not-a-sha'
            with self.assertRaisesRegex(ValueError, 'immutable'):
                capture.capture(Path('/unit/repository'), provider, plan)
            git.assert_not_called()

    def test_github_transport_reads_only_the_exact_pr_git_ref(self):
        transport = capture.GitHub(Path('/unit/repository'))
        with patch.object(capture.GitHub, 'request', return_value={'ref': 'refs/pull/7/head'}) as request:
            transport.pull_ref(PR)
        request.assert_called_once_with('GET', 'repos/owner/repo/git/ref/pull/7/head')


class ReuseRules(IsolatedRules):
    def test_reconciliation_status_does_not_invalidate_the_same_analyzed_revision(self):
        original = snapshot()
        task = {'id': 'inspect', 'kind': 'inspection', 'definition': 'leaf', 'resources': []}
        previous = capture.fingerprint(original, task)
        original['identities'] = identities(True)
        self.assertEqual(capture.fingerprint(original, task), previous)
        original['local_tree'] = 'new tree'
        self.assertNotEqual(capture.fingerprint(original, task), previous)

    def test_same_tree_new_revision_refreshes_only_head_sensitive_work(self):
        original = snapshot()
        ordinary = {'id': 'inspect', 'kind': 'inspection', 'definition': 'leaf', 'resources': []}
        headed = {**ordinary, 'id': 'headed', 'head_sensitive': True}
        changed = {**original, 'head': LOCAL, 'local_head': LOCAL, 'identities': identities(True)}
        self.assertEqual(capture.fingerprint(original, ordinary), capture.fingerprint(changed, ordinary))
        self.assertNotEqual(capture.fingerprint(original, headed), capture.fingerprint(changed, headed))

    def test_changed_rules_refresh_only_occurrences_using_them_and_discussion_refreshes_everyone(self):
        original = snapshot()
        ordinary = {'id': 'inspect', 'kind': 'inspection', 'definition': 'leaf', 'resources': []}
        ruled = {**ordinary, 'id': 'ruled', 'resources': ['rules']}
        changed = copy.deepcopy(original)
        changed['resource_digests']['rules'] = 'changed rules'
        self.assertEqual(capture.fingerprint(original, ordinary), capture.fingerprint(changed, ordinary))
        self.assertNotEqual(capture.fingerprint(original, ruled), capture.fingerprint(changed, ruled))
        changed['discussion'] = 'new discussion'
        for task in (ordinary, ruled):
            self.assertNotEqual(capture.fingerprint(original, task), capture.fingerprint(changed, task))


class ReconciliationRules(IsolatedRules):
    def test_current_identity_guard_and_provisional_record(self):
        observed = snapshot()
        self.assertEqual(app.provisional(observed), {'provisional': True, 'reason': observed['identities']['reason'],
            'pin': HEAD, 'mismatched': {'head': {'metadata': METADATA, 'git': HEAD}}})
        with self.assertRaisesRegex(app.ProvisionalIdentity, 'CI repair is withheld'):
            app.require_current(observed, 'CI repair')
        observed['identities'] = identities(True)
        self.assertIsNone(app.require_current(observed, 'CI repair'))
        self.assertEqual(app.provisional(observed), {'provisional': False})

    def test_retained_wait_counts_are_capped_and_only_explicit_grants_add_capacity(self):
        ledger = Mock(spec=['db', 'granted'])
        used, original, extra = 0, None, 0
        def query(sql, args):
            self.assertEqual(args, ('identity-reconciliation:' + HEAD,))
            cursor = Mock()
            cursor.fetchone.return_value = (used,) if 'SUM(amount)' in sql else original
            return cursor
        ledger.db.execute.side_effect = query
        ledger.granted.side_effect = lambda name: extra
        self.assertEqual(app.reconciliation(ledger, identities()), {'allowance': 'identity-reconciliation:' + HEAD,
            'attempts': 0, 'limit': 5, 'exhausted': False})
        for used, original, extra, limit, exhausted in ((5, (100,), 0, 5, True), (5, (5,), 1, 6, False),
                                                       (3, (2,), 0, 2, True)):
            with self.subTest(used=used, original=original, extra=extra):
                value = app.reconciliation(ledger, identities())
                self.assertEqual((value['limit'], value['exhausted']), (limit, exhausted))
