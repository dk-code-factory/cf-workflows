"""Public original issue source/admission/recovery; engine/native ports SCRIPTED."""
import copy
import json
from pathlib import Path
from unittest.mock import patch

import test_repository_drafting_public_execution as public_fixture
import test_repository_issue_drafting_lifecycle as issue_fixture
from test_installed_main_adapter import MainEngine
from cf_workflows import admission, installed_recovery, package
import action
from prfix.core import Ledger, read_artifact

ENTRY = 'dk-issue'


class IssuePublicEngine(public_fixture.OriginalPublicEngine):
    def package_identity(self, *, root):
        value = MainEngine.package_identity(self, root=root)
        raw = (Path(root)/'plugin.yaml').read_bytes()
        descriptor = json.loads(raw) if raw.startswith(b'{') else package.parse_descriptor(raw)
        selected = next(x for x in descriptor['skills'] if x['name'] == ENTRY)
        return {**value, 'skill':ENTRY, 'workflow':selected['workflow']}

    def projection(self, workflow):
        value = MainEngine.projection(self, workflow)
        value['provenance']['skill'] = ENTRY
        return value

    def inspect_workflow_pure_v1(self, *, workflow):
        value = MainEngine.inspect_workflow_pure_v1(self, workflow=workflow)
        for boundary in value['boundaries']:
            boundary['coordinate'] = boundary['coordinate'].replace('workflows/main.yml/', 'workflows/issue.yml/', 1)
        value['identity'] = admission.digest({k:v for k,v in value.items() if k != 'identity'})
        return value


class IssuePublicCase(public_fixture.PublicCase):
    deliver = issue_fixture.RepositoryIssueLifecycle.deliver

    def setUp(self):
        super().setUp()
        path = self.root/'.github/issue_template.md'
        path.parent.mkdir(exist_ok=True)
        path.write_text('## Problem\n\n## Expected behavior\n')
        self.engine = IssuePublicEngine(self)
        identity = self.engine.package_identity(root=self.install)
        self.context['skill'] = self.context['scope']['skill'] = ENTRY
        self.context['scope'].update(original_digest=identity['digest'], host_digest=identity['host_digest'])
        self.context.update(package_digest=identity['digest'], host_digest=identity['host_digest'])
        self.request = {'repository':'github.com/owner/repo',
            'instructions':'Draft an issue asking for the missing test.', 'logical_run':'public_original_issue'}
        self.context['request']['inputs'].update(request=self.request,
            entry_inputs={'options':{'template':'.github/issue_template.md'}})
        self.retained = self.state/'cf-workflows/installed-sessions'/installed_recovery.request_key(self.context['scope'])
        self.renew()

    def original(self, workflow):
        inputs = workflow['intent']['inputs']
        def preparation(operation, payload, key):
            with patch.object(action,'GitHub',side_effect=AssertionError('PR provider forbidden')):
                return action.handle(operation,{'protocol':'action-v1','phase':'execute','input':payload,
                    'context':{'operation_key':key,'execution_fingerprint':'public-original-issue-port'}},self.root)['result']['output']
        snapshot = preparation('snapshot_request',{'request':inputs['request'],'entry':ENTRY},'request')
        controls = {k:copy.deepcopy(v) for k,v in inputs.items() if k != 'request'}
        controls.update(entry=ENTRY, mode='fix')
        prepared = preparation('prepare',{'snapshot':snapshot['snapshot'],'controls':controls},'prepare')
        self.reference = prepared['plan']; self.plan = read_artifact(self.root,self.reference)
        self.task_id = self.plan['tasks'][0]['id']
        self.assertIsNone(self.plan['pr'])
        claimed = self.invoke('claim',{'task':self.task_id})['result']['output']
        self.assertTrue(self.deliver(claimed)['output']['complete'])
        self.assertEqual(self.invoke('publication_list',{'kind':'ordinary'})['result']['output'],{'items':[]})
        self.writer = Ledger(self.root,self.plan['logical_run'],None,journal_mode='DELETE')
        self.addCleanup(self.writer.close)
        self.completion = self.invoke('completion')['result']['output']
        self.engine.outputs = {k:self.completion[k] for k in ('complete','ready','repository_drafting')}
        self.engine.outputs['provisional'] = self.completion['provisional']['provisional']


class PublicIssueExecution(IssuePublicCase):
    test_genuine_public_run_returns_original_current_draft_and_lookup_only = public_fixture.PublicOriginalExecution.test_genuine_public_run_returns_original_current_draft_and_lookup_only
    test_deadline_refuses_before_capture_or_start_and_unreadable_result_never_reads_a_ledger = public_fixture.PublicOriginalExecution.test_deadline_refuses_before_capture_or_start_and_unreadable_result_never_reads_a_ledger
    test_lost_ack_then_missing_lookup_and_changed_current_inputs_never_start_again = public_fixture.PublicOriginalExecution.test_lost_ack_then_missing_lookup_and_changed_current_inputs_never_start_again
    test_original_reader_configuration_is_rechecked_after_the_actual_child = public_fixture.PublicOriginalExecution.test_original_reader_configuration_is_rechecked_after_the_actual_child

    def test_public_inspect_and_admit_preserve_issue_target_without_execution(self):
        for phase in ('inspect','admit'):
            self.context['request']['inputs']['phase'] = phase
            observed = self.dispatch()
            self.assertEqual(observed['status'], 'inspected' if phase == 'inspect' else 'admitted', observed)
            self.assertEqual(observed['target_execution'],'not_requested')
            value = observed['admission']
            projection = value['projection']['inputs'] if phase == 'inspect' else value['inputs']
            self.assertEqual(projection['tasks'],['draft-issue',{'stage':'publication'}])
            self.assertEqual(projection['permissions'],{})
            if phase == 'admit':
                snapshot = value['snapshot']
                self.assertIsNone(snapshot['request']['pr'])
                self.assertEqual(snapshot['request']['repository'],self.request['repository'])
                self.assertEqual([t['adapter'] for t in snapshot['plan']['tasks']],['draft-issue'])
        self.assertEqual(self.engine.calls['start'],0)
        self.assertFalse(list(self.state.rglob('*.sqlite*')))

    def test_original_proof_cannot_cross_repository_entries(self):
        from cf_workflows import installed_drafting
        self.assertEqual(self.dispatch()['status'],'complete')
        other = {'version':1, 'kind':'repository_drafting', 'entry':'dk-commit-message',
            'repository':self.request['repository'], 'request':self.request,
            'request_digest':admission.digest(self.request)}
        self.engine.outputs['repository_drafting']['target_digest'] = admission.digest(other)
        with patch.object(installed_drafting, '_reader_process', side_effect=AssertionError('foreign entry reached reader')):
            self.refused(self.dispatch())
        self.assertEqual(self.engine.calls['start'],1)

    def test_remote_authority_and_custom_controls_refuse_before_start(self):
        original = copy.deepcopy(self.context['request']['inputs'])
        cases = []
        for key,value in [('pr','https://github.com/owner/repo/pull/7'),('authorizations',{})]:
            item=copy.deepcopy(original); item['request'][key]=value; cases.append(item)
        for change in ({'entry_inputs':{'options':{'labels':['bug']}}},
                       {'entry_inputs':{'options':{'assignees':['owner']}}},
                       {'invocation':{'permissions':{'create_issue':True}}},
                       {'invocation':{'prompts':[{'text':'custom'}]}}):
            cases.append({**copy.deepcopy(original),**change})
        for value in cases:
            self.context['request']['inputs'] = value
            with self.subTest(inputs=value): self.refused(self.dispatch())
        self.assertEqual(self.engine.calls['start'],0)
        self.assertFalse(list(self.state.rglob('*.sqlite*')))


class PublicIssueRecovery(IssuePublicCase):
    test_real_backup_restore_keeps_the_original_lookup_and_missing_evidence_holds = public_fixture.OriginalPublicRecovery.test_real_backup_restore_keeps_the_original_lookup_and_missing_evidence_holds
