"""Original public action dispatch with real SQL; mounted/native ports SCRIPTED."""
import copy
from pathlib import Path
import unittest
from unittest.mock import patch

import test_selected_current_checklist_checkpoint as fixture
import action


class CurrentChecklistAction(unittest.TestCase):
    def setUp(self):
        self.f=fixture.CurrentSelectedChecklist('runTest');self.f.setUp();self.addCleanup(self.f.doCleanups)

    def setup(self):
        self.f.setup();self.f.ready_accept();self.a=self.f.a

    def handle(self,rpc=None):
        with patch.object(action,'app',self.a.module.app),patch.object(action,'Ledger',self.a.core.Ledger),\
            patch.object(action,'__file__',str(self.a.f.actions/'helpers/action.py')),self.a.observed(rpc or self.f.rpc):
            return action._handle('native_accept',copy.deepcopy(self.f.envelope),self.a.f.repo,self.a.c.provider)

    def test_public_selected_checklist_accept_joins_original_outer_and_report_transaction(self):
        self.setup();result=self.handle()['result']
        self.assertTrue(result['output']['complete'])
        self.assertEqual(result['evidence']['selected']['kind'],'cf-selected-current-action-join-v1')
        self.assertEqual(len(self.a.rows('claims')),1);self.assertEqual(len(self.a.rows('reservations')),1)
        self.assertEqual(len(self.a.rows('submissions')),1);self.assertEqual(len(self.a.rows('accepted_reports')),1)
        self.assertEqual([r['state']for r in self.a.rows('operations')if r['kind']=='native_accept'],['complete'])

    def test_public_selected_checklist_rejects_sibling_branch_before_report_write(self):
        self.setup();wire=self.f.envelope['input'];selected=self.a.job
        wire['results'][selected]=copy.deepcopy(wire['results']['checklist'])
        before=self.a.rows('operations')
        with self.assertRaises(self.a.rc.RuntimeUnavailable):self.handle()
        self.assertEqual(self.a.rows('submissions'),[]);self.assertEqual(self.a.rows('accepted_reports'),[])
        self.assertEqual(self.a.rows('claims')[0]['state'],'incomplete')
        self.assertEqual(self.a.rows('operations'),before)


class CurrentChecklistOptionalAction(unittest.TestCase):
    setUp=CurrentChecklistAction.setUp
    handle=CurrentChecklistAction.handle

    def rounds(self,required=False,final_report='incomplete'):
        producer=self.f.w.f.a.c.f
        producer.invocation['options']['tasks'][0]['reviewers'][0][0]['required']=required
        self.f.setup();self.a=self.f.a
        self.assertIs(self.a.plan['tasks'][0]['required'],required)
        results=[]
        for number in range(1,4):
            self.f.mode='prepare';self.f.phase='execute'
            self.f.f.proof['current_run']['original_action'].update(job_id='prepare',step_id='check')
            self.f.f.envelope['input']['round']=number
            self.f.f.envelope['context']['operation_key']='checklist-prepare-'+str(number)
            self.f.f.envelope['caller_deadline']['scope']['context']['operation_key']='checklist-prepare-'+str(number)
            self.f.f.port=self.f.f.source.native.CheckPreparePort.from_original_envelope(self.f.f.envelope)
            self.f.ready_accept()
            self.f.envelope['input']['round']=number
            self.f.envelope['context']['operation_key']='checklist-accept-'+str(number)
            self.f.envelope['caller_deadline']['scope']['context']['operation_key']='checklist-accept-'+str(number)
            report=self.f.envelope['input']['results']['checklist']['output']['report']
            report['complete']=False;report['blockers']=['original remaining checklist']
            if number==3 and final_report=='rejected':report['checklist']=[]
            results.append(self.handle()['result'])
        return results

    def test_optional_third_incomplete_public_round_settles_and_replays_without_effects(self):
        results=self.rounds()
        self.assertEqual([(r['output']['complete'],r['output']['settled'])for r in results],
                         [(False,False),(False,False),(False,True)])
        self.assertEqual(self.a.rows('claims')[0]['state'],'optional_failed')
        self.assertEqual([r['round']for r in self.a.rows('submissions')],[1,2,3])
        self.assertEqual(self.a.rows('accepted_reports'),[])
        before={t:self.a.rows(t)for t in ('claims','submissions','report_rejections','accepted_reports','operations','reservations')}
        self.assertEqual(self.handle()['result'],results[-1])
        self.assertEqual(before,{t:self.a.rows(t)for t in before})
        self.assertEqual(len(self.a.rows('claims')),1);self.assertEqual(len(self.a.rows('reservations')),1)

    def test_required_third_incomplete_public_round_never_settles(self):
        results=self.rounds(required=True)
        self.assertFalse(results[-1]['output']['settled'])
        self.assertEqual(self.a.rows('claims')[0]['state'],'incomplete')
        self.assertEqual(self.a.rows('accepted_reports'),[])

    def test_optional_third_contract_rejection_never_settles(self):
        try:self.rounds(final_report='rejected')
        except Exception as error:self.assertIs(type(error),self.a.rc.RuntimeUnavailable)
        else:self.fail('third rejected contract became a successful result')
        self.assertEqual(self.a.rows('claims')[0]['state'],'incomplete')
        self.assertEqual([r['round']for r in self.a.rows('report_rejections')],[0,3])

    def test_optional_terminal_replay_never_repairs_missing_or_changed_report_state(self):
        self.rounds();before={t:self.a.rows(t)for t in ('claims','submissions','operations','reservations')}
        claim=before['claims'][0]
        for state in ('complete','claimed','failed','superseded'):
            self.a.ledger.db.execute('UPDATE claims SET state=? WHERE id=?',(state,claim['id']))
            with self.subTest(state=state),self.assertRaises((self.a.rc.RuntimeUnavailable,ValueError)):self.handle()
        self.a.ledger.db.execute("UPDATE claims SET state='optional_failed' WHERE id=?",(claim['id'],))
        self.a.ledger.db.execute('DELETE FROM submissions WHERE claim_id=? AND round=3',(claim['id'],))
        damaged={t:self.a.rows(t)for t in before}
        with self.assertRaises(self.a.rc.RuntimeUnavailable):self.handle()
        self.assertEqual(damaged,{t:self.a.rows(t)for t in before})
        self.assertEqual(self.a.rows('operations'),before['operations'])

    def test_optional_terminal_callback_loss_rolls_back_original_settlement(self):
        seen=[];handle=self.handle
        def invoke(*args):
            if self.f.envelope['input']['round']!=3:return handle(*args)
            original=self.f.applied.history.report_result
            def lose(root,ledger,claim,assignment,inputs,result):
                if ledger.db.in_transaction and claim['state']=='optional_failed':
                    ledger.db.execute('DELETE FROM submissions WHERE round=3');seen.append(True)
                return original(root,ledger,claim,assignment,inputs,result)
            with patch.object(self.f.applied.history,'report_result',new=lose):return handle(*args)
        with patch.object(self,'handle',new=invoke):
            try:self.rounds()
            except Exception as error:self.assertIs(type(error),self.a.rc.RuntimeUnavailable)
            else:self.fail('lost original submission completed optional settlement')
        self.assertTrue(seen)
        self.assertEqual(self.a.rows('claims')[0]['state'],'incomplete')
        self.assertEqual([r['round']for r in self.a.rows('submissions')],[1,2])
        self.assertEqual(self.a.rows('accepted_reports'),[])
