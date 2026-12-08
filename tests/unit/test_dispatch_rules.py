"""Installed ingress and snapshot rules over literal envelopes and explicit read ports."""
import copy
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from cf_workflows import admission, installed_configuration, installed_dispatch, writes
from cf_workflows.validator_binding import BindingError


def context():
    return {'version': 1, 'skill': 'dk-config', 'scope': {
                'version': 1, 'skill': 'dk-config', 'request_id': 'request-1',
                'original_root': '/virtual/installation', 'workspace': '/virtual/workspace',
                'original_digest': '1' * 64, 'host_digest': '2' * 64, 'request_digest': '3' * 64},
            'request': {'inputs': {'mode': 'explain', 'prompt': 'Explain.',
                                   'input': {'schema_version': 1, 'request': {'instructions': 'Explain.',
                                              'repository': 'github.com/owner/repo'},
                                             'deployment': {
                                                 'controller': {'run-timeout': '2h'},
                                                 'execution': {'mode': 'container', 'image':
                                                     'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
                                                 'agents': {'native': {'provider': admission.CLAUDE_PROVIDER,
                                                                       'sandbox': 'read-only'}}},
                                             'configuration': None}}}}


class ClosedEngine:
    def __getattr__(self, name):
        raise AssertionError('unexpected engine operation: ' + name)


class InstallationRead(BaseException):
    pass


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('dispatch rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)


class DispatchRules(RuleCase):
    def test_unsupported_modes_and_envelopes_reject_without_engine_calls(self):
        for name, expected_path, update in (
                ('other skill', 'dispatcher', lambda c: c.update(skill='dk-pr-fix')),
                ('other scope', 'dispatcher.scope', lambda c: c['scope'].update(skill='dk-pr-fix')),
                ('unknown mode', 'inputs.mode', lambda c: c['request']['inputs'].update(mode='unsupported')),
                ('new turn allowance', 'inputs.turns', lambda c: c['request']['inputs'].update(turns=9)),
                ('invalid model type', 'inputs.model', lambda c: c['request']['inputs'].update(model=None)),
                ('unknown input', 'inputs', lambda c: c['request']['inputs'].update(command='anything')),
                ('unknown payload', 'inputs.input', lambda c: c['request']['inputs']['input'].update(configuration_path='/secret')),
                ('schema boolean', 'inputs.input.schema_version', lambda c: c['request']['inputs']['input'].update(schema_version=True)),
                ('changed instruction', 'inputs.prompt', lambda c: c['request']['inputs'].update(prompt='Other.')),
                ('invalid phase', 'inputs.input.phase', lambda c: c['request']['inputs']['input'].update(phase='retry')),
                ('missing deployment', 'deployment', lambda c: c['request']['inputs']['input'].update(deployment={})),
        ):
            with self.subTest(name=name):
                value = context()
                update(value)
                before = copy.deepcopy(value)
                result = installed_dispatch.dispatch(value, ClosedEngine())
                self.assertEqual(result['status'], 'rejected', result)
                self.assertEqual(result['error']['path'], expected_path, result)
                self.assertEqual(value, before)

    def test_inspection_never_accepts_remote_authority_or_an_imported_onboarding_store(self):
        value = context()
        value['request']['inputs']['input']['request']['authorizations'] = {
            'push': {'request_id': 'r1', 'instruction': 'Push it.', 'source': 'chat:1'}}
        result = installed_dispatch.dispatch(value, ClosedEngine())
        self.assertEqual((result['status'], result['error']['path']), ('rejected', 'request.authorizations'))
        value = context()
        value['skill'] = value['scope']['skill'] = 'dk-repo-onboard'
        del value['request']['inputs']['mode']
        value['request']['inputs']['input']['configuration'] = {'caller': 'document'}
        result = installed_dispatch.dispatch(value, ClosedEngine())
        self.assertEqual((result['status'], result['error']['path']), ('rejected', 'configuration'))

    def test_context_version_must_be_an_integer_and_malformed_envelopes_reject(self):
        for version in (True, None, 2, '1'):
            value = context()
            value['version'] = version
            self.assertEqual(installed_dispatch.dispatch(value, ClosedEngine())['error']['path'], 'dispatcher')
        for request in ({}, {'inputs': None}, {'inputs': []}):
            value = context()
            value['request'] = request
            self.assertEqual(installed_dispatch.dispatch(value, ClosedEngine())['status'], 'rejected')

    def test_valid_inspection_controls_reach_the_installation_asset_read(self):
        reads = []
        class Engine:
            def read_asset(self, name):
                reads.append(name)
                raise InstallationRead()
            def __getattr__(self, name):
                raise AssertionError('unexpected engine operation: ' + name)
        for skill, turns in (('dk-config', 8), ('dk-config', 8.0), ('dk-repo-onboard', 8)):
            value = context()
            value['skill'] = value['scope']['skill'] = skill
            value['request']['inputs'].update(model='fixture-model', turns=turns)
            if skill == 'dk-repo-onboard':
                del value['request']['inputs']['mode']
            reads.clear()
            before = copy.deepcopy(value)
            # The checked ingress stays real; directory identities are a metadata read port.
            with patch.object(Path, 'resolve', lambda path, **kwargs: path), \
                 patch.object(Path, 'is_symlink', lambda path: False), \
                 patch.object(Path, 'exists', lambda path: False), \
                 patch.dict(os.environ, {'XDG_STATE_HOME': '/virtual/state'}), \
                 self.subTest(skill=skill, turns=turns), self.assertRaises(InstallationRead):
                installed_dispatch.dispatch(value, Engine())
            self.assertEqual(len(reads), 1)
            self.assertEqual(value, before)


class SnapshotRules(RuleCase):
    def test_snapshot_store_cannot_change_original_document_or_supply_a_revision(self):
        original = {'schema_version': 1, 'revision': 'caller-value', 'scopes': []}
        before = copy.deepcopy(original)
        store = installed_dispatch.SnapshotStore(original)
        first = store.read()
        self.assertEqual(first['revision'], writes.revision(original))
        self.assertNotEqual(first['revision'], original['revision'])
        first['scopes'].append({'modified': True})
        self.assertEqual(store.read()['scopes'], [])
        self.assertEqual(original, before)
        self.assertFalse(hasattr(store, 'write'))

    def test_snapshot_copies_at_capture_and_reports_absence_without_inventing_a_document(self):
        self.assertIsNone(installed_dispatch.SnapshotStore(None).read())
        original = {'scopes': [{'id': 'initial'}]}
        store = installed_dispatch.SnapshotStore(original)
        initial = store.read()
        original['scopes'][0]['id'] = 'changed-after-capture'
        self.assertEqual(store.read(), initial)
        self.assertEqual(initial['scopes'], [{'id': 'initial'}])


class ConfigurationRoleRules(RuleCase):
    def test_saved_changes_require_exactly_one_role_for_each_provider(self):
        providers = {'configuration-reader': admission.CLAUDE_PROVIDER, 'plan-inspector': admission.CODEX_PROVIDER}
        transport = installed_configuration.ConfigurationTransport.__new__(installed_configuration.ConfigurationTransport)
        transport._roles({'runtime': {'providers': providers}})
        self.assertEqual((transport._configuration_role, transport._plan_role),
                         ('configuration-reader', 'plan-inspector'))
        for provider in (admission.CLAUDE_PROVIDER, admission.CODEX_PROVIDER):
            for declared in ({}, {'one': 'other-provider'}, {'one': provider, 'two': provider}):
                with self.subTest(provider=provider, declared=declared), self.assertRaisesRegex(BindingError, 'exactly one declared role'):
                    installed_configuration.ConfigurationTransport._role(declared, provider)


if __name__ == '__main__':
    unittest.main()
