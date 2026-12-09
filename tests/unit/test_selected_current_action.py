"""Real current producer, original action router and SQLite; RPC/mount SCRIPTED.

Paired original5s carrier/min2s read clocks prove guards, not physical timing or
selected native execution. Actual stock native lifecycle is qualified separately.
"""
import copy
import importlib
from pathlib import Path
import unittest
from unittest.mock import patch

import dk_pr_fix
import action
import test_selected_current_claim as fixture
import test_selected_current_applied as applied_fixture
import test_runtime_component_controls as wire
import selected_current_action_inverse as inverse


class CurrentActionSource(unittest.TestCase):
    def test_exact_original_whole_source_and_ast_inverse(self):
        import json
        rows=json.loads(inverse.MANIFEST.read_bytes())['files']
        self.assertEqual(len(rows),5)
        for path,row in rows.items():
            self.assertEqual(inverse.restore(path,(inverse.ROOT/path).read_bytes()),row['original'].encode())

    def test_inverse_refuses_changed_old_guard_and_new_closed_type_seam(self):
        path='cf_workflows/workflows/dk-pr-fix/workflows/helpers/action.py';raw=(inverse.ROOT/path).read_bytes()
        changed=raw.replace(b'if request.get("protocol") != "action-v1"',b'if False and request.get("protocol") != "action-v1"',1)
        self.assertNotEqual(changed,raw)
        with self.assertRaises(ValueError):inverse.restore(path,changed)
        changed=raw.replace(b'type(port) is _selected_module().ActionBinding',b'isinstance(port,_selected_module().ActionBinding)',1)
        self.assertNotEqual(changed,raw)
        with self.assertRaises(ValueError):inverse.restore(path,changed)


class CurrentAction(unittest.TestCase):
    def setUp(self):
        self.c=fixture.CurrentClaim('runTest');self.addCleanup(self.c.doCleanups)
        self.c.setUp()

    def setup(self,provider=None,child=False):
        c=self.c
        c.setup_current(provider,child)
        self.f=c.f;self.core=c.core;self.rc=c.rc;self.plan=c.plan;self.ledger=c.ledger
        self.module=importlib.import_module(c.module.__package__+'.selected_current_action')
        self.command='invoke';self.envelope=wire.envelope()
        self.envelope['context']=copy.deepcopy(c.port._context)
        self.envelope['runtime_owner']=copy.deepcopy(c.port._owner)
        self.envelope['task_state']=copy.deepcopy(c.port._descriptor)
        self.envelope['input']={'operation':'claim','payload':{'plan':c.inputs['plan'],'task':c.inputs['task'],
            'turns':self.plan['turns'],'cycle':1,'publication':''}}
        self.end=c.port._caller_end_ns;self.phase='execute'
        for name,value in (('app',c.original.app),('Ledger',self.core.Ledger),('__file__',str(self.f.actions/'helpers/action.py'))):
            p=patch.object(action,name,value);p.start();self.addCleanup(p.stop)

    def request(self,phase='execute',checkpoint=None):
        value=copy.deepcopy(self.envelope);value['phase']=phase
        value['caller_deadline']={'version':1,'clock':'linux-clock-monotonic-v1','end_ns':self.end,
            'scope':{'phase':phase,'context':{k:v for k,v in value['context'].items() if k not in ('execution_fingerprint','credential_refs')},
                'runtime_owner':copy.deepcopy(value['runtime_owner'])}}
        if checkpoint is not None:value['checkpoint']={'result':copy.deepcopy(checkpoint)}
        return value

    def rpc(self,descriptor,query,end):
        value=self.c.rpc(descriptor,query,end)
        if query['operation']=='get_current_run':value['phase']=self.phase
        elif 'current_run' in value:value['current_run']['phase']=self.phase
        return value

    def handle(self,phase='execute',checkpoint=None,rpc=None):
        self.phase=phase
        with self.c.observed(rpc or self.rpc):
            return action._handle(self.command,self.request(phase,checkpoint),self.f.repo,self.c.provider)

    def rows(self,name):return self.c.rows(name)

    def test_current_claim_outer_checkpoint_is_atomic_with_original_sql(self):
        self.setup();result=self.handle()['result']
        self.assertEqual([(r['kind'],r['state']) for r in self.rows('operations')],
            [('claim','complete'),('selected-current-claim-source-v1','complete')])
        self.assertEqual([len(self.rows(t)) for t in ('claims','review_rounds','reservations','accepted_reports')],[1,1,1,0])
        self.assertEqual(result['output']['task_input'],self.core.read_artifact(self.f.repo,self.rows('claims')[0]['assignment']))
        self.assertEqual(result['evidence']['selected']['kind'],'cf-selected-current-action-join-v1')

    def test_current_claim_duplicate_reopens_without_compiler_or_extra_reservation(self):
        self.setup();result=self.handle()['result'];before={t:self.rows(t) for t in ('claims','operations','reservations','review_rounds')}
        with patch.object(self.c.original.prepare,'prepare',side_effect=AssertionError('duplicate compiled')):
            self.assertEqual(self.handle()['result'],result)
        self.assertEqual(before,{t:self.rows(t) for t in before})

    def test_current_claim_readonly_reconcile_preserves_original_history(self):
        self.setup();result=self.handle()['result'];before={t:self.rows(t) for t in ('claims','operations','reservations','review_rounds')}
        self.assertEqual(self.handle('reconcile')['result'],result)
        self.assertEqual(before,{t:self.rows(t) for t in before})

    def test_current_claim_readonly_checkpoint_preserves_original_history(self):
        self.setup();result=self.handle()['result'];before={t:self.rows(t) for t in ('claims','operations','reservations','review_rounds')}
        self.assertTrue(self.handle('validate_checkpoint',result)['valid'])
        self.assertEqual(before,{t:self.rows(t) for t in before})

    def test_current_claim_lost_ack_replays_same_atomic_result(self):
        self.setup();completed=self.module.completed;captured=[]
        def lose(binding,output):
            result=completed(binding,output);captured.append(copy.deepcopy(result));raise OSError('lost original reply')
        with patch.object(self.module,'completed',side_effect=lose),self.assertRaises(OSError):self.handle()
        self.assertEqual(len(captured),1)
        self.assertEqual(self.handle()['result'],captured[0]['result'])
        self.assertEqual(len(self.rows('claims')),1);self.assertEqual(len(self.rows('reservations')),1)

    def test_current_claim_post_insert_owner_change_rolls_back_both_checkpoints(self):
        self.setup();save=self.module._save;seen=[]
        def saved(*args):
            result=save(*args);seen.append(True);return result
        def rpc(descriptor,query,end):
            value=self.rpc(descriptor,query,end)
            if seen and query['operation']=='get_current_run':value['runtime_owner']['generation']+=1
            return value
        with patch.object(self.module,'_save',side_effect=saved),self.assertRaises(self.rc.RuntimeUnavailable):self.handle(rpc=rpc)
        self.assertEqual(seen,[True]);self.assertEqual(self.rows('claims'),[])
        self.assertEqual([(r['kind'],r['state']) for r in self.rows('operations')],[('claim','uncertain')])
        self.assertEqual(len(self.rows('reservations')),1)
        self.assertEqual(self.handle('reconcile')['outcome'],'unknown')

    def test_current_claim_preinsert_reservation_loss_cannot_be_sealed_as_valid_basis(self):
        self.setup();bind=self.module.bind;held=[];injured=[]
        def bound(*args,**kwargs):
            result=bind(*args,**kwargs);held.append(result);return result
        def rpc(descriptor,query,end):
            value=self.rpc(descriptor,query,end)
            if held and not injured and held[0].connection.in_transaction and query['operation']=='get_current_run':
                held[0].connection.execute("DELETE FROM reservations WHERE name='review_cycles'")
                injured.append(True)
            return value
        with patch.object(self.module,'bind',side_effect=bound),self.assertRaises(self.rc.RuntimeUnavailable):self.handle(rpc=rpc)
        self.assertEqual(injured,[True]);self.assertEqual(self.rows('claims'),[])
        self.assertEqual([(r['kind'],r['state']) for r in self.rows('operations')],[('claim','uncertain')])
        self.assertEqual(len(self.rows('reservations')),1)

    def test_current_claim_partial_loss_is_unknown_without_repair(self):
        self.setup();self.handle()
        self.ledger.db.execute("DELETE FROM operations WHERE kind='selected-current-claim-source-v1'")
        before={t:self.rows(t) for t in ('claims','operations','reservations','review_rounds')}
        self.assertEqual(self.handle('reconcile')['outcome'],'unknown')
        self.assertEqual(before,{t:self.rows(t) for t in before})

    def test_current_claim_partial_loss_invalidates_checkpoint_without_repair(self):
        self.setup();result=self.handle()['result']
        self.ledger.db.execute("DELETE FROM operations WHERE kind='selected-current-claim-source-v1'")
        before={t:self.rows(t) for t in ('claims','operations','reservations','review_rounds')}
        self.assertFalse(self.handle('validate_checkpoint',result)['valid'])
        self.assertEqual(before,{t:self.rows(t) for t in before})

    def test_current_claim_missing_outer_record_refuses_execute_without_journal_repair(self):
        self.setup();self.handle();self.ledger.db.execute("DELETE FROM operations WHERE kind='claim'")
        before={t:self.rows(t) for t in ('claims','operations','reservations','review_rounds')}
        with self.assertRaises(ValueError):self.handle()
        self.assertEqual(before,{t:self.rows(t) for t in before})

    def test_current_claim_postcommit_source_callback_deletion_refuses_completed_action(self):
        self.setup();save=self.module._save;bindings=[];injured=[]
        def saved(binding,*args):
            result=save(binding,*args);bindings.append(binding);return result
        def rpc(descriptor,query,end):
            value=self.rpc(descriptor,query,end)
            if bindings and not injured and not bindings[0].original.ledger.db.in_transaction and query['operation']=='get_current_run':
                self.ledger.db.execute('DELETE FROM claims');injured.append(True)
            return value
        with patch.object(self.module,'_save',side_effect=saved),self.assertRaises(ValueError):self.handle(rpc=rpc)
        self.assertEqual(injured,[True]);self.assertEqual(self.rows('claims'),[])
        self.assertEqual([r['state'] for r in self.rows('operations')],['complete','complete'])

    def test_current_claim_final_replay_observation_duplicate_claim_refuses_completion(self):
        self.setup();result=self.handle()['result'];inspect=self.c.original._inspect;observed=[];injured=[]
        def inspected(*args):
            value=inspect(*args);observed.append(True);return value
        def rpc(descriptor,query,end):
            value=self.rpc(descriptor,query,end)
            if observed and not injured and query['operation']=='get_current_run':
                row=dict(self.rows('claims')[0]);row.update(id='claim_'+'e'*64,fingerprint='f'*64)
                self.ledger.db.execute('INSERT INTO claims('+','.join(row)+') VALUES('+','.join('?' for _ in row)+')',tuple(row.values()))
                injured.append(True)
            return value
        with patch.object(self.c.original,'_inspect',side_effect=inspected):
            self.assertFalse(self.handle('validate_checkpoint',result,rpc)['valid'])
        self.assertEqual(injured,[True]);self.assertEqual(len(self.rows('claims')),2)

    def test_current_parent_uses_original_guardian_process_with_exact_raw_envelope(self):
        self.setup();process=importlib.import_module(self.module.__package__+'.ordinary_process');request=self.request()
        sentinel={'protocol':'action-v1','phase':'execute','result':{'sentinel':True}}
        with patch.object(process,'invoke',return_value=sentinel) as invoke:
            self.assertEqual(action.handle('invoke',request,self.f.repo,self.c.provider),sentinel)
        invoke.assert_called_once_with('invoke',request,self.f.repo,self.c.provider)
        self.assertEqual(self.rows('operations'),[])

    def test_current_and_ordinary_capsule_collision_refuses_before_process(self):
        self.setup();(self.f.actions/'helpers/prfix/ordinary_input_capsule.json').write_text('{}')
        process=importlib.import_module(self.module.__package__+'.ordinary_process')
        with patch.object(process,'invoke',side_effect=AssertionError('conflicting source dispatched')),self.assertRaises(ValueError):
            action.handle('invoke',self.request(),self.f.repo,self.c.provider)
        self.assertEqual(self.rows('operations'),[])

    def test_plain_sibling_retains_original_claim_without_selected_receipt(self):
        self.setup();task=next(t for t in self.plan['tasks'] if t['kind']=='review' and not t.get('supplied_skill'))
        self.envelope['input']['payload']['task']=task['id']
        with patch.object(self.module,'bind',side_effect=AssertionError('plain sibling selected')):
            result=self.handle()['result']
        self.assertEqual(result['output']['task_input']['task'],task)
        self.assertNotIn('selected',result['evidence'])
        self.assertEqual([(r['kind'],r['state']) for r in self.rows('operations')],[('claim','complete')])
        self.assertEqual(self.rows('claims')[0]['task'],task['id'])
        self.assertFalse(self.module.owns(self.plan,self.ledger,
            {'claim':result['output']['claim']},'native_accept'))

    def test_expired_original_carrier_refuses_before_outer_reservation(self):
        self.setup();self.c.clock.now+=6
        with self.assertRaises(ValueError):self.handle()
        self.assertEqual(self.rows('operations'),[]);self.assertEqual(self.rows('claims'),[])
        self.assertEqual(self.rows('reservations'),[])

    def test_original_public_claim_and_native_accept_join_one_genuine_current_plan(self):
        self.setup();claimed=self.handle()['result']
        a=applied_fixture.CurrentApplied('runTest');a.c=self.c
        # The already genuine producer/plan remain the same. The original
        # private getter is still called and freshly authenticates the real
        # committed claim; no admitted dictionary or sealed object is invented.
        with patch.object(self.c,'setup_current',return_value=None):a.setup()
        self.assertTrue(a.claimed.reentry)
        self.assertEqual(a.record['result'],claimed['output'])
        with a.observed():result=action._handle('native_accept',a.envelope,self.f.repo,self.c.provider)['result']
        self.assertTrue(result['output']['complete'])
        self.assertEqual([(r['kind'],r['state']) for r in self.rows('operations')],
            [('claim','complete'),('selected-current-claim-source-v1','complete'),
             ('native_accept','complete'),('selected-current-applied-v1','complete')])
        self.assertEqual([len(self.rows(t)) for t in ('claims','submissions','accepted_reports','reservations')],[1,1,1,1])


class CurrentNativeAction(unittest.TestCase):
    def setUp(self):
        self.a=applied_fixture.CurrentApplied('runTest');self.addCleanup(self.a.doCleanups)
        self.a.setUp()

    def setup(self,provider=None,child=False):
        a=self.a
        a.setup(provider,child)
        self.c=a.c;self.f=a.f;self.core=a.core;self.rc=a.rc;self.plan=a.plan;self.ledger=a.ledger
        self.module=importlib.import_module(a.module.__package__+'.selected_current_action')
        self.phase='execute'
        for name,value in (('app',self.c.original.app),('Ledger',self.core.Ledger),('__file__',str(self.f.actions/'helpers/action.py'))):
            p=patch.object(action,name,value);p.start();self.addCleanup(p.stop)

    def rows(self,name):return self.c.rows(name)

    def handle(self,phase='execute',checkpoint=None,rpc=None):
        a=self.a;value=copy.deepcopy(a.envelope);value['input']=copy.deepcopy(a.wire);value['phase']=phase
        value['caller_deadline']['scope']['phase']=phase;a.proof['current_run']['phase']=phase
        if checkpoint is not None:value['checkpoint']={'result':copy.deepcopy(checkpoint)}
        with a.observed(rpc):return action._handle('native_accept',value,self.f.repo,self.c.provider)

    def test_current_native_accept_outer_checkpoint_commits_with_original_report(self):
        self.setup();result=self.handle()['result'];self.assertTrue(result['output']['complete'])
        self.assertEqual(result['output']['native_report'],self.a.report)
        self.assertEqual([(r['kind'],r['state']) for r in self.rows('operations')],
            [('selected-current-claim-source-v1','complete'),('native_accept','complete'),('selected-current-applied-v1','complete')])
        self.assertEqual([len(self.rows(t)) for t in ('claims','submissions','accepted_reports')],[1,1,1])
        self.assertIsNone(self.core.read_artifact(self.f.repo,self.rows('operations')[-1]['result'])['native']['usage']['cost_usd'])

    def test_current_claude_required_child_evidence_joins_original_acceptance(self):
        self.setup(fixture.producer_fixture.admission.CLAUDE_PROVIDER,child=True)
        result=self.handle()['result'];self.assertTrue(result['output']['complete'])
        inner=self.core.read_artifact(self.f.repo,self.rows('operations')[-1]['result'])
        self.assertEqual(len(inner['native']['children']),1)
        self.assertTrue(inner['native']['children'][0]['complete'])
        self.assertEqual(len(self.rows('accepted_reports')),1)

    def test_current_native_accept_duplicate_replays_without_new_report(self):
        self.setup();result=self.handle()['result'];before={t:self.rows(t) for t in ('claims','operations','submissions','accepted_reports','reservations')}
        with patch.object(self.c.original.prepare,'prepare',side_effect=AssertionError('duplicate compiled')):
            self.assertEqual(self.handle()['result'],result)
        self.assertEqual(before,{t:self.rows(t) for t in before})

    def test_current_native_accept_readonly_recovery_rechecks_actual_selected_evidence(self):
        self.setup();result=self.handle()['result']
        self.assertEqual(self.handle('reconcile')['result'],result)
        self.assertEqual(len(self.rows('accepted_reports')),1)

    def test_current_native_checkpoint_rechecks_actual_selected_evidence(self):
        self.setup();result=self.handle()['result']
        self.assertTrue(self.handle('validate_checkpoint',result)['valid'])
        self.assertEqual(len(self.rows('accepted_reports')),1)

    def test_current_native_changed_claim_task_cannot_bypass_selected_validation(self):
        self.setup();result=self.handle()['result']
        sibling=next(t for t in self.plan['tasks'] if t['kind']=='review' and not t.get('supplied_skill'))
        self.ledger.db.execute('UPDATE claims SET task=? WHERE id=?',(sibling['id'],self.a.wire['claim']))
        before={t:self.rows(t) for t in ('claims','operations','submissions','accepted_reports','reservations')}
        for phase in ('execute','reconcile','validate_checkpoint'):
            with self.subTest(phase=phase):
                if phase=='execute':
                    with self.assertRaises(ValueError):self.handle(phase)
                elif phase=='reconcile':
                    self.assertEqual(self.handle(phase)['outcome'],'unknown')
                else:
                    self.assertFalse(self.handle(phase,result)['valid'])
        self.assertEqual(before,{t:self.rows(t) for t in before})

    def test_current_native_outer_selected_receipt_survives_lost_inner_ownership(self):
        self.setup();result=self.handle()['result']
        sibling=next(t for t in self.plan['tasks'] if t['kind']=='review' and not t.get('supplied_skill'))
        claim=self.rows('claims')[0]
        assignment=self.core.read_artifact(self.f.repo,claim['assignment'])
        assignment['task']=copy.deepcopy(sibling)
        reference=self.core.artifact(self.f.repo,assignment)
        self.ledger.db.execute('UPDATE claims SET task=?,assignment=? WHERE id=?',
            (sibling['id'],reference,self.a.wire['claim']))
        self.ledger.db.execute("DELETE FROM operations WHERE kind='selected-current-applied-v1'")
        before={t:self.rows(t) for t in ('claims','operations','submissions','accepted_reports','reservations')}
        for phase in ('execute','reconcile','validate_checkpoint'):
            with self.subTest(phase=phase):
                if phase=='execute':
                    with self.assertRaises(ValueError):self.handle(phase)
                elif phase=='reconcile':
                    self.assertEqual(self.handle(phase)['outcome'],'unknown')
                else:
                    self.assertFalse(self.handle(phase,result)['valid'])
        self.assertEqual(before,{t:self.rows(t) for t in before})

    def test_current_native_rejection_keeps_original_rejected_sql_and_outer_receipt(self):
        self.setup();self.a.report['checklist']=[];result=self.handle()['result']
        self.assertFalse(result['output']['complete'])
        self.assertEqual([len(self.rows(t)) for t in ('submissions','report_rejections','accepted_reports')],[0,1,0])
        self.assertEqual(self.rows('claims')[0]['state'],'incomplete')
        self.assertEqual(self.rows('operations')[-2]['state'],'complete')

    def test_selected_continuation_refuses_without_original_checklist_scope(self):
        self.setup();self.a.report['checklist']=[];self.handle()
        value=copy.deepcopy(self.a.envelope)
        value['input']={'operation':'check_prepare','payload':{'plan':self.a.wire['plan'],
            'claim':self.a.wire['claim'],'agent':self.a.agent,'round':1}}
        before={t:self.rows(t) for t in ('claims','operations','submissions','report_rejections','reservations')}
        with self.a.observed(),self.assertRaisesRegex(self.a.rc.RuntimeUnavailable,'runtime component evidence unavailable'):
            action._handle('invoke',value,self.f.repo,self.c.provider)
        self.assertEqual(before,{t:self.rows(t) for t in before})

    def test_damaged_selected_continuation_refuses_after_assignment_and_journal_loss(self):
        self.setup();self.a.report['checklist']=[];self.handle()
        sibling=next(t for t in self.plan['tasks'] if t['kind']=='review' and not t.get('supplied_skill'))
        claim=self.rows('claims')[0]
        assignment=self.core.read_artifact(self.f.repo,claim['assignment'])
        assignment['task']=copy.deepcopy(sibling)
        reference=self.core.artifact(self.f.repo,assignment)
        self.ledger.db.execute('UPDATE claims SET task=?,assignment=? WHERE id=?',
            (sibling['id'],reference,self.a.wire['claim']))
        self.ledger.db.execute("DELETE FROM operations WHERE kind IN ('selected-current-applied-v1','selected-current-claim-source-v1','native_accept')")
        before={t:self.rows(t) for t in ('claims','operations','submissions','report_rejections','reservations')}
        for phase in ('execute','reconcile','validate_checkpoint'):
            with self.subTest(phase=phase):
                value=copy.deepcopy(self.a.envelope);value['phase']=phase
                value['caller_deadline']['scope']['phase']=phase;self.a.proof['current_run']['phase']=phase
                value['input']={'operation':'check_prepare','payload':{'plan':self.a.wire['plan'],
                    'claim':self.a.wire['claim'],'agent':self.a.agent,'round':1}}
                with self.a.observed(),self.assertRaises(ValueError):
                    action._handle('invoke',value,self.f.repo,self.c.provider)
        self.assertEqual(before,{t:self.rows(t) for t in before})

    def test_current_native_commit_owner_injury_rolls_back_outer_and_original_sql(self):
        self.setup();save=self.module._save;seen=[]
        def saved(*args):
            result=save(*args);seen.append(True);return result
        def rpc(descriptor,query,end):
            value=self.a.rpc(descriptor,query,end)
            if seen and query['operation']=='get_current_run':value['runtime_owner']['generation']+=1
            return value
        with patch.object(self.module,'_save',side_effect=saved),self.assertRaises(self.rc.RuntimeUnavailable):self.handle(rpc=rpc)
        self.assertEqual(seen,[True]);self.assertEqual(self.rows('submissions'),[]);self.assertEqual(self.rows('accepted_reports'),[])
        self.assertEqual(self.rows('claims')[0]['state'],'claimed')
        self.assertEqual([(r['kind'],r['state']) for r in self.rows('operations')],
            [('selected-current-claim-source-v1','complete'),('native_accept','uncertain')])

    def test_current_native_partial_loss_never_becomes_a_completed_checkpoint(self):
        self.setup();result=self.handle()['result'];self.ledger.db.execute('DELETE FROM submissions')
        before={t:self.rows(t) for t in ('claims','operations','submissions','accepted_reports','reservations')}
        self.assertEqual(self.handle('reconcile')['outcome'],'unknown')
        self.assertEqual(before,{t:self.rows(t) for t in before})

    def test_current_native_partial_loss_invalidates_checkpoint_without_repair(self):
        self.setup();result=self.handle()['result'];self.ledger.db.execute('DELETE FROM submissions')
        before={t:self.rows(t) for t in ('claims','operations','submissions','accepted_reports','reservations')}
        self.assertFalse(self.handle('validate_checkpoint',result)['valid'])
        self.assertEqual(before,{t:self.rows(t) for t in before})

    def test_current_native_missing_outer_record_refuses_execute_without_journal_repair(self):
        self.setup();self.handle();self.ledger.db.execute("DELETE FROM operations WHERE kind='native_accept'")
        before={t:self.rows(t) for t in ('claims','operations','submissions','accepted_reports','reservations')}
        with self.assertRaises(ValueError):self.handle()
        self.assertEqual(before,{t:self.rows(t) for t in before})


if __name__=='__main__':unittest.main()
