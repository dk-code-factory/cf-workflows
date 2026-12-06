"""Actual suite backup/loss/restore of original F2a witnesses; SCRIPTED engine.

No engine bundle, workspace restoration, provider or graph qualification.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch

from cf_workflows import admission,dk_pr_fix,recovery
import test_ordinary_finding_fix_nochange as fixer_fixture


class OrdinaryFixerRecovery(unittest.TestCase):
    def setUp(self):
        f=fixer_fixture.OrdinaryFindingFix('runTest');f.setUp();self.addCleanup(f.doCleanups)
        self.f=f;self.root=f.h.repo;self.core=f.core;self.rc=f.rc
        self.home=f.h.base/'suite-state-home';self.ns=self.home/'cf-workflows/repositories'/('a'*32)
        self.ns.parent.mkdir(parents=True,mode=0o700)
        old=f.core.state_directory(self.root);f.ledger.close();os.rename(old,self.ns)
        env=patch.dict(os.environ,CF_WORKFLOWS_STATE=str(self.ns));env.start();self.addCleanup(env.stop)
        self.open()
        self.path=f.fixer._path(self.root,f.plan['logical_run'],f.inputs['claim']);self.raw=self.path.read_bytes()
        self.backup=f.h.base/'original-backup'

    def open(self):
        f=self.f;ledger=self.core.Ledger(self.root,f.plan['logical_run'],f.plan['pr']['url'])
        f.ledger=f.f.ledger=f.f.f.ledger=ledger;self.addCleanup(ledger.close)

    def roundtrip(self):
        self.f.ledger.close()
        manifest=recovery.backup(self.home,self.backup)
        self.assertEqual(recovery.verify(self.backup),manifest)
        shutil.rmtree(self.home/'cf-workflows')
        if self.ns.exists():shutil.rmtree(self.ns)
        report=recovery.restore(self.backup,self.home)
        self.open()
        return manifest,report

    def test_completed_original_acceptance_total_suite_loss_restores_exact_witness_and_receipts(self):
        f=self.f;f.accept();self.assertIsNone(f.owner())
        before={t:f.rows(t) for t in ('claims','operations','submissions','accepted_reports','reservations','local_commits')}
        manifest,_=self.roundtrip()
        relative='repositories/'+'a'*32+'/ordinary-empty-fix/'+self.path.name
        self.assertEqual(manifest['files'][relative]['file'],'ordinary_empty_fix')
        self.assertEqual(self.path.read_bytes(),self.raw)
        self.assertEqual(self.path.parent.stat().st_mode&0o777,0o700)
        self.assertEqual(self.path.stat().st_mode&0o777,0o600)
        with patch.object(f.fixer,'retain',side_effect=AssertionError('restored witness repaired')):
            self.assertTrue(f.accept().reentry)
        self.assertEqual(before,{t:f.rows(t) for t in before});self.assertIsNone(f.owner())

    def test_partial_original_lease_total_loss_keeps_same_claim_key_no_repair_or_rebudget(self):
        # Remove this test fixture's completed claim transaction only by using
        # a separate ORIGINAL claim fixture whose actual before_insert fails.
        f=fixer_fixture.OrdinaryFindingFixClaim('runTest');f.setUp();self.addCleanup(f.doCleanups)
        old=f.core.state_directory(f.h.repo);f.ledger.close()
        home=f.h.base/'suite-state-home';ns=home/'cf-workflows/repositories'/('b'*32)
        ns.parent.mkdir(parents=True,mode=0o700);os.rename(old,ns)
        with patch.dict(os.environ,CF_WORKFLOWS_STATE=str(ns)):
            ledger=f.core.Ledger(f.h.repo,f.plan['logical_run'],f.plan['pr']['url']);self.addCleanup(ledger.close)
            f.ledger=f.f.ledger=f.f.f.ledger=ledger
            port=f.h.port(operation='claim')
            with patch.object(f.module._Intent,'before_insert',side_effect=f.rc.RuntimeUnavailable('owned preclaim loss')),\
                    self.assertRaises(f.rc.RuntimeUnavailable):f.f.claim(port=port)
            owner=f.owner();path=f.fixer._path(f.h.repo,*owner);raw=path.read_bytes()
            before={t:f.f.rows(t) for t in ('claims','operations','reservations')};ledger.close()
            backup=f.h.base/'partial-backup';recovery.backup(home,backup);recovery.verify(backup)
            shutil.rmtree(home/'cf-workflows');recovery.restore(backup,home)
            ledger=f.core.Ledger(f.h.repo,f.plan['logical_run'],f.plan['pr']['url']);self.addCleanup(ledger.close)
            f.ledger=f.f.ledger=f.f.f.ledger=ledger
            self.assertEqual(f.owner(),owner);self.assertEqual(path.read_bytes(),raw)
            self.assertEqual(before,{t:f.f.rows(t) for t in before})
            record=f.rc.strict_json(f.f.claim(port=port).record_json)
            self.assertEqual(record['result']['claim'],owner[1]);self.assertEqual(path.read_bytes(),raw)
            self.assertEqual(f.f.rows('reservations'),[]);self.assertTrue(f.f.claim(port=port).reentry)

    def test_missing_witness_after_owned_lease_stays_missing_through_restore_and_refuses(self):
        f=self.f;self.path.unlink();before={t:f.rows(t) for t in ('claims','operations','reservations')}
        self.roundtrip();self.assertFalse(self.path.exists())
        with patch.object(f.fixer,'retain',side_effect=AssertionError('lost witness recreated')),\
                self.assertRaises(self.rc.RuntimeUnavailable):f.f.claim()
        self.assertEqual(before,{t:f.rows(t) for t in before});self.assertFalse(self.path.exists())

    def test_exact_schema_filename_and_index_fields_refuse_even_when_rehashed(self):
        value=admission.load_json(self.raw)
        for injury in ('version-bool','extra','claim','capsule','input','assignment','plan','index','size-bool','head','task','canonical'):
            changed=copy.deepcopy(value)
            if injury=='version-bool':changed['version']=True
            elif injury=='extra':changed['foreign']=True
            elif injury=='claim':changed['claim']='claim_'+'0'*64
            elif injury=='capsule':changed['capsule_key']='0'*64
            elif injury=='input':changed['input_identity']='0'*64
            elif injury=='assignment':changed['assignment_sha256']='0'*64
            elif injury=='plan':changed['plan']='artifacts/'+'0'*64+'.json'
            elif injury=='index':changed['original']['index_sha256']='bad'
            elif injury=='size-bool':changed['original']['index_size']=True
            elif injury=='head':changed['original']['head']='bad'
            elif injury=='task':changed['task']='other'
            self.path.write_bytes((json.dumps(changed).encode() if injury=='canonical' else admission.canonical(changed)))
            try:
                with self.subTest(injury=injury),self.assertRaises(recovery.RecoveryError):recovery.check_file(self.path,'ordinary_empty_fix')
            finally:self.path.write_bytes(self.raw)
        self.assertEqual(self.path.read_bytes(),self.raw)

    def test_private_owned_namespace_singlelink_and_no_links_are_required(self):
        for directory in (self.ns,self.path.parent):
            directory.chmod(0o755)
            try:
                with self.assertRaises(recovery.RecoveryError):recovery.check_file(self.path,'ordinary_empty_fix')
            finally:directory.chmod(0o700)
        self.path.chmod(0o644)
        try:
            with self.assertRaises(recovery.RecoveryError):recovery.check_file(self.path,'ordinary_empty_fix')
        finally:self.path.chmod(0o600)
        link=self.path.with_name('linked');os.link(self.path,link)
        try:
            with self.assertRaises(recovery.RecoveryError):recovery.check_file(self.path,'ordinary_empty_fix')
            with self.assertRaises(recovery.RecoveryError):recovery.backup(self.home,self.backup)
        finally:link.unlink()
        self.path.unlink();self.path.symlink_to(self.backup)
        with self.assertRaises(recovery.RecoveryError):recovery.audit(self.home/'cf-workflows')

    def test_mounted_original_witness_real_backup_loss_restore_uses_same_typed_kind(self):
        f=self.f;f.accept();f.ledger.close()
        mounted=self.home/recovery.MOUNTED_PARENT/('c'*64)/dk_pr_fix.PACKAGE_NAME/dk_pr_fix.STATE_RESOURCE
        mounted.parent.mkdir(parents=True,mode=0o700);os.rename(self.ns,mounted)
        self.ns=mounted;os.environ['CF_WORKFLOWS_STATE']=str(mounted)
        self.path=f.fixer._path(self.root,f.plan['logical_run'],f.inputs['claim']);self.open()
        manifest,_=self.roundtrip()
        relative='mounted/'+'c'*64+'/ordinary-empty-fix/'+self.path.name
        self.assertEqual(manifest['files'][relative]['file'],'ordinary_empty_fix')
        self.assertEqual(self.path.read_bytes(),self.raw);self.assertTrue(f.accept().reentry)

    def test_other_json_namespace_is_still_refused(self):
        for relative in ('repositories/'+'a'*32+'/ordinary-empty-fix/other.json',
                         'repositories/'+'a'*32+'/ordinary-empty-fix/deeper/'+'b'*64+'.json',
                         'repositories/'+'a'*32+'/other-writer/'+'b'*64+'.json'):
            with self.assertRaises(recovery.RecoveryError):recovery.classify(relative)
