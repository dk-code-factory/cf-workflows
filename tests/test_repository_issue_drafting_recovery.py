"""Typed original repository issue backups and restore, without source recapture."""
import copy
import shutil
from unittest.mock import patch

from test_repository_drafting_recovery import RepositoryFixture, RoundTrip
from test_repository_issue_drafting_prepare import RepositoryIssueCompiler
from test_repository_issue_drafting_lifecycle import RepositoryIssueLifecycle
from test_repository_drafting_lifecycle import RepositoryCase
from cf_workflows import recovery
from prfix import repository_drafting
from prfix.core import Ledger, artifact, digest


class RepositoryIssueRecovery(RepositoryFixture):
    controls = RepositoryIssueCompiler.controls
    request = RepositoryIssueCompiler.request
    template = RepositoryIssueCompiler.template
    invoke = RepositoryCase.invoke
    deliver = RepositoryIssueLifecycle.deliver

    def changes(self):
        self.template()
        return RepositoryFixture.changes(self)

    test_genuine_compiler_ledger_backup_verify_restore_without_source_checkout = (
        RoundTrip.test_genuine_compiler_ledger_backup_verify_restore_without_source_checkout)

    def test_original_accepted_issue_report_and_owner_survive_actual_backup_and_restore(self):
        self.task_id = self.plan['tasks'][0]['id']
        claimed = self.invoke('claim',{'task':self.task_id})['result']['output']
        self.assertTrue(self.deliver(claimed)['output']['complete'])
        done = self.invoke('completion')['result']['output']
        before = self.rows()
        recovery.backup(self.home,self.backup)
        recovery.verify(self.backup)
        shutil.rmtree(self.home)
        with patch.object(repository_drafting,'capture',side_effect=AssertionError('restore recaptured source')):
            recovery.restore(self.backup,self.home)
        self.assertEqual(self.rows(),before)
        self.assertEqual(self.invoke('completion',key='after-restore')['result']['output']['reports'],done['reports'])
        again = self.invoke('claim',{'task':self.task_id},key='reuse-after-restore')['result']['output']
        self.assertFalse(again['invoke'])
        self.assertEqual(again['claim'],claimed['claim'])

    def test_rehashed_permission_type_remote_context_and_raw_source_injuries_refuse_recovery(self):
        for injury in ('permission','remote','raw'):
            bad = copy.deepcopy(self.plan)
            if injury == 'permission':bad['options']['permissions']['create_issue'] = 0
            elif injury == 'remote':bad['snapshot']['drafting']['evidence']['current'] = {'title':'foreign'}
            else:bad['snapshot']['repository_changes']['raw']['staged']['sha256'] = '0'*64
            bad['fingerprint'] = digest({k:v for k,v in bad.items() if k != 'fingerprint'})
            reference = artifact(self.root,bad)
            original = self.marker(input=bad['fingerprint'],result=reference)
            try:
                with self.subTest(injury=injury),self.assertRaises(recovery.RecoveryError):self.check()
            finally:self.marker(**original)
        self.assertEqual(self.check(),3)
