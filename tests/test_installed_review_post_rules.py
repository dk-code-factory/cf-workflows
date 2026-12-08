"""Installed review-post selection, preset, option and output rules in memory."""
import copy
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission, dk_pr_publish, installed_review_post, installed_workflow_state
from tests.test_installed_review_rules import prepared as review_record

ENTRY = 'dk-pr-review-post'
PR = 'https://github.com/owner/repo/pull/7'
GRANT = {'request_id': 'original-findings', 'instruction': 'Post verified findings.', 'source': 'chat:1'}


def prepared():
    value = review_record('dk-pr-review')
    value['original']['authorizations'] = {'post_findings': copy.deepcopy(GRANT)}
    value['effective_permissions']['post_findings']['effective'] = True
    value['custom'] = {'skills': [], 'prompts': [], 'preferences': []}
    return value


def transport():
    value = object.__new__(installed_review_post.ReviewPostTransport)
    value.context = {'request': {'inputs': {}}}
    value.contract = installed_workflow_state.contract(ENTRY)
    return value


def outputs(**changes):
    return {'complete': True, 'clean_review': False, 'ready': False, 'provisional': False, **changes}


class StopBeforeAdmission(BaseException):
    pass


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            boundary = patch(target, side_effect=AssertionError('installed review-post rule attempted I/O: ' + target))
            boundary.start()
            self.addCleanup(boundary.stop)


class EntryRules(IsolatedRules):
    def test_missing_foreign_custom_preset_and_option_inputs_refuse_before_admission(self):
        arguments = {'request': {'pr': PR, 'instructions': 'Post verified findings.',
                                 'authorizations': {'post_findings': GRANT}},
                     'configuration': None, 'deployment': {}, 'repository': Path('/unit/repository'),
                     'transport': Mock(spec=[])}
        invalid = ({'request': {**arguments['request'], 'authorizations': {}}},
            {'request': {**arguments['request'], 'authorizations': {'merge': {
                'request_id': 'foreign', 'instruction': 'Merge it.', 'source': 'chat:2'}}}},
            {'invocation': {'options': {'tasks': ['fix']}}}, {'options': {'nonblocking_event': 'APPROVE'}})
        with patch.object(dk_pr_publish.dk_pr_review, 'preflight', side_effect=StopBeforeAdmission('valid admission boundary')) as source:
            for supplied in invalid:
                with self.subTest(supplied=supplied):
                    rejected = dk_pr_publish.preflight(ENTRY, **{**arguments, **supplied})
                    self.assertEqual(rejected['preflight'], 'rejected')
            source.assert_not_called()
            with self.assertRaisesRegex(StopBeforeAdmission, 'valid admission boundary'):
                dk_pr_publish.preflight(ENTRY, **arguments)


class PresetRules(IsolatedRules):
    def test_prepared_review_post_requires_original_grant_and_no_custom_or_write_tasks(self):
        port, valid = transport(), prepared()
        self.assertIsNone(port._check_prepared(valid))
        mutations = [lambda v: v['original'].update(authorizations={}),
            lambda v: v['original'].update(authorizations={'merge': GRANT}),
            lambda v: v.update(semantic_required=True), lambda v: v['custom'].update(skills=['custom']),
            lambda v: v['custom'].update(prompts=['custom']), lambda v: v['custom'].update(preferences=['custom']),
            lambda v: v['tasks'][0].update(writes=True)]
        for mutate in mutations:
            changed = copy.deepcopy(valid)
            mutate(changed)
            with self.subTest(record=changed), self.assertRaises(admission.AdmissionError):
                port._check_prepared(changed)

    def test_restored_authority_preset_and_settings_keep_their_original_shape(self):
        valid = transport()._prepared_projection(prepared())['inputs']
        self.assertIsNone(installed_review_post.check_inputs(valid))
        approved = copy.deepcopy(valid)
        approved['permissions']['approve_pr'] = True
        self.assertIsNone(installed_review_post.check_inputs(approved))
        mutations = [lambda v: v['permissions'].update(merge=True), lambda v: v.update(reviewers=['review']),
            lambda v: v['settings'].update(include_summary=1), lambda v: v['settings'].update(request_changes='true'),
            lambda v: v['settings'].update(foreign=True), lambda v: v['permissions'].update(approve_fork_ci=True),
            lambda v: v['adapters'].pop('read-feedback'), lambda v: v['finalizers'].append('fix')]
        for mutate in mutations:
            changed = copy.deepcopy(valid)
            mutate(changed)
            with self.subTest(inputs=changed), self.assertRaises(admission.AdmissionError):
                installed_review_post.check_inputs(changed)

    def test_explicit_summary_and_blocking_event_update_only_their_own_settings(self):
        record = prepared()
        record['options']['settings']['value'] = {'include_summary': False, 'request_changes': True}
        for options, expected in (({}, {'include_summary': False, 'request_changes': True}),
                ({'include_summary': True}, {'include_summary': True, 'request_changes': True}),
                ({'blocking_event': 'COMMENT'}, {'include_summary': False, 'request_changes': False}),
                ({'include_summary': True, 'blocking_event': 'COMMENT'},
                 {'include_summary': True, 'request_changes': False})):
            port = transport()
            port.context['request']['inputs']['entry_inputs'] = {'options': options}
            with self.subTest(options=options):
                projected = port._prepared_projection(record)['inputs']
                self.assertEqual(projected['settings'], expected)
                self.assertEqual(projected['tasks'], ['read-feedback', {'stage': 'reviews'}])
                self.assertEqual(projected['reviewers'], [['review', 'simplify']])
                self.assertEqual({key for key, value in projected['permissions'].items() if value}, {'post_findings'})
        self.assertEqual(record['options']['settings']['value'], {'include_summary': False, 'request_changes': True})


class ResultRules(IsolatedRules):
    def test_declared_result_booleans_do_not_invent_completion_or_clean_review(self):
        port = transport()
        for value in (outputs(), outputs(clean_review=True, ready=True), outputs(complete=False),
                      outputs(complete=False, provisional=True)):
            self.assertEqual(port._outputs({'outputs': value}), value)
        for value in (outputs(complete=1), outputs(complete=False, clean_review=True),
                      outputs(complete=False, ready=True), outputs(provisional=True),
                      {**outputs(), 'publication': 'unverified'},
                      {key: value for key, value in outputs().items() if key != 'ready'}):
            with self.subTest(outputs=value), self.assertRaises(admission.AdmissionError):
                port._outputs({'outputs': value})
