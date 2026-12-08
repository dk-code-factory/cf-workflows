"""Fresh actual publication-audience checkpoint; no engine or host execution."""
import copy
import unittest
from unittest.mock import patch
from tests import test_public_entry_reply_full as original
from prfix import app, publishing
from prfix.core import digest
import action


class AudienceCheckpointCurrent(unittest.TestCase):
    def setUp(self):
        self.f = original.FullReplyHelper('test_original_reply_completes_with_independent_audience_and_one_exact_post')
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        setup = self.f.setup_reply
        def current_setup():
            value = setup()
            self.f.endpoint.CONTRACT = copy.deepcopy(self.f.endpoint.CONTRACT)
            self.f.endpoint.CONTRACT['implementation'] = self.f.plan_value['tasks'][0]['implementation']
            return value
        self.f.setup_reply = current_setup
        self.held = self.f.held()
        self.key = 'full-reply-'+str(self.f.operation_attempt-1)
        ident = digest([self.f.plan_value['logical_run'], 'claim', self.key])
        reference = self.f.ledger.db.execute('SELECT result FROM operations WHERE id=?', (ident,)).fetchone()[0]
        self.request = {'protocol':'action-v1', 'phase':'validate_checkpoint',
            'input':{'plan':self.f.plan_ref, 'publication':self.f.prepared['id'], 'task':'publication_audience'},
            'context':{'operation_key':self.key, 'execution_fingerprint':'pure-fixture-execution'},
            'checkpoint':{'result':action._retained_result(self.f.root, reference)['result']}}

    def validate(self):
        return action.handle('claim', self.request, self.f.root, self.f.provider)

    def test_one_fresh_capture_within_each_callback_and_next_callback_captures_again(self):
        real = app._snapshot
        with patch.object(app, '_snapshot', wraps=real) as captured:
            for count in (1, 2):
                before = len(self.f.calls)
                self.assertIs(self.validate()['valid'], True)
                self.assertEqual(captured.call_count, count)
                self.assertEqual(len(self.f.calls)-before, 7)
        self.assertEqual(self.f.ledger.db.execute('SELECT state FROM claims WHERE id=?',
            (self.held['claim'],)).fetchone()[0], 'claimed')


    def test_original_publication_source_checks_still_run_and_refuse_changed_coverage(self):
        real=app._snapshot
        original_source=publishing._source
        def source_with_stale_coverage(root,provider,ledger,plan,reference,**kwargs):
            # This check follows successful claim-currentness against the same
            # request-local snapshot. Source validation still independently runs.
            changed=copy.deepcopy(kwargs['snapshot']);changed['discussion']='stale accepted source'
            return original_source(root,provider,ledger,plan,reference,snapshot=changed)
        with patch.object(app,'_snapshot',wraps=real) as captured, \
             patch.object(publishing,'_source',side_effect=source_with_stale_coverage) as checked:
            self.assertIs(self.validate()['valid'],False)
            captured.assert_called_once();checked.assert_called_once()

    def test_foreign_publication_payload_conflicts_with_real_operation_journal(self):
        self.request['input']['publication']='response_'+'0'*48
        with self.assertRaisesRegex(ValueError,'helper operation identity conflict'):
            self.validate()


if __name__=='__main__':
    unittest.main()
