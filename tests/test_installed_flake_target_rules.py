"""Finite flake target and saved-observation rules with literal read ports."""
import copy
import hashlib
import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from tests import dk_pr_fix  # noqa: F401 (exposes the unchanged installed helper package)
from prfix import flakes, preparation
from cf_workflows import admission, ci_flakes, entries

REPOSITORY = 'github.com/owner/repo'
PR = 'https://github.com/owner/repo/pull/7'
SAVED = {'kind': 'saved', 'context': None, 'offset': 0, 'limit': 20}
TARGET = {'workflow': 'unit.yml', 'job': 'Test', 'test': 'TestFlaky', 'signature': 'original signature'}


class SourceReader:
    def prepare_admission(self, prepared):
        raise AssertionError('projection must consume the supplied admitted record')

    def verify_installation(self):
        return '5' * 64


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            boundary = patch(target, side_effect=AssertionError('flake target rule attempted I/O: ' + target))
            boundary.start()
            self.addCleanup(boundary.stop)


class SelectionRules(IsolatedRules):
    def test_saved_selection_is_finite_and_takes_no_scan_knobs(self):
        self.assertEqual(ci_flakes.check_selection(None), {'kind': 'scan'})
        self.assertEqual(ci_flakes.check_selection(SAVED), SAVED)
        selected = {**SAVED, 'context': {key: TARGET[key] for key in ci_flakes.CONTEXT}}
        detached = ci_flakes.check_selection(selected)
        detached['context']['test'] = 'Changed'
        self.assertEqual(selected['context']['test'], 'TestFlaky')
        invalid = ({'kind': 'unknown'}, {**SAVED, 'limit': True}, {**SAVED, 'limit': 101},
            {**SAVED, 'offset': -1}, {**SAVED, 'context': {'test': 'x'}}, {**SAVED, 'authority': 'write'},
            {'kind': 'scan', 'offset': 1})
        for value in invalid:
            with self.subTest(selection=value), self.assertRaises(admission.AdmissionError):
                ci_flakes.check_selection(value)
        for supplied in ({'options': {'max_runs': 1}}, {'targets': [TARGET]}):
            with self.subTest(supplied=supplied):
                port = Mock(spec=[])
                rejected = ci_flakes.installed_preflight(request={'repository': REPOSITORY, 'instructions': 'Saved.'},
                    selection=SAVED, deployment={}, repository=Path('/unit/repository'), transport=port, **supplied)
                self.assertEqual(rejected['preflight'], 'rejected')
                self.assertEqual(rejected['error']['path'], 'selection')
                self.assertEqual(port.mock_calls, [])


class RequestRules(IsolatedRules):
    def test_repository_targets_are_exclusive_and_generic_preparation_stays_pr_only(self):
        repository = {'repository': REPOSITORY, 'instructions': 'Repository.'}
        pull = {'pr': PR, 'instructions': 'PR.'}
        self.assertIsNone(admission.resolve_request(repository)['pr'])
        self.assertEqual(flakes.validate_request(repository), repository)
        self.assertEqual(preparation.validate_request(pull), pull)
        with self.assertRaises(ValueError):
            preparation.validate_request(repository)
        for request in ({'repository': REPOSITORY + '/extra', 'instructions': 'Bad.'},
                        {'repository': REPOSITORY, 'pr': PR, 'instructions': 'Both.'}):
            for validate in (admission.resolve_request, flakes.validate_request):
                with self.subTest(request=request, validator=validate.__name__), \
                        self.assertRaises((ValueError, admission.AdmissionError)):
                    validate(request)
        rejected = ci_flakes.installed_preflight(request={**repository, 'authorizations': {'create_issue': {
            'request_id': 'x', 'instruction': 'Write', 'source': 'user'}}}, deployment={},
            repository=Path('/unit/repository'), transport=Mock(spec=[]))
        self.assertEqual(rejected['preflight'], 'rejected')
        self.assertEqual(rejected['error']['path'], 'request.authorizations')

    def test_foreign_effect_grants_refuse_before_evidence_or_saved_registry_reads(self):
        for field in ('maintain_other', 'authorizations'):
            request = {'repository': REPOSITORY, 'instructions': 'Saved.', 'flakes': SAVED}
            grant = {'request_id': 'x', 'instruction': 'write', 'source': 'user'}
            request[field] = grant if field == 'maintain_other' else {'create_issue': grant}
            provider = Mock(spec=[])
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'takes no authorization'):
                flakes.collect_operation(Path('/unit/repository'), provider, request, {'options': {}, 'targets': []})
            self.assertEqual(provider.mock_calls, [])


class PreflightProjectionRules(IsolatedRules):
    def test_library_preflight_preserves_repository_pr_and_saved_content_without_staging(self):
        for kind in ('repository', 'pr', 'saved'):
            request = {'pr': PR, 'instructions': 'Scan exact repository.'} if kind == 'pr' else {
                'repository': REPOSITORY, 'instructions': 'Scan exact repository.'}
            selected = copy.deepcopy(SAVED) if kind == 'saved' else None
            admitted = {'preflight': 'admitted', 'snapshot': {'request': admission.resolve_request(request),
                'options': {'turns': {'value': 8}}}, 'entry': {'options': entries.check_options(ci_flakes.NAME, {'max_runs': 7})}}
            # The prior structural admission is a read port. Keep the real
            # projection, state path selection and content hashing below it.
            with patch.object(entries, 'preflight', return_value=admitted) as structural, \
                 patch.object(Path, 'resolve', lambda path, **kwargs: path), \
                 patch.object(Path, 'is_dir', lambda path: path == Path('/unit/repository')), \
                 patch.object(Path, 'is_symlink', return_value=False), patch.object(Path, 'exists', return_value=False), \
                 patch.object(os.path, 'lexists', return_value=False):
                call_options = {} if kind == 'saved' else {'options': {'max_runs': 7}}
                result = ci_flakes.installed_preflight(request=request, selection=selected, deployment={},
                    repository=Path('/unit/repository'), transport=SourceReader(),
                    home=Path('/unit/home'), install=Path('/unit/install'), **call_options)
            staged = {**request, 'logical_run': admitted['snapshot']['request']['logical_run']}
            if kind == 'saved':
                staged['flakes'] = SAVED
            with self.subTest(kind=kind):
                self.assertEqual(result['preflight'], 'admitted')
                self.assertEqual(result['state']['request_document'], staged)
                reference = 'requests/' + hashlib.sha256(admission.canonical(staged)).hexdigest() + '.json'
                self.assertEqual(result['inputs']['request'], reference)
                self.assertEqual(result['inputs']['targets'], [])
                self.assertEqual(result['inputs']['options'], {} if kind == 'saved' else {
                    key: item['value'] for key, item in admitted['entry']['options'].items()})
                self.assertNotIn('authorizations', staged)
                structural.assert_called_once()


class SessionRules(IsolatedRules):
    def test_quiet_and_saved_evidence_forbid_report_sessions(self):
        saved = {'status': 'complete', 'saved': True, 'verified': False, 'authority': 'none', 'waives': False,
                 'repository': REPOSITORY, 'items': [], 'total': 0, 'next_offset': None}
        quiet = {'kind': 'flakes_evidence', 'base': {'repository': REPOSITORY, 'authority': 'none', 'waives': False},
                 'found': {'tests': [], 'limits_reached': [], 'gaps': [], 'declared_unobserved': [],
                           'since': '2026-12-01', 'runs': 0, 'issues': 0, 'digest': 'a' * 64}}
        for record in (quiet, {'kind': 'flakes_saved', 'result': saved}):
            collected = {'session': False, 'evidence': 'artifact:original', 'result': None}
            inputs = {'collected': collected, 'session': {'status': 'skipped', 'agent': None, 'output': None}}
            with patch.object(flakes, 'read_artifact', return_value=record) as reader:
                accepted = flakes.check_operation(Path('/unit/repository'), inputs)
                self.assertEqual(accepted['status'], 'complete')
                self.assertEqual(accepted['authority'], 'none')
                self.assertFalse(accepted['waives'])
                if record['kind'] == 'flakes_saved':
                    self.assertIs(accepted['verified'], False)
                else:
                    self.assertTrue(accepted['covered'])
                    self.assertEqual(accepted['tests'], [])
                inputs['session'] = {'status': 'succeeded', 'agent': 'forbidden', 'output': {}}
                with self.subTest(kind=record['kind']), self.assertRaisesRegex(ValueError, 'no session runs'):
                    flakes.check_operation(Path('/unit/repository'), inputs)
                self.assertEqual(reader.call_count, 2)
