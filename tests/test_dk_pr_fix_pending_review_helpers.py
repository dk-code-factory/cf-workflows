"""Fresh action.py processes recover the original pending-review refusal (#18).

These are the process-boundary continuation of dk-workflows#260: conclusive
original refusals settle without replay, while ambiguous failures stay pending.
"""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import dk_pr_fix  # noqa: F401  (installed helpers and portable fixture imports)
import git_fixture
from prfix.core import Ledger, canonical, read_artifact
from prepared_fixture import prepare
from test_app import AppFixture, REVIEWER, VERIFIER
from test_dk_pr_fix_pending_review import CONFLICT, DRAFT, GitHubReviews
from test_dk_pr_fix_publication import REVIEW


# Only the GitHub transport and the exact crash boundary are substituted. Each
# process calls the production action.main, including its envelope, closure,
# operation correlation, immutable artifacts and SQLite transaction handling.
PROCESS = r'''
import copy, json, sys
from collections import Counter
from pathlib import Path
import action
from prfix.capture import HTTPFailure
from prfix.publication import Publication
from test_dk_pr_fix_pending_review import AMBIGUOUS, CONFLICT, DRAFT, GitHubReviews

path = Path(sys.argv.pop())
state = json.loads(path.read_text())
provider = GitHubReviews()
provider.__dict__.update(state['provider'])
provider.counts = Counter(provider.counts)
provider.review_comments = {int(key): value for key, value in provider.review_comments.items()}
failure = state.get('failure')
if failure:
    def refuse(fake):
        draft = {**copy.deepcopy(DRAFT), 'commit_id': fake.ev['metadata']['head']['sha']}
        if not any(row['id'] == draft['id'] for row in fake.ev['reviews']):
            fake.ev['reviews'].append(draft)
        fake.failure = (HTTPFailure(422, copy.deepcopy(CONFLICT)) if failure == 'conclusive'
                        else AMBIGUOUS[failure])
    provider.before_send = refuse
if state.get('stop_after_error'):
    def stop(*args):
        raise SystemExit(92)
    Publication._not_applied = stop
action.GitHub = lambda root: provider
sys.argv = ['action.py', 'invoke']
try:
    action.main()
finally:
    state['provider'] = {key: value for key, value in provider.__dict__.items()
                         if key not in {'failure', 'before_send'} and not callable(value)}
    state['processes'] = state.get('processes', 0) + 1
    path.write_text(json.dumps(state))
'''


class PendingReviewHelpers(unittest.TestCase):
    def setUp(self):
        git_fixture.isolate(self)
        temporary = tempfile.TemporaryDirectory(prefix="cf pending helper ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.fixture = AppFixture(self.root)
        request = copy.deepcopy(self.fixture.request)
        request['logical_run'] = 'pending-review-helpers'
        request['options']['permissions'] = {'post_findings': True}
        self.prepared = prepare(self.root, request, self.fixture.provider)
        self.plan = read_artifact(self.root, self.prepared['plan'])
        self.transport = self.root.parent / (self.root.name + '-transport.json')
        self.addCleanup(lambda: self.transport.unlink(missing_ok=True))
        provider = GitHubReviews()
        provider.ev = copy.deepcopy(self.fixture.provider.ev)
        self.transport.write_text(json.dumps({'provider': {key: value for key, value in provider.__dict__.items()
            if key not in {'failure', 'before_send'} and not callable(value)}}))
        self.sequence = 0

    def state(self, **changes):
        value = json.loads(self.transport.read_text())
        value.update(changes)
        self.transport.write_text(json.dumps(value))
        return value

    def helper(self, operation, inputs=None, *, phase='execute', key=None, error=None):
        self.sequence += 1
        # These are distinct engine-owned logical call coordinates, not new
        # publication IDs. Fresh preparation itself derives the attempt suffix.
        key = key or 'workflow-call-' + str(self.sequence)
        request = {'protocol': 'action-v1', 'phase': phase,
            'input': {'operation': operation, 'payload': {'plan': self.prepared['plan'], **(inputs or {})}},
            'context': {'operation_key': key, 'execution_fingerprint': self.plan['execution_fingerprint']}}
        environment = git_fixture.environment()
        environment['PYTHONDONTWRITEBYTECODE'] = '1'
        environment['PYTHONPATH'] = os.pathsep.join(dict.fromkeys(str(Path(path).resolve())
            for path in sys.path if path))
        child = subprocess.run([sys.executable, '-B', '-c', PROCESS, str(self.transport)],
            cwd=self.root, env=environment, input=canonical(request), capture_output=True, timeout=30)
        if error is not None:
            self.assertNotEqual(child.returncode, 0, child.stdout.decode())
            if isinstance(error, int):
                self.assertEqual(child.returncode, error, child.stderr.decode())
            else:
                self.assertIn(error, child.stderr.decode())
            self.assertEqual(child.stdout, b'')
            return None
        self.assertEqual(child.returncode, 0, child.stderr.decode())
        return json.loads(child.stdout)

    def publication(self):
        task = next(task for task in self.plan['tasks'] if task['kind'] == 'review')
        claimed = self.helper('claim', {'task': task['id']})['result']['output']
        review = {**copy.deepcopy(REVIEW), 'comments': [{**REVIEW['comments'][0], 'path': 'code.py'}]}
        proposal = {'kind': 'submit_review', 'head': self.fixture.head, 'target': self.fixture.target,
                    'payload': review}
        self.helper('accept', {'claim': claimed['claim'], 'agent': REVIEWER,
                              'report': self.fixture.report(operations=[proposal])})
        listed = self.helper('publication_list', {'kind': 'all'})['result']['output']['items']
        self.assertEqual(len(listed), 1)
        prepared = self.helper('publication_prepare', {'proposal': listed[0]})['result']['output']
        self.assertTrue(prepared['invoke'])
        return listed[0], prepared

    def audience(self, prepared):
        return self.fixture.report(audience={'fingerprint': prepared['fingerprint'], 'suitable': True,
            'audience': 'PR participants', 'evidence': ['source']})

    def journal(self, ident):
        with Ledger(self.root, self.plan['logical_run'], self.plan['pr']['url'], read_only=True) as ledger:
            row = dict(ledger.db.execute('SELECT * FROM publication_intents WHERE id=?', (ident,)).fetchone())
            events = [dict(event) for event in ledger.db.execute(
                'SELECT * FROM publication_events WHERE intent=? ORDER BY rowid', (ident,))]
            lock = ledger.db.execute('SELECT intent FROM publication_lock').fetchone()
            effects = ledger.db.execute('SELECT count(*) FROM publication_effects WHERE intent=?', (ident,)).fetchone()[0]
            return row, events, lock[0] if lock else None, effects

    def test_fresh_helpers_settle_original_rejection_without_resend_then_prepare_new_attempt(self):
        proposal, original = self.publication()
        self.state(failure='conclusive', stop_after_error=True)
        self.helper('publication_execute', {'id': original['id'], 'agent': VERIFIER,
            'report': self.audience(original)}, error=92)
        self.state(failure=None, stop_after_error=False)
        before = self.journal(original['id'])
        self.assertEqual((before[0]['state'], before[2], before[3]), ('pending', original['id'], 0))
        replay = self.helper('publication_prepare', {'proposal': proposal})['result']['output']
        self.assertEqual((replay['id'], replay['invoke']), (original['id'], False))
        self.helper('publication_recover', {'id': original['id']}, error='not_applied')
        rejected = self.journal(original['id'])
        self.assertEqual((rejected[0]['state'], rejected[2], rejected[3]), ('not_applied', None, 0))
        self.assertEqual(rejected[0]['receipt'], '')
        self.assertEqual(rejected[1][:-1], before[1])
        self.assertEqual([event['event'] for event in rejected[1]], ['prepared', 'dispatch', 'error', 'rejected'])
        retained = self.state()
        self.assertEqual(retained['provider']['counts']['write'], 1)
        draft = {**DRAFT, 'commit_id': self.fixture.head}
        self.assertEqual(retained['provider']['ev']['reviews'], [draft])
        # Repeated recovery is terminal rejection and changes no journal entry.
        self.helper('publication_recover', {'id': original['id']}, error='not_applied')
        self.assertEqual(self.journal(original['id']), rejected)
        self.helper('publication_prepare', {'proposal': proposal}, error='source changed before dispatch')
        # Only the actor's independent removal of the draft permits a new
        # explicitly scheduled preparation. No helper submits/deletes it.
        retained = self.state()
        retained['provider']['ev']['reviews'] = []
        self.transport.write_text(json.dumps(retained))
        fresh = self.helper('publication_prepare', {'proposal': proposal})['result']['output']
        self.assertEqual((fresh['id'], fresh['intent']['supersedes']), (original['id'] + '.r1', original['id']))
        self.assertEqual(fresh['intent']['payload'], original['intent']['payload'])
        self.helper('publication_execute', {'id': fresh['id'], 'agent': VERIFIER,
            'report': self.audience(original)}, error='exact publication')
        result = self.helper('publication_execute', {'id': fresh['id'], 'agent': VERIFIER,
            'report': self.audience(fresh)})['result']['output']
        self.helper('publication_record', {'id': fresh['id'], 'receipt': result['receipt']})
        self.assertEqual(self.state()['provider']['counts']['write'], 2)
        self.assertEqual(self.journal(original['id']), rejected)
        self.helper('publication_record', {'id': original['id'], 'receipt': result['receipt']},
                    error='only a dispatched publication')

    def test_ambiguous_error_and_current_draft_remain_pending_in_fresh_helpers(self):
        self.uncertain_recovery('generic 422', keep_draft=True)

    def test_timeout_and_missing_current_draft_remain_pending_in_fresh_helpers(self):
        self.uncertain_recovery('timeout', keep_draft=False)

    def uncertain_recovery(self, failure, *, keep_draft):
        _, original = self.publication()
        self.state(failure=failure)
        self.helper('publication_execute', {'id': original['id'], 'agent': VERIFIER,
            'report': self.audience(original)}, error='HTTPFailure' if failure == 'generic 422' else 'TimeoutError')
        saved = self.state(failure=None)
        if not keep_draft:
            saved['provider']['ev']['reviews'] = []
            self.transport.write_text(json.dumps(saved))
        before = self.journal(original['id'])
        self.helper('publication_recover', {'id': original['id']}, key='recover-uncertain', error='remains unresolved')
        self.assertEqual(self.journal(original['id']), before)
        observed = self.helper('publication_recover', {'id': original['id']},
                               key='recover-uncertain', phase='reconcile')
        self.assertEqual(observed['outcome'], 'unknown')
        self.assertEqual(self.journal(original['id']), before)
        self.assertEqual(self.state()['provider']['counts']['write'], 1)
        self.assertEqual(self.state()['provider']['ev']['reviews'],
                         [{**DRAFT, 'commit_id': self.fixture.head}] if keep_draft else [])

    def test_later_identical_review_never_becomes_original_rejected_receipt(self):
        proposal, original = self.publication()
        self.state(failure='conclusive', stop_after_error=True)
        self.helper('publication_execute', {'id': original['id'], 'agent': VERIFIER,
            'report': self.audience(original)}, error=92)
        saved = self.state(failure=None, stop_after_error=False)
        later = {'id': 640, 'user': {'id': 11, 'login': 'maintainer'}, 'state': 'COMMENTED',
                 'body': proposal['payload']['body'], 'commit_id': self.fixture.head}
        saved['provider']['ev']['reviews'] = [later]
        saved['provider']['review_comments']['640'] = [
            {'id': 940, 'user': {'id': 11}, **proposal['payload']['comments'][0]}]
        self.transport.write_text(json.dumps(saved))
        counts = saved['provider']['counts'].copy()
        self.helper('publication_recover', {'id': original['id']}, error='not_applied')
        row, events, lock, effects = self.journal(original['id'])
        self.assertEqual((row['state'], row['receipt'], lock, effects), ('not_applied', '', None, 0))
        self.assertEqual(self.state()['provider']['counts'], counts, 'rejection is settled before service observation')
        self.assertEqual(self.state()['provider']['ev']['reviews'], [later])
        self.assertEqual([event['event'] for event in events], ['prepared', 'dispatch', 'error', 'rejected'])

    def test_original_action_reconcile_and_execute_keep_the_existing_recovery_path(self):
        _, original = self.publication()
        inputs = {'id': original['id'], 'agent': VERIFIER, 'report': self.audience(original)}
        self.state(failure='conclusive', stop_after_error=True)
        self.helper('publication_execute', inputs, key='original-execute', error=92)
        self.state(failure=None, stop_after_error=False)
        before = self.journal(original['id'])
        observed = self.helper('publication_execute', inputs, phase='reconcile', key='original-execute')
        self.assertEqual(observed['outcome'], 'no_effect')
        self.assertEqual(observed['proof']['rejection']['body'], CONFLICT)
        self.assertEqual(self.journal(original['id']), before, 'action reconciliation remains read-only')
        self.helper('publication_execute', inputs, key='original-execute', error='not_applied')
        row, _, lock, effects = self.journal(original['id'])
        self.assertEqual((row['state'], row['receipt'], lock, effects), ('not_applied', '', None, 0))
        self.assertEqual(self.state()['provider']['counts']['write'], 1)

    def test_blocked_before_dispatch_is_not_a_successful_recovered_publication(self):
        _, original = self.publication()
        saved = self.state()
        saved['provider']['ev']['reviews'] = [{**DRAFT, 'commit_id': self.fixture.head}]
        self.transport.write_text(json.dumps(saved))
        self.helper('publication_execute', {'id': original['id'], 'agent': VERIFIER,
            'report': self.audience(original)}, error='stale or unaccepted')
        # If governing evidence changed, execution cannot dispatch at all. Its
        # retained audience does not turn a prepared/blocked no-effect state
        # into a successful publication during recovery.
        before = self.journal(original['id'])
        self.assertEqual(before[0]['state'], 'blocked')
        self.helper('publication_recover', {'id': original['id']}, error='remains unresolved')
        self.assertEqual(self.journal(original['id']), before)
        self.assertEqual(self.state()['provider']['counts'].get('write', 0), 0)


if __name__ == '__main__':
    unittest.main()
