"""Real original selected claim/rejection SQL; current RPC/kernel SCRIPTED."""
import copy
import importlib
import unittest
from unittest.mock import patch

import test_selected_current_applied as applied_fixture


class CurrentChecklistHistory(unittest.TestCase):
    def setUp(self):
        self.a=applied_fixture.CurrentApplied('runTest');self.a.setUp();self.addCleanup(self.a.doCleanups)

    def setup(self):
        a=self.a;a.setup();a.report['checklist']=[];self.initial=a.accept()
        self.module=importlib.import_module(a.module.__package__+'.selected_checklist_history')
        self.source=self.module.source
        self.proof=copy.deepcopy(a.proof)
        self.proof['current_run']['original_action'].update(job_id='prepare',step_id='check')
        self.envelope=copy.deepcopy(a.envelope)
        self.envelope['input']={'plan':a.wire['plan'],'claim':a.wire['claim'],'agent':a.agent,'round':1,'publication':''}
        self.envelope['context'].update(job_id='prepare',step_id='check')
        self.envelope['caller_deadline']['scope']['context']={k:v for k,v in self.envelope['context'].items()
            if k not in ('execution_fingerprint','credential_refs')}
        self.port=self.source.native.CheckPreparePort.from_original_envelope(self.envelope)
        self.calls=[]

    def rpc(self,descriptor,query,end):
        self.calls.append((copy.deepcopy(query),end))
        if query=={'operation':'get_current_run'}:return copy.deepcopy(self.proof['current_run'])
        self.assertEqual(query,{'operation':'get_current_source_mount_v2'})
        return copy.deepcopy(self.proof)

    def read(self,rpc=None):
        with self.a.observed(rpc or self.rpc):
            context=self.source.read(self.port,_actions_root=self.a.f.actions)
            return self.module.read(context,self.a.f.repo,self.a.ledger,self.a.plan)

    def test_actual_selected_claim_and_rejected_report_are_joined_without_dispatch(self):
        self.setup();before={t:self.a.rows(t)for t in ('claims','operations','report_rejections','reservations')}
        value=self.read();facts=self.a.rc.strict_json(value.facts_json)
        self.assertIs(type(value),self.module.SelectedPredecessor)
        self.assertEqual(facts['inputs'],self.envelope['input'])
        self.assertEqual(len(facts['history']),1)
        self.assertEqual(facts['history'][0]['record'],self.a.rc.strict_json(self.initial.record_json))
        self.assertEqual(facts['claim'],self.a.rows('claims')[0])
        self.assertFalse(hasattr(value,'prompt'));self.assertFalse(hasattr(value,'evidence_json'))
        self.assertEqual(before,{t:self.a.rows(t)for t in before})

    def test_deleted_rejection_at_final_source_observation_is_unknown_not_history(self):
        self.setup();injured=[]
        def rpc(d,q,e):
            result=self.rpc(d,q,e)
            if len(self.calls)==8:
                self.a.ledger.db.execute('DELETE FROM report_rejections');injured.append(True)
            return result
        with self.assertRaises(self.a.rc.RuntimeUnavailable):self.read(rpc)
        self.assertEqual(injured,[True]);self.assertEqual(self.a.rows('report_rejections'),[])
        self.assertEqual(len(self.a.rows('operations')),2)

    def test_false_accepted_row_for_original_rejection_refuses(self):
        self.setup();claim=self.a.rows('claims')[0]
        self.a.ledger.db.execute('INSERT INTO accepted_reports VALUES(?,?,?,?,?,?)',
            (claim['report'],claim['task'],'review','forged',self.a.agent,'{}'))
        with self.assertRaises(self.a.rc.RuntimeUnavailable):self.read()
        self.assertEqual(len(self.a.rows('accepted_reports')),1)

    def test_missing_initial_receipt_and_skipped_original_round_cannot_be_repaired(self):
        self.setup()
        [initial]=[row for row in self.a.rows('operations')if row['kind']=='selected-current-applied-v1']
        self.a.ledger.db.execute("DELETE FROM operations WHERE kind='selected-current-applied-v1'")
        with self.assertRaises(self.a.rc.RuntimeUnavailable):self.read()
        self.assertEqual(len(self.a.rows('operations')),1)
        self.a.ledger.db.execute('INSERT INTO operations(id,kind,input,state,result) VALUES(?,?,?,?,?)',
            tuple(initial[key]for key in ('id','kind','input','state','result')))
        self.read()
        self.envelope['input']['round']=2
        self.port=self.source.native.CheckPreparePort.from_original_envelope(self.envelope)
        saved=self.module._saved;lookups=[]
        def lookup(root,ledger,claim,number):
            lookups.append(number);return saved(root,ledger,claim,number)
        with patch.object(self.module,'_saved',new=lookup),self.assertRaises(self.a.rc.RuntimeUnavailable):self.read()
        self.assertIn(1,lookups)
        self.assertEqual([row for row in self.a.rows('operations')if row['kind']=='selected-current-applied-v1'],[initial])
