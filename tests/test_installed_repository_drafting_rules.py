"""Installed repository argument and coordinate rules without package admission fixtures."""
import copy
from pathlib import Path
import unittest
from unittest.mock import patch

from cf_workflows import drafting, installed_workflows

ENTRY = 'dk-commit-message'


class InstalledRepositoryDraftingRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('installed argument rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        guard = patch.object(Path, 'resolve', autospec=True, side_effect=lambda path, strict=False: path)
        guard.start()
        self.addCleanup(guard.stop)
        self.request = {'repository': 'github.com/owner/repo',
            'instructions': '  Describe only these local changes.\n', 'logical_run': 'public_repo_admission'}
        self.deployment = {'execution': {'mode': 'local', 'image': 'unit'}, 'agents': {}}
        self.options = {'subject_target_length': 64, 'body_wrap_length': 68}
        self.port = self.transport()
        self.stop = BaseException('valid original arguments reached preflight dependency')
        guard = patch.object(drafting, 'preflight', side_effect=self.stop)
        self.preflight = guard.start()
        self.addCleanup(guard.stop)

    def transport(self):
        port = object.__new__(installed_workflows.RepositoryDraftingTransport)
        port.context = {'skill': ENTRY, 'request': {'inputs': {'request': copy.deepcopy(self.request),
            'configuration': None, 'deployment': copy.deepcopy(self.deployment),
            'entry_inputs': {'options': copy.deepcopy(self.options)}}},
            'scope': {'workspace': '/unit/workspace', 'original_root': '/unit/install'}}
        port.roots = {'repository': Path('/unit/workspace'), 'cf-workflows': Path('/unit/install')}
        port.install = Path('/unit/install')
        return port

    def installed(self, *, port=None, **changes):
        arguments = {'request': self.request, 'configuration': None, 'deployment': self.deployment,
            'options': self.options, 'repository': Path('/unit/workspace'), 'install': Path('/unit/install'),
            'transport': self.port if port is None else port}
        return drafting.installed(ENTRY, **{**arguments, **changes})

    def admitted_arguments(self):
        with self.assertRaises(BaseException) as reached:
            self.installed()
        self.assertIs(reached.exception, self.stop)
        self.preflight.assert_called_once_with(ENTRY, request=self.request, configuration=None,
            deployment=self.deployment, repository=Path('/unit/workspace'), transport=self.port,
            options=self.options, roots=None, install=Path('/unit/install'), ledger=None)

    def test_direct_transport_coordinates_refuse_before_original_capture(self):
        for coordinate in ('repository_argument', 'install_argument', 'both_arguments',
                           'transport_repository_root', 'transport_install_root', 'transport_install'):
            port = self.transport()
            changes = {}
            if coordinate in ('repository_argument', 'both_arguments'):
                changes['repository'] = Path('/unit/foreign-checkout')
            if coordinate in ('install_argument', 'both_arguments'):
                changes['install'] = Path('/unit/foreign-installation')
            if coordinate == 'transport_repository_root': port.roots['repository'] = Path('/unit/foreign-checkout')
            elif coordinate == 'transport_install_root': port.roots['cf-workflows'] = Path('/unit/foreign-installation')
            elif coordinate == 'transport_install': port.install = Path('/unit/foreign-installation')
            with self.subTest(coordinate=coordinate):
                result = self.installed(port=port, **changes)
                self.assertEqual(result['preflight'], 'rejected')
                self.assertEqual(result['error']['path'], 'enclosing_roots')
        self.preflight.assert_not_called()
        self.admitted_arguments()

    def test_direct_arguments_are_bound_to_exact_original_request_and_entry(self):
        cases = [{'request': {**self.request, 'instructions': 'Different exact original ask.'}},
                 {'configuration': {}}, {'deployment': {**self.deployment, 'extra': True}},
                 {'invocation': {'permissions': {}}}, {'options': {'subject_target_length': 65}}]
        for changes in cases:
            with self.subTest(changes=changes):
                result = self.installed(**changes)
                self.assertEqual(result['preflight'], 'rejected')
                self.assertEqual(result['error']['path'], 'enclosing_request')
        foreign = self.transport()
        foreign.context['skill'] = 'dk-issue'
        result = self.installed(port=foreign)
        self.assertEqual(result['error']['path'], 'target.procedure')
        self.preflight.assert_not_called()
        self.admitted_arguments()

    def test_repository_request_and_option_invocation_permutations_reject_before_admission(self):
        for key, value in [('pr', 'https://github.com/owner/repo/pull/7'), ('authorizations', {}),
                           ('continuations', []), ('assignment_contract', 'legacy')]:
            with self.subTest(key=key):
                result = self.installed(request={**self.request, key: value})
                self.assertEqual(result['preflight'], 'rejected')
                self.assertEqual(result['error']['path'], 'request')
        for changes, path in [({'options': {'subject_target_length': True}}, 'options.subject_target_length'),
                              ({'invocation': {'prompts': []}}, 'invocation')]:
            result = self.installed(**changes)
            self.assertEqual(result['preflight'], 'rejected')
            self.assertEqual(result['error']['path'], path)
        self.preflight.assert_not_called()
        self.admitted_arguments()
