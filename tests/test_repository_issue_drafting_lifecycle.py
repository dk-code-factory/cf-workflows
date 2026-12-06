"""Original repository issue helper lifecycle; native envelopes remain scripted."""
from unittest.mock import patch

from test_dk_pr_review_findings import Fixture
import action
from test_repository_issue_drafting_prepare import RepositoryIssueCompiler
from test_repository_drafting_lifecycle import RepositoryCase
from test_dk_pr_fix_drafting import draft
from test_dk_pr_review import AGENTS
from prfix.core import Ledger, read_artifact


class RepositoryIssueLifecycle(Fixture):
    request = RepositoryIssueCompiler.request
    controls = RepositoryIssueCompiler.controls
    changes = RepositoryIssueCompiler.changes
    snapshot = RepositoryIssueCompiler.snapshot
    call = RepositoryIssueCompiler.call
    template = RepositoryIssueCompiler.template
    invoke = RepositoryCase.invoke

    def setUp(self):
        super().setUp()
        self.template()
        result = self.call(self.snapshot(self.request(logical_run='issue_lifecycle')))['result']['output']
        self.reference = result['plan']
        self.plan = read_artifact(self.root,self.reference)
        self.task_id = self.plan['tasks'][0]['id']

    def deliver(self, claimed):
        value = draft('Request the missing test',
            '## Problem\n\nA test is missing.\n\n## Expected behavior\n\nThe missing test is added.\n',
            template='.github/issue_template.md',
            claims=[{'text':'A test is missing.','sources':['instruction:request']}])
        report = self.report(deliverables={'draft':value})
        return self.invoke('native_accept',{'claim':claimed['claim'],'mode':'initial','round':0,'results':{
            'initial':{'status':'succeeded','output':{'agent':AGENTS[0],'report':report,'status':'succeeded'}},
            'retry':{'status':'skipped'},'checklist':{'status':'skipped'}}})['result']

    def test_actual_original_owner_acceptance_completion_and_empty_publication_stage(self):
        self.assertFalse(self.invoke('alignment_gate')['result']['output']['ready'])
        claimed = self.invoke('claim',{'task':self.task_id})['result']['output']
        self.assertTrue(claimed['invoke'])
        self.assertIsNone(self.plan['pr'])
        self.assertEqual(claimed['task_input']['drafting']['entry'],'dk-issue')
        accepted = self.deliver(claimed)
        self.assertTrue(accepted['output']['complete'],accepted)
        status = self.invoke('task_status',{'claim':claimed['claim']})['result']['output']
        self.assertTrue(status['complete'])
        barrier = self.invoke('publication_list',{'kind':'ordinary'})['result']
        self.assertEqual(barrier['output'],{'items':[]})
        self.assertTrue(self.invoke('publication_list',{'kind':'ordinary'},phase='validate_checkpoint',checkpoint=barrier)['valid'])
        done = self.invoke('completion')['result']['output']
        self.assertTrue(done['complete'])
        self.assertFalse(done['ready'])
        self.assertEqual(done['repository_drafting']['reports'],[accepted['output']['report']])
        again = self.invoke('claim',{'task':self.task_id},key='reuse')['result']['output']
        self.assertFalse(again['invoke'])
        self.assertEqual(again['claim'],claimed['claim'])
        with Ledger(self.root,self.plan['logical_run'],None,read_only=True) as ledger:
            for table,count in [('claims',1),('accepted_reports',1),('publication_intents',0),('groups',0)]:
                self.assertEqual(ledger.db.execute('SELECT count(*) FROM '+table).fetchone()[0],count)

    def test_original_empty_barrier_recovers_failed_read_and_all_publication_writes_refuse(self):
        from prfix import repository_drafting
        with patch.object(repository_drafting,'publications',side_effect=OSError('interrupted read')):
            with self.assertRaisesRegex(OSError,'interrupted read'):
                self.invoke('publication_list',{'kind':'ordinary'})
        self.assertEqual(self.invoke('publication_list',{'kind':'ordinary'},phase='reconcile')['outcome'],'no_effect')
        self.assertEqual(self.invoke('publication_list',{'kind':'ordinary'})['result']['output'],{'items':[]})
        for operation,payload in [('publication_list',{'kind':'all'}),('publication_prepare',{}),
                ('publication_execute',{}),('publication_record',{}),('publication_recover',{}),
                ('claim',{'task':self.task_id,'publication':'invented'})]:
            for phase in ('bindings','execute','validate_checkpoint','reconcile'):
                with self.subTest(operation=operation,phase=phase),patch.object(action,'Ledger',
                        side_effect=AssertionError('write reached repository issue Ledger')):
                    with self.assertRaises(ValueError):self.invoke(operation,payload,phase=phase)
        (self.root/'.github/issue_template.md').write_text('Changed original template\n')
        with self.assertRaisesRegex(ValueError,'local drafting inputs changed'):
            self.invoke('publication_list',{'kind':'ordinary'},key='fresh-after-change')
