"""Original fifth fixer SQL/Git controls; engine observations are SCRIPTED.

No provider/native/graph qualification is implied by these deterministic tests.
"""
import copy
import importlib
import time
import unittest
from unittest.mock import patch

import test_ordinary_baseline as baseline_fixture
import test_ordinary_baseline_applied as applied_fixture
from test_dk_pr_fix import git


class OrdinaryFindingFix(unittest.TestCase):
    def setUp(self):
        original=baseline_fixture.OrdinaryBaseline.setUp
        def setup(f):
            original(f)
            f.task=next(t for t in f.plan['tasks'] if t['id']=='finding_fix')
            f.inputs={**f.inputs,'task':f.task['id']}
        with patch.object(baseline_fixture.OrdinaryBaseline,'setUp',setup):
            applied_fixture.OrdinaryBaselineApplied.setUp(self)
        self.fixer=importlib.import_module(self.module.__package__+'.ordinary_fixer')
        self.assignment=self.record['projection']['original_call']['task_input']
        self.witness=self.record['writer_original']

    request=applied_fixture.OrdinaryBaselineApplied.request
    evidence=applied_fixture.OrdinaryBaselineApplied.evidence
    rpc=applied_fixture.OrdinaryBaselineApplied.rpc
    accept=applied_fixture.OrdinaryBaselineApplied.accept
    rows=applied_fixture.OrdinaryBaselineApplied.rows

    def owner(self):
        with self.module.capture._read_deadline(time.monotonic()+2):return self.fixer.lease(self.h.repo)

    def test_original_compiler_fifth_fixer_none_controls_nochange_sql_and_release(self):
        self.assertEqual(len(self.plan['tasks']),5)
        self.assertEqual(self.assignment['task'],self.plan['tasks'][-1])
        self.assertEqual(self.assignment['task']['id'],'finding_fix')
        self.assertEqual(self.assignment['findings'],[])
        self.assertEqual(self.assignment['verified_existing_fixes'],{})
        self.assertIsNone(self.record['projection']['requested_model'])
        self.assertEqual(self.record['projection']['original_call'],self.record['projection']['delivery_call'])
        self.assertEqual(self.owner(),(self.plan['logical_run'],self.inputs['claim']))
        with patch.object(self.module.app,'_commit',side_effect=AssertionError('no-change route committed Git')),\
                patch.object(self.module.app,'_stage_commit',side_effect=AssertionError('no-change route staged Git')):
            result=self.accept()
        self.assertTrue(self.rc.strict_json(result.result_json)['complete'])
        self.assertIsNone(self.owner())
        self.assertEqual(self.rows('local_commits'),[])
        self.assertEqual(self.rows('claims')[0]['state'],'complete')
        self.assertEqual(self.rows('accepted_reports')[0]['kind'],'fix')
        before={t:self.rows(t) for t in ('claims','operations','submissions','accepted_reports','reservations')}
        self.assertEqual(self.accept().evidence_json,result.evidence_json)
        self.assertEqual(before,{t:self.rows(t) for t in before})

    def test_changed_reports_refuse_before_original_git_and_sql_effects(self):
        original=copy.deepcopy(self.report)
        for field,value in (('changes',[{'path':'AGENTS.md'}]),('findings',[{'id':'new'}]),
                            ('dispositions',[{'id':'unknown'}]),('complete',False)):
            self.report.clear();self.report.update(copy.deepcopy(original));self.report[field]=value
            with self.subTest(field=field),patch.object(self.module.app,'_commit',side_effect=AssertionError('changed writer unheld')),\
                    patch.object(self.module.app,'_stage_commit',side_effect=AssertionError('changed writer staged')),\
                    self.assertRaises(self.rc.RuntimeUnavailable):self.accept()
            self.assertEqual(self.rows('submissions'),[]);self.assertEqual(self.rows('local_commits'),[])
            self.assertEqual(self.rows('claims')[0]['state'],'claimed')
        self.report.clear();self.report.update(original)
        self.assertTrue(self.rc.strict_json(self.accept().result_json)['complete'])

    def test_unchanged_native_v2_source_and_owner_injuries_still_refuse(self):
        applied_fixture.OrdinaryBaselineApplied.test_v2_source_coordinate_session_values_worker_and_digest_injuries_precede_accept_sql(self)

    def test_raw_index_only_change_refuses_without_resealing_original_witness(self):
        index=self.h.repo/'.git/index';raw=index.read_bytes()
        git(self.h.repo,'update-index','--assume-unchanged','AGENTS.md')
        self.assertNotEqual(index.read_bytes(),raw)
        self.assertEqual(git(self.h.repo,'status','--porcelain'),'')
        witness_path=self.fixer._path(self.h.repo,self.plan['logical_run'],self.inputs['claim']);before=witness_path.read_bytes()
        with self.assertRaises(self.rc.RuntimeUnavailable):self.accept()
        self.assertEqual(witness_path.read_bytes(),before)
        self.assertEqual(self.rows('submissions'),[]);self.assertEqual(self.rows('local_commits'),[])

    def test_head_worktree_index_lock_and_foreign_lease_refuse_before_acceptance(self):
        indexlock=self.h.repo/'.git/index.lock';indexlock.write_bytes(b'owned test lock')
        try:
            with self.assertRaises(self.rc.RuntimeUnavailable):self.accept()
        finally:indexlock.unlink()
        path=self.h.repo/'AGENTS.md';raw=path.read_bytes();path.write_bytes(raw+b'\nchanged native workspace\n')
        try:
            with self.assertRaises(self.rc.RuntimeUnavailable):self.accept()
        finally:path.write_bytes(raw)
        # A changed HEAD with the same tree is still a changed original attempt.
        old=git(self.h.repo,'rev-parse','HEAD')
        git(self.h.repo,'commit','--allow-empty','-m','owned test changed HEAD')
        try:
            with self.assertRaises(self.rc.RuntimeUnavailable):self.accept()
        finally:git(self.h.repo,'reset','--soft',old)
        with self.module.capture._read_deadline(time.monotonic()+2):
            db=self.core._writer_connect(self.core.state_directory(self.h.repo)/'workspace-writer.sqlite',time.monotonic()+2,readonly=False)
            try:db.execute("UPDATE writer SET logical_run='foreign',claim_id='foreign'");db.commit()
            finally:db.close()
        with self.assertRaises(self.rc.RuntimeUnavailable):self.accept()
        self.assertEqual(self.rows('submissions'),[]);self.assertEqual(self.rows('local_commits'),[])

    def test_lease_expiry_between_v2_and_accept_does_not_publish_report(self):
        def rpc(descriptor,query,end):
            value=self.rpc(descriptor,query,end)
            if query['operation']=='get_current_native_dependency_v2':
                self.core.writer_lease(self.h.repo,self.plan['logical_run'],self.inputs['claim'],release=True)
            return value
        with self.assertRaises(self.rc.RuntimeUnavailable):self.accept(rpc)
        self.assertEqual(self.rows('submissions'),[]);self.assertEqual(self.rows('claims')[0]['state'],'claimed')

    def test_actual_commit_then_release_response_loss_reentry_keeps_terminal_own_lease(self):
        real=self.module.app.writer_lease
        def lost(root,run,claim,**kw):
            if kw.get('release'):raise OSError('owned interruption after original accept commit before release')
            return real(root,run,claim,**kw)
        with patch.object(self.module.app,'writer_lease',side_effect=lost),self.assertRaises(self.rc.RuntimeUnavailable):self.accept()
        self.assertEqual(self.rows('claims')[0]['state'],'complete')
        self.assertEqual(self.owner(),(self.plan['logical_run'],self.inputs['claim']))
        before={t:self.rows(t) for t in ('claims','operations','submissions','accepted_reports','reservations')}
        value=self.accept();self.assertTrue(value.reentry)
        self.assertEqual(before,{t:self.rows(t) for t in before})
        self.assertEqual(self.owner(),(self.plan['logical_run'],self.inputs['claim']))
        self.core.writer_lease(self.h.repo,self.plan['logical_run'],self.inputs['claim'],release=True)
        self.assertTrue(self.accept().reentry)
        end=time.monotonic()+2
        db=self.core._writer_connect(self.core.state_directory(self.h.repo)/'workspace-writer.sqlite',end,readonly=False)
        try:db.execute("INSERT INTO writer VALUES(1,'foreign','foreign')")
        finally:db.close()
        with self.assertRaises(self.rc.RuntimeUnavailable):self.accept()
        self.assertEqual(before,{t:self.rows(t) for t in before})

    def test_actual_original_direct_accept_readonly_restore_is_not_a_new_effect(self):
        provider=self.f.f.f.provider
        # Real reader creates the exact existing transport; only its remote
        # request boundary is deterministic in this pure source test.
        with patch.object(self.module.capture.GitHub,'request',side_effect=provider.request):
            applied_fixture.OrdinaryBaselineApplied.test_original_direct_accept_atomic_outer_checkpoint_and_readonly_owner_recovery(self)

    def test_index_injury_inside_existing_accept_transaction_rolls_back_all_receipts(self):
        real=self.module._Intent.before_update
        def changed(intent):
            git(self.h.repo,'update-index','--assume-unchanged','AGENTS.md')
            return real(intent)
        with patch.object(self.module._Intent,'before_update',changed),self.assertRaises(self.rc.RuntimeUnavailable):self.accept()
        self.assertEqual(self.rows('claims')[0]['state'],'claimed')
        self.assertEqual(self.rows('submissions'),[]);self.assertEqual(self.rows('accepted_reports'),[])
        self.assertEqual([row['kind'] for row in self.rows('operations')],['ordinary-baseline-claim-v1'])
        self.assertEqual(self.rows('local_commits'),[])

    def test_writer_loss_after_report_sql_rolls_back_before_original_commit(self):
        real=self.module._Intent.commit
        def revoke(intent,*args):
            self.core.writer_lease(self.h.repo,self.plan['logical_run'],self.inputs['claim'],release=True)
            return real(intent,*args)
        with patch.object(self.module._Intent,'commit',revoke),self.assertRaises(self.rc.RuntimeUnavailable):self.accept()
        self.assertEqual(self.rows('claims')[0]['state'],'claimed')
        self.assertEqual(self.rows('submissions'),[]);self.assertEqual(self.rows('accepted_reports'),[])
        self.assertEqual([row['kind'] for row in self.rows('operations')],['ordinary-baseline-claim-v1'])
        self.assertEqual(self.rows('local_commits'),[])

    def test_terminal_claim_witness_loss_cannot_be_recreated_after_lease_release(self):
        self.accept();self.assertIsNone(self.owner())
        path=self.fixer._path(self.h.repo,self.plan['logical_run'],self.inputs['claim']);path.unlink()
        with patch.object(self.fixer,'retain',side_effect=AssertionError('terminal lost evidence repaired')),\
                self.assertRaises(self.rc.RuntimeUnavailable):self.f.claim()
        self.assertFalse(path.exists())

    def test_readonly_accept_noeffect_requires_native_history_own_lease_and_original_index(self):
        import action
        for name,value in (('app',self.module.app),('Ledger',self.core.Ledger),('__file__',str(self.h.actions/'helpers/action.py'))):
            p=patch.object(action,name,value);p.start();self.addCleanup(p.stop)
        provider=self.f.f.f.provider
        before={t:self.rows(t) for t in ('claims','operations','submissions','accepted_reports','reservations')}
        def run(injury=None):
            def rpc(descriptor,query,end):
                value=self.rpc(descriptor,query,end)
                if query['operation']=='get_current_run':value['phase']='reconcile'
                else:value['current_run']['phase']='reconcile'
                if injury=='native' and query['operation']=='get_current_native_dependency_v2':
                    value['dispatch_input_digest']='bad'
                return value
            with patch.object(self.rc,'_rpc',side_effect=rpc),\
                    patch.object(self.module.capture.GitHub,'request',side_effect=provider.request),\
                    patch.object(self.core,'artifact',side_effect=AssertionError('readonly wrote artifact')):
                return action._handle('native_accept',self.request('reconcile'),self.h.repo,provider)
        result=run();self.assertEqual(result['outcome'],'no_effect')
        self.assertEqual(result['proof']['native_consumption'],'historical-not-absent')
        self.assertEqual(result['proof']['historical_writer_lease'],[self.plan['logical_run'],self.inputs['claim']])
        self.assertEqual(run('native')['outcome'],'unknown')
        with self.ledger.transaction():
            self.ledger.db.execute('INSERT INTO local_commits VALUES(?,?,?,?,?,?)',
                (self.inputs['claim'],'0'*40,'1'*40,'2'*40,'historical commit intent','intent'))
        self.assertEqual(run()['outcome'],'unknown')
        with self.ledger.transaction():self.ledger.db.execute('DELETE FROM local_commits WHERE id=?',(self.inputs['claim'],))
        index=self.h.repo/'.git/index';raw=index.read_bytes()
        git(self.h.repo,'update-index','--assume-unchanged','AGENTS.md')
        try:self.assertEqual(run()['outcome'],'unknown')
        finally:index.write_bytes(raw)
        self.core.writer_lease(self.h.repo,self.plan['logical_run'],self.inputs['claim'],release=True)
        self.assertEqual(run()['outcome'],'unknown')
        self.assertEqual(before,{t:self.rows(t) for t in before})


class OrdinaryFindingFixClaim(unittest.TestCase):
    def setUp(self):
        f=baseline_fixture.OrdinaryBaseline('runTest');f.setUp();self.addCleanup(f.doCleanups)
        self.f=f;self.h=f.h;self.rc=f.rc;self.core=f.core;self.ledger=f.ledger;self.plan=f.plan;self.module=f.module
        f.task=next(t for t in self.plan['tasks'] if t['id']=='finding_fix');f.inputs={**f.inputs,'task':f.task['id']}
        self.fixer=importlib.import_module(self.module.__package__+'.ordinary_fixer')

    def owner(self):
        with self.module.capture._read_deadline(time.monotonic()+2):return self.fixer.lease(self.h.repo)

    def test_actual_lease_before_claim_interruption_reuses_original_key_and_witness(self):
        with patch.object(self.module._Intent,'before_insert',side_effect=self.rc.RuntimeUnavailable('owned interruption')),\
                self.assertRaises(self.rc.RuntimeUnavailable):self.f.claim()
        self.assertEqual(self.f.rows('claims'),[]);self.assertEqual(self.f.rows('operations'),[])
        owner=self.owner();self.assertEqual(owner[0],self.plan['logical_run'])
        path=self.fixer._path(self.h.repo,*owner);raw=path.read_bytes()
        self.assertEqual(self.f.rows('reservations'),[])
        record=self.rc.strict_json(self.f.claim().record_json)
        self.assertEqual(record['result']['claim'],owner[1]);self.assertEqual(path.read_bytes(),raw)
        self.assertEqual(len(self.f.rows('claims')),1);self.assertEqual(self.f.rows('reservations'),[])
        self.assertTrue(self.f.claim().reentry)

    def test_lost_original_witness_after_partial_owned_lease_is_never_repaired(self):
        with patch.object(self.module._Intent,'before_insert',side_effect=self.rc.RuntimeUnavailable('owned interruption')),\
                self.assertRaises(self.rc.RuntimeUnavailable):self.f.claim()
        owner=self.owner();path=self.fixer._path(self.h.repo,*owner);path.unlink()
        with patch.object(self.fixer,'original_state',side_effect=AssertionError('resealed current mutable index')),\
                self.assertRaises(self.rc.RuntimeUnavailable):self.f.claim()
        self.assertFalse(path.exists());self.assertEqual(self.owner(),owner)
        self.assertEqual(self.f.rows('claims'),[])

    def test_original_witness_no_clobber_reentry_and_rehashed_or_missing_injuries(self):
        value=self.f.claim();record=self.rc.strict_json(value.record_json);owner=self.owner()
        path=self.fixer._path(self.h.repo,*owner);raw=path.read_bytes()
        changed=self.core.bounded_json(raw);changed['original']['index_sha256']='0'*64
        self.core.atomic_json(path,changed)
        with self.assertRaises(self.rc.RuntimeUnavailable):self.f.claim()
        self.assertEqual(path.read_bytes(),self.core.canonical(changed))
        path.write_bytes(raw)
        self.assertTrue(self.f.claim().reentry)
        path.unlink()
        with self.assertRaises(self.rc.RuntimeUnavailable):self.f.claim()
        self.assertFalse(path.exists());self.assertEqual(self.f.rows('claims')[0]['id'],record['result']['claim'])

    def test_original_claim_direct_wire_and_readonly_checkpoint_remain_atomic(self):
        provider=self.f.f.f.provider
        with patch.object(self.module.capture.GitHub,'request',side_effect=provider.request):
            baseline_fixture.OrdinaryBaseline.test_original_action_outer_checkpoint_is_atomic_and_readonly_restorable(self.f)

    def test_readonly_partial_lease_noeffect_preserves_original_index_witness_without_repair(self):
        import action
        import test_runtime_component_controls as wire
        for name,value in (('app',self.module.app),('Ledger',self.core.Ledger),('__file__',str(self.h.actions/'helpers/action.py'))):
            p=patch.object(action,name,value);p.start();self.addCleanup(p.stop)
        envelope=wire.envelope();envelope['input']={'operation':'claim','payload':{
            'plan':self.f.inputs['plan'],'task':'finding_fix','turns':self.plan['turns'],'cycle':1,'publication':''}}
        end=time.monotonic_ns()+8_000_000_000;provider=self.f.f.f.provider
        def run(phase):
            value=copy.deepcopy(envelope);value['phase']=phase
            value['caller_deadline']={'version':1,'clock':'linux-clock-monotonic-v1','end_ns':end,
                'scope':{'phase':phase,'context':{k:v for k,v in value['context'].items() if k not in ('execution_fingerprint','credential_refs')},
                    'runtime_owner':copy.deepcopy(value['runtime_owner'])}}
            def rpc(descriptor,query,deadline):
                result=self.f.rpc(descriptor,query,deadline)
                if query['operation']=='get_current_run':result['phase']=phase
                elif 'current_run' in result:result['current_run']['phase']=phase
                return result
            with patch.object(self.rc,'_rpc',side_effect=rpc),patch.object(self.module.capture.GitHub,'request',side_effect=provider.request):
                return action._handle('invoke',value,self.h.repo,provider)
        with patch.object(self.module._Intent,'before_insert',side_effect=self.rc.RuntimeUnavailable('owned interruption')),\
                self.assertRaises(self.rc.RuntimeUnavailable):run('execute')
        owner=self.owner();path=self.fixer._path(self.h.repo,*owner);raw=path.read_bytes()
        before={t:self.f.rows(t) for t in ('claims','operations','reservations')}
        with patch.object(self.core,'artifact',side_effect=AssertionError('readonly published artifact')):
            result=run('reconcile')
        self.assertEqual(result['outcome'],'no_effect')
        self.assertEqual(result['proof']['native_dispatch_absence'],'not-inferred')
        self.assertEqual(result['proof']['historical_writer_lease'],list(owner))
        self.assertEqual(before,{t:self.f.rows(t) for t in before});self.assertEqual(path.read_bytes(),raw)
        path.unlink()
        self.assertEqual(run('reconcile')['outcome'],'unknown');self.assertFalse(path.exists())

    def test_competing_first_witness_is_not_overwritten_or_accepted(self):
        real=self.fixer.os.link;seen=[]
        def compete(source,destination,**kw):
            candidate=self.core.bounded_json(source.read_bytes())
            candidate['original']['index_sha256']='0'*64
            self.core.atomic_json(destination,candidate);seen.append(destination.read_bytes())
            return real(source,destination,**kw)
        with patch.object(self.fixer.os,'link',side_effect=compete),self.assertRaises(self.rc.RuntimeUnavailable):self.f.claim()
        self.assertEqual(len(seen),1)
        path=next((self.core.state_directory(self.h.repo)/'ordinary-empty-fix').glob('*.json'))
        self.assertEqual(path.read_bytes(),seen[0]);self.assertIsNone(self.owner())
        self.assertEqual(self.f.rows('claims'),[]);self.assertEqual(self.f.rows('operations'),[])

    def test_original_empty_assignment_is_finite_not_a_generic_writer_grant(self):
        value=self.rc.strict_json(self.f.claim().record_json)['projection']['original_call']['task_input']
        for injury in ('findings','verified-fix','other-task','controlled','writes','mode'):
            changed=copy.deepcopy(value);plan=copy.deepcopy(self.plan)
            if injury=='findings':changed['findings']=[{'id':'foreign'}]
            elif injury=='verified-fix':changed['verified_existing_fixes']={'foreign':{}}
            elif injury=='other-task':changed['task']=next(t for t in plan['tasks'] if t['kind']=='review')
            elif injury=='controlled':changed['task']['agent']={'reasoning_effort':'high'}
            elif injury=='writes':changed['task']['writes']=False
            else:plan['mode']='review'
            with self.subTest(injury=injury),self.assertRaises(self.rc.RuntimeUnavailable):self.fixer.assignment(plan,changed)
