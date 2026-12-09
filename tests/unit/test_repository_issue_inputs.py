"""Genuine admission/projection with SCRIPTED capability ports; no dispatch or provider."""
import copy
import unittest

import test_drafting as original
from cf_workflows import admission, drafting, repository_issue_inputs as issue


class RepositoryIssueInputs(unittest.TestCase):
    def setUp(self):
        original.Fixture.setUp(self)

    def write(self, *args):
        return original.Fixture.write(self, *args)

    def admitted(self, *, grant=False, configured=None):
        configuration = original.Fixture.configuration(self, *(['create_issue'] if grant else []))
        configuration['scopes'][0]['options']['settings'] = {'drafting': {'dk-issue': configured or {}}}
        request = {'repository': original.REPOSITORY, 'instructions': 'Draft only the evidenced issue.',
                   'logical_run': 'issue-inputs'}
        if grant:
            request['authorizations'] = {'create_issue': copy.deepcopy(original.GRANTS['create_issue'])}
        result = drafting.preflight('dk-issue', request=request, configuration=configuration,
            deployment=self.deployment, repository=self.repo, transport=original.Fixture.transport(self))
        self.assertEqual(result['preflight'], 'admitted', result.get('error'))
        return result['snapshot']

    def test_genuine_grant_and_configured_permission_survive_exact_projection(self):
        snapshot = self.admitted(grant=True, configured={'labels': ['bug']})
        projected = issue.projection(snapshot, {'metadata': {'assignees': ['alice']}})
        self.assertEqual(projected['request_document']['authorizations'], snapshot['request']['authorizations'])
        self.assertEqual(projected['inputs']['permissions'], {'create_issue': True, 'edit_issue': False})
        self.assertEqual(projected['inputs']['settings']['drafting']['dk-issue'],
                         {'labels': ['bug'], 'metadata': {'assignees': ['alice']}})
        self.assertEqual(projected['inputs']['tasks'], ['draft-issue', {'stage': 'publication'}])
        self.assertEqual(projected['request_reference'], 'requests/' + admission.digest(projected['request_document']) + '.json')
        self.assertNotIn('pr', projected['request_document'])
        self.assertEqual(self.fake.calls['native_session'], 0)
        self.assertEqual(self.github.calls, [])

    def test_empty_readonly_request_keeps_original_family_and_exact_projection(self):
        snapshot = self.admitted()
        self.assertFalse(issue.applicable(snapshot, {}))
        old = drafting._repository_projection(snapshot, name='dk-issue')
        self.assertNotIn('authorizations', old['request_document'])
        self.assertEqual(old['inputs']['permissions'], {})
        self.assertEqual(self.fake.calls['native_session'], 0)

    def test_requested_empty_names_override_configuration_without_erasing_its_provenance(self):
        snapshot = self.admitted(configured={'labels': ['bug'], 'assignees': ['alice']})
        original_snapshot = copy.deepcopy(snapshot)
        supplied = {'options': {'labels': []}, 'metadata': {'assignees': []}}
        self.assertTrue(issue.applicable(snapshot, supplied))
        projected = issue.projection(snapshot, supplied)
        self.assertEqual(projected['inputs']['settings']['drafting']['dk-issue'],
                         {'labels': [], 'assignees': ['alice'], 'metadata': {'assignees': []}})
        self.assertEqual(snapshot, original_snapshot)
        self.assertEqual(supplied['metadata'], {'assignees': []})

    def test_update_is_an_actual_issue_number_and_never_a_fabricated_pr(self):
        snapshot = self.admitted()
        projected = issue.projection(snapshot, {'issue': 7, 'metadata': {'labels': []}})
        self.assertEqual(projected['inputs']['settings']['drafting']['dk-issue']['issue'], 7)
        self.assertEqual(projected['request_document']['repository'], original.REPOSITORY)
        self.assertNotIn('pr', projected['request_document'])
        self.assertEqual(projected['request_document']['authorizations'], {})
        for number in (True, 0, -1, '7'):
            with self.subTest(number=number), self.assertRaises(admission.AdmissionError):
                issue.projection(snapshot, {'issue': number})

    def test_foreign_action_and_disabled_explicit_grant_cannot_be_projected(self):
        snapshot = self.admitted(grant=True)
        for action in ('create_issue', 'push'):
            injured = copy.deepcopy(snapshot)
            injured['request']['authorizations'] = {action: original.GRANTS['create_issue']}
            injured['permissions'][action]['effective'] = False
            with self.subTest(action=action), self.assertRaises(admission.AdmissionError):
                issue.projection(injured, {})

    def test_unrequested_metadata_options_and_target_forms_stay_closed(self):
        snapshot = self.admitted()
        for supplied in ({'metadata': {'milestone': '1'}}, {'metadata': {'labels': ['bug', 'bug']}},
                         {'options': {'foreign': True}}, {'profile': 'caller-runtime'}):
            with self.subTest(supplied=supplied), self.assertRaises(admission.AdmissionError):
                issue.projection(snapshot, supplied)
        with self.assertRaises(admission.AdmissionError):
            issue.request({'repository': original.REPOSITORY, 'instructions': 'Draft.', 'pr': original.PR})

    def test_fixed_preset_custom_and_sibling_settings_checks_are_preserved(self):
        snapshot = self.admitted()
        changed = copy.deepcopy(snapshot)
        changed['plan']['tasks'][0]['writes'] = True
        with self.assertRaises(admission.AdmissionError):
            issue.constraints(changed)
        for saved_settings in ({'scalar': True, 'count': 2, 'drafting': False},
                               {'drafting': {'dk-issue': {'labels': ['bug'], 'assignees': ['alice']}}}):
            configuration = original.Fixture.configuration(self)
            configuration['scopes'][0]['options']['settings'] = saved_settings
            admission.check_configuration(configuration)
            admission.check_scope_body(configuration['scopes'][0], 'scope', {})
        for saved_settings in ({'other': {'labels': []}}, {'drafting': {'dk-pr-description': {}}},
                               {'drafting': {'dk-issue': {'metadata': {'labels': []}}}},
                               {'drafting': {'dk-issue': None}}):
            configuration = original.Fixture.configuration(self)
            configuration['scopes'][0]['options']['settings'] = saved_settings
            with self.subTest(settings=saved_settings), self.assertRaises(admission.AdmissionError):
                admission.check_scope_body(configuration['scopes'][0], 'scope', {})
        changed = copy.deepcopy(snapshot)
        changed['options']['settings']['value']['drafting']['dk-pr-description'] = {}
        with self.assertRaises(admission.AdmissionError):
            issue.constraints(changed)

    def test_projected_request_metadata_and_permission_data_are_detached(self):
        snapshot = self.admitted(grant=True)
        supplied = {'metadata': {'labels': ['bug']}}
        projected = issue.projection(snapshot, supplied)
        projected['request_document']['authorizations']['create_issue']['instruction'] = 'Changed'
        projected['inputs']['settings']['drafting']['dk-issue']['metadata']['labels'].clear()
        self.assertEqual(snapshot['request']['authorizations']['create_issue'], original.GRANTS['create_issue'])
        self.assertEqual(supplied['metadata']['labels'], ['bug'])
