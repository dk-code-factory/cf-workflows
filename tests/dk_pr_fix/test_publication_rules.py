"""Publication decisions on literal intents and narrow accepted/read ports."""
import copy
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import tests.dk_pr_fix
from prfix.core import digest, identity
from prfix.publication import Publication, PublicationError, repository_merge_requirements
from .test_publication import (FakeGitHub, HEAD, BASE, OTHER, MERGE, AUTH, GRANTS,
                               PERMISSION_INPUTS, review_page, review_request)


class PublicationRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('publication rule crossed I/O boundary: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        self.pr = identity('https://github.com/o/r/pull/7')
        self.provider = FakeGitHub()
        self.plan = dict(logical_run='fixture', pr=self.pr, instructions='Original exact instruction',
                         authorizations=copy.deepcopy(GRANTS), options={'permissions': {key: True for key in PERMISSION_INPUTS}})
        self.ready = dict(ready=True, head=HEAD, target=BASE, clean_review=True, verified=True,
                          ci={'head': HEAD, 'success': True}, evidence=['accepted:live'])
        self.sources = Mock(side_effect=lambda source: source.startswith('accepted:'))
        self.readiness = Mock(side_effect=lambda intent: copy.deepcopy(self.ready))
        self.publication = Publication(object(), self.provider, Path('/unit/workspace'), self.plan,
                                       readiness=self.readiness, source_validator=self.sources)

    def intent(self, kind='reply', payload=None):
        action, permission = {'reply': ('reply', 'reply_to_feedback'), 'reply_inline': ('reply', 'reply_to_feedback'),
                              'merge': ('merge', 'merge'), 'resolve_thread': ('resolve_thread', 'resolve_threads')}[kind]
        return dict(run='fixture', pr=self.pr, kind=kind, pr_id=700, head=HEAD, lease=HEAD, target=BASE,
            branch='feature', head_repository='o/r', actor_id=11,
            payload={'body': 'Fixed with a regression fixture.'} if payload is None else payload,
            authorization=copy.deepcopy(AUTH), action=action, permission=permission, sources=['accepted:report-1'],
            discussion=digest({'comments': [], 'reviews': [], 'inline': [], 'threads': []}), before={'comment_ids': []})

    def saved(self, intent):
        return dict(id='op-1', fingerprint=digest(intent), intent=intent, state='pending', receipt=None, response=None)

    def audience(self, intent):
        return dict(fingerprint=digest(intent), suitable=True, audience='PR participants', evidence=['accepted:audience-1'])

    def test_valid_reply_gate_checks_source_ports_without_dispatch_or_storage(self):
        intent = self.intent()
        self.assertIsNone(self.publication._gate(intent, self.provider.ev, self.audience(intent)))
        self.assertEqual(self.sources.call_args_list, [unittest.mock.call('accepted:report-1'), unittest.mock.call('accepted:audience-1')])
        self.assertEqual(self.provider.writes, [])

    def test_actor_incoming_discussion_head_target_and_audience_drift_block(self):
        intent = self.intent()
        original = copy.deepcopy(self.provider.ev)
        for mutation in (
            lambda ev: ev['viewer'].update(id=99),
            lambda ev: ev['metadata']['head'].update(sha=OTHER),
            lambda ev: ev['metadata']['base'].update(sha=OTHER),
            lambda ev: ev['comments'].append({'id': 99, 'body': 'new', 'user': {'id': 12}})):
            ev = copy.deepcopy(original); mutation(ev)
            with self.subTest(mutation=mutation), self.assertRaises(PublicationError):
                self.publication._gate(intent, ev, self.audience(intent))
        with self.assertRaisesRegex(PublicationError, 'exact payload fingerprint'):
            self.publication._gate(intent, original, {**self.audience(intent), 'fingerprint': 'wrong'})
        self.assertEqual(self.provider.writes, [])

    def test_authority_permission_and_source_are_checked(self):
        proposal = dict(kind='reply', head=HEAD, target=BASE, payload={'body': 'Fixed'}, sources=['accepted:report-1'])
        original = copy.deepcopy(self.plan)
        for action in (
            lambda: self.plan['authorizations'].clear(),
            lambda: self.plan['options']['permissions'].update(reply_to_feedback=False),
            lambda: setattr(self.publication, 'source_validator', lambda source: False)):
            action()
            with self.subTest(action=action), self.assertRaises((PublicationError, ValueError)):
                self.publication.prepare(proposal)
            self.plan.clear(); self.plan.update(copy.deepcopy(original))
            self.publication.source_validator = self.sources
        self.assertEqual(self.provider.calls, [])

    def test_edited_receipt_actor_invalidates_exact_checkpoint(self):
        intent = self.intent()
        saved = self.saved(intent)
        reply = {'id': 123, 'body': intent['payload']['body'], 'user': {'id': 11}}
        self.provider.ev['comments'] = [reply]
        receipt = dict(id='op-1', fingerprint=digest(intent), run='fixture', kind='reply', pr=self.pr['url'],
            head=HEAD, actor_id=11, result=reply, evidence=['read-only exact service reconciliation'])
        self.assertTrue(self.publication._validate_receipt(saved, receipt, self.provider.ev))
        self.assertFalse(self.publication._validate_receipt(saved, {**receipt, 'actor_id': 999}, self.provider.ev))
        self.provider.ev['comments'] = []
        self.assertFalse(self.publication._validate_receipt(saved, receipt, self.provider.ev))

    def test_thread_resolution_cannot_use_general_reply(self):
        inline = self.intent('reply_inline', {'body': 'Fixed', 'comment_id': 15})
        reply = {'id': 124, 'in_reply_to_id': 15, 'body': 'Fixed', 'user': {'id': 11}}
        self.provider.ev['inline'] = [{'id': 15, 'body': 'Please fix', 'user': {'id': 21}}, reply]
        thread = {'id': 'thread15', 'isResolved': False, 'comments': {'nodes': [{'databaseId': 15}]}}
        self.provider.ev['threads'] = [thread]
        saved = self.saved(inline)
        saved['state'] = 'applied'
        saved['receipt'] = dict(id='op-1', fingerprint=digest(inline), run='fixture', kind='reply_inline', pr=self.pr['url'],
            head=HEAD, actor_id=11, result=reply, evidence=['read-only exact service reconciliation'])
        resolve = self.intent('resolve_thread', {'thread_id': 'thread15', 'reply_operation': 'op-1'})
        with patch.object(self.publication, '_load', return_value=saved) as retained:
            self.assertEqual(self.publication._check_resolution(resolve, self.provider.ev), thread)
            retained.assert_called_once_with('op-1')
            saved['intent'] = self.intent()
            with self.assertRaisesRegex(PublicationError, 'inline answer'):
                self.publication._check_resolution(resolve, self.provider.ev)

    def test_merge_requires_separate_authority_and_exact_fresh_readiness(self):
        intent = self.intent('merge', {'merge_method': 'merge'})
        self.plan['authorizations'].pop('merge')
        with self.assertRaisesRegex(PublicationError, 'authorization'): self.publication._authorization('merge')
        self.plan['authorizations']['merge'] = copy.deepcopy(AUTH)
        self.assertIsNone(self.publication._merge_gate(intent, self.provider.ev))
        self.readiness.assert_called_once_with(intent)
        for key, value in (('head', OTHER), ('target', OTHER), ('clean_review', False), ('verified', False),
                           ('ready', False), ('ci', {'head': OTHER, 'success': True}), ('ci', {'head': HEAD, 'success': False})):
            original = copy.deepcopy(self.ready)
            self.ready[key] = value
            with self.subTest(key=key, value=value), self.assertRaises(PublicationError):
                self.publication._merge_gate(intent, self.provider.ev)
            self.ready.clear(); self.ready.update(original)
        self.assertEqual(self.provider.writes, [])

    def test_merge_reconciliation_rejects_wrong_actor_and_parents(self):
        intent = self.intent('merge', {'merge_method': 'merge'})
        saved = self.saved(intent)
        self.provider.ev['metadata'].update(state='closed', merged=True, merge_commit_sha=MERGE, merged_by={'id': 11})
        original = self.provider.request
        def request(method, path, payload=None):
            if path == 'repos/o/r/compare/' + BASE + '...' + OTHER:
                self.assertEqual(method, 'GET')
                return {'status': 'diverged', 'behind_by': 1}
            return original(method, path, payload)
        with patch.object(self.provider, 'request', side_effect=request):
            self.assertEqual(self.publication._observe(saved, self.provider.ev)['outcome'], 'completed')
            self.provider.ev['metadata']['merged_by']['id'] = 99
            self.assertEqual(self.publication._observe(saved, self.provider.ev)['outcome'], 'unknown')
            self.provider.ev['metadata']['merged_by']['id'] = 11
            self.provider.parents = [OTHER, HEAD]
            self.assertEqual(self.publication._observe(saved, self.provider.ev)['outcome'], 'unknown')
            self.provider.parents = [BASE, HEAD]
            self.assertEqual(self.publication._observe(saved, self.provider.ev)['outcome'], 'completed')
        self.assertEqual(self.provider.writes, [])
