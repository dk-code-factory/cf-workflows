"""Installed onboarding rules over literal scope, plan, report and result records.

No installation, repository, engine run or state journal is created. The real
capture/result/report validators run through asset and result read ports.
"""
import copy
import hashlib
from pathlib import Path
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from cf_workflows import (acceptance, admission, configuration, configuration_binding, dk_pr_fix, installed_configuration,
                          installed_dispatch, installed_recovery, installed_semantics, installed_sessions,
                          scoped_admission, semantic)
from cf_workflows.validator_binding import BindingError

DEFINITION = b'name: onboarding configuration\ninstructions: Read the exact assignment.\n'
DEFINITION_SHA = hashlib.sha256(DEFINITION).hexdigest()


def context():
    request = {'repository': 'github.com/owner/repo', 'instructions': 'Onboard this repository.'}
    inputs = {'mode': 'onboard', 'prompt': request['instructions'], 'model': 'reader-model', 'turns': 8,
              'input': {'schema_version': 1, 'request': request, 'deployment': {
                  'execution': {'mode': 'container', 'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
                  'agents': {'z-claude': {'provider': admission.CLAUDE_PROVIDER}}}, 'configuration': None}}
    return {'version': 1, 'skill': 'dk-repo-onboard', 'request': {'inputs': inputs},
            'scope': {'version': 1, 'skill': 'dk-repo-onboard', 'request_id': 'original',
                      'workspace': '/unit/repository', 'original_root': '/unit/install',
                      'host_digest': '2' * 64, 'original_digest': '3' * 64, 'request_digest': admission.digest(inputs)}}


def plan_report():
    scope = {key: hashlib.sha256(key.encode()).hexdigest() for key in scoped_admission.SCOPE_FIELDS}
    return {**scope, 'version': 1, 'kind': 'dispatcher-plan-pure-v1',
            'selection_binding': 'captured-config-only', 'execution_authority': 'none',
            'local_runtime': 'not_checked', 'live_conformance': 'not_checked', 'bound': True,
            'pending': False, 'admitted': True, 'selected_role': 'z-claude', 'selected_runtime': scoped_admission.RUNTIME,
            'policy_revision': scoped_admission.POLICY_REVISION, 'identity': '1' * 64, 'config_sha256': '2' * 64,
            'sources_digest': '3' * 64, 'inputs_digest': '4' * 64, 'occurrences': [{
                'coordinate': 'workflows/configure-onboard.yml/jobs/onboard/steps/1', 'status': 'admitted',
                'role_identity': '5' * 64, 'definition_sha256': DEFINITION_SHA, 'definition_digest': '6' * 64,
                'controls_digest': '7' * 64, 'output_digest': '8' * 64,
                'runtime_policy': {'mode': 'read-only', 'provider': admission.CLAUDE_PROVIDER,
                                   'profile': semantic.VALIDATOR_POLICY_PROFILE, 'native_tools': []},
                'effective_controls': {'model': 'reader-model', 'effort': '', 'native_tools': [], 'broker_grants': [],
                                       'turns': 8, 'turn_ceiling': 32, 'formatting_tool': True}}]}


def transport():
    port = object.__new__(installed_sessions.EngineTransport)
    port.admission_mode = 'onboard'
    port.context = {'skill': 'dk-repo-onboard'}
    port.install = Path('/unit/install')
    port.controls = {'model': 'reader-model'}
    port._providers = {'z-claude': admission.CLAUDE_PROVIDER}
    port.admission_scope = {key: plan_report()[key] for key in scoped_admission.SCOPE_FIELDS}
    port.engine = Mock(spec=['inspect_plan_pure_v1', 'session_result'])
    port.engine.inspect_plan_pure_v1.return_value = plan_report()
    assets = {configuration_binding.DEFINITION: DEFINITION}
    port.read_asset = assets.__getitem__
    return port


def native_result():
    return {'version': 1, 'ready': True, 'plan_identity': 'a' * 64,
            'session': {'run_id': 'run-original', 'status': 'succeeded'}, 'selected_role': 'z-claude',
            'definition_sha256': DEFINITION_SHA, 'model': 'reader-model', 'agent': 'worker1',
            'task_attempt_id': 'attempt1', 'invocation_id': 'invocation1', 'policy': {
                'native_role': 'z-claude', 'grant': {'mode': 'read-only', 'provider': admission.CLAUDE_PROVIDER,
                    'profile': semantic.VALIDATOR_POLICY_PROFILE, 'native_tools': []}, 'agent': 'worker1',
                'task_attempt_id': 'attempt1', 'invocation_id': 'invocation1', 'session_fingerprint': 'f' * 64,
                'formatting_tool': True}, 'structured': {'outcome': 'Inspected.'}}


def inventory():
    return {'sources': [
        {'path': 'AGENTS.md', 'status': 'inspected', 'selection': 'selected', 'lines': 1, 'reason': None},
        {'path': 'sub/AGENTS.md', 'status': 'inspected', 'selection': 'unselected', 'lines': 1, 'reason': None}], 'gaps': []}


def report():
    return {'sources': [{'path': item['path'], 'status': 'inspected'} for item in inventory()['sources']],
            'rules': [{'text': 'Preserve intent.', 'source': item['path'], 'line': 1, 'scope': '.',
                       'authority': 'selected repository rule' if item['selection'] == 'selected' else 'evidence only'}
                      for item in inventory()['sources']], 'facts': [],
            'configuration': [{'path': 'scopes.repo.options.tasks', 'status': 'active'}],
            'conflicts': [], 'gaps': [], 'outcome': 'Inspected.'}


class StopBeforeSource(BaseException):
    pass


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            boundary = patch(target, side_effect=AssertionError('installed onboard rule attempted I/O: ' + target))
            boundary.start()
            self.addCleanup(boundary.stop)


class EntryRules(RuleCase):
    def test_invalid_envelopes_reject_before_engine_or_state_effects(self):
        mutations = (
            lambda c: c.update(version=True), lambda c: c.update(skill='other'),
            lambda c: c['scope'].update(skill='dk-config'),
            lambda c: c['request']['inputs'].update(mode='explain'),
            lambda c: c['request']['inputs'].update(prompt='Changed.'),
            lambda c: c['request']['inputs'].update(turns=9),
            lambda c: c['request']['inputs'].update(model=None),
            lambda c: c['request']['inputs'].update(model='not a model'),
            lambda c: c['request']['inputs'].update(effort='high'),
            lambda c: c['request']['inputs']['input'].update(configuration={}),
            lambda c: c['request']['inputs']['input'].update(configuration_path='/secret'),
            lambda c: c['request']['inputs']['input'].update(invocation={'options': {}}),
            lambda c: c['request']['inputs']['input'].update(invocation={'prompts': [{'text': 'custom'}]}),
            lambda c: c['request']['inputs']['input']['request'].update(authorizations={
                'push': {'request_id': 'grant', 'instruction': 'Push explicitly.', 'source': 'user'}}))
        with patch.object(installed_semantics, 'SemanticTransport', return_value=SimpleNamespace(inspect_only=False)), \
                patch.object(installed_configuration, 'ConfigurationStore', return_value=Mock(spec=['read'])), \
                patch.object(dk_pr_fix, 'verify_installation', side_effect=StopBeforeSource('valid source boundary')) as source:
            for index, mutate in enumerate(mutations):
                value = context()
                mutate(value)
                with self.subTest(index=index):
                    result = installed_dispatch.dispatch(value, Mock(spec=[]))
                    self.assertEqual(result['status'], 'rejected', result)
            source.assert_not_called()
            valid = context()
            del valid['request']['inputs']['mode']
            valid['request']['inputs']['model'] = ''
            with self.assertRaisesRegex(StopBeforeSource, 'valid source boundary'):
                installed_dispatch.dispatch(valid, Mock(spec=[]))
            source.assert_called_once()


class InputRules(RuleCase):
    def test_oversized_mailbox_is_rejected_before_native_dispatch(self):
        task = {'mode': 'onboard', 'native': {'model': 'reader-model'}, 'readable': {}, 'context': {'text': 'Guidance.'}}
        self.assertEqual(configuration_binding.session_inputs(task, {})['input']['files'], {})
        task['context']['text'] = 'x' * (1 << 20)
        with self.assertRaisesRegex(BindingError, 'engine task mailbox'):
            configuration_binding.session_inputs(task, {})


class CaptureRules(RuleCase):
    def test_pure_coordinate_definition_controls_policy_and_role_are_bound(self):
        port = transport()
        supplied = {'correlation_key': 'claim1'}
        captured, bound = port._pure(supplied)
        self.assertEqual(bound['selected_role'], 'z-claude')
        self.assertEqual(captured, plan_report())
        mutations = (
            lambda r: r['occurrences'][0].update(coordinate='workflows/configure-explain.yml/jobs/explain/steps/1'),
            lambda r: r['occurrences'][0].update(definition_sha256='f' * 64),
            lambda r: r['occurrences'][0]['effective_controls'].update(turns=9),
            lambda r: r['occurrences'][0]['effective_controls'].update(model='foreign'),
            lambda r: r['occurrences'][0]['effective_controls'].update(native_tools=['Read']),
            lambda r: r['occurrences'][0]['effective_controls'].update(broker_grants=['shell']),
            lambda r: r['occurrences'][0]['runtime_policy'].update(mode='write'),
            lambda r: r.update(selected_role='other'), lambda r: r.update(selected_runtime='foreign'))
        for index, mutate in enumerate(mutations):
            bad = plan_report()
            mutate(bad)
            port.engine.inspect_plan_pure_v1.return_value = bad
            with self.subTest(index=index), self.assertRaises((BindingError, admission.AdmissionError)):
                port._pure(supplied)


class ResultRules(RuleCase):
    def test_foreign_result_identity_policy_or_runtime_never_becomes_a_report(self):
        port = transport()
        task = {'mode': 'onboard', 'agent': 'z-claude', 'role': 'leaf', 'definition_sha256': DEFINITION_SHA,
                'provider': admission.CLAUDE_PROVIDER, 'claim': 'claim1', 'native': {'model': 'reader-model'}}
        session = {'native_role': 'z-claude', 'expected_identity': 'a' * 64}
        port.engine.session_result.return_value = native_result()
        valid = port._result(task, session, {'run_id': 'run-original'}, plan_report())
        self.assertEqual(valid['output'], {'outcome': 'Inspected.'})
        self.assertEqual(valid['observation']['native'], {'model': 'reader-model'})
        mutations = (
            lambda r: r.update(plan_identity='f' * 64), lambda r: r['session'].update(run_id='foreign'),
            lambda r: r.update(selected_role='other'), lambda r: r.update(definition_sha256='f' * 64),
            lambda r: r.update(model='foreign'), lambda r: r.update(task_attempt_id='foreign'),
            lambda r: r.update(invocation_id='foreign'), lambda r: r.update(agent='foreign'),
            lambda r: r['policy'].update(native_role='other'), lambda r: r.pop('policy'),
            lambda r: r['policy']['grant'].update(native_tools=['Read']))
        for index, mutate in enumerate(mutations):
            bad = native_result()
            mutate(bad)
            port.engine.session_result.return_value = bad
            with self.subTest(index=index), self.assertRaises((BindingError, admission.AdmissionError)):
                port._result(task, session, {'run_id': 'run-original'}, plan_report())


class ReportRules(RuleCase):
    def test_incomplete_report_preserves_the_uninspected_source(self):
        current = {'valid': True, 'paths': ['scopes.repo.options.tasks']}
        self.assertEqual(configuration.check_report(report(), inventory(), current)['status'], 'complete')
        incomplete = report()
        incomplete['sources'][1]['status'] = 'uninspected'
        incomplete['rules'].pop()
        checked = configuration.check_report(incomplete, inventory(), current)
        self.assertEqual(checked['status'], 'incomplete')
        self.assertEqual(checked['sources'][1]['reported'], 'uninspected')
        self.assertIn('sub/AGENTS.md', {gap['subject'] for gap in checked['gaps']})

    def test_fabricated_authority_source_upgrade_and_citations_are_rejected(self):
        current = {'valid': True, 'paths': ['scopes.repo.options.tasks']}
        self.assertEqual(configuration.check_report(report(), inventory(), current)['status'], 'complete')
        for mutate in (lambda r: r['rules'][-1].update(authority='selected repository rule'),
                       lambda r: r['rules'][0].update(line=999),
                       lambda r: r['configuration'].append({'path': '/unknown', 'status': 'active'}),
                       lambda r: r['sources'].append({'path': 'unknown', 'status': 'inspected'})):
            bad = report()
            mutate(bad)
            with self.subTest(output=bad), self.assertRaises(admission.AdmissionError):
                configuration.check_report(bad, inventory(), current)
        unsafe = inventory()
        unsafe['sources'][1].update(status='unsafe', lines=0, reason='symlink leaves repository')
        with self.assertRaisesRegex(admission.AdmissionError, 'unsafe source cannot be reported as inspected'):
            configuration.check_report(report(), unsafe, current)


class StateRules(RuleCase):
    def test_canonical_state_rechecks_primary_and_every_sidecar_for_link_or_file_type_changes(self):
        path = Path('/unit/state/configuration.json')
        port = SimpleNamespace(install=Path('/unit/install'), context={'scope': {'workspace': '/unit/repository'}})
        paths = {'configuration': path}
        with patch.object(acceptance, 'locations', return_value=paths), \
                patch.object(Path, 'resolve', lambda path: path), patch.object(Path, 'is_symlink', return_value=False), \
                patch.object(Path, 'exists', return_value=False), patch('os.path.lexists', return_value=False):
            self.assertEqual(installed_configuration.state_paths(port), paths)
        for suffix in ('', '.lock', '-wal', '-shm', '-journal'):
            unsafe = path.with_name(path.name + suffix)
            for mode, links in ((stat.S_IFLNK | 0o777, 1), (stat.S_IFDIR | 0o700, 1), (stat.S_IFREG | 0o600, 2)):
                with self.subTest(suffix=suffix, mode=mode, links=links), \
                        patch.object(acceptance, 'locations', return_value=paths), \
                        patch.object(Path, 'resolve', lambda path: path), patch.object(Path, 'is_symlink', return_value=False), \
                        patch.object(Path, 'exists', return_value=False), \
                        patch('os.path.lexists', side_effect=lambda candidate: candidate == unsafe), \
                        patch.object(Path, 'lstat', return_value=SimpleNamespace(st_mode=mode, st_nlink=links)), \
                        self.assertRaisesRegex(BindingError, 'regular files without links'):
                    installed_configuration.state_paths(port)


class RecoveryRules(RuleCase):
    def test_onboard_slots_reject_foreign_coordinates_and_preserve_the_owned_package(self):
        scope = context()['scope']
        root = Path('/unit/state/installed-sessions') / installed_recovery.request_key(scope)
        target = 'workflows/configure-onboard.yml'
        key = admission.digest({'source': scope['original_digest'], 'host': scope['host_digest'],
                                'skill': scope['skill'], 'target': target})
        original = {'intent': {'scope': scope, 'derived_root': str(root / 'packages' / key),
                              'derived_digest': 'a' * 64, 'inputs': {}}, 'correlation_key': 'claim1',
                    'purpose': 'configuration', 'result_workflow': target, 'result_job': 'onboard',
                    'result_step': 'session', 'expected_pure_identity': 'b' * 64, 'expected_identity': 'c' * 64,
                    'native_role': 'z-claude'}
        self.assertEqual(installed_recovery.session(original, True, root), (scope, key, root))
        for purpose, workflow, job, step in (
                ('configuration', 'workflows/configure-explain.yml', 'explain', 'session'),
                ('configuration', 'workflows/configure-change.yml', 'change', 'session'),
                ('validation', 'workflows/assess-validate.yml', 'validate', 'validator'),
                ('clarification', 'workflows/assess-clarify.yml', 'clarify', 'question')):
            forged = {**original, 'purpose': purpose, 'result_workflow': workflow, 'result_job': job, 'result_step': step}
            with self.subTest(workflow=workflow), self.assertRaises((ValueError, admission.AdmissionError)):
                installed_recovery.session(forged, True, root)
