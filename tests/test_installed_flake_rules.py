"""Installed flakes option, retained-input and result policies over literal records."""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission, ci_flakes, entries, installed_flakes, installed_workflow_state

ENTRY, WORKFLOW = 'dk-ci-flakes', 'workflows/flakes.yml'
PR = 'https://github.com/owner/repo/pull/7'
TARGET = {'workflow': 'unit.yml', 'job': 'go', 'test': 'TestOriginal', 'signature': 'actual signature'}
SAVED = {'kind': 'saved', 'context': {key: TARGET[key] for key in ci_flakes.CONTEXT}, 'offset': 2, 'limit': 3}


def context():
    return {'version': 1, 'skill': ENTRY, 'scope': {'version': 1, 'skill': ENTRY, 'request_id': 'original',
            'workspace': '/unit/repository', 'original_root': '/unit/install', 'original_digest': '1' * 64,
            'host_digest': '2' * 64, 'request_digest': '3' * 64}, 'request': {'inputs': {
                'configuration': None, 'request': {'pr': PR, 'instructions': 'Inspect flaky tests.'}, 'deployment': {}}}}


def prepared():
    return {'original': {'pr': {'url': PR}, 'repository': None, 'logical_run': 'original',
                         'original_instructions': 'Inspect flaky tests.'},
            'semantic_required': False, 'custom': {'skills': [], 'prompts': [], 'preferences': []},
            'effective_permissions': {}, 'options': {'tasks': {'value': ['inspect-flakes']},
                'finalizers': {'value': []}, 'reviewers': {'value': []}, 'turns': {'value': 8}}}


def outputs():
    return {'complete': True, 'result': {'status': 'complete', 'authority': 'none', 'waives': False,
            'covered': False, 'gaps': ['bounded scan fixture gap'], 'tests': []}}


def transport():
    value = object.__new__(installed_flakes.FlakesTransport)
    value.context = context()
    value.contract = installed_workflow_state.contract(ENTRY)
    value.identity = {'digest': '4' * 64, 'host_digest': '2' * 64, 'name': admission.SUITE,
                      'version': '1.0.0', 'engine_version': '0.5.0', 'skill': ENTRY, 'workflow': WORKFLOW}
    value._caller_deadline = None
    value.engine = Mock(spec=['read_workflow_result'])
    return value


class StopAtInstallation(BaseException):
    pass


class InstallationBoundary:
    def prepare_admission(self, prepared):
        raise AssertionError('ingress test reached installed preparation')

    def verify_installation(self):
        raise StopAtInstallation('valid source boundary')


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            boundary = patch(target, side_effect=AssertionError('installed flake rule attempted I/O: ' + target))
            boundary.start()
            self.addCleanup(boundary.stop)


class EntryRules(IsolatedRules):
    def test_original_options_selections_custom_inputs_and_authority_refuse_before_installation(self):
        invalid = [{'options': {'max_runs': 0}}, {'options': {'invented': True}},
            {'selection': {'kind': 'saved', 'context': None, 'offset': 0, 'limit': 101}},
            {'selection': {'kind': 'saved', 'context': None, 'offset': 0, 'limit': 2}, 'options': {'max_runs': 3}},
            {'targets': []}, {'selection': {'kind': 'scan', 'limit': 2}},
            {'invocation': {'prompts': [{'invented': True}]}}, {'invocation': {'permissions': {'rerun_ci': True}}}]
        arguments = {'request': context()['request']['inputs']['request'], 'deployment': {},
                     'repository': Path('/unit/repository'), 'transport': InstallationBoundary()}
        for supplied in invalid:
            with self.subTest(supplied=supplied):
                rejected = ci_flakes.installed_preflight(**arguments, **supplied)
                self.assertEqual(rejected['preflight'], 'rejected')
        with self.assertRaisesRegex(StopAtInstallation, 'valid source boundary'):
            ci_flakes.installed_preflight(**arguments)
        ctx = context()
        ctx['request']['inputs']['configuration'] = {'invented': True}
        port = Mock(spec=['resume'])
        port.resume.return_value = None
        with patch.object(installed_flakes, 'FlakesTransport', return_value=port), \
                self.assertRaisesRegex(admission.AdmissionError, 'not governing configuration'):
            installed_flakes.dispatch(ctx, Mock(spec=['read_workflow_result']))
        port.resume.assert_called_once_with()


class ProjectionRules(IsolatedRules):
    def test_scan_saved_and_repository_requests_keep_their_exact_original_content(self):
        for kind in ('scan-pr', 'scan-repository', 'saved'):
            record, selected = prepared(), {'options': {'lookback_days': 7, 'max_runs': 4, 'max_issues': 6},
                                            'targets': [copy.deepcopy(TARGET)]}
            staged = {'pr': PR, 'instructions': 'Inspect flaky tests.', 'logical_run': 'original'}
            expected_options = copy.deepcopy(selected['options'])
            if kind == 'scan-repository':
                record['original'].update(pr=None, repository='github.com/org/project')
                staged.pop('pr')
                staged['repository'] = 'github.com/org/project'
            elif kind == 'saved':
                selected = {'selection': copy.deepcopy(SAVED)}
                staged['flakes'] = SAVED
                expected_options = {}
            with self.subTest(kind=kind):
                projected = installed_flakes.projection(record, selected)
                reference = 'requests/' + hashlib.sha256(admission.canonical(staged)).hexdigest() + '.json'
                self.assertEqual(projected['request_document'], staged)
                self.assertEqual(projected['request_reference'], reference)
                self.assertEqual(projected['inputs'], {'request': reference, 'options': expected_options,
                    'targets': [] if kind == 'saved' else [TARGET], 'turns': 8})
                if kind != 'saved':
                    projected['inputs']['targets'][0]['test'] = 'Changed'
                    self.assertEqual(selected['targets'], [TARGET])

    def test_retained_scan_options_targets_and_turns_are_closed_and_typed(self):
        options = {key: item['value'] for key, item in entries.check_options(ENTRY, None).items()}
        valid = {'request': 'requests/' + 'a' * 64 + '.json', 'options': options, 'targets': [TARGET], 'turns': 8}
        self.assertIsNone(installed_flakes.check_inputs(valid))
        self.assertIsNone(installed_flakes.check_inputs({**valid, 'options': {}, 'targets': []}))
        for change in ({'options': {'max_runs': 4}}, {'options': {**options, 'max_runs': 1001}},
                       {'options': {}}, {'targets': 'not-an-array'}, {'turns': True}, {'turns': 0},
                       {'targets': [{'workflow': 'unit.yml', 'job': 'go', 'test': 'MissingSignature'}]}):
            with self.subTest(change=change), self.assertRaises(admission.AdmissionError):
                installed_flakes.check_inputs({**valid, **change})

    def test_prepared_report_preset_never_accepts_custom_inputs_or_write_authority(self):
        port, valid = transport(), prepared()
        self.assertIsNone(port._check_prepared(valid))
        mutations = [lambda v: v.update(semantic_required=True),
            lambda v: v['custom'].update(prompts=['custom']),
            lambda v: v['effective_permissions'].update(rerun_ci={'effective': True}),
            lambda v: v['options']['tasks'].update(value=['read-feedback']),
            lambda v: v['options']['finalizers'].update(value=['publish']),
            lambda v: v['options']['reviewers'].update(value=['review'])]
        for mutate in mutations:
            changed = copy.deepcopy(valid)
            mutate(changed)
            with self.subTest(changed=changed), self.assertRaises(admission.AdmissionError):
                port._check_prepared(changed)


class ResultRules(IsolatedRules):
    def test_outputs_cannot_invent_readiness_verification_or_waiver(self):
        port = transport()
        self.assertEqual(port._outputs({'outputs': outputs()}), outputs())
        saved = {'complete': True, 'result': {'status': 'complete', 'saved': True, 'verified': False,
                                             'authority': 'none', 'waives': False, 'observations': []}}
        self.assertEqual(port._outputs({'outputs': saved}), saved)
        invalid = [
            {'complete': True, 'result': {'status': 'incomplete', 'authority': 'none', 'waives': False}},
            {'complete': True, 'result': {'status': 'complete', 'authority': 'none', 'waives': True}},
            {'complete': True, 'result': {'status': 'complete', 'saved': True, 'verified': True,
                                         'authority': 'none', 'waives': False}},
            {**outputs(), 'ready': True}, {**outputs(), 'complete': 1},
            {'complete': True, 'result': {'status': 'complete', 'authority': 'rerun_ci', 'waives': False}}]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(admission.AdmissionError):
                port._outputs({'outputs': value})

    def test_missing_evidence_settles_as_original_blocker_without_completion(self):
        port = transport()
        scope = port.context['scope']
        projection = {'version': 1, 'run_id': 'b' * 32, 'status': 'succeeded', 'package': port.identity,
            'provenance': {'version': 1, 'request_id': scope['request_id'], 'request_digest': scope['request_digest'],
                'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
                'source_digest': scope['original_digest'], 'host_digest': scope['host_digest'],
                'skill': ENTRY, 'purpose': 'workflow'}}
        value = {'complete': False, 'result': {'status': 'incomplete', 'authority': 'none', 'waives': False,
                                              'blockers': ['exact attempt logs unavailable']}}
        port.engine.read_workflow_result.return_value = {'version': 1, 'workflow': projection,
            'plan_identity': 'c' * 64, 'terminal': True, 'succeeded': True, 'ready': True, 'outputs': value}
        accepted = port.observe({'expected_identity': 'c' * 64}, projection)
        self.assertEqual(accepted['status'], 'settled')
        self.assertFalse(accepted['complete'])
        self.assertEqual(accepted['result']['blockers'], ['exact attempt logs unavailable'])
        self.assertNotIn('ready', accepted)
        self.assertNotIn('provisional', accepted)
