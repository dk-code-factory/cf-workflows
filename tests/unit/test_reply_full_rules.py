"""Original reply publication and finite service rules over explicit memory values."""
import copy
import unittest
from unittest.mock import patch

from tests import dk_pr_fix  # noqa: F401 (installed helper imports)
from tests import test_public_entry_reply_full as full
from prfix.core import digest
from prfix.publication import Publication, PublicationError, _discussion


service = full.service
POST = ['api', '--hostname', 'github.com', '--method', 'POST',
    'repos/fixture/one-leaf/issues/17/comments', '--include', '--input', '-']
COMMENTS = ['api', '--hostname', 'github.com', '--method', 'GET',
    'repos/fixture/one-leaf/issues/17/comments?per_page=100&page=1']


def values():
    payload = {'body': 'Literal source-backed reply.'}
    contract = {'payload': payload, 'reply': {'id': 401, 'body': payload['body'],
        'user': {'id': 1, 'login': 'fixture'}, 'html_url': 'https://github.com/fixture/one-leaf/pull/17#issuecomment-401'}}
    manifest = {'get': {COMMENTS[5]: [{'id': 400, 'body': 'Original question.'}], 'user': {'id': 1}},
        'graphql': {'input': {'query': 'literal input'}, 'result': {'data': {}}}, 'logs': {}}
    return contract, manifest, {'version': 1, 'posts': 0, 'reply': None}


def gate_values():
    authority = {'request_id': 'fixture-reply', 'instruction': 'Answer the exact comment.', 'source': 'fixture:grant'}
    publisher = object.__new__(Publication)
    publisher.plan = {'authorizations': {'reply': copy.deepcopy(authority)},
        'options': {'permissions': {'reply_to_feedback': True}}}
    publisher.source_validator = lambda reference: reference.startswith('accepted:')
    live = {'metadata': {'id': 17, 'state': 'open', 'merged': False,
        'head': {'sha': 'a' * 40, 'ref': 'topic', 'repo': {'full_name': 'fixture/one-leaf'}},
        'base': {'sha': 'b' * 40}}, 'viewer': {'id': 1},
        'comments': [{'id': 400, 'body': 'Original question.'}]}
    intent = {'id': 'original-reply', 'kind': 'reply', 'action': 'reply', 'permission': 'reply_to_feedback',
        'authorization': authority, 'lease': 'a' * 40, 'target': 'b' * 40,
        'branch': 'topic', 'head_repository': 'fixture/one-leaf', 'actor_id': 1, 'pr_id': 17,
        'sources': ['accepted:producer'], 'discussion': _discussion(live),
        'source': {'kind': 'comment', 'id': 400, 'fingerprint': digest(live['comments'][0])},
        'payload': {'body': 'Literal source-backed reply.'}}
    audience = {'fingerprint': digest(intent), 'suitable': True, 'audience': 'PR participants',
        'evidence': ['accepted:independent-audience']}
    return publisher, intent, live, audience


class ReplyFullRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('reply rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)

    def test_disabled_permission_never_posts(self):
        publisher, intent, live, audience = gate_values()
        publisher._gate(intent, live, audience)
        for permissions in ({}, {'reply_to_feedback': False}, {'reply_to_feedback': 1}, {'resolve_threads': True}):
            publisher.plan['options']['permissions'] = permissions
            with self.subTest(permissions=permissions), self.assertRaisesRegex(PublicationError, 'configured permission no longer allows'):
                publisher._gate(intent, live, audience)

    def test_withdrawn_grant_never_posts(self):
        publisher, intent, live, audience = gate_values()
        publisher._gate(intent, live, audience)
        for grants in ({}, {'resolve_thread': copy.deepcopy(intent['authorization'])}):
            publisher.plan['authorizations'] = grants
            with self.subTest(grants=grants), self.assertRaisesRegex(PublicationError, 'retained user authority was withdrawn'):
                publisher._gate(intent, live, audience)
        publisher.plan['authorizations'] = {'reply': {**intent['authorization'], 'request_id': 'other'}}
        with self.assertRaisesRegex(PublicationError, 'retained user authority changed'):
            publisher._gate(intent, live, audience)

    def test_finite_post_unknown_mutations_changed_body_and_duplicate_dispatch_refuse(self):
        contract, manifest, empty = values()
        before = copy.deepcopy((contract, manifest, empty))
        for argv, raw in ((POST, b'{}'), (POST + ['other'], service.original.canonical(contract['payload'])),
                (['api', '--hostname', 'github.com', '--method', 'DELETE', POST[5]], b''),
                (['api', '--hostname', 'github.com', '--method', 'POST', 'graphql', '--include', '--input', '-'],
                 b'{"query":"mutation{resolveReviewThread}"}')):
            with self.subTest(argv=argv), self.assertRaises(ValueError):
                service.transition(argv, raw, manifest, empty, 'success', contract)
        output, state, lost = service.transition(POST, service.original.canonical(contract['payload']), manifest,
            empty, 'success', contract)
        self.assertFalse(lost)
        self.assertEqual(output, b'HTTP/1.1 201 Created\r\nContent-Type: application/json\r\n\r\n' +
            service.original.canonical(contract['reply']) + b'\n')
        self.assertEqual(state, {'version': 1, 'posts': 1, 'reply': contract['reply']})
        with self.assertRaises(ValueError):
            service.transition(POST, service.original.canonical(contract['payload']), manifest, state, 'success', contract)
        observed, after, lost = service.transition(COMMENTS, b'', manifest, state, 'lost-ack', contract)
        self.assertEqual(service.original.decode(observed), [*manifest['get'][COMMENTS[5]], contract['reply']])
        self.assertEqual(after, state); self.assertFalse(lost)
        self.assertEqual((contract, manifest, empty), before)

    def test_closed_state_and_scenario_injuries_refuse_without_mutation(self):
        contract, manifest, empty = values()
        injuries = [None, [], {**empty, 'extra': True}, {**empty, 'version': True},
            {**empty, 'version': 2}, {**empty, 'posts': True}, {**empty, 'posts': -1},
            {**empty, 'posts': 2}, {**empty, 'reply': contract['reply']}, {**empty, 'posts': 1},
            {'version': 1, 'posts': 1, 'reply': {**contract['reply'], 'id': 402}}]
        for state in injuries:
            before = copy.deepcopy(state)
            with self.subTest(state=state), self.assertRaises(ValueError):
                service.transition(COMMENTS, b'', manifest, state, 'success', contract)
            self.assertEqual(state, before)
        for mode in ('foreign', '', None, True):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                service.transition(POST, service.original.canonical(contract['payload']), manifest, empty, mode, contract)

    def test_lost_ack_retains_same_single_effect_and_comments_require_original_obligation(self):
        contract, manifest, empty = values()
        output, state, lost = service.transition(POST, service.original.canonical(contract['payload']), manifest,
            empty, 'lost-ack', contract)
        self.assertTrue(lost); self.assertIn(b'201 Created', output)
        self.assertEqual(state['posts'], 1)
        observed, unchanged, lost = service.transition(['api', '--hostname', 'github.com', '--method', 'GET', 'user'],
            b'', manifest, state, 'success', contract)
        self.assertEqual(observed, b'{"id":1}\n'); self.assertEqual(unchanged, state); self.assertFalse(lost)
        self.assertIsNot(unchanged, state); self.assertIsNot(unchanged['reply'], state['reply'])
        for rows in ([], [{'id': 399}], [{'id': 400}, {'id': 401}]):
            changed = copy.deepcopy(manifest); changed['get'][COMMENTS[5]] = rows
            with self.subTest(rows=rows), self.assertRaisesRegex(ValueError, 'comment:400 obligation differs'):
                service.transition(COMMENTS, b'', changed, state, 'success', contract)
