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

    def handle(self):
        with patch.object(action,'app',self.a.module.app),patch.object(action,'Ledger',self.a.core.Ledger),\
            patch.object(action,'__file__',str(self.a.f.actions/'helpers/action.py')),self.a.observed(self.f.rpc):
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
