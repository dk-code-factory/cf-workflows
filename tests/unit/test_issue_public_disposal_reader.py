"""Real owned original journals/SQL/artifacts; only engine ports are SCRIPTED.

The setup drives analysis before its terminal public observation; it never
asks a current five-output root to accept the old four-output terminal shape.
No controller, provider or public runtime qualification is asserted.
"""
import copy
import hashlib
from pathlib import Path
import shutil
import threading
import time
import unittest
from unittest.mock import patch

from test_issue_disposition_protocol import DispositionProtocol
from test_issue_public_execution import PublicFixture
from cf_workflows import admission, installed_dispatch, installed_issue_alternatives, issue_disposal_observation, recovery
from prfix.core import Ledger, artifact, read_artifact


def _fixture():
    class ReaderFixture(DispositionProtocol):
        current_disposal_root = True
        def dispatch(self):
            # Stop SCRIPTED execution immediately after the fifth original native
            # stage. The real original start/journal exist, but no terminal result
            # is returned by the engine until the test finishes actual disposal.
            self.engine.pause_after = 5
            result = PublicFixture.dispatch(self)
            self.engine.pause_after = None
            self.assertEqual(result['status'], 'waiting')
            self.assertTrue(self.invoke('alternatives_next')['result']['output']['settled'])
            terminal = self.invoke('alternatives_status', key='terminal')['result']['output']
            return {'analysis': terminal['terminal']}
    return ReaderFixture('runTest')


class PublicDisposalReader(unittest.TestCase):
    def setUp(self):
        self.case = _fixture()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()

    def outputs(self):
        case = self.case
        disposed = case.call('execute')['result']['output']
        case.engine.outputs = {'complete': True, 'ready': False, 'provisional': False,
            'analysis': case.terminal, 'assessment_disposition': disposed}
        return disposed

    def observe(self):
        return installed_dispatch.dispatch(self.case.context, self.case.engine)

    def refused(self):
        # Public dispatch reports validation errors as a blocked/rejected value;
        # a private read may also raise a strict source/ownership failure.
        try:
            result = self.observe()
        except (ValueError, OSError):
            return
        self.assertIn(result['status'], ('blocked', 'rejected'), result)
        self.assertNotEqual(result.get('disposal', {}).get('status'), 'disposed')

    def test_current_fifth_output_joins_original_receipts_and_absence_readonly(self):
        disposed = self.outputs()
        before = self.case.rows()
        with patch.object(self.case.engine, 'start_workflow', side_effect=AssertionError('no restart')):
            result = self.observe()
            self.assertEqual(result['status'], 'complete', result)
            self.assertEqual(result['disposal'], {'status': 'disposed', 'tombstone': disposed['tombstone']})
            self.assertNotIn('qualification', result)
            self.assertEqual(self.observe(), result)
        self.assertEqual(self.case.rows(), before)
        self.assertEqual(self.case.mutations, 1)

    def test_current_root_requires_exact_true_disposal_shape_and_matching_tombstone(self):
        self.outputs()
        original = copy.deepcopy(self.case.engine.outputs)
        changes = (lambda out: out.pop('assessment_disposition'),
            lambda out: out['assessment_disposition'].update(disposed=1),
            lambda out: out['assessment_disposition'].update(disposed=False),
            lambda out: out['assessment_disposition'].update(extra=True),
            lambda out: out['assessment_disposition'].update(tombstone=out['analysis']),
            lambda out: out.update(analysis=out['assessment_disposition']['tombstone']),
            lambda out: out.update(ready=True))
        before = self.case.rows()
        for change in changes:
            self.case.engine.outputs = copy.deepcopy(original)
            change(self.case.engine.outputs)
            with self.subTest(injury=change):
                self.refused()
        self.assertEqual(self.case.rows(), before)

    def test_uncertain_or_missing_canonical_pair_never_completes(self):
        self.outputs()
        case = self.case
        with Ledger(case.repo, case.plan['logical_run'], None) as ledger:
            with ledger.transaction():
                ledger.db.execute("UPDATE operations SET state='uncertain' WHERE kind='issue_alternatives_dispose_finalized'")
        before = case.rows()
        self.refused()
        self.assertEqual(case.rows(), before)

    def test_recreated_scratch_or_tampered_artifact_never_completes(self):
        output = self.outputs()
        case = self.case
        namespace = Path(case.original['issue']['namespace'])
        tombstone = read_artifact(case.repo, output['tombstone'])
        directory = namespace / 'issue-assessments' / tombstone['key']
        directory.mkdir(mode=0o700)
        self.refused()
        directory.rmdir()
        path = namespace / output['tombstone']
        path.write_bytes(path.read_bytes() + b' ')
        self.refused()

    def test_changed_original_attempt_or_root_cannot_adopt_committed_disposal(self):
        self.outputs()
        original = self.case.engine.projection
        def foreign(workflow):
            result = original(workflow)
            result['run_id'] = '8' * 32
            return result
        with patch.object(self.case.engine, 'projection', side_effect=foreign):
            self.refused()

    def test_unclosed_retained_handle_is_refused_even_with_content_addressed_receipt(self):
        self.outputs()
        case = self.case
        from cf_workflows import issue_disposal_observation, issue_assessment_recovery
        namespace = Path(case.original['issue']['namespace'])
        terminal = read_artifact(case.repo, case.terminal)
        bound = issue_assessment_recovery.disposition_binding(namespace, terminal['key'],
            recovery._issue_plan, recovery._issue_identity)
        # Use a new genuine content-addressed receipt in a detached bound value;
        # do not mutate a pinned artifact or bypass the strict native validator.
        changed = copy.deepcopy(bound)
        intent = read_artifact(case.repo, changed['disposition']['intent'])
        receipt = read_artifact(case.repo, intent['receipt'])
        changes = (
            lambda native: native['handles'][0]['messages'][0].update(cleanup_confirmed=False),
            lambda native: native['handles'][0].update(closed=False),
            lambda native: native['handles'].pop(),
            lambda native: native['handles'][0].update(agent='agent_' + 'f' * 32),
            lambda native: native['handles'][0].update(message_owner_attempt_id='f' * 32),
            lambda native: native['handles'][0]['messages'][0].update(status='unknown'),
            lambda native: native.update(finalized=False),
            lambda native: native.update(root_run_id='f' * 32))
        for change in changes:
            current = copy.deepcopy(receipt)
            change(current['result']['output']['native_handles'])
            current_intent = copy.deepcopy(intent)
            current_intent['receipt'] = artifact(case.repo, current)
            changed['disposition']['intent'] = artifact(case.repo, current_intent)
            with self.subTest(injury=change), self.assertRaises(admission.AdmissionError):
                issue_disposal_observation._closed_handles(changed, namespace)

    def test_wrong_saved_disposal_attempt_input_is_not_a_complete_receipt(self):
        self.outputs()
        case = self.case
        with Ledger(case.repo, case.plan['logical_run'], None) as ledger:
            with ledger.transaction():
                ledger.db.execute("UPDATE operations SET input=? WHERE kind='issue_alternatives_dispose_finalized'", ('f' * 64,))
        before = case.rows()
        self.refused()
        self.assertEqual(case.rows(), before)

    def test_authorized_absence_restore_retains_disposed_observation_without_resend(self):
        disposed = self.outputs()
        case = self.case
        backup = case.base / 'reader-disposed-backup'
        recovery.backup(case.state, backup, install=case.install)
        shutil.rmtree(case.state)
        recovery.restore(backup, case.state, install=case.install)
        with patch.object(case.engine, 'start_workflow', side_effect=AssertionError('no restart')):
            result = self.observe()
        self.assertEqual(result['status'], 'complete', result)
        self.assertEqual(result['disposal'], {'status': 'disposed', 'tombstone': disposed['tombstone']})
        self.assertNotIn('qualification', result)

    def test_elapsed_original_end_cannot_publish_an_otherwise_valid_disposal(self):
        self.outputs()
        case = self.case
        result = self.observe()
        transport = installed_issue_alternatives.IssueAlternativesTransport(case.context, case.engine,
            roots={'repository': case.repo, 'cf-workflows': case.install}, install=case.install)
        scope = transport.context['scope']
        transport.context.update(package_digest=scope['original_digest'], host_digest=scope['host_digest'])
        end = time.monotonic_ns() + 500_000_000
        transport._caller_deadline = {'version': 1, 'clock': 'linux-clock-monotonic-v1',
            'end_ns': end, 'scope': copy.deepcopy(scope)}
        original = issue_disposal_observation._closed_handles
        def expire(*args):
            original(*args)
            while (remaining := end - time.monotonic_ns()) > 0:
                threading.Event().wait(remaining / 1_000_000_000)
        before = case.rows()
        with patch.object(issue_disposal_observation, '_closed_handles', side_effect=expire):
            with self.assertRaisesRegex(admission.AdmissionError, 'caller end elapsed'):
                issue_disposal_observation.observe(transport, case.original['workflow'], result)
        self.assertEqual(case.rows(), before)


class HistoricalPublicDisposalReader(unittest.TestCase):
    def test_exact_original_four_output_contract_is_preserved_independently(self):
        # Retain a real original I3 package; do not omit the fifth output from
        # the current authored root or let an old recipe activate disposal.
        case = PublicFixture('runTest')
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.assertEqual(hashlib.sha256((case.install / 'workflows/issue-alternatives-repository.yml').read_bytes()).hexdigest(),
            'f84074c7860c5c66d92a8d8f790e6b17da3241bb70eee4bd135693c19e7d6876')
        result = case.dispatch()
        self.assertEqual(result['status'], 'complete', result)
        self.assertNotIn('assessment_disposition', result)
        self.assertEqual(result['disposal']['status'], 'held')
        self.assertNotIn('qualification', result)
        case.engine.outputs['assessment_disposition'] = {'disposed': True, 'tombstone': case.engine.outputs['analysis']}
        refused = case.dispatch()
        self.assertIn(refused['status'], ('blocked', 'rejected'), refused)
