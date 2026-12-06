"""Real local compiler/lifecycle; only native delivery envelopes are SCRIPTED ports."""
import copy
import json
import sqlite3
from unittest.mock import patch

from test_dk_pr_review_findings import Fixture, git
import test_repository_drafting_prepare as compiler_tests
from test_dk_pr_fix_drafting import message
from test_dk_pr_review import AGENTS
import action
from prfix import app, repository_drafting
from prfix.core import Ledger, artifact, read_artifact, digest, canonical, state_directory


class RepositoryCase(Fixture):
    request = compiler_tests.RepositoryCompiler.request
    controls = compiler_tests.RepositoryCompiler.controls
    changes = compiler_tests.RepositoryCompiler.changes
    snapshot = compiler_tests.RepositoryCompiler.snapshot
    call = compiler_tests.RepositoryCompiler.call

    def setUp(self):
        super().setUp()
        self.changes()
        result = self.call(self.snapshot(self.request(logical_run='local_lifecycle')))['result']['output']
        self.reference = result['plan']; self.plan = read_artifact(self.root, self.reference)
        self.task_id = self.plan['tasks'][0]['id']

    def invoke(self, operation, payload=None, *, key=None, phase='execute', checkpoint=None):
        envelope = {'protocol':'action-v1','phase':phase,
            'context':{'operation_key':key or operation,'execution_fingerprint':self.plan['execution_fingerprint']},
            'input':{'plan':self.reference, **(payload or {})}}
        if checkpoint is not None: envelope['checkpoint'] = {'result':checkpoint}
        with patch.object(action,'GitHub',side_effect=AssertionError('local lifecycle cannot construct PR provider')):
            return action.handle(operation,envelope,self.root)

    def deliver_native(self, claimed, *, complete=True, mode='initial', round_number=0, key='native'):
        report = self.report(complete=complete, deliverables={'draft':message(
            text='Describe the local changes\n\nRetain the staged and unstaged input.\n', included=('code.py','new.txt'))})
        if not complete:
            report['checklist'][0]['status']='incomplete';report['checklist'][0]['evidence']=[]
        outputs = {k:{'status':'skipped','output':{}} for k in ('initial','retry','checklist')}
        outputs[mode] = {'status':'succeeded','output':{'agent':AGENTS[0],'report':report,
            'status':'succeeded','error':None,'failure_class':None,'unsafe_failure_class':None}}
        return self.invoke('native_accept',{'claim':claimed['claim'],'mode':mode,'round':round_number,
            'publication':'','results':outputs},key=key)['result']


class RepositoryLifecycle(RepositoryCase):
    def test_genuine_local_claim_native_acceptance_current_reuse_and_typed_completion(self):
        binding = self.invoke('claim',{'task':self.task_id},phase='bindings')
        self.assertEqual(binding['bindings']['logical_run'],self.plan['logical_run'])
        empty = self.invoke('coverage')['result']['output'];self.assertEqual(empty['missing'],[self.task_id])
        claimed_result = self.invoke('claim',{'task':self.task_id})['result'];claimed=claimed_result['output']
        self.assertTrue(claimed['invoke']);self.assertEqual(claimed['task_input']['snapshot']['target'],self.plan['target'])
        accepted = self.deliver_native(claimed);self.assertTrue(accepted['output']['complete'],accepted)
        status = self.invoke('task_status',{'claim':claimed['claim']})['result']['output']
        self.assertEqual(status,{'complete':True,'claim':claimed['claim'],'report':accepted['output']['report']})
        reused = self.invoke('claim',{'task':self.task_id},key='reuse')['result']['output']
        self.assertEqual((reused['claim'],reused['invoke'],reused['task_input']), (claimed['claim'],False,{}))
        done = self.invoke('completion')['result']['output']
        self.assertEqual(done['kind'],'repository_drafting_completion');self.assertTrue(done['complete'])
        self.assertEqual([done[k] for k in ('ready','verified','clean_review')],[False]*3)
        self.assertEqual(done['reports'],[accepted['output']['report']])
        with Ledger(self.root,self.plan['logical_run'],None,read_only=True) as ledger:
            self.assertEqual(ledger.db.execute('SELECT count(*) FROM claims').fetchone()[0],1)
            self.assertEqual(ledger.db.execute('SELECT count(*) FROM accepted_reports').fetchone()[0],1)
            self.assertEqual(ledger.db.execute('SELECT count(*) FROM groups').fetchone()[0],0)
        self.assertTrue(self.invoke('claim',{'task':self.task_id},phase='validate_checkpoint',checkpoint=claimed_result)['valid'])


class RepositoryCheckpoints(RepositoryCase):
    def test_all_seven_checkpoints_reject_changed_governing_bytes_without_another_claim(self):
        first=self.invoke('claim',{'task':self.task_id})['result'];claim=first['output']
        incomplete=self.deliver_native(claim,complete=False)
        self.assertFalse(incomplete['output']['complete'])
        preparation=self.invoke('check_prepare',{'claim':claim['claim'],'agent':AGENTS[0],'round':1})['result']
        self.assertTrue(self.invoke('check_prepare',{'claim':claim['claim'],'agent':AGENTS[0],'round':1},
            phase='validate_checkpoint',checkpoint=preparation)['valid'])
        accepted=self.deliver_native(claim,mode='checklist',round_number=1,key='native-checklist')
        self.assertTrue(accepted['output']['complete'],accepted)
        native_payload={'claim':claim['claim'],'mode':'checklist','round':1,'publication':'',
            'results':{k:{'status':'skipped','output':{}} for k in ('initial','retry','checklist')}}
        native_payload['results']['checklist']={'status':'succeeded','output':{
            'agent':AGENTS[0],'report':accepted['output']['native_report'],'status':'succeeded',
            'error':None,'failure_class':None,'unsafe_failure_class':None}}
        cases=[('claim',{'task':self.task_id},'claim',first),
            ('claim',{'task':self.task_id},'reuse',self.invoke('claim',{'task':self.task_id},key='reuse')['result']),
            ('native_accept',native_payload,'native-checklist',accepted),
            ('task_status',{'claim':claim['claim']},'task_status',self.invoke('task_status',{'claim':claim['claim']})['result']),
            ('coverage',{},'coverage',self.invoke('coverage')['result']),
            ('alignment_gate',{},'alignment_gate',self.invoke('alignment_gate')['result']),
            ('completion',{},'completion',self.invoke('completion')['result'])]
        for operation,payload,key,result in cases:
            with self.subTest(current=operation,key=key):
                self.assertTrue(self.invoke(operation,payload,key=key,phase='validate_checkpoint',checkpoint=result)['valid'])
        # Completed sessions cannot authorize an earlier checklist dispatch.
        self.assertFalse(self.invoke('check_prepare',{'claim':claim['claim'],'agent':AGENTS[0],'round':1},
            phase='validate_checkpoint',checkpoint=preparation)['valid'])
        before=(self.root/'AGENTS.md').read_bytes();(self.root/'AGENTS.md').write_bytes(before+b'\nChanged governing instructions.\n')
        for operation,payload,key,result in cases+[('check_prepare',{'claim':claim['claim'],'agent':AGENTS[0],'round':1},'check_prepare',preparation)]:
            with self.subTest(stale=operation,key=key):
                self.assertFalse(self.invoke(operation,payload,key=key,phase='validate_checkpoint',checkpoint=result)['valid'])
        # Historical reconciliation remains the exact old receipt, not currency.
        self.assertEqual(self.invoke('completion',phase='reconcile')['result'],cases[-1][3])
        (self.root/'AGENTS.md').write_bytes(before)
        self.assertTrue(self.invoke('completion',phase='validate_checkpoint',checkpoint=cases[-1][3])['valid'])
        with Ledger(self.root,self.plan['logical_run'],None,read_only=True) as ledger:
            self.assertEqual(ledger.db.execute('SELECT count(*) FROM claims').fetchone()[0],1)
            self.assertEqual(ledger.db.execute('SELECT count(*) FROM submissions').fetchone()[0],2)

    def test_retry_keeps_original_session_and_reservation_and_lost_delivery_replays(self):
        claimed=self.invoke('claim',{'task':self.task_id})['result']['output']
        inputs={'claim':claimed['claim'],'mode':'initial','round':0,'publication':'',
            'results':{k:{'status':'skipped','output':{}} for k in ('initial','retry','checklist')}}
        inputs['results']['initial']={'status':'succeeded','output':{'agent':AGENTS[0],'report':{},
            'status':'failed','error':'session limit','failure_class':'provider_failure','unsafe_failure_class':''}}
        result=self.invoke('native_accept',inputs,key='original-failure')['result']
        self.assertTrue(result['output']['retry'])
        self.assertTrue(self.invoke('native_accept',inputs,key='original-failure',phase='validate_checkpoint',checkpoint=result)['valid'])
        self.assertEqual(self.invoke('native_accept',inputs,key='original-failure')['result'],result)
        self.assertEqual(self.invoke('native_accept',inputs,key='original-failure',phase='reconcile')['result'],result)
        with Ledger(self.root,self.plan['logical_run'],None,read_only=True) as ledger:
            rows=[dict(r) for r in ledger.db.execute('SELECT * FROM reservations')]
            self.assertEqual([(r['operation'],r['amount']) for r in rows],[('original-session-retry',1)])
        with self.assertRaises(ValueError):self.invoke('claim',{'task':self.task_id},key='replacement')
        accepted=self.deliver_native(claimed,mode='retry',key='retry-delivery');self.assertTrue(accepted['output']['complete'])
        self.assertFalse(self.invoke('native_accept',inputs,key='original-failure',phase='validate_checkpoint',checkpoint=result)['valid'])


class RepositoryAssociations(RepositoryCase):
    def test_original_assignment_native_submission_and_accepted_rows_are_one_current_chain(self):
        claimed=self.invoke('claim',{'task':self.task_id})['result']['output'];accepted=self.deliver_native(claimed)
        # Match the repository writer's canonical DELETE representation while
        # retaining this independent corruption connection across helper calls.
        with Ledger(self.root,self.plan['logical_run'],None,journal_mode='DELETE') as ledger:
            self.assertEqual(ledger.db.execute('PRAGMA journal_mode').fetchone()[0], 'delete')
            original={table:[tuple(row) for row in ledger.db.execute('SELECT * FROM '+table)]
                for table in ('claims','submissions','accepted_reports')}
            for injury in ('claim-agent','submission-agent','accepted-agent','assignment','report-contract','preferences','missing-wrapper'):
                with self.subTest(injury=injury):
                    hidden=None
                    if injury=='claim-agent':ledger.db.execute('UPDATE claims SET agent=?', (AGENTS[1],))
                    if injury=='submission-agent':ledger.db.execute('UPDATE submissions SET agent=?', (AGENTS[1],))
                    if injury=='accepted-agent':ledger.db.execute('UPDATE accepted_reports SET agent=?', (AGENTS[1],))
                    if injury=='assignment':
                        delivered=copy.deepcopy(claimed['task_input']);delivered['invocation']+=1
                        ledger.db.execute('UPDATE claims SET assignment=?',(artifact(self.root,delivered),))
                    if injury in ('report-contract','preferences'):
                        delivered=copy.deepcopy(claimed['task_input'])
                        if injury=='report-contract':delivered['report_contract']='foreign original report protocol'
                        else:delivered['preferences']={'foreign':'not part of the original assignment'}
                        ledger.db.execute('UPDATE claims SET assignment=?',(artifact(self.root,delivered),))
                    if injury=='missing-wrapper':
                        path=state_directory(self.root)/accepted['output']['report'];hidden=path.with_suffix('.held');path.rename(hidden)
                    try:
                        with self.assertRaises((ValueError,FileNotFoundError)):
                            self.invoke('task_status',{'claim':claimed['claim']},key='bad-'+injury)
                        with self.assertRaises((ValueError,FileNotFoundError)):
                            self.invoke('coverage',key='coverage-'+injury)
                    finally:
                        if hidden is not None:hidden.rename(path)
                        for table,rows in original.items():
                            ledger.db.execute('DELETE FROM '+table)
                            for row in rows:ledger.db.execute('INSERT INTO '+table+' VALUES('+','.join('?' for _ in row)+')',row)
            self.assertTrue(self.invoke('task_status',{'claim':claimed['claim']},key='restored')['result']['output']['complete'])

    def test_changed_raw_template_history_resource_and_definition_never_reuse_old_coverage(self):
        claimed=self.invoke('claim',{'task':self.task_id})['result']['output'];self.deliver_native(claimed)
        path=self.root/'new.txt';before=path.read_bytes();path.write_bytes(b'changed raw\x00binary')
        with self.assertRaises(ValueError):self.invoke('task_status',{'claim':claimed['claim']},key='changed-raw')
        self.assertFalse(self.invoke('coverage',key='coverage-changed')['result']['output']['complete'])
        path.write_bytes(before)
        git(self.root,'config','commit.template','.new-template');(self.root/'.new-template').write_text('A new message template\n')
        with self.assertRaises(ValueError):self.invoke('task_status',{'claim':claimed['claim']},key='changed-template')
        git(self.root,'config','--unset','commit.template');(self.root/'.new-template').unlink()
        head=git(self.root,'rev-parse','HEAD');tree=git(self.root,'rev-parse','HEAD^{tree}')
        newer=git(self.root,'commit-tree',tree,'-p',head,'-m','A new human style record')
        git(self.root,'update-ref','HEAD',newer,head)
        try:
            with self.assertRaises(ValueError):self.invoke('task_status',{'claim':claimed['claim']},key='changed-history')
        finally:git(self.root,'update-ref','HEAD',head,newer)
        with patch.object(repository_drafting,'_definitions',return_value={**self.plan['definitions'],'leaf':'f'*64}):
            with self.assertRaises(ValueError):self.invoke('coverage',key='changed-definition')
        resource=self.root/'code.py';raw=resource.read_bytes();resource.write_bytes(raw+b'changed resource\n')
        with self.assertRaises(ValueError):self.invoke('coverage',key='changed-resource')
        resource.write_bytes(raw)
        self.assertTrue(self.invoke('task_status',{'claim':claimed['claim']},key='restored')['result']['output']['complete'])


class RepositoryRouteRefusals(RepositoryCase):
    def test_closed_operations_publication_controls_owner_and_provider_hold_in_every_phase(self):
        for phase in ('bindings','execute','validate_checkpoint','reconcile'):
            for operation in ('accept','turn_result','extend','continue','ci','alignment','publication_list',
                              'publication_execute','split_apply','decisions_answer','unknown'):
                with self.subTest(phase=phase,operation=operation),self.assertRaises(ValueError):
                    self.invoke(operation,phase=phase)
            for operation in repository_drafting.OPERATIONS:
                with self.subTest(phase=phase,publication=operation),self.assertRaises(ValueError):
                    self.invoke(operation,{'task':self.task_id,'publication':'foreign'},phase=phase)
            with self.assertRaises(ValueError):self.invoke('claim',{'task':self.task_id,'unknown':True},phase=phase)
        with Ledger(self.root,self.plan['logical_run'],None) as ledger:
            ident=digest(['drafting_prepare_binding',self.plan['logical_run']]);owner=tuple(ledger.db.execute('SELECT * FROM operations WHERE id=?',(ident,)).fetchone())
            ledger.db.execute('DELETE FROM operations WHERE id=?',(ident,))
            try:
                for phase in ('bindings','execute','validate_checkpoint','reconcile'):
                    with self.subTest(missing_owner=phase),self.assertRaises(ValueError):
                        self.invoke('coverage',phase=phase)
            finally:ledger.db.execute('INSERT INTO operations VALUES(?,?,?,?,?)',owner)
            self.assertEqual(ledger.db.execute('SELECT count(*) FROM claims').fetchone()[0],0)
            self.assertEqual(ledger.db.execute('SELECT count(*) FROM accepted_reports').fetchone()[0],0)
