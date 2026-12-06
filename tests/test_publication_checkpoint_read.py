"""Real local publication journal; no engine/provider/GitHub execution credit."""
import copy
import unittest
from unittest.mock import patch

from tests.test_public_entry_reply_full import FullReplyHelper, service
import action
from prfix import publishing
from prfix.core import digest


class PublicationCheckpointRead(unittest.TestCase):
    def setUp(self):
        self.fixture = FullReplyHelper('test_original_reply_completes_with_independent_audience_and_one_exact_post')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.f = self.fixture
        original_setup = self.f.setup_reply
        def current_closure_setup():
            result = original_setup()
            # This component consumes the actual helper closure; every original
            # role/grant/source/report field stays unchanged.
            self.f.endpoint.CONTRACT = copy.deepcopy(self.f.endpoint.CONTRACT)
            self.f.endpoint.CONTRACT['implementation'] = self.f.plan_value['tasks'][0]['implementation']
            return result
        self.f.setup_reply = current_closure_setup
        held = self.f.held()
        self.inputs = self.f.finish_audience(held)
        self.key = 'full-reply-' + str(self.f.operation_attempt)
        self.request = {'protocol': 'action-v1', 'phase': 'validate_checkpoint',
            'input': {'plan': self.f.plan_ref, **self.inputs},
            'context': {'operation_key': self.key, 'execution_fingerprint': 'pure-fixture-execution'}}

    def pending(self):
        self.f.mode = 'lost-ack'
        with self.assertRaises(service.LostAcknowledgement):
            self.f.op('publication_execute', self.inputs)
        request = {**self.request, 'phase': 'reconcile'}
        result = action.handle('publication_execute', request, self.f.root, self.f.provider)
        self.assertEqual(result['outcome'], 'completed')
        self.assertIn('publication_proof', result['result']['evidence'])
        self.request['checkpoint'] = {'result': result['result']}

    def validate(self):
        return action.handle('publication_execute', self.request, self.f.root, self.f.provider)

    def test_one_actual_current_effect_capture_per_publication_proof_checkpoint(self):
        self.pending()
        original = publishing.validate_operation
        with patch.object(publishing, 'validate_operation', wraps=original) as checked:
            before = len(self.f.calls)
            self.assertIs(self.validate()['valid'], True)
            self.assertEqual((checked.call_count, len(self.f.calls) - before), (1, 7))
            # Nothing survives the call: the next request checks the world again.
            before = len(self.f.calls)
            self.assertIs(self.validate()['valid'], True)
            self.assertEqual((checked.call_count, len(self.f.calls) - before), (2, 7))
        self.assertEqual(self.f.ledger.db.execute('SELECT state FROM publication_intents').fetchone()[0], 'pending')
        self.assertEqual(__import__('json').loads(self.f.service_state.read_bytes())['posts'], 1)

    def test_artifact_backed_checkpoint_still_checks_current_effect_once(self):
        output = self.f.op('publication_execute', self.inputs)
        ident = digest([self.f.plan_value['logical_run'], 'publication_execute', self.key])
        saved = self.f.ledger.db.execute('SELECT result FROM operations WHERE id=?', (ident,)).fetchone()[0]
        self.request['checkpoint'] = {'result': action._retained_result(self.f.root, saved)['result']}
        original = publishing.validate_operation
        with patch.object(publishing, 'validate_operation', wraps=original) as checked:
            before = len(self.f.calls)
            self.assertIs(self.validate()['valid'], True)
            self.assertEqual((checked.call_count, len(self.f.calls) - before), (1, 7))

    def test_false_current_effect_check_is_not_repeated_or_accepted(self):
        self.pending()
        with patch.object(publishing, 'validate_operation', return_value=False) as checked:
            self.assertIs(self.validate()['valid'], False)
            checked.assert_called_once()

    def test_foreign_operation_and_input_evidence_refuse_before_remote_observation(self):
        self.pending()
        original = copy.deepcopy(self.request['checkpoint'])
        for field in ('operation', 'input'):
            self.request['checkpoint'] = copy.deepcopy(original)
            self.request['checkpoint']['result']['evidence'][field] = '0' * 64
            with patch.object(publishing, 'validate_operation', side_effect=AssertionError('foreign evidence observed')):
                self.assertIs(self.validate()['valid'], False)

    def test_stale_or_missing_current_effect_refuses_without_resend(self):
        import json
        self.pending()
        state = self.f.service_state
        state.write_bytes(json.dumps({'version': 1, 'posts': 0, 'reply': None}).encode())
        original = publishing.validate_operation
        with patch.object(publishing, 'validate_operation', wraps=original) as checked:
            self.assertIs(self.validate()['valid'], False)
            checked.assert_called_once()
        self.assertEqual(json.loads(state.read_bytes())['posts'], 0)
        self.assertEqual(sum(argv[1:] == service.POST for argv, _ in self.f.calls), 1)

    def test_changed_receipt_or_private_state_owner_refuses(self):
        self.pending()
        original_checkpoint = copy.deepcopy(self.request['checkpoint'])
        self.request['checkpoint']['result']['output']['receipt']['result']['id'] = 999
        self.assertIs(self.validate()['valid'], False)
        # The backend ownership checks remain independent of call deduplication.
        self.request['checkpoint'] = original_checkpoint
        self.f.service_state.unlink()
        self.f.service_state.symlink_to(self.f.root / 'source.txt')
        self.assertIs(self.validate()['valid'], False)

    def test_corrupt_retained_audience_evidence_and_rendered_input_refuse(self):
        self.pending()
        original = copy.deepcopy(self.request)
        self.request['input']['id'] = 'response_' + '0' * 48
        with patch.object(publishing, 'validate_operation', side_effect=AssertionError('changed input observed')):
            with self.assertRaisesRegex(ValueError, 'helper operation identity conflict'):
                self.validate()
        self.request = original
        reference = self.f.ledger.db.execute(
            "SELECT reference FROM accepted_reports WHERE task LIKE 'audience:%'").fetchone()[0]
        from pathlib import Path
        (Path(self.f.state_dir) / reference).write_bytes(b'{}')
        self.assertIs(self.validate()['valid'], False)

    def test_publication_proof_current_validation_precedes_local_target_checkpoint(self):
        self.pending()
        original = publishing.validate_operation
        evidence = self.request['checkpoint']['result']['evidence']
        with patch.object(publishing, 'validate_operation', wraps=original) as checked, \
             patch('prfix.repository_drafting.checkpoint', return_value=True) as local:
            result = action._validate_checkpoint('publication_execute', self.f.root, self.f.provider,
                self.f.ledger, {**self.f.plan_value, 'target': {}}, self.request['input'],
                evidence['operation'], evidence['input'], self.request['checkpoint']['result'])
            self.assertIs(result['valid'], True)
            checked.assert_called_once(); local.assert_called_once()
        with patch.object(publishing, 'validate_operation', return_value=False) as checked, \
             patch('prfix.repository_drafting.checkpoint', side_effect=AssertionError('invalid proof reached target')):
            result = action._validate_checkpoint('publication_execute', self.f.root, self.f.provider,
                self.f.ledger, {**self.f.plan_value, 'target': {}}, self.request['input'],
                evidence['operation'], evidence['input'], self.request['checkpoint']['result'])
            self.assertIs(result['valid'], False)
            checked.assert_called_once()
