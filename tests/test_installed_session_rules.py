"""Installed session validation over literal assignments, result records and read ports."""
import copy
import hashlib
import json
import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission, configuration_binding, installed_sessions, semantic
from cf_workflows.configuration import SessionPending
from cf_workflows.validator_binding import BindingError

DEFINITION = b'definition'


def task():
    return {'skill': 'cf-workflows:dk-config', 'mode': 'explain', 'provider': admission.CLAUDE_PROVIDER,
            'claim': 'cfg-explain-original', 'agent': 'native', 'role': 'leaf', 'definition_sha256': '4' * 64,
            'native': {}, 'readable': {}}


def result():
    return {'version': 1, 'session': {'run_id': 'c' * 32, 'status': 'running'}, 'plan_identity': 'b' * 64,
            'ready': True, 'definition_sha256': hashlib.sha256(DEFINITION).hexdigest(), 'agent': 'worker-1',
            'task_attempt_id': 'attempt-1', 'invocation_id': 'invocation-1', 'model': 'configured-model',
            'policy': {'grant': {'mode': 'read-only', 'provider': admission.CLAUDE_PROVIDER,
                'profile': semantic.VALIDATOR_POLICY_PROFILE, 'native_tools': []}, 'agent': 'worker-1',
                'invocation_id': 'invocation-1', 'task_attempt_id': 'attempt-1',
                'session_fingerprint': 'f' * 64, 'formatting_tool': True},
            'structured': {'explanation': 'Captured settings.', 'citations': [],
                           'tool_policy': {'grant': {'mode': 'FORGED'}}}}


def session():
    return {'expected_identity': 'b' * 64, 'expected_pure_identity': 'a' * 64,
            'correlation_key': 'cfg-explain-original', 'purpose': 'configuration',
            'intent': {'scope': {'request_id': 'request-1'}, 'derived_root': '/unit/derived',
                       'derived_digest': '5' * 64, 'inputs': {'assignment': task()}}}


def transport():
    value = object.__new__(installed_sessions.EngineTransport)
    value.engine = Mock(spec=['session_result'])
    value.install = Path('/unit/install')
    def read_asset(name):
        if name != configuration_binding.DEFINITION:
            raise AssertionError('undeclared definition read: ' + name)
        return DEFINITION
    value.read_asset = read_asset
    return value


def context():
    return {'skill': 'dk-config', 'scope': {'workspace': '/unit/workspace',
            'request_id': 'original-request', 'request_digest': '1' * 64}}


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            boundary = patch(target, side_effect=AssertionError('installed session rule attempted I/O: ' + target))
            boundary.start()
            self.addCleanup(boundary.stop)


class ResultRules(IsolatedRules):
    def check(self, value):
        port = transport()
        port.engine.session_result.return_value = value
        report = {'occurrences': [{'effective_controls': {'model': 'configured-model'}}]}
        return port._result(task(), session(), {'run_id': 'c' * 32}, report)

    def test_independent_policy_authority_is_separate_from_business_output(self):
        accepted = self.check(result())
        self.assertEqual(accepted['observation']['tool_policy'], result()['policy'])
        self.assertEqual(accepted['output']['tool_policy']['grant']['mode'], 'FORGED')
        self.assertEqual(accepted['observation']['claim'], task()['claim'])
        changed = result()
        changed['policy']['invocation_id'] = 'foreign-invocation'
        with self.assertRaisesRegex(BindingError, 'policy identities differ'):
            self.check(changed)

    def test_each_fresh_result_rechecks_plan_run_definition_model_policy_and_readiness(self):
        self.check(result())
        cases = ((('plan_identity',), 'foreign', False), (('session', 'run_id'), 'foreign', False),
                 (('definition_sha256',), 'f' * 64, False), (('model',), 'foreign-model', False),
                 (('policy', 'invocation_id'), 'foreign', False),
                 (('session', 'status'), 'failed', False), (('ready',), False, True))
        for path, replacement, pending in cases:
            value = result()
            target = value
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = replacement
            with self.subTest(field=path), self.assertRaises((BindingError, SessionPending)) as raised:
                self.check(value)
            self.assertEqual(isinstance(raised.exception, SessionPending), pending)

    def test_unreadable_original_lifecycle_never_fabricates_a_completed_output(self):
        for status in ('failed', 'canceled', 'skipped', 'succeeded', 'interrupted'):
            value = result()
            value['ready'] = False
            value['session']['status'] = status
            with self.subTest(status=status), self.assertRaises(BindingError):
                self.check(value)
        for status in ('queued', 'running', 'waiting'):
            value = result()
            value['ready'] = False
            value['session']['status'] = status
            with self.subTest(status=status), self.assertRaises(SessionPending) as pending:
                self.check(value)
            self.assertEqual(pending.exception.status, 'waiting')


class ReferenceRules(IsolatedRules):
    def test_reference_ignores_only_enclosing_status_and_preserves_all_other_evidence(self):
        value = result()
        value.update(physical_run_id='physical-original', selected_role='native', definition_name='leaf',
                     future_result_binding={'value': 'original'})
        value['session'].update(package={'digest': 'd' * 64}, provenance={'request_digest': 'e' * 64},
                                future_binding='original')
        original = copy.deepcopy(value)
        reference = installed_sessions.EngineTransport._result_reference(session(), value)
        for status in ('succeeded', 'running', 'waiting'):
            other = copy.deepcopy(value)
            other['session']['status'] = status
            self.assertEqual(installed_sessions.EngineTransport._result_reference(session(), other), reference)
        changes = ((('physical_run_id',), 'another-physical'), (('selected_role',), 'another-role'),
                   (('definition_name',), 'another-definition'),
                   (('structured', 'explanation'), 'Changed original output.'),
                   (('policy', 'session_fingerprint'), 'a' * 64),
                   (('session', 'package', 'digest'), 'b' * 64),
                   (('session', 'provenance', 'request_digest'), 'c' * 64),
                   (('future_result_binding', 'value'), 'changed'), (('session', 'future_binding'), 'changed'))
        for path, replacement in changes:
            changed = copy.deepcopy(value)
            target = changed
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = replacement
            with self.subTest(field=path):
                self.assertNotEqual(installed_sessions.EngineTransport._result_reference(session(), changed), reference)
        changed_session = session()
        changed_session['correlation_key'] = 'another-claim'
        self.assertNotEqual(installed_sessions.EngineTransport._result_reference(changed_session, value), reference)
        self.assertEqual(value, original)


class StateSelectionRules(IsolatedRules):
    def setUp(self):
        super().setUp()
        # Metadata is the constructor's read port. It describes a canonical,
        # currently absent directory tree; actual link/file traversal stays in integration.
        for target, value in (('resolve', lambda path: Path(os.path.normpath(str(path)))),
                              ('is_symlink', lambda path: False), ('exists', lambda path: False)):
            boundary = patch.object(Path, target, value)
            boundary.start()
            self.addCleanup(boundary.stop)

    def port(self, value=None, **options):
        engine = Mock(spec=[])
        value = installed_sessions.EngineTransport(value or context(), engine, roots={},
            install='/unit/installed', **options)
        self.assertEqual(engine.mock_calls, [])
        return value

    def test_partition_uses_only_canonical_workspace_enclosing_request_and_skill(self):
        with patch.dict(os.environ, {'XDG_STATE_HOME': '/unit/state'}):
            first = self.port()
            changed = context()
            changed['scope']['request_digest'] = '2' * 64
            changed['request'] = {'logical_run': 'changed', 'repository': 'github.com/other/repository'}
            self.assertEqual(self.port(changed).retained_root, first.retained_root)
            self.assertEqual(first.retained_root, Path('/unit/state/cf-workflows/installed-sessions') / first.request_key)
            for field, replacement in (('request_id', 'another-request'), ('workspace', '/unit/another-workspace')):
                changed = context()
                changed['scope'][field] = replacement
                self.assertNotEqual(self.port(changed).retained_root, first.retained_root)
            self.assertNotEqual(self.port({**context(), 'skill': 'another-skill'}).retained_root, first.retained_root)

    def test_home_fallback_selects_external_state_without_an_engine_call(self):
        with patch.dict(os.environ, {'HOME': '/unit/home', 'XDG_STATE_HOME': ''}):
            port = self.port()
            self.assertEqual(port.retained_root,
                             Path('/unit/home/.local/state/cf-workflows/installed-sessions') / port.request_key)

    def test_relative_noncanonical_and_overlapping_state_locations_refuse(self):
        for unsafe in ('relative', '/unit/other/../state', '/unit/workspace', '/unit/workspace/state',
                       '/unit/installed/state', '/unit'):
            with self.subTest(path=unsafe), self.assertRaises(admission.AdmissionError):
                self.port(retained_root=unsafe)
        for unsafe in ('relative', '/unit/workspace/state', '/unit/installed/state'):
            with self.subTest(xdg=unsafe), patch.dict(os.environ, {'XDG_STATE_HOME': unsafe}), \
                    self.assertRaises(admission.AdmissionError):
                self.port()


def installation_values():
    descriptor = ('schema-version: 1\nname: example\nversion: 1.0.0\nengine-version: 0.2.5\n'
                  'hosts: [codex, claude]\nskills:\n  - name: dk-config\n'
                  '    path: skills/dk-config/SKILL.md\n    workflow: workflows/config.yml\n'
                  '    host-dispatcher:\n      protocol-version: 1\n      entrypoint: host/main.py\n'
                  'resources: [workflows/]\n')
    original = {'plugin.yaml': descriptor.encode(), 'skills/dk-config/SKILL.md': b'Original entry.\n',
                'workflows/agents/leaf.yaml': b'name: leaf\n'}
    record = {'version': 1, 'files': {name: hashlib.sha256(content).hexdigest()
              for name, content in original.items()}, 'descriptor': descriptor,
              'entries': {'skills/dk-config/SKILL.md': 'Original entry.\n'}}
    assets = {**original, 'plugin.yaml': descriptor.replace('hosts: [codex, claude]', 'hosts: [codex]')
              .replace('resources: [workflows/]', 'resources: [workflows/agents/leaf.yaml, generated.json]').encode(),
              'skills/dk-config/SKILL.md': b'Original entry.\nGenerated route.\n'}
    return record, assets


class InstallationSourceRules(IsolatedRules):
    def check(self, record, assets):
        def captured(name):
            self.assertEqual(name, 'host/cf_workflows/source-installation.json')
            return json.dumps(record).encode()
        with patch.object(admission, 'read_file', side_effect=lambda root, name, at: assets[name]):
            return installed_sessions.verify_source_installation(Path('/unit/install'), captured)

    def test_generated_descriptor_changes_preserve_every_original_source_and_entry(self):
        record, assets = installation_values()
        self.assertEqual(self.check(record, assets), admission.digest(record['files']))
        mutations = (
            lambda r, a: r.update(version=True), lambda r, a: r.update(files=[]),
            lambda r, a: r['entries'].clear(),
            lambda r, a: a.update({'plugin.yaml': a['plugin.yaml'].replace(b'version: 1.0.0', b'version: 2.0.0')}),
            lambda r, a: a.update({'plugin.yaml': a['plugin.yaml'].replace(b'hosts: [codex]', b'hosts: []')}),
            lambda r, a: a.update({'plugin.yaml': a['plugin.yaml'].replace(b'hosts: [codex]', b'hosts: [codex, codex]')}),
            lambda r, a: a.update({'plugin.yaml': a['plugin.yaml'].replace(b'hosts: [codex]', b'hosts: [other]')}),
            lambda r, a: a.update({'plugin.yaml': a['plugin.yaml'].replace(
                b'resources: [workflows/agents/leaf.yaml, generated.json]', b'resources: []')}),
            lambda r, a: r['files'].update({'workflows/agents/leaf.yaml': 'wrong'}),
            lambda r, a: r['entries'].update({'skills/dk-config/SKILL.md': 'Changed original.\n'}),
            lambda r, a: a.update({'skills/dk-config/SKILL.md': b'Changed entry.\n'}),
            lambda r, a: a.update({'workflows/agents/leaf.yaml': b'name: forged\n'}),
        )
        for mutate in mutations:
            changed_record, changed_assets = copy.deepcopy(record), copy.deepcopy(assets)
            mutate(changed_record, changed_assets)
            with self.subTest(record=changed_record, assets=changed_assets), self.assertRaises((ValueError, admission.AdmissionError)):
                self.check(changed_record, changed_assets)
