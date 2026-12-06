"""Check synthetic wire data through original drafting acceptance before runtime."""
from test_dk_pr_review_findings import Fixture
import test_repository_drafting_lifecycle as commit_fixture
import test_repository_issue_drafting_lifecycle as issue_fixture
from tests.fixtures.repository_drafting.reports import report
from test_dk_pr_review import AGENTS


class CommitRuntimeReport(commit_fixture.RepositoryCase):
    def test_actual_report_matches_original_native_acceptance(self):
        claimed=self.invoke('claim',{'task':self.task_id})['result']['output']
        value=report(claimed['task_input'],self.root)
        accepted=self.invoke('native_accept',{'claim':claimed['claim'],'mode':'initial','round':0,
            'results':{'initial':{'status':'succeeded','output':{'agent':AGENTS[0],'report':value,'status':'succeeded'}},
                       'retry':{'status':'skipped'},'checklist':{'status':'skipped'}}})['result']['output']
        self.assertTrue(accepted['complete'],accepted)


class IssueRuntimeReport(Fixture):
    def setUp(self):
        super().setUp()
        from prfix.core import read_artifact
        self.template()
        result=self.call(self.snapshot(self.request(logical_run='runtime_issue_report')))['result']['output']
        self.reference=result['plan'];self.plan=read_artifact(self.root,self.reference)
        self.task_id=self.plan['tasks'][0]['id']
    request=issue_fixture.RepositoryIssueLifecycle.request
    controls=issue_fixture.RepositoryIssueLifecycle.controls
    changes=issue_fixture.RepositoryIssueLifecycle.changes
    snapshot=issue_fixture.RepositoryIssueLifecycle.snapshot
    call=issue_fixture.RepositoryIssueLifecycle.call
    template=issue_fixture.RepositoryIssueLifecycle.template
    invoke=issue_fixture.RepositoryIssueLifecycle.invoke
    test_actual_report_matches_original_native_acceptance=CommitRuntimeReport.test_actual_report_matches_original_native_acceptance
