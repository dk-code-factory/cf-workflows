"""Genuine public admission/capture; SCRIPTED pure engine ports never execute."""
import copy
import json
import subprocess
from pathlib import Path
from unittest.mock import patch

from test_installed_main_adapter import MainCase, MainEngine
from cf_workflows import admission, dk_pr_fix, drafting, installed_dispatch, installed_plans, package
from cf_workflows import installed_drafting, installed_repository_issue as public
from test_repository_issue_subject import GRANT


class IssueEngine(MainEngine):
    def package_identity(self, *, root):
        value = super().package_identity(root=root)
        raw = (Path(root) / 'plugin.yaml').read_bytes()
        descriptor = json.loads(raw) if raw.startswith(b'{') else package.parse_descriptor(raw)
        selected = next(row for row in descriptor['skills'] if row['name'] == 'dk-issue')
        return {**value, 'skill': 'dk-issue', 'workflow': selected['workflow']}

    def inspect_workflow_pure_v1(self, *, workflow):
        value = super().inspect_workflow_pure_v1(workflow=workflow)
        for row in value['boundaries']:
            row['coordinate'] = row['coordinate'].replace('workflows/main.yml/', 'workflows/issue.yml/', 1)
        value['identity'] = admission.digest({key: item for key, item in value.items() if key != 'identity'})
        return value

    def inspect_plan_pure_v1(self, *, session):
        return self.inspect_workflow_pure_v1(workflow={'intent': session['intent']})

    def start_workflow(self, **arguments):
        raise AssertionError('public source control cannot start an engine workflow')

    def native_session(self, **arguments):
        raise AssertionError('public source control cannot start native execution')


class InstalledRepositoryIssuePublic(MainCase):
    def setUp(self):
        super().setUp()
        subprocess.run(['git', '-C', str(self.repo), 'add', '.'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(self.repo), '-c', 'user.name=Fixture', '-c',
                        'user.email=fixture@example.test', 'commit', '-qm', 'Retain issue inputs'],
                       check=True, capture_output=True)
        self.engine = IssueEngine(self)
        identity = self.engine.package_identity(root=self.install)
        self.request = {'repository': 'github.com/owner/repo', 'instructions': 'Draft the evidenced issue.',
                        'logical_run': 'public_issue_capture', 'authorizations': {'create_issue': copy.deepcopy(GRANT)}}
        self.context['skill'] = self.context['scope']['skill'] = 'dk-issue'
        self.context['scope'].update(original_digest=identity['digest'], host_digest=identity['host_digest'])
        self.context['request']['inputs'].update(request=self.request, phase='admit',
            invocation={'permissions': {'create_issue': True}},
            entry_inputs={'options': {'labels': ['bug']}, 'metadata': {'assignees': ['alice']}})

    def test_actual_public_capture_and_inspection_keep_grants_metadata_and_original_graph(self):
        values = self.context['request']['inputs']
        port = installed_plans.ProspectiveTransport(self.context, self.engine,
            roots={'repository': self.repo, dk_pr_fix.INSTALL_ROOT: self.install}, install=self.install,
            inspect_only=True, retained_root=self.retained / 'inspect')
        inspected = drafting.installed('dk-issue', request=self.request, configuration=None,
            deployment=self.deployment, repository=self.repo, transport=port, install=self.install,
            invocation=values['invocation'], options=values['entry_inputs']['options'],
            metadata=values['entry_inputs']['metadata'])
        self.assertEqual(inspected['preflight'], 'inspected', inspected)
        result = installed_dispatch.dispatch(self.context, self.engine)
        self.assertEqual(result['status'], 'admitted', result)
        prepared = result['admission']
        self.assertEqual(prepared['inputs'], inspected['projection']['inputs'])
        self.assertEqual(prepared['state']['request_document']['authorizations'], self.request['authorizations'])
        self.assertEqual(prepared['inputs']['permissions'], {'create_issue': True, 'edit_issue': False})
        self.assertEqual(prepared['inputs']['settings']['drafting']['dk-issue'],
                         {'labels': ['bug'], 'metadata': {'assignees': ['alice']}})
        self.assertEqual(prepared['inputs']['tasks'], ['draft-issue', {'stage': 'publication'}])
        self.assertEqual(prepared['installation']['entry'], 'workflows/issue.yml')
        self.assertEqual(result['target_execution'], 'not_requested')
        self.assertEqual(self.engine.calls['start'], 0)

    def test_empty_readonly_inputs_preserve_original_family_without_new_authority(self):
        values = self.context['request']['inputs']
        values['request'].pop('authorizations')
        values.pop('invocation')
        values['entry_inputs'] = {}
        result = installed_dispatch.dispatch(self.context, self.engine)
        self.assertEqual(result['status'], 'admitted', result)
        prepared = result['admission']
        self.assertEqual(prepared['inputs']['permissions'], {})
        self.assertNotIn('authorizations', prepared['state']['request_document'])
        self.assertEqual(prepared['inputs']['tasks'], ['draft-issue', {'stage': 'publication'}])
        self.assertEqual(self.engine.calls['start'], 0)

    def test_disabled_grant_foreign_fields_and_changed_enclosing_request_refuse(self):
        original = copy.deepcopy(self.context)
        for change in ('disabled', 'foreign-field', 'foreign-action'):
            self.context = copy.deepcopy(original)
            values = self.context['request']['inputs']
            if change == 'disabled':
                values['invocation']['permissions']['create_issue'] = False
            elif change == 'foreign-field':
                values['entry_inputs']['milestone'] = 'unsupported'
            else:
                values['request']['authorizations'] = {'edit_pr': copy.deepcopy(GRANT)}
            before = self.engine.calls['pure']
            with self.subTest(change=change):
                result = installed_dispatch.dispatch(self.context, self.engine)
                self.assertIn(result['status'], ('blocked', 'rejected'), result)
                self.assertEqual(self.engine.calls['pure'], before)

    def test_output_routing_keeps_old_proof_reader_and_requires_closed_new_completion(self):
        transport = object.__new__(public.Transport)
        old = {'complete': True, 'ready': False, 'provisional': False,
               'repository_drafting': {'kind': 'repository-drafting-public-proof-v1'}}
        with patch.object(installed_drafting, 'current_draft', return_value={'old': True}) as reader:
            self.assertEqual(transport._outputs({'outputs': old}), {'old': True})
            reader.assert_called_once_with(transport, old['repository_drafting'])
        new = copy.deepcopy(old)
        new['repository_drafting']['kind'] = 'repository-issue-public-proof-v1'
        with patch.object(public, 'current_issue', return_value={'new': True}) as reader:
            self.assertEqual(transport._outputs({'outputs': new}), {'new': True})
            for field in ('complete', 'ready', 'provisional'):
                injured = copy.deepcopy(new)
                injured[field] = not injured[field]
                with self.subTest(field=field), self.assertRaises(admission.AdmissionError):
                    transport._outputs({'outputs': injured})
            self.assertEqual(reader.call_count, 1)
