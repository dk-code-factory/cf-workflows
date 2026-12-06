"""Actual original round1 app SQL; all authenticated engine RPCs SCRIPTED."""
import copy
import hashlib
import importlib
import unittest
from unittest.mock import patch

import test_ordinary_checklist_checkpoint as prepared_fixture
import test_retained_source as retained_fixture
import test_ordinary_baseline_applied as baseline_fixture


class OriginalChecklistApplied(unittest.TestCase):
    def fixture(self,controlled=True,rejected=False,incomplete=False):
        helper=prepared_fixture.OriginalChecklistCheckpoint('runTest');self.addCleanup(helper.doCleanups)
        f,h,checkpoint,port,provider,old_rpc,phase,calls,prepared_native=helper.fixture(controlled)
        with patch.object(f.rc,'_rpc',side_effect=old_rpc):
            prepared=checkpoint.execute(port,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)['result']
        module=importlib.import_module(checkpoint.__package__+'.ordinary_checklist_applied')
        raw=h.base_files['workflows/native.yml'][1]
        (h.actions/'native.yml').write_bytes(raw);(h.actions/'native.yml').chmod(0o444)
        _,proof,_=retained_fixture.RetainedReader.proof(h)
        proof['current_run']['provenance']=copy.deepcopy(prepared_native['current_run']['provenance'])
        proof['current_run']['original_action'].update(workflow='workflows/native.yml',job_id='accept',step_id='accepted',attempt_id='checklist-accept')
        proof['helper_capture']['workflow']='workflows/native.yml'
        envelope=copy.deepcopy(f.original_checklist_envelope)
        envelope['context'].update(job_id='accept',step_id='accepted',attempt_id='checklist-accept',operation_key='original-checklist-accept')
        envelope['caller_deadline']['scope']['context']={k:v for k,v in envelope['context'].items()
            if k not in ('execution_fingerprint','credential_refs')}
        report=copy.deepcopy(f.report);report['complete']=not incomplete
        if rejected:report['checklist']=[]
        selected={'agent':f.inputs['agent'],'report':report,'status':'succeeded','error':'','failure_class':'','unsafe_failure_class':''}
        envelope['input']={'plan':f.inputs['plan'],'claim':f.inputs['claim'],'mode':'checklist','round':1,
            'publication':'','results':{'initial':{'status':'skipped','output':{}},'retry':{'status':'skipped','output':{}},
                'checklist':{'status':'succeeded','output':selected}}}
        initial_record=next(f.core.read_artifact(h.repo,r['result']) for r in f.rows('operations') if r['kind']==checkpoint._KIND)
        old=f.rc.strict_json(f.rc.go_json(initial_record['predecessor']['initial_native']))
        native=copy.deepcopy(old)
        native.update(current_run=copy.deepcopy(proof['current_run']),coordinate='workflows/native.yml/jobs/checklist/steps/task',
            attempt_id='checklist-selected-attempt',selected_attempt_id='checklist-selected-attempt',
            task_attempt_id='checklist-owner-attempt',message_owner_attempt_id='checklist-owner-attempt',
            invocation_id='checklist-message-2',operation_digest='1'*64,dispatch_input_digest='2'*64,
            structured_sha256=hashlib.sha256(f.rc.go_json(report)).hexdigest(),
            message={'sequence':2,'generation':old['message']['generation'],'status':'succeeded'},
            worker={'task_turns':old['delivery']['turns'],'remaining_turns':6,'status':'idle'})
        schema=f.rc.strict_json(raw)['schemas']['task-report']
        native.update(module.initial.delivery_digests({'prompt':prepared['output']['prompt'],'task_input':prepared['output']['task_input']},schema))
        calls=[]
        def rpc(descriptor,query,end):
            calls.append((query['operation'],end))
            if query['operation']=='get_current_native_dependency_v2':return copy.deepcopy(native)
            return copy.deepcopy(proof if query['operation']=='get_current_source_closure_v1' else proof['current_run'])
        return f,h,module,provider,envelope,rpc,calls,native,prepared

    def test_original_controlled_baseline_complete_incomplete_and_contract_rejected_reports_commit_with_proofs(self):
        for controlled,rejected,incomplete in ((True,False,False),(False,False,False),(True,False,True),(False,True,False)):
            f,h,module,provider,envelope,rpc,calls,native,prepared=self.fixture(controlled,rejected,incomplete)
            reservations=f.rows('reservations');claims=f.rows('claims')
            with self.subTest(controlled=controlled,rejected=rejected,incomplete=incomplete),patch.object(f.rc,'_rpc',side_effect=rpc):
                result=module.accept(envelope,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)['result']
            self.assertEqual([op for op,end in calls],['get_current_source_closure_v1']+['get_current_native_dependency_v2']*3)
            self.assertEqual(len({end for op,end in calls}),1)
            self.assertTrue(all(end<=envelope['caller_deadline']['end_ns']/1e9 for op,end in calls))
            self.assertEqual(f.rows('reservations'),reservations);self.assertEqual(len(f.rows('claims')),len(claims))
            self.assertEqual(result['output']['complete'],not (rejected or incomplete))
            self.assertEqual(result['output']['native_report'],envelope['input']['results']['checklist']['output']['report'])
            self.assertNotIn('feedback',result['output']);self.assertNotIn('checklist',result['output'])
            row=next(r for r in f.rows('operations') if r['kind']==module._KIND)
            proof=f.core.read_artifact(h.repo,row['result'])
            self.assertEqual(proof['native'],native);self.assertEqual(proof['inputs']['round'],1)
            self.assertEqual(proof['claim_row']['report'],result['output']['report'])
            self.assertEqual(row['state'],'complete')
            outer=next(r for r in f.rows('operations') if r['id']==result['evidence']['operation'])
            self.assertEqual(outer['state'],'complete');self.assertEqual(outer['result'],result['evidence']['artifact'])
            table='report_rejections' if rejected else 'submissions'
            self.assertEqual([r['round'] for r in f.rows(table) if r['round']==1],[1])

    def test_flat_original_wire_refuses_wrappers_wrong_modes_rounds_and_noncanonical_branches_before_source_read(self):
        f,h,module,provider,envelope,rpc,calls,native,prepared=self.fixture()
        before={t:f.rows(t) for t in ('claims','operations','reservations','submissions')}
        for injury in ('wrapped','mode','round0','round2','round-bool','publication','extra','initial-active','retry-active','status','error'):
            value=copy.deepcopy(envelope)
            if injury=='wrapped':value['input']={'operation':'native_accept','payload':value['input']}
            elif injury=='mode':value['input']['mode']='retry'
            elif injury=='round0':value['input']['round']=0
            elif injury=='round2':value['input']['round']=2
            elif injury=='round-bool':value['input']['round']=True
            elif injury=='publication':value['input']['publication']='foreign'
            elif injury=='extra':value['input']['selector']='foreign'
            elif injury=='initial-active':value['input']['results']['initial']['status']='succeeded'
            elif injury=='retry-active':value['input']['results']['retry']['status']='succeeded'
            elif injury=='status':value['input']['results']['checklist']['output']['status']='failed'
            else:value['input']['results']['checklist']['output']['error']='unknown'
            with self.subTest(injury=injury),patch.object(f.rc,'_rpc',side_effect=rpc),self.assertRaises(f.rc.RuntimeUnavailable):
                module.accept(value,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)
        self.assertEqual(calls,[]);self.assertEqual(before,{t:f.rows(t) for t in before})

    def test_native_identity_prompt_contract_scope_and_current_worker_injuries_refuse_before_report_sql(self):
        f,h,module,provider,envelope,rpc,calls,native,prepared=self.fixture()
        before={t:f.rows(t) for t in ('claims','operations','reservations','submissions')}
        for path,value in ((('coordinate',),'workflows/native.yml/jobs/initial/steps/task'),(('current_run','runtime_owner','generation'),99),
                (('agent',),'agent_'+'0'*32),(('session_fingerprint',),'0'*64),(('definition_identity',),'0'*64),
                (('delivery','effort'),'foreign'),(('delivery','turns'),True),(('message','sequence'),1),
                (('message','generation'),False),(('message','status'),'failed'),(('worker','status'),'closed'),
                (('worker','remaining_turns'),9),(('prompt_sha256',),'0'*64),(('input_sha256',),'0'*64),
                (('output_sha256',),'0'*64),(('structured_sha256',),'0'*64),(('skill_identity',),'foreign')):
            injured=copy.deepcopy(native);target=injured
            for k in path[:-1]:target=target[k]
            target[path[-1]]=value
            def read(descriptor,query,end):
                return copy.deepcopy(injured) if query['operation']=='get_current_native_dependency_v2' else rpc(descriptor,query,end)
            with self.subTest(path=path),patch.object(f.rc,'_rpc',side_effect=read),self.assertRaises(f.rc.RuntimeUnavailable):
                module.accept(envelope,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)
        self.assertEqual(before,{t:f.rows(t) for t in before})

    def test_real_report_transaction_interruption_rolls_back_original_rows_and_both_receipts(self):
        f,h,module,provider,envelope,rpc,calls,native,prepared=self.fixture()
        before={t:f.rows(t) for t in ('claims','reservations','submissions','report_rejections')}
        f.ledger.db.execute("CREATE TEMP TRIGGER fail_checklist_proof BEFORE INSERT ON operations WHEN NEW.kind='ordinary-checklist-applied-v1' BEGIN SELECT RAISE(ABORT,'fixture after original report SQL'); END")
        with patch.object(f.rc,'_rpc',side_effect=rpc),self.assertRaises(f.rc.RuntimeUnavailable):
            module.accept(envelope,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)
        self.assertEqual(before,{t:f.rows(t) for t in before})
        self.assertFalse(any(r['kind']==module._KIND for r in f.rows('operations')))
        self.assertEqual([r['state'] for r in f.rows('operations') if r['kind']=='native_accept'],['uncertain'])

    def test_final_native_revocation_and_claim_mutation_roll_back_and_no_default_route_is_enabled(self):
        for injury in ('final-native','before-claim','final-mount'):
            f,h,module,provider,envelope,rpc,calls,native,prepared=self.fixture()
            before={t:f.rows(t) for t in ('claims','reservations','submissions','report_rejections')}
            def read(descriptor,query,end):
                value=rpc(descriptor,query,end);n=sum(op=='get_current_native_dependency_v2' for op,stop in calls)
                if query['operation']=='get_current_native_dependency_v2':
                    if injury=='final-native' and n==3:value['worker']['remaining_turns']=5
                    elif injury=='before-claim' and n==2:f.ledger.db.execute("UPDATE claims SET state='superseded' WHERE id=?",(f.inputs['claim'],))
                    elif injury=='final-mount' and n==3:
                        p=h.actions/'native.yml';p.chmod(0o600);p.write_bytes(p.read_bytes()+b'\n')
                return value
            with self.subTest(injury=injury),patch.object(f.rc,'_rpc',side_effect=read),self.assertRaises(f.rc.RuntimeUnavailable):
                module.accept(envelope,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)
            self.assertEqual(before,{t:f.rows(t) for t in before})
            self.assertFalse(any(r['kind']==module._KIND for r in f.rows('operations')))
        import action
        self.assertIn('ordinary checklist continuation remains HOLD',__import__('pathlib').Path(action.__file__).read_text())

    def test_missing_preparation_and_unsealed_or_combined_permits_never_enter_report_transaction(self):
        f,h,module,provider,envelope,rpc,calls,native,prepared=self.fixture()
        wire,inputs=module._wire(envelope)
        for kwargs in ({'_ordinary_checklist':object()}, {'_ordinary_checklist':object(),'_ordinary_applied':object()},
                       {'_ordinary_checklist':object(),'_ordinary_source':object()}):
            with self.assertRaises(ValueError):module.app.accept(h.repo,provider,f.ledger,f.plan,inputs,**kwargs)
        with f.ledger.transaction():f.ledger.db.execute('DELETE FROM operations WHERE kind=?',(module.checkpoint._KIND,))
        before={t:f.rows(t) for t in ('claims','operations','reservations','submissions')}
        with patch.object(f.rc,'_rpc',side_effect=rpc),self.assertRaises(f.rc.RuntimeUnavailable):
            module.accept(envelope,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)
        self.assertEqual(before,{t:f.rows(t) for t in before})

    def test_committed_response_loss_keeps_original_result_and_fresh_sql_proof_without_replaying_acceptance(self):
        f,h,module,provider,envelope,rpc,calls,native,prepared=self.fixture()
        original_read=f.core.read_artifact
        def lost(root,reference):
            committed=f.ledger.db.execute("SELECT result FROM operations WHERE kind='native_accept' AND state='complete'").fetchone()
            if committed and not f.ledger.db.in_transaction and reference==committed['result']:
                raise OSError('fixture response lost after original report/proof commit')
            return original_read(root,reference)
        with patch.object(f.rc,'_rpc',side_effect=rpc),patch.object(f.core,'read_artifact',side_effect=lost),self.assertRaises(f.rc.RuntimeUnavailable):
            module.accept(envelope,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)
        before={t:f.rows(t) for t in ('claims','operations','reservations','submissions','report_rejections')}
        inner=next(r for r in before['operations'] if r['kind']==module._KIND)
        outer=next(r for r in before['operations'] if r['kind']=='native_accept')
        self.assertEqual((inner['state'],outer['state']),('complete','complete'))
        with f.core.Ledger(h.repo,f.plan['logical_run'],f.plan['pr']['url'],read_only=True) as readonly:
            # This is real fresh SQLite proof inspection, NOT the still-missing
            # D2b authenticated historical checkpoint/reentry consumer.
            record=original_read(h.repo,inner['result']);base={k:v for k,v in record.items() if k not in ('result','report_reference','claim_row')}
            self.assertEqual(inner['input'],f.core.digest(base));self.assertEqual(record['native'],native)
            row=dict(readonly.db.execute('SELECT * FROM claims WHERE id=?',(f.inputs['claim'],)).fetchone())
            self.assertEqual(row,record['claim_row'])
            module._result_rows(h.repo,readonly,row,original_read(h.repo,row['assignment']),record['inputs'],record['result'])
            wrapper=original_read(h.repo,outer['result'])
            self.assertEqual(wrapper['result']['evidence']['ordinary_checklist_applied']['reference'],inner['result'])
            self.assertEqual(wrapper['result']['output']['report'],row['report'])
        with patch.object(f.rc,'_rpc',side_effect=rpc),self.assertRaises(f.rc.RuntimeUnavailable):
            module.accept(envelope,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)
        self.assertEqual(before,{t:f.rows(t) for t in before})

    def test_legacy_native_source_read_keeps_remote_guards_and_closed_seed_has_no_worker_grant(self):
        f,h,module,provider,envelope,rpc,calls,native,prepared=self.fixture()
        port=module.source.NativeAcceptPort.from_original_envelope(envelope)
        with patch.object(f.rc,'_rpc',side_effect=rpc):
            old=module.source.read(port,_actions_root=h.actions)
            self.assertEqual([op for op,end in calls],['get_current_run','get_current_source_closure_v1','get_current_run'])
            calls.clear();new=module.source.read_for_checklist_accept(port,_actions_root=h.actions)
            self.assertEqual([op for op,end in calls],['get_current_source_closure_v1'])
            self.assertEqual(old.before_json,new.before_json);self.assertEqual(old.association_json,new.association_json)
            calls.clear();new.recheck_local();self.assertEqual(calls,[])
            self.assertFalse(hasattr(new,'continuation_allowed'));self.assertFalse(hasattr(new,'prompt'))

    def test_original_verifier_definition_and_duplicate_sibling_session_guard_are_retained(self):
        original=baseline_fixture.OrdinaryBaselineApplied
        with patch.object(baseline_fixture,'OrdinaryBaselineApplied',side_effect=lambda name:
                original('test_original_verifier_distinct_role_and_session_accepts_without_inheriting_selected_controls')):
            f,h,module,provider,envelope,rpc,calls,native,prepared=self.fixture(False)
        task=module.app._task(f.plan,f.rows('claims')[0]['task'])
        self.assertEqual(task['id'],'finding_verification');self.assertNotIn('agent',task)
        self.assertNotIn('native_control',task)
        with patch.object(f.rc,'_rpc',side_effect=rpc):
            result=module.accept(envelope,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)['result']
        row=next(r for r in f.rows('operations') if r['kind']==module._KIND)
        proof=f.core.read_artifact(h.repo,row['result'])
        self.assertEqual(proof['native']['definition_sha256'],hashlib.sha256(h.base_files['workflows/agents/verifier.yaml'][1]).hexdigest())
        self.assertEqual(proof['native']['delivery'],native['delivery']);self.assertTrue(result['output']['complete'])
        f,h,module,provider,envelope,rpc,calls,native,prepared=self.fixture()
        row=copy.deepcopy(f.rows('claims')[0]);row.update(id='foreign-sibling-claim',task='finding_verification')
        with f.ledger.transaction():f.ledger.db.execute('INSERT INTO claims('+','.join(row)+') VALUES('+','.join('?' for k in row)+')',tuple(row.values()))
        before={t:f.rows(t) for t in ('claims','operations','reservations','submissions')}
        with patch.object(f.rc,'_rpc',side_effect=rpc),self.assertRaises(f.rc.RuntimeUnavailable):
            module.accept(envelope,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)
        self.assertEqual(before,{t:f.rows(t) for t in before})

    def test_numeric_contract_rejection_preserves_original_json_number_values_and_exact_native_digest(self):
        f,h,module,provider,envelope,rpc,calls,native,prepared=self.fixture()
        report=envelope['input']['results']['checklist']['output']['report']
        report['checklist']=[]  # Original existing contract-error path, not a new schema rule.
        report['foreign_numeric_contract_field']={'fraction':0.1,'whole_decimal':1.0,'large_integer':9007199254740993}
        native['structured_sha256']=hashlib.sha256(f.rc.go_json(report)).hexdigest()
        with patch.object(f.rc,'_rpc',side_effect=rpc):
            result=module.accept(envelope,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)['result']
        self.assertFalse(result['output']['complete'])
        row=next(r for r in f.rows('report_rejections') if r['round']==1)
        actual=f.core.bounded_json(row['report'])
        self.assertEqual(actual,report);self.assertIs(type(actual['foreign_numeric_contract_field']['fraction']),float)
        saved=f.core.read_artifact(h.repo,result['output']['report'])
        self.assertEqual(saved['report'],report)

    def test_original_app_parser_must_preserve_every_authenticated_numeric_token(self):
        f,h,module,provider,envelope,rpc,calls,native,prepared=self.fixture()
        for raw in (b'{"value":0.1}',b'{"value":1.0}',b'{"value":9007199254740993}'):
            self.assertEqual(f.rc.go_json(module._application_json(raw)),raw)
        for raw in (b'{"value":1e3}',b'{"value":9007199254740993.0}',b'{"value":-0}',
                    b'{"value":0.10000000000000001}',b'{"value":1,"value":2}',b'{"value":NaN}'):
            with self.subTest(raw=raw),self.assertRaises((ValueError,f.rc.RuntimeUnavailable)):
                module._application_json(raw)
