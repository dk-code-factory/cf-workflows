"""Source-only finalizer: actual Git/O1/O2/Walk/journal; SCRIPTED engine handle port.

No engine finalization/disposal qualification is asserted by these tests.
"""
import copy
import base64
import hashlib
import json
import multiprocessing
from pathlib import Path
import shutil
import sqlite3
import time
from unittest.mock import patch

import yaml
from test_issue_public_execution import PublicFixture, EXECUTION
import action
from cf_workflows import dk_pr_fix
from cf_workflows import recovery
from prfix import issue_alternatives as issue, issue_finalization as final, runtime_controls as runtime
from prfix.core import Ledger, read_artifact, state_directory, digest


class IssueFinalization(PublicFixture):
    def setUp(self):
        super().setUp()
        outcome=self.dispatch()
        self.terminal=outcome['analysis']
        self.finalized=False;self.mutations=0;self.injury=None
        self.scratch=state_directory(self.repo)/'issue-assessments'
        self.history={path.name:path.read_bytes() for path in self.scratch.rglob('issue.alignment.sqlite*')}
        self.history_sql=self.sql_history()
        self.restored=False

    def sql_history(self):
        result={}
        for path in self.scratch.rglob('issue.alignment.sqlite'):
            db=sqlite3.connect('file:'+str(path)+'?mode=ro',uri=True)
            try:result[path.name]=list(db.iterdump())
            finally:db.close()
        return result

    def envelope(self,phase='execute',checkpoint=None):
        context={'run_id':self.current['root_run_id'],'job_id':final.handles.JOB,'step_id':final.handles.STEP,
            'iteration':1,'attempt_id':'9'*32,'attempt':1,'generation':1,
            'operation_key':'original-finalizer','execution_fingerprint':EXECUTION}
        owner=copy.deepcopy(self.current['runtime_owner'])
        envelope={'protocol':'action-v1','phase':phase,'context':context,'runtime_owner':owner,
            'input':{'operation':final.OPERATION,'payload':{'plan':self.reference,'task':self.task,'terminal':self.terminal}},
            'task_state':{'socket':'/engine-task-state/rpc.sock','token':'f'*64}}
        envelope['caller_deadline']={'version':1,'clock':'linux-clock-monotonic-v1','end_ns':time.monotonic_ns()+2_000_000_000,
            'scope':{'phase':phase,'context':{k:v for k,v in context.items() if k!='execution_fingerprint'},'runtime_owner':owner}}
        if checkpoint is not None:envelope['checkpoint']={'result':checkpoint}
        return envelope

    def rpc(self,envelope):
        def call(descriptor,query,deadline):
            self.assertEqual(descriptor,envelope['task_state'])
            self.assertLessEqual(deadline*1e9,envelope['caller_deadline']['end_ns'])
            self.assertIn(query,({'operation':'get_current_run'},{'operation':'get_current_native_handles_v1'}, {'operation':'finalize_current_native_handles_v1'},{'operation':'get_current_original_root_source_v1'}))
            if query['operation']=='finalize_current_native_handles_v1':
                self.mutations+=1
                if self.injury:self.injury()
                self.finalized=True
            current={**copy.deepcopy(self.current),'phase':envelope['phase'],
                'original_action':{'workflow':final.handles.ROOT,**{k:v for k,v in envelope['context'].items()
                    if k not in ('operation_key','execution_fingerprint')}}}
            if query['operation']=='get_current_run':return current
            if query['operation']=='get_current_original_root_source_v1':
                raw=(dk_pr_fix.INSTALL/final.handles.ROOT).read_bytes()
                return {'version':1,'kind':'helper-original-root-source-v1','execution_authority':'none','current_run':current,
                    'capture_identity':'6'*64,'root':{'workflow':final.handles.ROOT,'mode':0o644,'size':len(raw),
                    'sha256':hashlib.sha256(raw).hexdigest(),'data':base64.b64encode(raw).decode()}}
            result={'version':1,'kind':'helper-native-handles-v1','execution_authority':'none','current_run':current,
                'scope_digest':'5'*64,'capture_identity':'6'*64,'finalized':self.finalized,'handles':[]}
            for i in range(1,6):
                attempt=format(100+i,'032x')
                result['handles'].append({'run_id':format(200+i,'032x'),'workflow':final.handles.STAGE,
                    'job':'native','step':'stage','iteration':1,'attempt_id':attempt,'attempt_status':'succeeded',
                    'message_owner_attempt_id':attempt,'attempt':1,'agent':'agent_'+format(i,'032x'),
                    'worker_present':True,'closed':self.finalized,'messages':[{'message_id':format(300+i,'032x'),
                        'sequence':1,'generation':1,'status':'succeeded','session_fingerprint':'2'*64,
                        'result_sha256':'3'*64,'terminal':True,'cleanup_confirmed':self.finalized}]})
            # Historical failed partial is retained independently of accepted stages.
            result['handles'][0]['messages'].append({'message_id':'8'*32,'sequence':2,'generation':0,
                'status':'canceled','session_fingerprint':'','result_sha256':'7'*64,
                'terminal':True,'cleanup_confirmed':self.finalized})
            return result
        return call

    def finalize(self,phase='execute',checkpoint=None):
        envelope=self.envelope(phase,checkpoint)
        with patch.object(runtime,'_rpc',side_effect=self.rpc(envelope)), \
             patch.object(action,'GitHub',side_effect=AssertionError('no provider')):
            result=action.handle('invoke',envelope,self.repo)
        if phase=='execute':self.commit_receipt(result['result']['output'])
        return result

    def commit_receipt(self,closure,phase='execute',checkpoint=None):
        envelope=self.envelope(phase,checkpoint)
        envelope['context']['step_id']=final.handles.COMMIT_STEP
        envelope['context']['operation_key']='original-finalizer-receipt'
        envelope['input']['operation']='issue_alternatives_commit_finalization'
        envelope['input']['payload']['closure']=closure
        envelope['caller_deadline']['scope']['context']={k:v for k,v in envelope['context'].items() if k!='execution_fingerprint'}
        with patch.object(runtime,'_rpc',side_effect=self.rpc(envelope)),patch.object(action,'GitHub',side_effect=AssertionError('no provider')):
            return action.handle('invoke',envelope,self.repo)

    def preserved(self):
        if self.restored:
            # The suite's SQLite backup/restore changes physical header counters;
            # every historical assessment row must remain identical.
            self.assertEqual(self.sql_history(),self.history_sql)
        else:
            self.assertEqual({path.name:path.read_bytes() for path in self.scratch.rglob('issue.alignment.sqlite*')},self.history)
        terminal=read_artifact(self.repo,self.terminal)
        self.assertEqual(len(terminal['attempts']),5)
        self.assertTrue(all(read_artifact(self.repo,ref)['result'] is not None for ref in terminal['attempts']))

    def test_fixed_inline_graph_has_literal_hold_no_input_activation_or_generic_privilege(self):
        graph=yaml.safe_load((dk_pr_fix.INSTALL/'workflows/issue-alternatives-repository.yml').read_text())
        node=graph['jobs']['finalize_assessments']
        # Keep this historical selector identity; I3 enables only the fixed two-step job.
        self.assertEqual(node['if'],'${{ true }}');self.assertEqual(node['needs'],['analysis'])
        step,commit=node['steps']
        self.assertEqual(commit['id'],final.handles.COMMIT_STEP)
        self.assertNotIn('native-handles',commit)
        self.assertEqual(commit['input']['payload']['closure'],'${{ steps.finalize.outputs }}')
        self.assertEqual(step['id'],final.handles.STEP)
        self.assertEqual(step['native-handles'],'close-direct-needs-v1')
        self.assertEqual(step['caller-deadline'],'original-context-v1')
        self.assertEqual(step['effect'],'external_mutation')
        self.assertEqual(step['input']['operation'],final.OPERATION)
        self.assertNotIn('native-handles',(dk_pr_fix.INSTALL/'workflows/helper.yml').read_text())
        self.assertNotIn('dispose',json.dumps(graph['jobs']))
        self.preserved()

    def test_authored_two_step_wire_executes_then_readonly_reentry_joins_committed_receipt(self):
        # Actual authored wire/dataflow, real application journals; RPC is SCRIPTED.
        graph=yaml.safe_load((dk_pr_fix.INSTALL/final.handles.ROOT).read_bytes())
        node=graph['jobs']['finalize_assessments']
        self.assertEqual(node['if'],'${{ true }}')
        self.assertEqual(node['container']['files'],['helpers/','agents/','native.yml'])
        self.assertEqual([step['id'] for step in node['steps']],['finalize','commit_finalization'])
        closure=None
        for step in node['steps']:
            self.assertEqual(step['argv'],['python3','-B','/actions/helpers/action.py','invoke'])
            self.assertEqual((step['protocol'],step['effect'],step['caller-deadline']),
                ('action-v1','external_mutation','original-context-v1'))
            values={'${{ needs.analysis.outputs.plan }}':self.reference,
                '${{ needs.analysis.outputs.task }}':self.task,
                '${{ needs.analysis.outputs.result.terminal }}':self.terminal,
                '${{ steps.finalize.outputs }}':closure}
            payload={key:copy.deepcopy(values[value]) for key,value in step['input']['payload'].items()}
            def call(phase,checkpoint=None):
                envelope=self.envelope(phase,checkpoint)
                envelope['context'].update(step_id=step['id'],operation_key='authored-'+step['id'])
                envelope['input']={'operation':step['input']['operation'],'payload':copy.deepcopy(payload)}
                envelope['caller_deadline']['scope']['context']={k:v for k,v in envelope['context'].items()
                    if k!='execution_fingerprint'}
                with patch.object(runtime,'_rpc',side_effect=self.rpc(envelope)),patch.object(action,'GitHub',side_effect=AssertionError('no provider')):
                    return action.handle(step['argv'][-1],envelope,self.repo)
            call('bindings')
            result=call('execute')['result']
            if step['id']=='finalize':closure=result['output']
            before=self.sql_history()
            self.assertEqual(call('reconcile')['result'],result)
            self.assertTrue(call('validate_checkpoint',result)['valid'])
            self.assertEqual(self.sql_history(),before)
        self.assertEqual(self.mutations,1)
        with Ledger(self.repo,self.plan['logical_run'],None,read_only=True) as ledger:
            rows=[dict(row) for row in ledger.db.execute('SELECT * FROM operations')
                if row['kind'] in (final.OPERATION,final.KIND)]
            self.assertEqual(len(rows),2)
            self.assertEqual({row['state'] for row in rows},{'complete'})
        self.assertNotIn('dispose',json.dumps(node))
        self.preserved()

    def test_success_exact_reentry_checkpoint_and_future_disposition_still_hold_public_disposal(self):
        result=self.finalize()['result'];self.assertEqual(self.mutations,1)
        self.assertEqual(self.finalize()['result'],result);self.assertEqual(self.mutations,1)
        self.assertEqual(self.finalize('reconcile')['result'],result)
        self.assertTrue(self.finalize('validate_checkpoint',result)['valid'])
        self.assertEqual(result['output']['native_handles']['handles'][0]['messages'][1]['status'],'canceled')
        envelope=self.envelope()
        with Ledger(self.repo,self.plan['logical_run'],None) as ledger,patch.object(runtime,'_rpc',side_effect=self.rpc(envelope)):
            with ledger.transaction():
                self.assertEqual(final.require_disposition(self.repo,ledger,self.plan,envelope['input']['payload'],envelope)['output'],result['output'])
        with self.assertRaisesRegex(ValueError,'terminal handles are not qualified'):
            self.invoke('issue_alternatives_dispose',status='untrusted')
        with self.assertRaisesRegex(ValueError,'finalization'):
            self.invoke('alternatives_next',key='writer-after-close')
        self.preserved()

    def test_lost_response_keeps_intent_history_and_reconciles_read_only_before_capturing(self):
        def lost():
            self.finalized=True
            raise OSError('lost actual finalization response')
        self.injury=lost
        with self.assertRaisesRegex(OSError,'lost actual'):self.finalize()
        self.injury=None
        with Ledger(self.repo,self.plan['logical_run'],None,read_only=True) as ledger:
            before=list(ledger.db.iterdump())
        recovered=self.finalize('reconcile');self.assertEqual(recovered['outcome'],'completed')
        with Ledger(self.repo,self.plan['logical_run'],None,read_only=True) as ledger:
            self.assertEqual(list(ledger.db.iterdump()),before)
            self.assertEqual(ledger.db.execute('SELECT state FROM operations WHERE kind=?',(final.KIND,)).fetchone()[0],'uncertain')
        self.assertTrue(self.finalize('validate_checkpoint',recovered['result'])['valid'])
        self.assertEqual(self.mutations,1);self.preserved()
        self.commit_receipt(recovered['result']['output'])
        result=self.finalize('reconcile')['result']
        self.assertEqual(self.mutations,1)
        self.assertEqual(self.finalize('reconcile')['result'],result)
        self.preserved()

    def test_failed_close_retains_scratch_and_writer_fence_and_owner_change_refuses(self):
        def fail():raise OSError('active original writer remains')
        self.injury=fail
        with self.assertRaisesRegex(OSError,'active original'):self.finalize()
        self.assertEqual(self.finalize('reconcile')['outcome'],'unknown')
        with self.assertRaisesRegex(ValueError,'finalization'):
            self.invoke('alternatives_next',key='writer-after-intent')
        envelope=self.envelope();rpc=self.rpc(envelope)
        def foreign(*args):
            response=rpc(*args);response['current_run']['native_plan_identity']='8'*64
            return response
        with patch.object(runtime,'_rpc',side_effect=foreign),self.assertRaises(runtime.RuntimeUnavailable):
            action.handle('invoke',envelope,self.repo)
        self.preserved()

    def test_new_writer_is_excluded_during_engine_close_and_readonly_hooks_never_mutate(self):
        self.assertEqual(self.finalize('reconcile')['outcome'],'no_effect')
        self.assertFalse(self.finalize('validate_checkpoint')['valid'])
        self.finalize('bindings');self.assertEqual(self.mutations,0)
        def writer():
            context=multiprocessing.get_context('fork');queue=context.Queue()
            def contender():
                try:self.invoke('alternatives_next',key='writer-during-join')
                except ValueError as error:queue.put(str(error))
                else:queue.put('UNEXPECTED WRITE')
            process=context.Process(target=contender);process.start()
            process.join(1)
            if process.is_alive():process.terminate();process.join();self.fail('writer did not terminate within original bound')
            self.assertEqual(process.exitcode,0)
            self.assertIn('finalization',queue.get(timeout=.2));queue.close();queue.join_thread()
        self.injury=writer
        self.finalize();self.assertEqual(self.mutations,1);self.preserved()

    def test_uncertain_intent_survives_authorized_restore_without_rebinding_original_marker(self):
        def fail():
            self.finalized=True
            raise OSError('close remains uncertain')
        self.injury=fail
        with self.assertRaisesRegex(OSError,'uncertain'):self.finalize()
        namespace=Path(self.original['issue']['namespace'])
        with Ledger(self.repo,self.plan['logical_run'],None,read_only=True) as ledger:
            rows=[tuple(row) for row in ledger.db.execute('SELECT * FROM operations ORDER BY rowid')]
        backup=self.base/'finalization-backup'
        recovery.backup(self.state,backup,install=self.install);recovery.verify(backup)
        shutil.rmtree(self.state)
        restored=recovery.restore(backup,self.state,install=self.install)
        self.assertEqual(restored['blocked'],[])
        self.restored=True
        with Ledger(self.repo,self.plan['logical_run'],None,read_only=True) as ledger:
            after=[tuple(row) for row in ledger.db.execute("SELECT * FROM operations WHERE kind!='issue_assessment_restore' ORDER BY rowid")]
            self.assertEqual(after,rows)
        self.assertTrue(namespace.is_dir());self.preserved()
        with self.assertRaisesRegex(ValueError,'finalization'):
            self.invoke('alternatives_next',key='writer-after-pending-restore')
        self.injury=None
        recovered=self.finalize('reconcile')
        self.assertEqual(recovered['outcome'],'completed')
        self.commit_receipt(recovered['result']['output'])
        self.assertEqual(self.mutations,1);self.preserved()

    def test_success_label_cannot_replace_joined_cleanup_or_an_actual_accepted_session(self):
        envelope=self.envelope();rpc=self.rpc(envelope)
        def unsafe(descriptor,query,deadline):
            response=rpc(descriptor,query,deadline)
            if response['finalized']:
                response['handles'][0]['messages'][0]['cleanup_confirmed']=False
            return response
        with patch.object(runtime,'_rpc',side_effect=unsafe),self.assertRaises(runtime.RuntimeUnavailable):
            action.handle('invoke',envelope,self.repo)
        with Ledger(self.repo,self.plan['logical_run'],None,read_only=True) as ledger:
            row=ledger.db.execute("SELECT state FROM operations WHERE kind=?",(final.KIND,)).fetchone()
            self.assertEqual(row['state'],'uncertain')
        self.assertEqual(self.mutations,1);self.preserved()
        def missing(descriptor,query,deadline):
            response=rpc(descriptor,query,deadline)
            response['handles'].pop()
            return response
        with patch.object(runtime,'_rpc',side_effect=missing),self.assertRaises(runtime.RuntimeUnavailable):
            action.handle('invoke',envelope,self.repo)
        self.assertEqual(self.mutations,1);self.preserved()

    def test_generic_helper_context_and_caller_selected_handle_inputs_refuse_before_rpc(self):
        original=self.envelope()
        for mutate in (lambda e:e['input']['payload'].update(handles=['agent_'+format(1,'032x')]),
                       lambda e:e['input']['payload'].update(root_run_id=self.current['root_run_id']),
                       lambda e:e['context'].update(job_id='action',step_id='action')):
            envelope=copy.deepcopy(original);mutate(envelope)
            envelope['caller_deadline']['scope']['context']={k:v for k,v in envelope['context'].items()
                if k!='execution_fingerprint'}
            with patch.object(runtime,'_rpc',side_effect=AssertionError('no RPC')),self.assertRaises(runtime.RuntimeUnavailable):
                action.handle('invoke',envelope,self.repo)
        self.assertEqual(self.mutations,0);self.preserved()

    def test_preadmission_bindings_needs_only_original_current_identity_and_stable_contract(self):
        envelope=self.envelope('bindings');rpc=self.rpc(envelope);calls=[]
        def before_admit(descriptor,query,deadline):
            calls.append(query)
            self.assertEqual(query,{'operation':'get_current_run'})
            return rpc(descriptor,query,deadline)
        def rows():
            with Ledger(self.repo,self.plan['logical_run'],None,read_only=True) as ledger:
                return list(ledger.db.iterdump())
        before=rows()
        with patch.object(runtime,'_rpc',side_effect=before_admit), \
             patch.object(final,'_terminal',side_effect=AssertionError('bindings cannot inspect terminal results')), \
             patch.object(issue,'_closure',side_effect=AssertionError('bindings cannot inspect terminal results')):
            initial=action.handle('invoke',envelope,self.repo)
        self.assertEqual(calls,[{'operation':'get_current_run'}]);self.assertEqual(rows(),before)
        self.finalize()
        self.assertEqual(self.finalize('bindings'),initial)
        self.assertEqual(self.mutations,1);self.preserved()

    def test_actual_execute_requires_physical_handle_journal_and_positive_original_coordinate(self):
        envelope=self.envelope();calls=[]
        def missing_journal(descriptor,query,deadline):
            calls.append(query)
            self.assertEqual(query,{'operation':'get_current_native_handles_v1'})
            raise runtime.RuntimeUnavailable('original physical action attempt is not admitted')
        with patch.object(runtime,'_rpc',side_effect=missing_journal),self.assertRaisesRegex(runtime.RuntimeUnavailable,'not admitted'):
            action.handle('invoke',envelope,self.repo)
        self.assertEqual(calls,[{'operation':'get_current_native_handles_v1'}])
        with Ledger(self.repo,self.plan['logical_run'],None,read_only=True) as ledger:
            self.assertEqual(ledger.db.execute('SELECT count(*) FROM operations WHERE kind IN (?,?)',
                (final.OPERATION,final.KIND)).fetchone()[0],0)
        envelope['context']['iteration']=0;envelope['caller_deadline']['scope']['context']['iteration']=0
        with patch.object(runtime,'_rpc',side_effect=AssertionError('zero index cannot inspect')),self.assertRaises(runtime.RuntimeUnavailable):
            action.handle('invoke',envelope,self.repo)
        self.assertEqual(self.mutations,0);self.preserved()
