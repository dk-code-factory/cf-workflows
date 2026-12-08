"""Publication identity, observation and merge gate rules use memory values and reader ports."""
import copy
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from tests import dk_pr_fix  # noqa: F401 (exposes installed production helpers only)
from prfix.core import digest, identity
from prfix.publication import (EXTENSIONS, PERMISSION_INPUTS, SCOPES, SUPPORTED, Publication, PublicationError,
                               Drift, _discussion, repository_merge_requirements)

HEAD, BASE, OTHER, MERGE = 'a' * 40, 'b' * 40, 'c' * 40, 'd' * 40
AUTH = {'request_id': 'user-1', 'instruction': 'Publish exactly what was accepted.', 'source': 'chat:1'}
PR = identity('https://github.com/o/r/pull/7')


def review_request(kind='User', name='alice'):
    reviewer = {'__typename': kind, 'id': kind + '_' + name}
    reviewer.update({'login': name} if kind == 'User' else {'slug': name, 'organization': {'login': 'o'}})
    return {'id': 'request_' + reviewer['id'], 'requestedReviewer': reviewer}


def review_page(nodes=(), total=None, next_cursor=None):
    return {'totalCount': len(nodes) if total is None else total, 'nodes': list(nodes),
            'pageInfo': {'hasNextPage': next_cursor is not None, 'endCursor': next_cursor}}


def live_values():
    return {'metadata': {'id': 700, 'number': 7, 'state': 'open', 'merged': False, 'draft': False,
             'mergeable': True, 'mergeable_state': 'clean', 'title': 'Before', 'body': 'Old description',
             'head': {'sha': HEAD, 'ref': 'feature', 'repo': {'full_name': 'o/r'}}, 'base': {'sha': BASE}},
            'viewer': {'id': 11, 'login': 'maintainer'}, 'comments': [], 'reviews': [], 'inline': [], 'threads': []}


def ready_values():
    return {'ready': True, 'complete': True, 'head': HEAD, 'target': BASE, 'clean_review': True,
            'verified': True, 'ci': {'head': HEAD, 'success': True}, 'evidence': ['accepted:live']}


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('unit rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        self.publisher = object.__new__(Publication)
        self.publisher.pr = PR
        self.publisher.repo = 'repos/o/r'
        self.publisher.pr_path = 'repos/o/r/pulls/7'
        self.publisher.provider = Mock(spec=['request'])
        self.publisher.plan = {'logical_run': 'run', 'authorizations': {action: AUTH for action, _ in SCOPES.values()},
                               'options': {'permissions': dict.fromkeys(PERMISSION_INPUTS, True)}}
        self.live = live_values()

    def saved(self, kind, payload):
        action, permission = SCOPES[kind]
        intent = {'run': 'run', 'kind': kind, 'head': HEAD, 'lease': HEAD, 'target': BASE, 'actor_id': 11,
                  'pr_id': 700, 'branch': 'feature', 'head_repository': 'o/r', 'action': action,
                  'permission': permission, 'authorization': AUTH, 'payload': payload,
                  'sources': ['accepted:report'], 'before': {}, 'discussion': _discussion(self.live)}
        return {'id': 'operation', 'fingerprint': digest(intent), 'intent': intent}


class AuthorityAndBinding(IsolatedRules):
    def test_unavailable_kinds_and_disabled_defaults_deny_without_service_calls(self):
        for kind in SCOPES:
            self.assertEqual(self.publisher._kind(kind), kind)
            self.assertEqual(self.publisher._authorization(kind), AUTH)
            self.publisher._permission(kind)
        for kind in (None, [], 'undeclared'):
            with self.subTest(kind=kind), self.assertRaises(PublicationError):
                self.publisher._kind(kind)
        for kind, owner in EXTENSIONS.items():
            with self.assertRaisesRegex(PublicationError, owner):
                self.publisher._kind(kind)
        for permissions, grants, message in (({}, None, 'permission forbids'),
                                             (None, {'iterate': AUTH}, 'authorization required'),
                                             (None, {}, 'authorization required')):
            plan = copy.deepcopy(self.publisher.plan)
            if permissions is not None:
                plan['options']['permissions'] = permissions
            if grants is not None:
                plan['authorizations'] = grants
            self.publisher.plan = plan
            for kind in SUPPORTED:
                with self.subTest(kind=kind, message=message), self.assertRaisesRegex(PublicationError, message):
                    self.publisher.prepare({'kind': kind, 'head': HEAD, 'target': BASE,
                                            'payload': {}, 'sources': ['accepted:report']})
        with self.assertRaisesRegex(PublicationError, 'APPROVE|approve_pr'):
            self.publisher._payload('submit_review', {'event': 'APPROVE', 'body': 'Verified finding.', 'comments': []})
        self.publisher.provider.request.assert_not_called()

    def test_dispatch_binding_rejects_each_changed_field_and_grant(self):
        original = self.saved('edit_pr', {'title': 'After'})
        original['intent']['before'] = {'title': 'Before'}
        original['fingerprint'] = digest(original['intent'])
        self.publisher.source_validator = lambda source: source.startswith('accepted:')
        audience = {'fingerprint': original['fingerprint'], 'suitable': True, 'audience': 'PR participants',
                    'evidence': ['accepted:audience']}
        self.publisher._gate(original['intent'], self.live, audience)
        mutations = {
            'head': lambda: self.live['metadata']['head'].update(sha=OTHER),
            'target': lambda: self.live['metadata']['base'].update(sha=OTHER),
            'actor': lambda: self.live['viewer'].update(id=99),
            'numeric PR': lambda: self.live['metadata'].update(id=701),
            'discussion': lambda: self.live['comments'].append({'id': 5, 'body': 'new', 'user': {'id': 3}}),
            'source': lambda: setattr(self.publisher, 'source_validator', lambda source: False),
            'permission': lambda: self.publisher.plan['options']['permissions'].update(edit_pr=False),
            'authority': lambda: self.publisher.plan['authorizations'].update(edit_pr={**AUTH, 'request_id': 'user-2'}),
            'withdrawn': lambda: self.publisher.plan['authorizations'].pop('edit_pr'),
            'field': lambda: self.live['metadata'].update(title='Edited by someone else'),
            'deleted fork': lambda: self.live['metadata']['head'].update(repo=None)}
        plan = copy.deepcopy(self.publisher.plan)
        for name, mutate in mutations.items():
            with self.subTest(name=name):
                self.live = live_values()
                self.publisher.plan = copy.deepcopy(plan)
                self.publisher.source_validator = lambda source: source.startswith('accepted:')
                mutate()
                with self.assertRaises(Drift):
                    self.publisher._gate(original['intent'], self.live, audience)
        self.publisher.provider.request.assert_not_called()


class ObservationRules(IsolatedRules):
    def test_cleared_pr_body_reported_as_null_is_observed(self):
        saved = self.saved('edit_pr', {'body': ''})
        self.live['metadata']['body'] = None
        result = self.publisher._observe(saved, self.live)
        self.assertEqual(result['outcome'], 'completed')
        self.assertEqual(result['result']['result'], {'body': ''})
        self.assertTrue(self.publisher._validate_receipt(saved, result['result'], self.live))
        self.live['metadata']['body'] = 'changed'
        self.assertEqual(self.publisher._observe(saved, self.live)['outcome'], 'unknown')

    def test_review_request_is_observed_under_canonical_login_case(self):
        saved = self.saved('request_review', {'reviewers': ['Alice'], 'team_reviewers': ['Core-Team']})
        self.publisher.provider.request.return_value = {'users': [{'login': 'alice'}], 'teams': [{'slug': 'core-team'}]}
        result = self.publisher._observe(saved, self.live)
        self.assertEqual(result['outcome'], 'completed')
        self.publisher.provider.request.assert_called_once_with('GET', 'repos/o/r/pulls/7/requested_reviewers', None)
        self.publisher.provider.request.return_value = {'users': [], 'teams': []}
        self.assertEqual(self.publisher._observe(saved, self.live)['outcome'], 'unknown')

    def test_applied_rerun_receipt_ignores_later_run_progress(self):
        saved = self.saved('ci_rerun', {'run_id': 14, 'attempt': 1, 'reason': 'Verified failure'})
        run = {'id': 14, 'head_sha': HEAD, 'run_attempt': 2, 'status': 'queued'}
        self.publisher.provider.request.side_effect = lambda *args: copy.deepcopy(run)
        receipt = self.publisher._observe(saved, self.live)['result']
        run.update(status='in_progress', updated_at='later')
        self.assertTrue(self.publisher._validate_receipt(saved, receipt, self.live))
        run['run_attempt'] = 3
        self.assertFalse(self.publisher._validate_receipt(saved, receipt, self.live))

    def test_applied_merge_receipt_ignores_later_pr_activity(self):
        saved = self.saved('merge', {'merge_method': 'merge'})
        self.live['metadata'].update(state='closed', merged=True, merge_commit_sha=MERGE, merged_by={'id': 11})
        commit = {'sha': MERGE, 'parents': [{'sha': BASE}, {'sha': HEAD}]}
        self.publisher.provider.request.return_value = commit
        receipt = self.publisher._observe(saved, self.live)['result']
        self.live['metadata'].update(comments=3, updated_at='later')
        self.assertTrue(self.publisher._validate_receipt(saved, receipt, self.live))
        self.live['metadata']['merged_by']['id'] = 99
        self.assertFalse(self.publisher._validate_receipt(saved, receipt, self.live))

    def test_merge_onto_advanced_base_requires_ancestry_evidence(self):
        saved = self.saved('merge', {'merge_method': 'merge'})
        self.live['metadata'].update(state='closed', merged=True, merge_commit_sha=MERGE, merged_by={'id': 11})
        advanced = 'e' * 40
        for status, outcome in (('ahead', 'completed'), ('diverged', 'unknown')):
            with self.subTest(status=status):
                def read(method, path, payload):
                    if path == 'repos/o/r/git/commits/' + MERGE:
                        return {'sha': MERGE, 'parents': [{'sha': advanced}, {'sha': HEAD}]}
                    self.assertEqual(path, f'repos/o/r/compare/{BASE}...{advanced}')
                    return {'status': status, 'behind_by': 0 if status == 'ahead' else 1}
                self.publisher.provider.request.side_effect = read
                self.assertEqual(self.publisher._observe(saved, self.live)['outcome'], outcome)


class MergeRequirements(IsolatedRules):
    def setUp(self):
        super().setUp()
        self.state = {'headRefOid': HEAD, 'isDraft': False, 'mergeable': 'MERGEABLE',
                      'mergeStateStatus': 'CLEAN', 'reviewDecision': 'APPROVED'}
        self.page = review_page()
        self.publisher.provider.request.side_effect = self.read

    def read(self, method, path, payload):
        self.assertEqual((method, path), ('POST', 'graphql'))
        return {'data': {'repository': {'pullRequest': {**self.state, 'reviewRequests': self.page}}}}

    def check(self):
        return repository_merge_requirements(self.publisher.provider, PR, self.live['metadata'], HEAD)


    def test_missing_malformed_or_unavailable_request_enumeration_holds(self):
        self.check()
        for page in (None, {}, review_page(total=1), review_page(next_cursor='page2'),
                     review_page([{'id': 'r', 'requestedReviewer': {'__typename': 'Bot', 'id': 'b'}}])):
            with self.subTest(page=page), self.assertRaisesRegex(PublicationError, 'review request'):
                self.page = page
                self.check()
        self.publisher.provider.request.side_effect = OSError('request enumeration unavailable')
        with self.assertRaisesRegex(OSError, 'enumeration unavailable'):
            self.check()

    def test_review_decision_must_be_complete_and_satisfied(self):
        for decision in ('APPROVED', None):
            self.state['reviewDecision'] = decision
            self.check()
        for decision in ('REVIEW_REQUIRED', 'CHANGES_REQUESTED', '', 'UNKNOWN'):
            with self.subTest(decision=decision), self.assertRaisesRegex(PublicationError, 'review decision'):
                self.state['reviewDecision'] = decision
                self.check()
        del self.state['reviewDecision']
        with self.assertRaisesRegex(PublicationError, 'incomplete'):
            self.check()

    def test_incomplete_independent_review_verification_or_ci_holds(self):
        intent = self.saved('merge', {'merge_method': 'merge'})['intent']
        ready = ready_values()
        self.publisher.readiness = lambda intent: copy.deepcopy(ready)
        self.publisher._merge_gate(intent, self.live)
        self.publisher.provider.request.reset_mock()
        for change, pattern in (({'ready': False}, 'incomplete'), ({'clean_review': False}, 'independent'),
                                ({'verified': False}, 'independent'), ({'ci': {'head': HEAD, 'success': False}}, 'CI'),
                                ({'ci': {'head': OTHER, 'success': True}}, 'CI'), ({'head': OTHER}, 'another head'),
                                ({'target': OTHER}, 'another head'), ({'evidence': []}, 'evidence')):
            with self.subTest(change=change), self.assertRaisesRegex(PublicationError, pattern):
                ready = {**ready_values(), **change}
                self.publisher._merge_gate(intent, self.live)
        self.publisher.provider.request.assert_not_called()
        ready = ready_values()
        self.publisher._merge_gate(intent, self.live)
        self.publisher.provider.request.assert_called_once()
