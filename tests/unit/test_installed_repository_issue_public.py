"""Genuine public capture/reservation; engine and reader delivery are SCRIPTED."""
import copy
import json
import time
import subprocess
from pathlib import Path
from unittest.mock import patch

from test_installed_main_adapter import MainCase, MainEngine
from cf_workflows import admission, derived_package, dk_pr_fix, drafting, installed_dispatch, installed_plans, installed_recovery, package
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

    def test_disabled_grant_and_foreign_fields_or_actions_refuse(self):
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

    def test_direct_arguments_bind_original_request_grants_metadata_and_configuration(self):
        values = self.context['request']['inputs']
        port = public.Transport(self.context, self.engine,
            roots={'repository': self.repo, dk_pr_fix.INSTALL_ROOT: self.install}, install=self.install)
        arguments = {'request': self.request, 'configuration': None, 'deployment': self.deployment,
            'repository': self.repo, 'transport': port, 'install': self.install,
            'invocation': values['invocation'], 'options': values['entry_inputs']['options'],
            'metadata': values['entry_inputs']['metadata']}
        stop = BaseException('valid arguments reached original preflight')
        with patch.object(dk_pr_fix, 'verify_preflight_installation', side_effect=stop) as preflight:
            with self.assertRaises(BaseException) as reached:
                public.installed(**arguments)
            self.assertIs(reached.exception, stop)
            preflight.reset_mock()
            changes = [{'request': {**self.request, 'instructions': 'Different original request.'}},
                {'request': {**self.request, 'authorizations': {}}},
                {'configuration': {}}, {'deployment': {**self.deployment, 'extra': True}},
                {'invocation': {'permissions': {'create_issue': False}}},
                {'options': {'labels': ['different']}}, {'metadata': {'assignees': ['other']}},
                {'issue': 9}]
            for change in changes:
                with self.subTest(change=change):
                    refused = public.installed(**{**arguments, **change})
                    self.assertEqual(refused['preflight'], 'rejected', refused)
                    self.assertEqual(refused['error']['path'], 'enclosing_request')
            preflight.assert_not_called()
            require = admission.require
            def bypass_capture(condition, path, message):
                return require(True if path == 'enclosing_request' else condition, path, message)
            with patch.object(admission, 'require', side_effect=bypass_capture):
                with self.assertRaises(BaseException) as bypassed:
                    public.installed(**{**arguments, **changes[0]})
                self.assertIs(bypassed.exception, stop)

    def test_provider_capture_runs_reserves_and_reads_retained_completion_without_restart(self):
        class Engine(IssueEngine):
            inspect_workflow = MainEngine.inspect_workflow
            start_workflow = MainEngine.start_workflow
            def projection(self, workflow):
                value = MainEngine.projection(self, workflow)
                value['provenance']['skill'] = 'dk-issue'
                return value
        self.engine = Engine(self)
        self.retained = self.state / 'cf-workflows/installed-sessions' / installed_recovery.request_key(self.context['scope'])
        self.context.update(package_digest=self.context['scope']['original_digest'],
                            host_digest=self.context['scope']['host_digest'])
        self.context['request']['inputs']['phase'] = 'run'
        self.context['caller_deadline'] = {'version': 1, 'clock': 'linux-clock-monotonic-v1',
            'end_ns': time.clock_gettime_ns(time.CLOCK_MONOTONIC) + 30_000_000_000,
            'scope': copy.deepcopy(self.context['scope'])}
        target = public.inputs.staged_request(self.request)
        proof = {'version': 1, 'kind': 'repository-issue-public-proof-v1',
            'plan': 'artifacts/' + 'a' * 64 + '.json', 'completion_operation': 'b' * 64,
            'plan_fingerprint': 'c' * 64, 'logical_run': self.request['logical_run'],
            'target_digest': admission.digest({'version': 1, 'kind': 'repository_issue',
                'entry': 'dk-issue', 'repository': target['repository'], 'request': target,
                'request_digest': admission.digest(target)}), 'input_digest': 'e' * 64,
            'reports': ['artifacts/' + 'f' * 64 + '.json'], 'publications': []}
        wire = {'complete': True, 'ready': False, 'clean_review': False, 'provisional': False,
            'local_draft': {'title': 'SCRIPTED reader result'}, 'repository': target['repository'],
            'logical_run': proof['logical_run'], 'plan': proof['plan'], 'reports': proof['reports'],
            'proof': proof, 'publications': [], 'remote_observation': 'retained-original-completion'}
        self.engine.outputs = {'complete': True, 'ready': False, 'provisional': False,
                               'repository_drafting': proof}
        seen = []
        def reader(argv, payload, **options):
            workflow = self.engine.started[0]
            self.assertEqual(argv[-1], str(Path(workflow['intent']['derived_root']) /
                                          'workflows/helpers/repository_issue_read.py'))
            self.assertEqual(admission.load_json(payload), {'version': 1,
                'kind': 'repository-issue-reader-v1', 'request': workflow['intent']['inputs']['request'],
                'proof': proof})
            self.assertEqual(options['end_ns'], self.context['caller_deadline']['end_ns'])
            seen.append(True)
            return admission.canonical({'version': 1, 'kind': 'repository-issue-reader-v1',
                                        'result': wire, 'landlock_abi': 3})
        # Only the child delivery is SCRIPTED; current_issue and reservation,
        # package/config/request/proof/receipt checks execute unchanged.
        with patch.object(public, '_reader_process', side_effect=reader):
            first = self.dispatch()
            self.assertEqual(first['status'], 'complete', first)
            self.assertEqual(first['local_draft'], wire['local_draft'])
            saved_path = self.saved_path()
            original = saved_path.read_bytes()
            saved = derived_package.read(saved_path)
            self.assertTrue(saved['attempted'])
            projected = saved['workflow']['intent']['inputs']
            self.assertEqual(projected['permissions'], {'create_issue': True, 'edit_issue': False})
            self.assertEqual(projected['settings']['drafting']['dk-issue'],
                {'labels': ['bug'], 'metadata': {'assignees': ['alice']}})
            self.assertEqual(self.dispatch(), first)
            self.assertEqual(self.engine.calls['start'], 1)
            self.assertEqual(len(seen), 2)
            captured = copy.deepcopy(self.context)
            for field, value in [('request', {**self.request, 'authorizations': {}}),
                                 ('entry_inputs', {'metadata': {'assignees': ['other']}})]:
                self.context = copy.deepcopy(captured)
                self.context['request']['inputs'][field] = value
                with self.subTest(field=field):
                    self.refused(self.dispatch())
            self.context = captured
            for injury in ('permission', 'metadata', 'request'):
                changed = copy.deepcopy(saved)
                inputs = changed['workflow']['intent']['inputs']
                if injury == 'permission': inputs['permissions']['edit_pr'] = True
                elif injury == 'metadata': inputs['settings']['drafting']['dk-issue']['metadata']['milestone'] = 7
                else: inputs['request'] = 'requests/' + '0' * 64 + '.json'
                derived_package.write(saved_path, changed)
                try:
                    with self.subTest(injury=injury): self.refused(self.dispatch())
                finally: saved_path.write_bytes(original)
            self.assertEqual(self.engine.calls['start'], 1)
            self.assertEqual(len(seen), 2)
            self.assertEqual(self.dispatch(), first)
            self.assertEqual(len(seen), 3)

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
