"""Original incomplete-report SQL joins; no current-worker or prompt grant."""
import copy
import importlib
import time
import unittest
from unittest.mock import patch

import test_ordinary_applied as controlled_fixture
import test_ordinary_baseline_applied as baseline_fixture
import test_retained_source as retained_fixture
import test_runtime_component_controls as wire


class InitialChecklistPredecessor(unittest.TestCase):
    def setup_fixture(self,controlled=True,rejected=False):
        f=(controlled_fixture.OrdinaryApplied if controlled else baseline_fixture.OrdinaryBaselineApplied)('runTest')
        f.setUp();self.addCleanup(f.doCleanups)
        report=f.inputs['report']
        if rejected:report['checklist']=[]
        else:report['complete']=False
        accepted=f.accept();h=f.f.f if controlled else f.h
        module=importlib.import_module(f.module.__package__+'.ordinary_checklist')
        (h.actions/'native.yml').unlink()
        _,proof,_=retained_fixture.RetainedReader.proof(h)
        proof['current_run']['provenance']=copy.deepcopy(h.proof['current_run']['provenance'])
        proof['current_run']['original_action'].update(workflow='workflows/native.yml',job_id='prepare',step_id='check')
        proof['helper_capture']['workflow']='workflows/native.yml'
        envelope=wire.envelope();envelope['context'].update(job_id='prepare',step_id='check')
        envelope['input']={'plan':f.inputs['plan'],'claim':f.inputs['claim'],'agent':f.inputs['agent'],'round':1,'publication':''}
        end=time.monotonic_ns()+8_000_000_000
        envelope['caller_deadline']={'version':1,'clock':'linux-clock-monotonic-v1','end_ns':end,
            'scope':{'phase':'execute','context':{k:v for k,v in envelope['context'].items() if k not in ('execution_fingerprint','credential_refs')},
                'runtime_owner':copy.deepcopy(envelope['runtime_owner'])}}
        port=module.source.CheckPreparePort.from_original_envelope(envelope)
        def rpc(descriptor,query,deadline):
            return copy.deepcopy(proof if query['operation']=='get_current_source_closure_v1' else proof['current_run'])
        f.original_checklist_envelope=envelope
        return f,h,module,port,rpc,accepted

    def test_actual_controlled_baseline_incomplete_and_rejected_original_sql_bind(self):
        for controlled,rejected in ((True,False),(True,True),(False,False),(False,True)):
            f,h,module,port,rpc,accepted=self.setup_fixture(controlled,rejected)
            with self.subTest(controlled=controlled,rejected=rejected),patch.object(f.rc,'_rpc',side_effect=rpc):
                context=module.source.read(port,_actions_root=h.actions)
                before={t:f.rows(t) for t in ('claims','operations','submissions','report_rejections','reservations')}
                value=module.initial_predecessor(context,h.repo,f.ledger,f.plan)
                facts=f.rc.strict_json(value.facts_json)
                self.assertEqual(facts['claim']['state'],'incomplete')
                self.assertEqual(f.core.read_artifact(h.repo,facts['applied_operation']['result']),f.rc.strict_json(accepted.evidence_json))
                original=f.core.read_artifact(h.repo,facts['prior_report_reference'])
                self.assertEqual(original['claim'],f.inputs['claim'])
                self.assertEqual('contract_error' in original,rejected)
                self.assertFalse(hasattr(value,'prompt'));self.assertFalse(hasattr(value,'continuation_allowed'))
                # The same exact guard is valid inside the EXISTING checkpoint
                # transaction; it never opens another one or mutates SQL.
                with f.ledger.transaction():value.recheck(f.plan)
                self.assertEqual(before,{t:f.rows(t) for t in before})

    def test_original_envelope_input_is_detached_and_cannot_be_swapped_after_source_read(self):
        f,h,module,port,rpc,_=self.setup_fixture()
        with patch.object(f.rc,'_rpc',side_effect=rpc):
            context=module.source.read(port,_actions_root=h.actions)
            f.original_checklist_envelope['input']['agent']='foreign'
            value=module.initial_predecessor(context,h.repo,f.ledger,f.plan)
            self.assertEqual(f.rc.strict_json(value.facts_json)['inputs']['agent'],f.inputs['agent'])

    def test_missing_original_receipt_or_duplicate_prior_round_refuses_without_repair(self):
        f,h,module,port,rpc,_=self.setup_fixture()
        with patch.object(f.rc,'_rpc',side_effect=rpc):
            context=module.source.read(port,_actions_root=h.actions)
            row=f.rows('operations')[0]
            with f.ledger.transaction():f.ledger.db.execute('DELETE FROM operations WHERE id=?',(row['id'],))
            before={t:f.rows(t) for t in ('claims','operations','reservations')}
            with self.assertRaises(f.rc.RuntimeUnavailable):module.initial_predecessor(context,h.repo,f.ledger,f.plan)
            self.assertEqual(before,{t:f.rows(t) for t in before})
            with f.ledger.transaction():
                f.ledger.db.execute('INSERT INTO operations(id,kind,input,state,result) VALUES(?,?,?,?,?)',tuple(row[k] for k in ('id','kind','input','state','result')))
                f.ledger.db.execute('INSERT INTO report_rejections VALUES(?,?,?,?,?)',(f.inputs['claim'],0,f.inputs['agent'],'{}','foreign'))
            with self.assertRaises(f.rc.RuntimeUnavailable):module.initial_predecessor(context,h.repo,f.ledger,f.plan)

    def test_same_tx_claim_change_and_rehashed_historical_report_refuse(self):
        f,h,module,port,rpc,_=self.setup_fixture()
        with patch.object(f.rc,'_rpc',side_effect=rpc):
            context=module.source.read(port,_actions_root=h.actions)
            value=module.initial_predecessor(context,h.repo,f.ledger,f.plan)
            with self.assertRaises(f.rc.RuntimeUnavailable),f.ledger.transaction():
                f.ledger.db.execute("UPDATE claims SET state='superseded' WHERE id=?",(f.inputs['claim'],))
                value.recheck(f.plan)
            self.assertEqual(f.rows('claims')[0]['state'],'incomplete')
            # Rehashing artifact and SQL receipt cannot hide an altered actual
            # report digest; the old v2 hashes and SQL/result join still bind it.
            row=f.rows('operations')[-1];prior=f.core.read_artifact(h.repo,row['result'])
            prior['inputs']['report']['blockers']=['changed history']
            base={k:v for k,v in prior.items() if k not in ('result','report_reference','claim_row')}
            with f.ledger.transaction():f.ledger.db.execute('UPDATE operations SET result=?,input=? WHERE id=?',
                (f.core.artifact(h.repo,prior),f.core.digest(base),row['id']))
            with self.assertRaises(f.rc.RuntimeUnavailable):module.initial_predecessor(context,h.repo,f.ledger,f.plan)

    def test_later_round_completed_claim_and_foreign_currentness_never_release_a_prompt(self):
        for injury in ('later-round','complete','current-owner','mounted-source','expired'):
            f,h,module,port,rpc,_=self.setup_fixture()
            with self.subTest(injury=injury),patch.object(f.rc,'_rpc',side_effect=rpc):
                if injury=='later-round':
                    f.original_checklist_envelope['input']['round']=2
                    port=module.source.CheckPreparePort.from_original_envelope(f.original_checklist_envelope)
                context=module.source.read(port,_actions_root=h.actions)
                if injury=='complete':
                    with f.ledger.transaction():f.ledger.db.execute("UPDATE claims SET state='complete' WHERE id=?",(f.inputs['claim'],))
                before={t:f.rows(t) for t in ('claims','operations','submissions','report_rejections','reservations')}
                if injury=='current-owner':
                    def foreign(descriptor,query,end):
                        value=rpc(descriptor,query,end);value['runtime_owner']['generation']+=1
                        return value
                    read=patch.object(f.rc,'_rpc',side_effect=foreign)
                elif injury=='mounted-source':
                    path=h.actions/'helpers/prfix/checklist.py'
                    path.chmod(0o600);path.write_bytes(path.read_bytes()+b'\n# changed retained source\n')
                    read=patch.object(f.rc,'_rpc',side_effect=rpc)
                elif injury=='expired':
                    read=patch.object(f.rc.time,'monotonic',return_value=context.deadline+1)
                else:read=patch.object(f.rc,'_rpc',side_effect=rpc)
                with read,self.assertRaises(f.rc.RuntimeUnavailable):
                    module.initial_predecessor(context,h.repo,f.ledger,f.plan)
                self.assertEqual(before,{t:f.rows(t) for t in before})
