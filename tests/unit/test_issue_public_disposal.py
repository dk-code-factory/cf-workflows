"""Public typed route, real owned Git/SQL/artifacts; SCRIPTED engine read proof.

These controls do not qualify a physical engine or enable public transport HOLD.
"""
import copy
import time
import unittest
from unittest.mock import patch

from test_issue_disposition_protocol import DispositionProtocol
import action
from prfix import issue_disposition as disposal, runtime_controls as runtime
from prfix.core import Ledger


class PublicFinalizedDisposal(unittest.TestCase):
    def setUp(self):
        # Composition avoids registering the historical fixture's inherited tests.
        self.fixture = DispositionProtocol('runTest')
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()

    def call(self, phase, checkpoint=None, *, change=None, read=None, transform=None):
        case = self.fixture
        envelope = case.disposition_envelope()
        envelope['phase'] = phase
        envelope['caller_deadline']['scope']['phase'] = phase
        if checkpoint is not None:
            envelope['checkpoint'] = {'result': checkpoint}
        if change is not None:
            change(envelope)
        original = case.rpc(envelope)
        def observed(descriptor, query, deadline):
            case.queries.append(query['operation'])
            result = original(descriptor, query, deadline)
            return transform(query, result) if transform else result
        with patch.object(runtime, '_rpc', side_effect=read or observed), \
             patch.object(action, 'GitHub', side_effect=AssertionError('no provider')):
            return action.handle('invoke', envelope, case.repo)

    def test_registered_bindings_reads_only_current_dispose_coordinate(self):
        case = self.fixture
        before = case.rows()
        result = self.call('bindings')
        self.assertEqual(case.queries, ['get_current_run'])
        self.assertEqual(result['read_only_phases'], ['bindings', 'reconcile', 'validate_checkpoint'])
        self.assertEqual(case.rows(), before)
        case.preserved()
        self.assertEqual(case.mutations, 1)

    def test_registered_execute_and_lost_reply_reuse_exact_committed_receipt(self):
        case = self.fixture
        result = self.call('execute')['result']
        self.assertTrue(result['output']['disposed'])
        self.assertFalse(list(case.scratch.iterdir()))
        rows = case.rows()
        with patch.object(disposal.os, 'unlink', side_effect=AssertionError('no resend')):
            recovered = self.call('reconcile')
            self.assertEqual((recovered['outcome'], recovered['result']), ('completed', result))
            self.assertTrue(self.call('validate_checkpoint', result)['valid'])
            self.assertFalse(self.call('validate_checkpoint', {'output': {'disposed': True}})['valid'])
        self.assertEqual(case.rows(), rows)
        self.assertEqual(case.mutations, 1)
        self.assertNotIn('finalize_current_native_handles_v1', case.queries)

    def test_wrong_step_or_job_refuses_before_authenticated_read_or_effect(self):
        case = self.fixture
        before = case.rows()
        for field, value in [('step_id', 'finalize'), ('job_id', 'foreign')]:
            def change(envelope):
                envelope['context'][field] = value
                envelope['caller_deadline']['scope']['context'][field] = value
            with self.subTest(field=field), self.assertRaises(runtime.RuntimeUnavailable):
                self.call('execute', change=change,
                          read=lambda *args: self.fail('wrong coordinate reached RPC'))
        self.assertEqual(case.rows(), before)
        case.preserved()

    def test_missing_expired_or_payload_deadline_refuses_before_reads(self):
        case = self.fixture
        before = case.rows()
        def absent(envelope):
            del envelope['caller_deadline']
        def expired(envelope):
            envelope['caller_deadline']['end_ns'] = time.monotonic_ns() - 1
        def supplied(envelope):
            envelope['input']['payload']['caller_deadline'] = copy.deepcopy(envelope['caller_deadline'])
        for change in (absent, expired, supplied):
            with self.subTest(injury=change.__name__), self.assertRaises((runtime.RuntimeUnavailable, ValueError)):
                self.call('execute', change=change,
                          read=lambda *args: self.fail('invalid deadline reached RPC'))
        self.assertEqual(case.rows(), before)
        case.preserved()

    def test_foreign_current_owner_refuses_without_disposition_intent(self):
        case = self.fixture
        before = case.rows()
        def foreign(query, result):
            if query['operation'] == 'get_current_prior_finalizer_v1':
                result['current_run']['runtime_owner']['generation'] += 1
            return result
        with self.assertRaises(runtime.RuntimeUnavailable):
            self.call('execute', transform=foreign)
        self.assertEqual(case.rows(), before)
        case.preserved()

    def test_unfinalized_handles_never_authorize_removal(self):
        case = self.fixture
        before = case.rows()
        case.finalized = False
        with self.assertRaises(runtime.RuntimeUnavailable):
            self.call('execute')
        self.assertEqual(case.rows(), before)
        case.preserved()
        self.assertEqual(case.mutations, 1)

    def test_unknown_pending_intent_reconciles_without_execution_resend(self):
        case = self.fixture
        original = disposal.os.unlink
        def fail_owned(name, **kwargs):
            if 'dir_fd' in kwargs:
                raise OSError('SCRIPTED before first unlink')
            return original(name, **kwargs)
        with patch.object(disposal.os, 'unlink', side_effect=fail_owned), self.assertRaisesRegex(OSError, 'first unlink'):
            self.call('execute')
        rows = case.rows()
        self.assertTrue(any(row[1] == 'issue_assessment_disposition' and row[3] == 'uncertain' for row in rows))
        with patch.object(disposal.os, 'unlink', side_effect=AssertionError('read-only hook unlinked')):
            self.assertEqual(self.call('reconcile')['outcome'], 'unknown')
            self.assertFalse(self.call('validate_checkpoint', {'fabricated': True})['valid'])
        self.assertEqual(case.rows(), rows)
        case.preserved()
        self.assertEqual(case.mutations, 1)

    def test_missing_committed_finalizer_receipt_refuses_before_effect(self):
        case = self.fixture
        with Ledger(case.repo, case.plan['logical_run'], None) as ledger:
            with ledger.transaction():
                ledger.db.execute("UPDATE operations SET state='uncertain' WHERE kind='issue_alternatives_finalize'")
        rows = case.rows()
        with self.assertRaises(runtime.RuntimeUnavailable):
            self.call('execute')
        self.assertEqual(case.rows(), rows)
        case.preserved()

    def test_generic_dispose_remains_refused_for_original_public_root(self):
        case = self.fixture
        before = case.rows()
        with self.assertRaisesRegex(ValueError, 'disposal held'):
            case.invoke('issue_alternatives_dispose', status='untrusted')
        self.assertEqual(case.rows(), before)
        case.preserved()
