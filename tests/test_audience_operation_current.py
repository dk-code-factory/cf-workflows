"""One request-local audience observation through real claim and acceptance."""
import copy
import unittest
from unittest.mock import patch
from tests import test_public_entry_reply_full as original
from prfix import app,publishing
from prfix.core import digest
from prfix.publication import PublicationError


class AudienceOperationCurrent(unittest.TestCase):
    def setUp(self):
        self.f=original.FullReplyHelper('test_original_reply_completes_with_independent_audience_and_one_exact_post')
        self.f.setUp();self.addCleanup(self.f.doCleanups)
        setup=self.f.setup_reply
        def current_setup():
            value=setup();self.f.endpoint.CONTRACT=copy.deepcopy(self.f.endpoint.CONTRACT)
            self.f.endpoint.CONTRACT['implementation']=self.f.plan_value['tasks'][0]['implementation']
            return value
        self.f.setup_reply=current_setup
        self.f.setup_reply();proposal=self.f.accept_responder()
        self.f.prepared=self.f.op('publication_prepare',{'proposal':proposal})

    def claim(self):
        self.held=self.f.op('claim',{'publication':self.f.prepared['id'],'task':'publication_audience'})
        self.f.audience=app.read_artifact(self.f.root,app._claim(self.f.ledger,self.held['claim'])['assignment'])
        return self.held

    def test_actual_audience_claim_captures_once_and_source_and_assignment_share_same_snapshot(self):
        real=app._snapshot;seen=[];source=publishing._source
        def observed(*args):
            value=real(*args);seen.append(value);return value
        before=len(self.f.calls)
        with patch.object(app,'_snapshot',side_effect=observed) as captured, \
             patch.object(publishing,'_source',wraps=source) as checked:
            self.claim();captured.assert_called_once();checked.assert_called_once()
            self.assertIs(checked.call_args.kwargs['snapshot'],seen[0])
            self.assertEqual(self.f.audience['snapshot'],seen[0])
        self.assertEqual(len(self.f.calls)-before,7)

    def test_actual_audience_native_accept_captures_once_and_next_callback_captures_again(self):
        self.claim();real=app._snapshot;before=len(self.f.calls)
        with patch.object(app,'_snapshot',wraps=real) as captured:
            self.f.finish_audience(self.held)
            # native_accept captures once; task_status's existing audience guard
            # is a distinct later callback and must capture independently.
            self.assertEqual(captured.call_count,2)
        self.assertEqual(len(self.f.calls)-before,14)
        self.assertEqual(app._claim(self.f.ledger,self.held['claim'])['state'],'complete')

    def test_next_native_callback_observes_changed_source_and_refuses(self):
        self.claim();real=app._snapshot
        def stale(*args):
            value=real(*args);return {**value,'discussion':'changed original feedback'}
        with patch.object(app,'_snapshot',side_effect=stale) as captured:
            with self.assertRaisesRegex(PublicationError,'source no longer covers'):
                self.f.finish_audience(self.held)
            captured.assert_called_once()
        self.assertNotEqual(app._claim(self.f.ledger,self.held['claim'])['state'],'complete')

    def test_changed_local_source_before_next_callback_refuses_original_native_report(self):
        self.claim();(self.f.root/'source.txt').write_text('changed evidence\n')
        with self.assertRaises(ValueError):self.f.finish_audience(self.held)
        self.assertNotEqual(app._claim(self.f.ledger,self.held['claim'])['state'],'complete')

    def test_foreign_source_and_original_intent_identity_are_still_checked(self):
        with patch.object(publishing,'_source',side_effect=PublicationError('foreign source')):
            with self.assertRaisesRegex(PublicationError,'foreign source'):self.claim()
        with self.assertRaises(PublicationError):
            self.f.op('claim',{'publication':'response_'+'0'*48,'task':'publication_audience'})

    def test_wrong_native_agent_and_forged_report_never_gain_coverage(self):
        self.claim();report=self.f.audience_result()
        def accept(agent, value):
            return self.f.op('native_accept',{'publication':self.f.prepared['id'],
                'claim':self.held['claim'],'round':0,'results':{
                    'initial':{'status':'succeeded','output':{'agent':agent,'report':value,'status':'succeeded'}},
                    'retry':{'status':'skipped'},'checklist':{'status':'skipped'}}})
        with self.assertRaisesRegex(ValueError,'native agent|native session'):
            accept('not-an-engine-agent',report)
        bad=copy.deepcopy(report);bad['evidence'][0]['sha256']='0'*64
        with self.assertRaisesRegex(ValueError,'source evidence'):
            accept(original.AUDIENCE,bad)
        self.assertNotEqual(app._claim(self.f.ledger,self.held['claim'])['state'],'complete')

    def test_task_dependent_snapshot_context_keeps_separate_fresh_captures(self):
        from prfix import decisions
        real=app._snapshot;original_occurrence=decisions.occurrence
        def task_dependent(plan):
            if len(plan['tasks'])==1 and plan['tasks'][0]['kind']=='reply':
                return plan['tasks'][0]
            return original_occurrence(plan)
        snapshots=[]
        def observed(*args):
            value=real(*args);snapshots.append(value);return value
        with patch.object(decisions,'occurrence',side_effect=task_dependent), \
             patch.object(decisions,'capture_issues',return_value={'source':'original task context'}), \
             patch.object(app,'_snapshot',side_effect=observed) as captured:
            self.claim();self.assertEqual(captured.call_count,2)
        self.assertEqual(snapshots[0]['decision_issues'],{'source':'original task context'})
        self.assertNotIn('decision_issues',snapshots[1])
        self.assertEqual(self.f.audience['snapshot'],snapshots[1])

    def test_plain_task_cannot_consume_internal_audience_observation(self):
        task=self.f.plan_value['tasks'][0]
        with self.assertRaisesRegex(ValueError,'exact read-only publication task'):
            app.prepare_claim(self.f.root,self.f.provider,self.f.ledger,self.f.plan_value,
                {'task':task['id']},_audience_snapshot={})

    def test_non_audience_and_default_direct_audience_calls_remain_fresh(self):
        real=app._snapshot
        with patch.object(app,'_snapshot',wraps=real) as captured:
            self.f.op('alignment_gate',{})
            captured.assert_called_once()
        self.claim()
        active,inputs=publishing.audience_scope(self.f.root,self.f.provider,self.f.ledger,
            self.f.plan_value,'claim',{'publication':self.f.prepared['id'],'task':'publication_audience'})
        # Direct helper calls have no request-local observation and keep their
        # original fresh read. A completed claim/current result is not cached.
        with patch.object(app,'_snapshot',wraps=real) as captured:
            with self.assertRaisesRegex(ValueError,'unfinished logical claim'):
                app.prepare_claim(self.f.root,self.f.provider,self.f.ledger,active,inputs)
            captured.assert_called_once()


if __name__=='__main__':
    unittest.main()
