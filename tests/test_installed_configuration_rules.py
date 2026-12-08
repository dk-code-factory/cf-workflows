"""Saved-configuration ingress, role, codec and sealed-write rules in memory.

The installed integration suite keeps stores, engine starts, CAS and recovery.
These units substitute only filesystem, engine-result and transport ports.
"""
import copy
import hashlib
import json
from pathlib import Path
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from cf_workflows import (admission, configuration_binding, entry_inspection, installed_configuration as installed,
                          installed_dispatch, installed_plans, installed_sessions, scoped_admission)
from cf_workflows.validator_binding import BindingError

PR = 'https://github.com/owner/repo/pull/7'
OPERATIONS = [
    {'op': 'add_scope', 'scope': 'repo', 'selector': {'kind': 'repository', 'id': 'github.com/owner/repo'}},
    {'op': 'set_permission', 'scope': 'repo', 'action': 'push', 'value': True}]


def context():
    request = {'pr': PR, 'logical_run': 'configuration-original', 'instructions': 'Save these exact settings.'}
    deployment = {'execution': {'mode': 'container', 'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
                  'agents': {'a-codex': {'provider': admission.CODEX_PROVIDER},
                             'z-claude': {'provider': admission.CLAUDE_PROVIDER}}}
    return {'version': 1, 'skill': 'dk-config', 'scope': {'skill': 'dk-config',
            'original_root': '/unit/install', 'workspace': '/unit/repository'}, 'request': {'inputs': {
                'mode': 'change', 'prompt': request['instructions'], 'input': {
                    'schema_version': 1, 'request': request, 'deployment': deployment, 'configuration': None}}}}


class StopBeforeState(BaseException):
    pass


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            boundary = patch(target, side_effect=AssertionError('installed configuration rule attempted I/O: ' + target))
            boundary.start()
            self.addCleanup(boundary.stop)


class OperationRules(RuleCase):
    def test_inner_operation_json_rejects_duplicate_keys_and_nonfinite_numbers(self):
        malformed = (
            '{"op":"set_permission","scope":"repo","action":"push","value":true,"value":false}',
            r'{"op":"set_permission","scope":"repo","action":"push","value":true,"v\u0061lue":false}',
            '{"op":"add_scope","scope":"another","selector":{"kind":"repository",'
            '"id":"github.com/other/repo","id":"github.com/owner/repo"}}',
            *('{"op":"set_permission","scope":"repo","action":"push","value":' + value + '}'
              for value in ('NaN', 'Infinity', '-Infinity', '1e999', '-1e999')))
        for operation in malformed:
            output = {'operations': [operation]}
            original = copy.deepcopy(output)
            with self.subTest(operation=operation), self.assertRaisesRegex(BindingError, 'not JSON'):
                configuration_binding.output({'mode': 'change'}, output)
            self.assertEqual(output, original)
        valid = {'operations': [json.dumps(operation) for operation in OPERATIONS]}
        self.assertEqual(configuration_binding.output({'mode': 'change'}, valid)['operations'], OPERATIONS)

    def test_escaped_operation_key_decodes_without_changing_the_native_payload(self):
        output = {'outcome': 'proposal', 'summary': 'Exact change.', 'questions': [], 'resolutions': [],
                  'operations': [json.dumps(OPERATIONS[0]),
                    r'{"op":"set_permission","scope":"repo","action":"push","v\u0061lue":true}']}
        original = copy.deepcopy(output)
        decoded = configuration_binding.output({'mode': 'change'}, output)
        self.assertEqual(decoded['operations'], OPERATIONS)
        self.assertEqual(output, original)


class EntryRules(RuleCase):
    def test_malformed_payloads_reject_before_a_transport_or_state_is_constructed(self):
        valid = context()
        cases = []
        for invocation in (False, [], '', 0):
            changed = copy.deepcopy(valid)
            changed['request']['inputs']['input']['invocation'] = invocation
            cases.append((changed, 'invocation'))
        changed = copy.deepcopy(valid)
        changed['request']['inputs']['input']['store'] = '/foreign'
        cases.append((changed, 'inputs.input'))
        changed = copy.deepcopy(valid)
        changed['request']['inputs']['prompt'] = 'Rewritten ask.'
        cases.append((changed, 'inputs.prompt'))
        changed = copy.deepcopy(valid)
        changed['request']['inputs']['input']['configuration'] = {}
        cases.append((changed, 'configuration'))
        changed = copy.deepcopy(valid)
        changed['request']['inputs']['input']['request']['authorizations'] = {
            'push': {'request_id': 'r1', 'instruction': 'Push.', 'source': 'chat:1'}}
        cases.append((changed, 'request.authorizations'))
        with patch.object(installed, 'ConfigurationTransport', side_effect=StopBeforeState('valid transport boundary')) as port:
            for supplied, path in cases:
                with self.subTest(path=path):
                    result = installed_dispatch.dispatch(supplied, Mock(spec=[]))
                    self.assertEqual((result['status'], result['error']['path']), ('rejected', path))
            port.assert_not_called()
            with self.assertRaisesRegex(StopBeforeState, 'valid transport boundary'):
                installed_dispatch.dispatch(valid, Mock(spec=[]))
            port.assert_called_once()


class RoleRules(RuleCase):
    def test_exactly_one_declared_role_for_each_provider_is_selected(self):
        providers = {'a-codex': admission.CODEX_PROVIDER, 'z-claude': admission.CLAUDE_PROVIDER}
        transport = object.__new__(installed.ConfigurationTransport)
        transport._roles({'runtime': {'providers': providers}})
        self.assertEqual((transport._configuration_role, transport._plan_role), ('z-claude', 'a-codex'))
        self.assertEqual(providers, {'a-codex': admission.CODEX_PROVIDER, 'z-claude': admission.CLAUDE_PROVIDER})
        for replacement in ({'a-codex': admission.CODEX_PROVIDER},
                            {**providers, 'other-claude': admission.CLAUDE_PROVIDER},
                            {'z-claude': admission.CLAUDE_PROVIDER},
                            {**providers, 'other-codex': admission.CODEX_PROVIDER}):
            with self.subTest(providers=replacement), self.assertRaisesRegex(BindingError, 'exactly one declared role'):
                transport._roles({'runtime': {'providers': replacement}})

    def test_native_result_and_controller_policy_keep_the_original_selected_role(self):
        transport = object.__new__(installed_sessions.EngineTransport)
        engine = Mock(spec=['session_result'])
        transport.engine = engine
        session = {'native_role': 'z-claude', 'correlation_key': 'claim1'}
        valid = {'ready': True, 'selected_role': 'z-claude', 'policy': {'native_role': 'z-claude'}}
        engine.session_result.return_value = valid
        self.assertEqual(transport._session_result(session, 'run1'), valid)
        engine.session_result.assert_called_once_with(session=session, run_id='run1')
        for result in ({**valid, 'selected_role': 'other'}, {**valid, 'policy': {'native_role': 'other'}},
                       {**valid, 'policy': None}, []):
            engine.session_result.return_value = result
            with self.subTest(result=result), self.assertRaisesRegex(BindingError, 'another configured role'):
                transport._session_result(session, 'run1')
        engine.session_result.return_value = {'ready': False}
        self.assertEqual(transport._session_result(session, 'run1'), {'ready': False})


class StateRules(RuleCase):
    def test_existing_state_must_be_a_regular_file_without_extra_links(self):
        path = Path('/unit/state/configuration.json')
        with patch('os.path.lexists', return_value=False), patch.object(Path, 'lstat') as stat_port:
            self.assertIsNone(installed._file(path))
            stat_port.assert_not_called()
        for mode, links, accepted in ((stat.S_IFREG | 0o600, 1, True), (stat.S_IFREG | 0o600, 2, False),
                                      (stat.S_IFLNK | 0o777, 1, False), (stat.S_IFDIR | 0o700, 1, False)):
            with self.subTest(mode=mode, links=links), patch('os.path.lexists', return_value=True), \
                    patch.object(Path, 'lstat', return_value=SimpleNamespace(st_mode=mode, st_nlink=links)):
                if accepted:
                    self.assertIsNone(installed._file(path))
                else:
                    with self.assertRaisesRegex(BindingError, 'regular files without links'):
                        installed._file(path)


def sealed_capture():
    caller = {'version': 1, 'request_id': 'request1', 'request_digest': '1' * 64,
              'workspace': '/unit/repository', 'original_digest': '2' * 64, 'host_digest': '3' * 64,
              'skill': 'dk-config'}
    catalog = [{'name': 'dk-config', 'path': 'skills/dk-config/SKILL.md', 'workflow': 'workflows/config.yml'},
               {'name': 'dk-pr-fix', 'path': 'skills/dk-pr-fix/SKILL.md', 'workflow': installed.PLAN}]
    scope = {key: hashlib.sha256(key.encode()).hexdigest() for key in scoped_admission.SCOPE_FIELDS}
    config = b'actual configured role bytes\n'
    arguments = {'caller_scope': caller, 'catalog': catalog, 'entry': 'dk-pr-fix', 'scope': scope,
                 'config_sha256': hashlib.sha256(config).hexdigest(), 'inputs_sha256': '4' * 64,
                 'providers': {'a-codex': admission.CODEX_PROVIDER}, 'workflow': installed.PLAN}
    plan = {**scope, 'version': 1, 'kind': 'dispatcher-entry-structural-plan-v1',
            'policy_revision': scoped_admission.POLICY_REVISION, 'selection_binding': 'captured-cross-entry-inspection-only',
            'execution_authority': 'none', 'local_runtime': 'not_checked', 'live_conformance': 'not_checked',
            'bound': True, 'pending': True, 'admitted': False, 'selected_role': 'a-codex',
            'selected_runtime': installed_plans.CODEX_RUNTIME, 'config_sha256': arguments['config_sha256'],
            'inputs_digest': arguments['inputs_sha256'], 'sources_digest': '5' * 64, 'occurrences': [],
            'boundaries': [{'coordinate': installed.PLAN + '/jobs/root/steps/0', 'kind': 'orchestration',
                            'identity': '6' * 64, 'status': 'pending_execution_admission'}]}
    report = {'version': 1, 'kind': 'dispatcher-entry-plan-pure-v1', 'identity': '7' * 64, 'status': 'pending',
              'caller_digest': entry_inspection.caller_digest(caller), 'caller_skill': 'dk-config', 'entry': 'dk-pr-fix',
              'target_digest': '8' * 64, 'catalog_digest': entry_inspection.catalog_digest(catalog), 'plan': plan}
    return report, arguments, config


class WriteBindingRules(RuleCase):
    def fixture(self):
        report, arguments, config = sealed_capture()
        self.assertEqual(entry_inspection.evidence(report, **arguments), report)
        transport = object.__new__(installed.ConfigurationTransport)
        transport.engine = Mock(spec=['inspect_entry_plan_pure_v1', 'package_identity'])
        transport.engine.inspect_entry_plan_pure_v1.return_value = copy.deepcopy(report)
        package_identity = {'digest': '9' * 64, 'engine_version': '0.8.0'}
        transport.engine.package_identity.return_value = copy.deepcopy(package_identity)
        selection = {'intent': {'derived_root': '/unit/derived'}, 'expected_identity': report['identity']}
        transport._plan_capture = (selection, arguments, package_identity, config)
        transport._plan_evidence = copy.deepcopy(report)
        transport.roots = {'repository': Path('/unit/repository')}
        document = {'schema_version': 1, 'kind': 'configuration', 'scopes': []}
        result = {'prospective_plan': {'identity': report['identity']},
                  'snapshot': {'sources': {'configuration_digest': admission.digest(document)}}}
        return transport, result, document, config

    def test_a_saved_write_requires_the_exact_sealed_document_and_plan_identity(self):
        transport, result, document, config = self.fixture()
        with patch.object(admission, 'read_file', return_value=config):
            self.assertIsNone(transport.verify_configuration_write(result, document))
        for changed_result, changed_document in (({**result, 'prospective_plan': {'identity': '0' * 64}}, document),
                                               (result, {**document, 'scopes': ['changed']})):
            transport.engine.reset_mock()
            with self.subTest(result=changed_result), self.assertRaisesRegex(BindingError, 'exact prospective document binding'):
                transport.verify_configuration_write(changed_result, changed_document)
            transport.engine.inspect_entry_plan_pure_v1.assert_not_called()
        transport._plan_capture = None
        with self.assertRaisesRegex(BindingError, 'exact prospective document binding'):
            transport.verify_configuration_write(result, document)

    def test_plan_package_and_configured_role_bytes_are_rechecked_before_cas(self):
        transport, result, document, config = self.fixture()
        for changed in ('plan', 'package', 'configuration'):
            current, result, document, config = self.fixture()
            if changed == 'plan':
                current.engine.inspect_entry_plan_pure_v1.return_value['identity'] = '0' * 64
            elif changed == 'package':
                current.engine.package_identity.return_value['digest'] = '0' * 64
            with self.subTest(changed=changed), patch.object(admission, 'read_file',
                    return_value=b'changed configured role bytes\n' if changed == 'configuration' else config), \
                    self.assertRaisesRegex(BindingError, 'default plan changed before configuration write'):
                current.verify_configuration_write(result, document)
        with patch.object(admission, 'read_file', return_value=config):
            self.assertIsNone(transport.verify_configuration_write(result, document))
