"""Feedback view and disposition rules (dk-workflows#244) with literal observations and in-memory record readers."""
from collections import Counter
import copy
from contextlib import nullcontext
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from tests import dk_pr_fix  # noqa: F401 (exposes installed production helpers only)
from prfix import feedback

PR = {'url': 'https://github.com/owner/repo/pull/7', 'number': 7}
URL = 'https://github.com/owner/repo/pull/7'
AUTHOR = {'id': 1, 'login': 'author', 'type': 'User'}
REVIEWER = {'id': 2, 'login': 'reviewer', 'type': 'User'}
BOB = {'id': 3, 'login': 'bob', 'type': 'User'}
BOT = {'id': 4, 'login': 'github-code-quality[bot]', 'type': 'Bot'}
BOTH = {'reply': {'effective': True}, 'resolve_thread': {'effective': True}}
REPLY_ONLY = {'reply': {'effective': True}, 'resolve_thread': {'effective': False}}
NONE = {'reply': {'effective': False}, 'resolve_thread': {'effective': False}}


def at(minute):
    return f'2026-11-25T10:{minute:02d}:00Z'


class GitHub:
    """Serves one mutable discussion; every operation other than capture fails."""

    def __init__(self):
        self.calls = Counter()
        self.ev = {'metadata': {'html_url': URL, 'number': 7, 'user': AUTHOR},
                   'viewer': {'id': 1, 'login': 'author'},
                   'comments': [], 'reviews': [], 'inline': [], 'threads': []}

    def __getattr__(self, name):
        def operation(*args, **kwargs):
            self.calls[name] += 1
            if name != 'capture':
                raise AssertionError('unconfigured fixture operation: ' + name)
            return copy.deepcopy(self.ev)
        return operation

    def inline(self, ident, user, body, minute, parent=None, thread=None):
        item = {'id': ident, 'user': user, 'body': body, 'created_at': at(minute),
                'html_url': f'{URL}#discussion_r{ident}', 'in_reply_to_id': parent}
        self.ev['inline'].append(item)
        if parent is None:
            self.ev['threads'].append({'id': thread or f'T{ident}', 'isResolved': False, 'isOutdated': False,
                                       'comments': {'nodes': [{'id': f'N{ident}', 'databaseId': ident}]}})
        return item

    def comment(self, ident, user, body, minute):
        item = {'id': ident, 'user': user, 'body': body, 'created_at': at(minute),
                'html_url': f'{URL}#issuecomment-{ident}'}
        self.ev['comments'].append(item)
        return item

    def review(self, ident, user, body, minute):
        item = {'id': ident, 'user': user, 'body': body, 'submitted_at': at(minute), 'state': 'COMMENTED',
                'html_url': f'{URL}#pullrequestreview-{ident}'}
        self.ev['reviews'].append(item)
        return item


def request(ident, excerpt, addressee='author', implementation='none', response=None, **extra):
    return {'id': ident, 'excerpt': excerpt, 'addressee': addressee, 'implementation': implementation,
            'response': response or {'disposition': 'reply'}, **extra}


def no_reply(reason, why='Not addressed to the PR author.'):
    return {'disposition': 'no_reply', 'reason': reason, 'justification': why}


def answered(kind, ident, why='The existing answer covers the concern.'):
    return {'disposition': 'already_answered', 'reply': {'kind': kind, 'id': ident}, 'justification': why}


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('unit rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        self.github = GitHub()

    def view(self):
        return feedback.observe(self.github, PR)

    def assess(self, view, key, *requests):
        return feedback.validate(view, assessment(view, key, *requests))

    def rejects(self, message, view, key, *requests):
        with self.assertRaisesRegex(feedback.FeedbackError, message):
            self.assess(view, key, *requests)


def assessment(view, key, *requests):
    return {'source': key, 'fingerprint': feedback.View.fingerprint(view.sources[key]), 'requests': list(requests)}


def records(*assessments, identities=None, replies=None):
    """A read-only retained-record port: literal assessments, identities and reply keys."""
    reader = Mock(spec=feedback.Unrecorded)
    reader.current.side_effect = lambda key, fingerprint: next((copy.deepcopy(value) for value in reversed(assessments)
        if value['source'] == key and value['fingerprint'] == fingerprint), None)
    reader.history.side_effect = lambda key: [copy.deepcopy(value) for value in assessments if value['source'] == key]
    reader.identity.side_effect = lambda key: (identities or {}).get(key)
    reader.replies.side_effect = lambda key, fingerprint: list((replies or {}).get((key, fingerprint), []))
    return reader


class ViewRules(IsolatedRules):
    def test_incomplete_or_foreign_evidence_rejects(self):
        self.assertEqual(feedback.observe(self.github, PR).sources, {})
        cases = [lambda ev: ev.pop('threads'), lambda ev: ev['metadata'].update(number=8),
                 lambda ev: ev['inline'].append({'id': 5, 'user': REVIEWER, 'body': 'x', 'in_reply_to_id': 4}),
                 lambda ev: ev['comments'].extend([{'id': 5, 'user': REVIEWER}] * 2),
                 # code-scan #5: malformed thread nodes reject instead of raising AttributeError.
                 lambda ev: ev['threads'].append({'id': 'T5', 'comments': 'x'}),
                 lambda ev: ev['threads'].append({'id': 'T5', 'comments': {'nodes': [5]}})]
        for mutate in cases:
            github = GitHub()
            mutate(github.ev)
            with self.assertRaises(feedback.FeedbackError):
                feedback.observe(github, PR)
            self.assertEqual(github.calls, Counter(capture=1))

    def test_unhashable_assessment_source_rejects(self):
        # code-scan #5: an agent report's source is untrusted shape.
        for source in (['inline:1'], {'key': 'inline:1'}):
            with self.subTest(source=source), self.assertRaisesRegex(feedback.FeedbackError, 'no current feedback source'):
                feedback.validate(self.view(), {'source': source, 'fingerprint': '', 'requests': []})

    def test_unconfigured_operations_fail_without_live_fallback(self):
        with self.assertRaisesRegex(AssertionError, 'unconfigured fixture operation: request'):
            self.github.request('POST', 'repos/owner/repo/issues/7/comments', {'body': 'x'})

    def test_an_answer_must_follow_the_source_and_come_from_someone_else(self):
        self.github.inline(100, REVIEWER, 'Is this lock needed?', 3)
        self.github.inline(99, REVIEWER, 'Also: same question as above.', 4, parent=100)
        self.github.inline(98, AUTHOR, 'Earlier note.', 2, parent=100)
        view = self.view()
        for ident in (99, 98):
            self.rejects('later reply', view, 'inline:100', request('r1', 'lock needed', response=answered('inline', ident)))

    def test_responders_and_empty_review_bodies_are_not_sources(self):
        self.github.comment(800, AUTHOR, 'Rebased onto main.', 1)
        self.github.review(801, REVIEWER, '', 2)
        self.github.ev['viewer'] = {'id': 9, 'login': 'automation'}
        self.github.comment(802, {'id': 9, 'login': 'automation', 'type': 'User'}, 'Published fixes.', 3)
        view = self.view()
        self.assertEqual(view.sources, {})
        self.assertEqual(feedback.stage(feedback.Unrecorded(), view, NONE)['status'], 'complete')
        self.assertEqual(view.responders, {1, 9})


class AssessmentRules(IsolatedRules):
    def test_participant_claims_must_be_sourced(self):
        self.github.inline(100, REVIEWER, 'This leaks the handle on error. @bob, does the pool rely on it?', 1)
        view = self.view()
        for participant, message in (('carol', 'neither mentioned'), ('author', 'someone other'),
                                     ('reviewer', 'someone other'), ('not a login', 'account login')):
            self.rejects(message, view, 'inline:100',
                         request('r1', 'This leaks the handle on error.', implementation='fixed'),
                         request('r2', 'does the pool rely on it?', 'participant', participant=participant,
                                 response=no_reply('addressed_to_participant')))
        self.rejects('reason must be addressed_to_participant', view, 'inline:100',
                     request('r2', 'does the pool rely on it?', 'participant', participant='bob',
                             response=no_reply('no_author_reply_needed')))
        self.rejects('optional discussion stays optional', view, 'inline:100',
                     request('r2', 'does the pool rely on it?', 'participant', participant='bob'))
        self.rejects('not quoted', view, 'inline:100', request('r1', 'The handle is fine.', implementation='fixed'))
        # An explicit user instruction to answer makes the question required.
        value = self.assess(view, 'inline:100', request('r2', 'does the pool rely on it?', 'participant',
                                                      participant='bob', instructed=True))
        self.assertEqual(feedback.stage(records(value), view, BOTH)['replies_needed'], ['inline:100'])

    def test_declining_bot_and_style_suggestions_does_not_remove_the_answer(self):
        self.github.inline(100, BOT, 'Writing to a static field from an instance method is a code smell.', 1)
        self.github.inline(200, REVIEWER, 'nit: rename `x` to `count` for readability.', 2)
        view = self.view()
        for key, excerpt, category, implementation in (('inline:100', 'static field', 'correctness', 'intentional'),
                                                        ('inline:200', 'rename `x`', 'style', 'rejected')):
            self.assess(view, key, request('r1', excerpt, implementation=implementation, category=category))
            for addressee, reason in (('author', 'no_author_reply_needed'), ('none', 'no_author_reply_needed'),
                                      ('author', 'addressed_to_participant')):
                with self.subTest(key=key, addressee=addressee, reason=reason):
                    self.rejects('author|addressee', view, key, request('r1', excerpt, addressee, implementation,
                        no_reply(reason, 'Bot style suggestion; existing code is intentional.'), category=category))
        self.assertTrue(view.sources['inline:100']['author']['bot'])

    def test_assessment_and_request_shapes_are_validated_before_retention(self):
        self.github.comment(100, REVIEWER, 'Please fix the leak.', 1)
        view = self.view()
        valid = assessment(view, 'comment:100', request('q', 'fix the leak', implementation='fixed', paths=['code.py']))
        self.assertEqual(feedback.validate(view, valid), valid)
        for mutate, message in (
                (lambda value: value.update(extra=True), 'exactly'),
                (lambda value: value.update(requests=[]), 'at least one'),
                (lambda value: value.update(fingerprint='stale'), 'source changed'),
                (lambda value: value['requests'][0].update(extra=True), 'request requires'),
                (lambda value: value['requests'].append(copy.deepcopy(value['requests'][0])), 'duplicate request'),
                (lambda value: value['requests'][0].update(id=[]), 'request ID'),
                (lambda value: value['requests'][0].update(excerpt='not present'), 'not quoted'),
                (lambda value: value['requests'][0].update(addressee='maintainer'), 'addressee'),
                (lambda value: value['requests'][0].update(implementation='ignored'), 'implementation'),
                (lambda value: value['requests'][0].update(participant='bob'), 'required exactly'),
                (lambda value: value['requests'][0].update(instructed=1), 'boolean'),
                (lambda value: value['requests'][0].update(category=''), 'nonempty'),
                (lambda value: value['requests'][0].update(paths=[]), 'distinct repository paths'),
                (lambda value: value['requests'][0].update(paths=['code.py', 'code.py']), 'distinct repository paths'),
                (lambda value: value['requests'][0].update(paths=['bad\0path']), 'distinct repository paths'),
                (lambda value: value['requests'][0].update(implementation='rejected'), 'fixed decision')):
            with self.subTest(message=message), self.assertRaisesRegex(feedback.FeedbackError, message):
                changed = copy.deepcopy(valid)
                mutate(changed)
                feedback.validate(view, changed)

    def test_implementation_dispositions_and_response_fields_are_independent(self):
        self.github.comment(100, REVIEWER, 'Please fix the leak.', 1)
        view = self.view()
        for implementation in ('fixed', 'intentional', 'rejected', 'deferred', 'none'):
            valid = request('q', 'fix the leak', implementation=implementation)
            self.assertEqual(self.assess(view, 'comment:100', valid)['requests'][0]['implementation'], implementation)
        for response, message in ((None, 'disposition required'),
                                   ({'disposition': 'unsupported'}, 'unsupported response'),
                                   ({'disposition': 'reply', 'reason': 'extra'}, 'takes no other fields'),
                                   ({'disposition': 'already_answered'}, 'requires reply'),
                                   ({'disposition': 'already_answered', 'reply': {'kind': 'review', 'id': 1},
                                     'justification': 'Answered.'}, 'kind and id')):
            with self.subTest(response=response):
                value = request('q', 'fix the leak')
                value['response'] = response
                self.rejects(message, view, 'comment:100', value)
        optional = request('q', 'fix the leak', 'none', response=no_reply('no_author_reply_needed'))
        self.assess(view, 'comment:100', optional)
        self.rejects('author', view, 'comment:100', {**optional, 'implementation': 'rejected'})
        self.rejects('justification', view, 'comment:100', {**optional,
            'response': {**optional['response'], 'justification': ''}})


class RecordRules(IsolatedRules):
    def test_reassessment_preserves_participant_and_implementation_decisions(self):
        self.github.inline(100, REVIEWER, '@bob did you benchmark this?', 1)
        view = self.view()
        prior = self.assess(view, 'inline:100', request('q', '@bob did you benchmark this?', 'participant',
            participant='bob', response=no_reply('addressed_to_participant')))
        reader = records(prior)
        self.assertEqual(feedback.check(reader, view, prior), prior)
        for ident in ('q', 'other'):
            changed = assessment(view, 'inline:100', request(ident, '@bob did you benchmark this?', 'none',
                                  response=no_reply('no_author_reply_needed')))
            with self.subTest(ident=ident), self.assertRaisesRegex(feedback.FeedbackError, 'drops the question for bob'):
                feedback.check(reader, view, changed)
        upgraded = assessment(view, 'inline:100', request('q', '@bob did you benchmark this?', 'participant',
                                                         participant='bob', instructed=True))
        self.assertEqual(feedback.check(reader, view, upgraded), upgraded)
        fixed = self.assess(view, 'inline:100', request('q', 'benchmark this', implementation='fixed'))
        reader = records(fixed)
        for implementation in ('rejected', 'deferred', 'none'):
            with self.subTest(implementation=implementation), self.assertRaisesRegex(feedback.FeedbackError,
                    'changes the settled implementation'):
                feedback.check(reader, view, assessment(view, 'inline:100', request('q', 'benchmark this',
                                                                                   implementation=implementation)))
        self.assertTrue(feedback.decided(reader, 'inline:100', 'q', 'fixed'))
        self.assertFalse(feedback.decided(reader, 'inline:100', 'q', 'rejected'))

    def test_recorded_source_identity_is_immutable_across_login_and_thread_changes(self):
        self.github.inline(100, REVIEWER, 'Please fix the leak.', 1)
        view = self.view()
        value = assessment(view, 'inline:100', request('q', 'fix the leak'))
        identity = view.identity(view.sources['inline:100'])
        original = feedback.dumps(identity)
        reader = records(identities={'inline:100': original})
        self.assertEqual(feedback.check(reader, view, value), value)
        view.sources['inline:100']['author']['login'] = 'renamed'
        view.sources['inline:100']['thread'] = 'remapped'
        self.assertEqual(feedback.check(reader, view, value), value)
        for field, changed in (('author_id', 999), ('root', 200)):
            with self.subTest(field=field), self.assertRaisesRegex(feedback.FeedbackError, 'identity changed'):
                reader.identity.return_value = None
                reader.identity.side_effect = lambda key: feedback.dumps({**identity, field: changed})
                feedback.check(reader, view, value)

    def test_reply_recording_checks_observation_location_and_responder_before_write(self):
        self.github.inline(100, BOT, 'Please fix the static field.', 1)
        self.github.inline(300, REVIEWER, 'Please guard null input.', 5)
        view = self.view()
        value = self.assess(view, 'inline:100', request('q', 'static field', implementation='intentional'))
        ledger = object.__new__(feedback.Ledger)
        ledger.current = records(value).current
        ledger.db = Mock()
        ledger.transaction = Mock(return_value=nullcontext())
        with self.assertRaisesRegex(feedback.FeedbackError, 'not observable'):
            ledger.record_reply(view, 'inline:100', {'kind': 'inline', 'id': 101}, 'intent:uncertain')
        self.github.inline(101, AUTHOR, 'Intentional.', 7, parent=300)
        self.github.inline(102, REVIEWER, 'I think it is fine.', 8, parent=100)
        self.github.comment(901, AUTHOR, 'Intentional, see the docs.', 9)
        view = self.view()
        for kind, ident in (('inline', 101), ('inline', 102), ('comment', 901)):
            with self.subTest(kind=kind, ident=ident), self.assertRaisesRegex(feedback.FeedbackError, 'own location'):
                ledger.record_reply(view, 'inline:100', {'kind': kind, 'id': ident}, 'intent:x')
        with self.assertRaisesRegex(feedback.FeedbackError, 'no current response obligation'):
            ledger.record_reply(view, 'inline:300', {'kind': 'inline', 'id': 101}, 'intent:x')
        ledger.transaction.assert_not_called()
        ledger.db.execute.assert_not_called()
        self.github.inline(103, AUTHOR, 'Intentional: the field is thread-local.', 10, parent=100)
        self.assertEqual(ledger.record_reply(self.view(), 'inline:100', {'kind': 'inline', 'id': 103}, 'intent:1'),
                         'inline:103')
        ledger.transaction.assert_called_once_with()
        self.assertEqual(ledger.db.execute.call_args.args[1],
                         ('inline:100', value['fingerprint'], 'inline:103', '"intent:1"'))


class StageRules(IsolatedRules):
    def test_unauthorized_replies_keep_the_obligation_and_block_completion(self):
        self.github.inline(100, BOT, 'Writing to a static field is a code smell.', 1)
        self.github.inline(200, REVIEWER, 'Please rename `x`.', 2)
        view = self.view()
        first = self.assess(view, 'inline:100', request('r1', 'static field', implementation='intentional'))
        second = self.assess(view, 'inline:200', request('r1', 'rename `x`', implementation='fixed'))
        reader = records(first, second)
        self.assertEqual(feedback.stage(reader, view, BOTH)['status'], 'pending')
        for permissions in (NONE, {}, {'reply': {'enabled': True, 'effective': False}}, {'reply': {'effective': 1}}):
            with self.subTest(permissions=permissions):
                result = feedback.stage(reader, view, permissions)
                self.assertEqual((result['status'], result['replies_needed']), ('blocked', ['inline:100', 'inline:200']))
        self.assertEqual(self.github.calls, Counter(capture=1))


    def test_unrecorded_sources_and_missing_observed_replies_are_reported(self):
        self.github.inline(100, REVIEWER, 'Is this thread-safe?', 1)
        view = self.view()
        self.assertEqual(feedback.stage(feedback.Unrecorded(), view, BOTH)['unassessed'], ['inline:100'])
        value = self.assess(view, 'inline:100', request('q', 'thread-safe'))
        reader = records(value, replies={('inline:100', value['fingerprint']): ['inline:101']})
        result = feedback.stage(reader, view, BOTH)['sources']['inline:100']
        self.assertEqual((result['status'], result['reason'], result['replies']), ('reply_needed', 'reply_unavailable', []))
        self.github.ev['threads'][0]['isResolved'] = True
        self.assertEqual(feedback.stage(reader, self.view(), BOTH)['replies_needed'], ['inline:100'])


class AnswerLinks(IsolatedRules):
    def test_links_match_the_whole_comment_identity(self):
        self.github.comment(12, REVIEWER, 'Why does this leak the handle?', 1)
        self.github.comment(123, BOB, 'Unrelated question', 2)
        self.github.review(45, REVIEWER, 'Please split this method.', 3)
        self.github.comment(500, AUTHOR, f'Re {URL}#issuecomment-123 and {URL}#pullrequestreview-456: done.', 4)
        self.github.comment(501, AUTHOR, f'Reply to [comment]({URL}#issuecomment-12): fixed.', 5)
        view = self.view()
        for key, excerpt in (('comment:12', 'leak the handle'), ('review:45', 'split')):
            self.rejects('later reply', view, key, request('q', excerpt, response=answered('comment', 500)))
        self.assess(view, 'comment:12', request('q', 'leak the handle', response=answered('comment', 501)))
        for suffix in ('3', '-other', '_other', 'abc'):
            self.assertFalse(feedback.links(URL + '#issuecomment-12' + suffix, URL + '#issuecomment-12'))
        self.assertTrue(feedback.links('[source](' + URL + '#issuecomment-12)', URL + '#issuecomment-12'))
        self.assertFalse(feedback.links(None, URL))
