"""Pending-review classification and HTTP decoding with values and one I/O port."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from tests import dk_pr_fix  # noqa: F401 (only exposes the installed production helpers)
from prfix import capture
from prfix.capture import CommandFailed, HTTPFailure
from prfix.publication import (PENDING_REVIEW_ERROR, Publication, failure_record,
                              pending_review_rejection)


CONFLICT = {'message': 'Unprocessable Entity', 'errors': [PENDING_REVIEW_ERROR], 'status': '422'}
# Keep these values reusable by the persisted recovery fixtures. No fixture is
# executed to construct them, and classification never reads a live draft.
AMBIGUOUS = {
    'generic 422': HTTPFailure(422, {'message': 'Validation Failed', 'errors': [
        {'resource': 'PullRequestReview', 'code': 'custom', 'message': 'Line could not be resolved'}]}),
    'pending error plus another': HTTPFailure(422, {**CONFLICT, 'errors': [PENDING_REVIEW_ERROR, 'Other']}),
    'pending error as object': HTTPFailure(422, {**CONFLICT, 'errors': [{'message': PENDING_REVIEW_ERROR}]}),
    'different message': HTTPFailure(422, {**CONFLICT, 'message': 'Validation Failed'}),
    'created object': HTTPFailure(422, {**CONFLICT, 'id': 501}),
    'other status': HTTPFailure(400, CONFLICT),
    'status disagrees': HTTPFailure(422, {**CONFLICT, 'status': '400'}),
    'malformed body': HTTPFailure(422, None),
    'timeout': TimeoutError('fixture command deadline exceeded'),
    'transport error': OSError('fixture connection reset'),
    'unclassified command failure': CommandFailed('gh', 1, b''),
}


def review_intent():
    return {'kind': 'submit_review', 'payload': {
        'event': 'COMMENT', 'body': 'Verified finding.', 'comments': []}}


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_bytes', 'subprocess.Popen'):
            guard = patch(target, side_effect=AssertionError('unit rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)


class PendingReviews(IsolatedRules):
    def test_classifier_needs_exact_original_evidence(self):
        intent = review_intent()
        conclusive = failure_record(HTTPFailure(422, copy.deepcopy(CONFLICT)))
        self.assertEqual(pending_review_rejection(intent, conclusive)['status'], 422)
        body = {key: value for key, value in CONFLICT.items() if key != 'status'}
        self.assertIsNotNone(pending_review_rejection(intent, failure_record(HTTPFailure(422, body))))
        for name, failure in AMBIGUOUS.items():
            with self.subTest(failure=name):
                self.assertIsNone(pending_review_rejection(intent, failure_record(failure)))
        self.assertIsNone(pending_review_rejection({'kind': 'reply'}, conclusive))
        self.assertIsNone(pending_review_rejection(intent, {**conclusive, 'type': 'OSError'}))
        self.assertIsNone(pending_review_rejection(intent, None))

    def test_failure_and_classifier_records_are_detached(self):
        original = HTTPFailure(422, copy.deepcopy(CONFLICT))
        retained = failure_record(original)
        proof = pending_review_rejection(review_intent(), retained)
        self.assertEqual(retained, {'type': 'HTTPFailure', 'status': 422, 'body': CONFLICT})
        self.assertEqual(proof['body'], CONFLICT)
        original.body['errors'].append('changed error object')
        self.assertEqual(retained['body'], CONFLICT)
        retained['body']['errors'].append('changed retained record')
        self.assertEqual(proof['body'], CONFLICT)
        self.assertEqual(failure_record(OSError('private transport detail')), {'type': 'OSError'})

    def test_retained_rejection_requires_one_unacknowledged_dispatch(self):
        saved = {'id': 'review', 'intent': review_intent()}
        failure = failure_record(HTTPFailure(422, copy.deepcopy(CONFLICT)))
        original = [{'event': 'prepared', 'value': {}}, {'event': 'dispatch', 'value': {}},
                    {'event': 'error', 'value': failure}]
        # Replace only the retained-event reader; execute the production join
        # and classifier without constructing a publisher, repository or ledger.
        publisher = object.__new__(Publication)
        publisher.events = Mock(return_value=original)
        self.assertEqual(publisher._retained_rejection(saved),
                         pending_review_rejection(saved['intent'], failure))
        publisher.events.assert_called_once_with('review')
        for events in (original + [{'event': 'dispatch', 'value': {}}],
                       original + [{'event': 'error', 'value': failure}],
                       original + [{'event': 'response', 'value': {'id': 501}}],
                       [row for row in original if row['event'] != 'dispatch'],
                       [row for row in original if row['event'] != 'error']):
            with self.subTest(events=events):
                publisher.events.return_value = events
                self.assertIsNone(publisher._retained_rejection(saved))
        publisher.events.reset_mock()
        self.assertIsNone(publisher._retained_rejection({'id': 'reply', 'intent': {'kind': 'reply'}}))
        publisher.events.assert_not_called()

    def test_only_pending_reviews_of_the_original_actor_hold(self):
        owned = {'id': 77, 'state': 'PENDING', 'user': {'id': 11, 'login': 'original'}}
        other = {'id': 78, 'state': 'PENDING', 'user': {'id': 21, 'login': 'original'}}
        completed = {'id': 79, 'state': 'COMMENTED', 'user': {'id': 11}}
        incomplete = {'id': 80, 'state': 'PENDING'}
        evidence = {'reviews': [owned, other, completed, incomplete]}
        self.assertEqual(Publication._pending_reviews(11, evidence), [owned])
        self.assertEqual(Publication._pending_reviews(21, evidence), [other])
        self.assertEqual(Publication._pending_reviews(31, evidence), [])
        self.assertEqual(Publication._pending_reviews(11, {}), [])


class TransportFailures(IsolatedRules):
    def setUp(self):
        super().setUp()
        self.provider = capture.GitHub(Path('/unit/workspace'))


    def failing(self, stdout):
        return patch.object(capture, "run", side_effect=CommandFailed("gh", 1, stdout))


    def test_write_failure_keeps_status_and_body(self):
        body = json.dumps(CONFLICT).encode()
        for separator in (b"\r\n\r\n", b"\n\n"):
            stdout = b"HTTP/2.0 422 Unprocessable Entity\r\nContent-Type: application/json" + separator + body
            with self.subTest(separator=separator), self.failing(stdout) as transport, \
                    self.assertRaises(HTTPFailure) as failed:
                self.provider.request("POST", "repos/o/r/pulls/7/reviews", {"body": "x"})
            self.assertEqual((failed.exception.status, failed.exception.body), (422, CONFLICT))
            self.assertIn("--include", transport.call_args.args[1])
        with self.failing(b"HTTP/2.0 422 Unprocessable Entity\r\n\r\nnot json"), \
                self.assertRaises(HTTPFailure) as failed:
            self.provider.request("POST", "repos/o/r/pulls/7/reviews", {"body": "x"})
        self.assertEqual((failed.exception.status, failed.exception.body), (422, None))


    def test_unparseable_or_read_failures_stay_unclassified(self):
        for stdout in (b"", b"{\"message\": \"Unprocessable Entity\"}", b"HTTP/2.0 200 OK\r\n\r\n{}"):
            with self.subTest(stdout=stdout), self.failing(stdout), self.assertRaises(CommandFailed):
                self.provider.request("POST", "repos/o/r/pulls/7/reviews", {"body": "x"})
        with self.failing(b"HTTP/2.0 404 Not Found\r\n\r\n{}") as transport, self.assertRaises(CommandFailed):
            self.provider.request("GET", "repos/o/r/pulls/7")
        self.assertNotIn("--include", transport.call_args.args[1])


    def test_successful_write_returns_only_the_body(self):
        stdout = b"HTTP/2.0 200 OK\r\nX-GitHub-Request-Id: 1\r\n\r\n{\"id\": 501}"
        with patch.object(capture, "run", return_value=stdout):
            self.assertEqual(self.provider.request("POST", "repos/o/r/pulls/7/reviews", {"body": "x"}), {"id": 501})
        with patch.object(capture, "run", return_value=b"HTTP/2.0 204 No Content\r\nX-GitHub-Request-Id: 1\r\n"):
            self.assertEqual(self.provider.request("DELETE", "repos/o/r/pulls/7/requested_reviewers"), {})
        with patch.object(capture, "run", return_value=b"HTTP/2.0 422 Unprocessable Entity\r\n\r\n{}"), \
                self.assertRaisesRegex(ValueError, "successful exit"):
            self.provider.request("POST", "repos/o/r/pulls/7/reviews", {"body": "x"})


class PendingReviewRecoveryRules(unittest.TestCase):
    """Recovery decisions run the real journal join and service observation rules."""

    def setUp(self):
        from prfix.core import digest
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('review recovery rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        self.root, self.provider, self.ledger = Path('/unit/workspace'), object(), object()
        self.plan = {'logical_run': 'review-recovery'}
        intent = {**review_intent(), 'actor_id': 11, 'head': 'a' * 40,
                  'run': 'review-recovery', 'before': {'review_ids': []}}
        self.saved = {'id': 'review', 'state': 'pending', 'intent': intent,
                      'fingerprint': digest(intent), 'receipt': None, 'response': None}
        self.events = [{'event': 'prepared', 'value': {}}, {'event': 'dispatch', 'value': {}},
                       {'event': 'error', 'value': failure_record(AMBIGUOUS['generic 422'])}]
        self.evidence = {'metadata': {}, 'viewer': {'id': 11}, 'reviews': [
            {'id': 77, 'user': {'id': 11}, 'state': 'PENDING',
             'body': 'Unrelated draft', 'commit_id': 'a' * 40}]}
        self.publisher = object.__new__(Publication)
        self.publisher.pr = {'url': 'https://github.com/o/r/pull/7'}
        self.publisher.pr_path = 'repos/o/r/pulls/7'
        self.publisher._load = Mock(side_effect=self.load)
        self.publisher.events = Mock(side_effect=lambda ident: copy.deepcopy(self.events))
        self.publisher._current = Mock(side_effect=self.current)
        self.publisher._request = Mock(side_effect=AssertionError('unexpected provider request'))
        self.publisher._not_applied = Mock()

    def load(self, ident):
        self.assertEqual(ident, 'review')
        return copy.deepcopy(self.saved)

    def current(self, intent):
        self.assertEqual(intent, self.saved['intent'])
        return copy.deepcopy(self.evidence)

    def recover(self):
        from prfix import publishing
        return publishing.publication_recover(self.root, self.provider, self.ledger, self.plan, {'id': 'review'})

    def test_ambiguous_error_and_current_draft_remain_pending_in_fresh_helpers(self):
        from prfix import publishing
        before = copy.deepcopy(self.saved)
        draft_reviews = copy.deepcopy(self.evidence['reviews'])
        with patch.object(publishing, '_publication', return_value=self.publisher) as factory, \
             patch.object(publishing, '_retained_audience', return_value={'agent': 'independent'}) as audience:
            for name in ('generic 422', 'timeout', 'transport error'):
                self.events[-1]['value'] = failure_record(AMBIGUOUS[name])
                for reviews in (copy.deepcopy(draft_reviews), []):
                    self.evidence['reviews'] = reviews
                    with self.subTest(failure=name, reviews=reviews):
                        observed = self.publisher.reconcile('review')
                        self.assertEqual(observed['outcome'], 'unknown')
                        with self.assertRaisesRegex(publishing.PublicationError, 'remains unresolved'):
                            self.recover()
                        self.assertEqual(self.saved, before)
            self.assertEqual(factory.call_count, 6)
            factory.assert_called_with(self.root, self.provider, self.ledger, self.plan)
            self.assertEqual(audience.call_count, 6)
            audience.assert_called_with(self.root, self.ledger, self.saved)
        self.publisher._request.assert_not_called()
        self.publisher._not_applied.assert_not_called()

    def test_blocked_before_dispatch_is_not_a_successful_recovered_publication(self):
        from prfix import publishing
        with patch.object(publishing, '_publication', return_value=self.publisher), \
             patch.object(publishing, '_retained_audience', return_value={'agent': 'independent'}) as audience:
            for state in ('prepared', 'blocked', 'not_applied'):
                self.saved['state'] = state
                before = copy.deepcopy(self.saved)
                with self.subTest(state=state):
                    self.assertEqual(self.publisher.reconcile('review'), {'outcome': 'no_effect',
                        'proof': {'intent': self.saved['fingerprint'], 'state': state}})
                    with self.assertRaisesRegex(publishing.PublicationError, 'remains unresolved'):
                        self.recover()
                    self.assertEqual(self.saved, before)
                audience.assert_called_with(self.root, self.ledger, self.saved)
        self.publisher._current.assert_not_called()
        self.publisher._request.assert_not_called()
        self.publisher._not_applied.assert_not_called()

    def test_original_refusal_precedes_later_identical_service_observation(self):
        from prfix import publishing
        self.events[-1]['value'] = failure_record(HTTPFailure(422, copy.deepcopy(CONFLICT)))
        self.evidence['reviews'] = [{'id': 640, 'user': {'id': 11}, 'state': 'COMMENTED',
            'body': self.saved['intent']['payload']['body'], 'commit_id': self.saved['intent']['head']}]
        proof = pending_review_rejection(self.saved['intent'], self.events[-1]['value'])
        self.assertEqual(self.publisher.reconcile('review'), {'outcome': 'no_effect',
            'proof': {'intent': self.saved['fingerprint'], 'state': 'pending', 'rejection': proof}})
        with patch.object(publishing, '_publication', return_value=self.publisher), \
             patch.object(publishing, '_retained_audience', return_value={'agent': 'independent'}), \
             self.assertRaisesRegex(publishing.PublicationError, 'not_applied'):
            self.recover()
        self.publisher._not_applied.assert_called_once_with(self.saved, proof)
        self.publisher._current.assert_not_called()
        self.publisher._request.assert_not_called()

    def test_recovery_records_only_an_exact_completed_service_observation(self):
        from prfix import publishing
        review = {'id': 640, 'user': {'id': 11}, 'state': 'COMMENTED',
                  'body': self.saved['intent']['payload']['body'], 'commit_id': self.saved['intent']['head']}
        self.evidence['reviews'] = [review]
        self.publisher._request.side_effect = None
        self.publisher._request.return_value = []
        expected = self.publisher._receipt(self.saved, {'review': review, 'comments': []})
        with patch.object(publishing, '_publication', return_value=self.publisher) as factory, \
             patch.object(publishing, '_retained_audience', return_value={'agent': 'independent'}) as audience, \
             patch.object(publishing, 'publication_record', return_value={'id': 'review', 'receipt': expected}) as record:
            self.assertEqual(self.recover(), {'id': 'review', 'receipt': expected})
        factory.assert_called_once_with(self.root, self.provider, self.ledger, self.plan)
        audience.assert_called_once_with(self.root, self.ledger, self.saved)
        record.assert_called_once_with(self.root, self.provider, self.ledger, self.plan,
                                       {'id': 'review', 'receipt': expected})
        self.publisher._request.assert_called_once_with('GET', 'repos/o/r/pulls/7/reviews/640/comments?per_page=100')
        self.publisher._not_applied.assert_not_called()

    def test_action_reconciliation_forwards_rejection_without_creating_a_receipt(self):
        import action
        from prfix import publishing
        self.events[-1]['value'] = failure_record(HTTPFailure(422, copy.deepcopy(CONFLICT)))
        with patch.object(publishing, '_publication', return_value=self.publisher) as factory:
            observed = action._reconcile('publication_execute', self.root, self.provider,
                self.ledger, self.plan, {'id': 'review'}, 'original-execute', 'input-fingerprint', {'state': 'pending'})
        self.assertEqual(observed, self.publisher.reconcile('review'))
        self.assertEqual(observed['outcome'], 'no_effect')
        self.assertNotIn('result', observed)
        factory.assert_called_once_with(self.root, self.provider, self.ledger, self.plan)
        self.publisher._current.assert_not_called()
        self.publisher._not_applied.assert_not_called()

    def test_action_reconciliation_wraps_only_completed_receipts(self):
        import action
        from prfix import publishing
        observed = {'outcome': 'completed', 'proof': {'intent': 'original'},
                    'result': {'id': 'review', 'result': {'review': {'id': 640}}}}
        with patch.object(publishing, 'reconcile_operation', return_value=observed) as reconcile:
            result = action._reconcile('publication_recover', self.root, self.provider,
                self.ledger, self.plan, {'id': 'review'}, 'recovery-call', 'input-fingerprint', {'state': 'pending'})
        self.assertEqual(result, {'outcome': 'completed', 'proof': observed['proof'],
            'result': {'output': {'id': 'review', 'receipt': observed['result']},
                'evidence': {'operation': 'recovery-call', 'input': 'input-fingerprint', 'publication_proof': observed['proof']}}})
        reconcile.assert_called_once_with(self.root, self.provider, self.ledger, self.plan, {'id': 'review'})
